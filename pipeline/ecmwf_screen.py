"""ECMWF IFS point forecasts from Open-Meteo's previous-runs API, to SCREEN whether
ECMWF is worth a bulk download (docs/BACKTEST.md). Free for non-commercial use.

No leakage, conservatively: Open-Meteo assembles "previous_dayN" by lead time, so
every hour of operating day D is taken from runs started on UTC day D-2 (day2 for
hours on UTC date D, day3 for hours on D+1). Those runs are all available well
before 10:00 CT on D-1; a live forecast would have newer runs, so this understates
ECMWF's value. Stored as source 'ecmwf_om' with run_time = D-2 00:00 UTC (a marker).
Wind is at 100 m, stored in the 80 m columns.

    uv run python -m pipeline.ecmwf_screen --start 2024-11-01 --end 2026-12-13
"""

from __future__ import annotations

import argparse
import logging
import time
from datetime import UTC, date, datetime, timedelta

import pandas as pd
import requests

from db.models import WeatherForecast
from db.session import get_engine
from db.upsert import dedupe, upsert
from pipeline.config import POINTS, operating_day_hours
from pipeline.jobs import setup_logging, with_retries

log = logging.getLogger("gridcast")
SOURCE = "ecmwf_om"
URL = "https://previous-runs-api.open-meteo.com/v1/forecast"
VARS = {
    "temperature_2m": "temp_c",
    "dew_point_2m": "dewpoint_c",
    "wind_speed_100m": "wind_speed_80m",
    "wind_direction_100m": "wind_dir_80m",
    "shortwave_radiation": "ghi_wm2",
    "cloud_cover": "cloud_pct",
}


def fetch(points, start: date, end: date) -> dict[str, pd.DataFrame]:
    """{point name: frame indexed by UTC hour, columns '<var>_previous_day2/3'}."""
    hourly = [f"{v}_previous_day{n}" for n in (2, 3) for v in VARS]
    r = requests.get(
        URL,
        params={
            "latitude": ",".join(str(p.lat) for p in points),
            "longitude": ",".join(str(p.lon) for p in points),
            "hourly": ",".join(hourly),
            "models": "ecmwf_ifs025",
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "wind_speed_unit": "ms",
            "timezone": "UTC",
        },
        timeout=120,
        headers={"User-Agent": "gridcast"},
    )
    r.raise_for_status()
    data = r.json()
    data = data if isinstance(data, list) else [data]
    out = {}
    for p, d in zip(points, data, strict=True):
        h = d["hourly"]
        df = pd.DataFrame({k: v for k, v in h.items() if k != "time"})
        df.index = pd.to_datetime(h["time"]).tz_localize("UTC")
        out[p.name] = df
    return out


def day_rows(frames: dict[str, pd.DataFrame], day: date) -> list[dict]:
    """Rows for operating day ``day``, every hour from runs on UTC day D-2."""
    hours = operating_day_hours(day)
    run = datetime(day.year, day.month, day.day, tzinfo=UTC) - timedelta(days=2)
    rows = []
    for point, df in frames.items():
        for t in hours:
            n = 2 + (t.date() - day).days  # UTC date D -> day2, D+1 -> day3
            if t not in df.index:
                continue
            vals = {col: df.at[t, f"{v}_previous_day{n}"] for v, col in VARS.items()}
            rows.append(
                {
                    "source": SOURCE,
                    "run_time": run,
                    "point": point,
                    "valid_time": t.to_pydatetime(),
                    **{k: (None if pd.isna(x) else float(x)) for k, x in vals.items()},
                }
            )
    return rows


def backfill(engine, start: date, end: date) -> None:
    span = timedelta(days=60)
    a = start
    while a < end:
        b = min(a + span, end)
        frames: dict[str, pd.DataFrame] = {}
        for i in range(0, len(POINTS), 10):
            frames |= with_retries(fetch, POINTS[i : i + 10], a, b + timedelta(days=1))
            time.sleep(2)  # be gentle with the free API
        rows = []
        for k in range((b - a).days):
            rows += day_rows(frames, a + timedelta(days=k))
        rows = dedupe(rows, ["source", "run_time", "point", "valid_time"])
        with engine.begin() as conn:
            upsert(conn, WeatherForecast, rows)
        log.info("ecmwf_om %s..%s: %d rows", a, b, len(rows))
        a = b


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--start", type=date.fromisoformat, required=True)
    p.add_argument("--end", type=date.fromisoformat, required=True)
    a = p.parse_args()
    setup_logging()
    backfill(get_engine(), a.start, a.end)


if __name__ == "__main__":
    main()
