"""ERCOT hourly wind output and HSL by geographic region (NP4-742-CD), for per-region
wind models (docs/BACKTEST.md suggestion 5).

Each posting carries several days of hourly actuals; the backfill takes day D from
the next day's last posting (around 23:55 CT), the first that has all of D.

    uv run python -m pipeline.wind_region --start 2024-11-01 --end 2026-12-13
"""

from __future__ import annotations

import argparse
import logging
import time
from datetime import date, timedelta

import pandas as pd
from sqlalchemy import text

from db.models import ErcotWindRegion
from db.session import get_engine
from db.upsert import dedupe, upsert
from pipeline.config import operating_day_hours
from pipeline.jobs import setup_logging, with_retries
from pipeline.schema import require

log = logging.getLogger("gridcast")
REGIONS = ("PANHANDLE", "COASTAL", "SOUTH", "WEST", "NORTH")


def region_rows(df: pd.DataFrame, day: date | None) -> list[dict]:
    """Rows for ``day``'s hours (every hour with an actual if ``day`` is None):
    actual output (GEN) and HSL per region."""
    hours = set(operating_day_hours(day)) if day is not None else None
    starts = pd.to_datetime(df["Interval Start"], utc=True)
    rows = []
    # regional capacity is only published as "COP HSL <region>" (plant operating
    # plans); there is no plain "HSL <region>" column, in old postings or new
    require(
        df.columns,
        ["Interval Start", *(f"{k} {r}" for r in REGIONS for k in ("GEN", "COP HSL"))],
        "ERCOT wind by region (NP4-742-CD)",
    )
    for region in REGIONS:
        gen, hsl = f"GEN {region}", f"COP HSL {region}"
        for t, g, h in zip(starts, df[gen], df[hsl], strict=True):
            if (hours is None or t in hours) and pd.notna(g):
                rows.append(
                    {
                        "interval_start": t.to_pydatetime(),
                        "region": region,
                        "actual_mw": float(g),
                        "hsl_mw": None if pd.isna(h) else float(h),
                    }
                )
    return rows


def backfill(engine, start: date, end: date, need_hsl: bool = False) -> None:
    """Fetch missing days; with ``need_hsl`` also days stored without regional HSL."""
    from pipeline.ercot_history import api_client

    col = "hsl_mw" if need_hsl else "*"
    with engine.connect() as conn:
        have = {
            r[0]
            for r in conn.execute(
                text(
                    "SELECT (interval_start AT TIME ZONE 'America/Chicago')::date d "
                    "FROM ercot_wind_region "
                    f"GROUP BY 1 HAVING count({col}) >= 5 * 24"
                )
            )
        }
    days = [
        start + timedelta(days=k)
        for k in range((end - start).days)
        if start + timedelta(days=k) not in have
    ]
    log.info("wind_region: %d days to fetch", len(days))
    api = api_client()
    for i, d in enumerate(days, 1):
        # the next day's last posting: day d's own 23:55 posting lacks its final hour
        a = pd.Timestamp(d + timedelta(days=1), tz="US/Central") + pd.Timedelta(hours=23)
        try:
            df = with_retries(
                api.get_wind_actual_and_forecast_by_geographical_region_hourly,
                a,
                end=a + pd.Timedelta(minutes=59),
            )
            rows = dedupe(region_rows(df, d), ["interval_start", "region"])
            with engine.begin() as conn:
                upsert(conn, ErcotWindRegion, rows)
        except Exception as exc:  # noqa: BLE001 - logged, the next run retries the day
            log.warning("wind_region %s failed: %s", d, exc)
            continue
        if i % 30 == 0 or not rows:
            log.info("wind_region %s: %d rows (%d/%d)", d, len(rows), i, len(days))
        time.sleep(1.0)  # stay under the API's rate limit


def run_live(engine) -> None:
    """Store the hourly actuals in ERCOT's newest regional posting (it repeats the
    last two days). Idempotent; scheduled hourly."""
    from pipeline.ercot_history import api_client
    from pipeline.jobs import job_run, run_step

    def step() -> int:
        now = pd.Timestamp.now(tz="US/Central")
        df = api_client().get_wind_actual_and_forecast_by_geographical_region_hourly(
            now - pd.Timedelta(hours=2), end=now
        )
        if df.empty:
            raise RuntimeError("no regional wind posting in the last 2 hours")
        latest = df[df["Publish Time"] == df["Publish Time"].max()]
        rows = dedupe(region_rows(latest, None), ["interval_start", "region"])
        with engine.begin() as conn:
            return upsert(conn, ErcotWindRegion, rows)

    with job_run(engine, "wind_region") as problems:
        run_step(engine, "wind_region", "regional wind", problems, step)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--start", type=date.fromisoformat, required=True)
    p.add_argument("--end", type=date.fromisoformat, required=True)
    p.add_argument("--need-hsl", action="store_true", help="refetch days stored without HSL")
    a = p.parse_args()
    setup_logging()
    backfill(get_engine(), a.start, a.end, a.need_hsl)


if __name__ == "__main__":
    main()
