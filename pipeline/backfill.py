"""Backfill history. Resumable and idempotent: days already stored are skipped, so it
can be stopped, restarted, or split across machines by date range.

    uv run python -m pipeline.backfill --start 2026-06-12 --parallel 4
    uv run python -m pipeline.backfill --start 2024-12-12 --end 2026-06-12 --skip-ercot

Parts (each can be skipped):
- load:  ERCOT hourly actual load from --load-start (default 2022-01-01), by month.
- ercot: for each operating day in [--start, --end]: ERCOT's day-ahead forecast
         snapshot, its last forecast before each hour, and solar/wind actuals + HSL.
- hrrr:  for each operating day in [--start, --end]: the HRRR run a live forecast would
         have used (see weather.hrrr_run_for_issue), at all weather points.
"""

from __future__ import annotations

import argparse
import os
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import date, datetime, timedelta

import pandas as pd
from sqlalchemy import Engine, insert, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from db.models import (
    ErcotForecastLatest,
    ErcotForecastSnapshot,
    ErcotFuelMix,
    ErcotLoad,
    ErcotLoadZone,
    ErcotRenewables,
    ErcotSpp,
    JobGap,
    WeatherForecast,
)
from db.session import get_engine
from db.upsert import dedupe, upsert
from pipeline import archive, ercot, weather
from pipeline import ercot_history as eh
from pipeline import fuel_mix_history as fmh
from pipeline.config import CT, TARGETS, UTC, issue_time, operating_day_hours
from pipeline.jobs import job_run, log, setup_logging, with_retries

JOB = "backfill"


def days(start: date, end: date) -> list[date]:
    """Operating days in [start, end)."""
    return [start + timedelta(days=i) for i in range((end - start).days)]


def month_starts(start: date, end: date) -> list[date]:
    out, d = [], start.replace(day=1)
    while d < end:
        out.append(d)
        d = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
    return out


def _resolve(conn, dataset: str) -> None:
    """A day that now succeeded closes any gap logged for it earlier."""
    conn.execute(
        text("UPDATE job_gap SET resolved_at = now() WHERE dataset = :d AND resolved_at IS NULL"),
        {"d": dataset},
    )


def _gap(engine: Engine, dataset: str, err: Exception) -> None:
    msg = f"{type(err).__name__}: {err}"[:2000]
    log.warning("%s failed: %s", dataset, msg)
    with engine.begin() as conn:
        conn.execute(insert(JobGap).values(job=JOB, dataset=dataset, error=msg))


# --- ERCOT hourly load -----------------------------------------------------


def backfill_load(engine: Engine, api, start: date, end: date) -> None:
    for m in month_starts(start, end):
        m_end = min((m.replace(day=28) + timedelta(days=4)).replace(day=1), end)
        expected = sum(len(operating_day_hours(d)) for d in days(m, m_end))
        with engine.connect() as conn:
            have = conn.execute(
                text(
                    "SELECT count(*) / 8 FROM ercot_load_zone "  # 8 zones per hour
                    "WHERE interval_start >= :a AND interval_start < :b"
                ),
                {"a": operating_day_hours(m)[0], "b": operating_day_hours(m_end)[0]},
            ).scalar_one()
        if have >= expected:
            continue
        try:
            rows, zones = with_retries(eh.fetch_load_hourly_range_both, api, m, m_end)
            with engine.begin() as conn:
                upsert(conn, ErcotLoad, dedupe(rows, ["interval_start", "resolution_min"]))
                upsert(conn, ErcotLoadZone, dedupe(zones, ["interval_start", "zone"]))
            log.info("load %s: %s rows", m.strftime("%Y-%m"), len(rows))
        except Exception as exc:  # noqa: BLE001
            _gap(engine, f"load_hourly {m:%Y-%m}", exc)


# --- ERCOT forecasts + renewables actuals ----------------------------------


def in_window(rows: list[dict], start: date, end: date) -> list[dict]:
    """Keep rows whose interval starts inside operating days [start, end)."""
    a, b = operating_day_hours(start)[0], operating_day_hours(end)[0]
    return [r for r in rows if a <= r["interval_start"] < b]


def backfill_prices(engine: Engine, start: date, end: date) -> None:
    """Real-time (15-min) and day-ahead (hourly) prices at hubs and load zones.

    ERCOT's yearly files cover most of the window in one download each; days the
    yearly file doesn't reach yet are fetched one day at a time.
    """
    client = ercot._client()
    for market, yearly in (("RT", client.get_rtm_spp), ("DA", client.get_dam_spp)):
        covered_to = start
        for year in range(start.year, end.year + 1):
            try:
                rows = in_window(ercot.spp_rows(with_retries(yearly, year), market), start, end)
            except Exception as exc:  # noqa: BLE001
                _gap(engine, f"spp_{market} {year}", exc)
                continue
            with engine.begin() as conn:
                upsert(conn, ErcotSpp, dedupe(rows, ["market", "location", "interval_start"]))
            if rows:
                last = max(r["interval_start"] for r in rows).astimezone(CT).date()
                covered_to = max(covered_to, last + timedelta(days=1))
            log.info("prices %s %s: %s rows", market, year, len(rows))
        for d in days(covered_to, min(end, datetime.now(CT).date() + timedelta(days=1))):
            try:
                rows = in_window(with_retries(ercot.fetch_spp, d, market), d, d + timedelta(days=1))
                with engine.begin() as conn:
                    upsert(conn, ErcotSpp, dedupe(rows, ["market", "location", "interval_start"]))
                log.info("prices %s %s: %s rows (daily)", market, d, len(rows))
            except Exception as exc:  # noqa: BLE001
                _gap(engine, f"spp_{market} {d}", exc)


def backfill_fuel_mix(engine: Engine, start: date, end: date) -> None:
    """15-minute generation by fuel from ERCOT's yearly spreadsheet (about monthly)."""
    for year in range(start.year, end.year + 1):
        try:
            path = with_retries(fmh.fetch_year, year)
            sheets = fmh.month_sheets(path, start, end)
        except Exception as exc:  # noqa: BLE001
            _gap(engine, f"fuel_mix {year}", exc)
            continue
        for df in sheets:
            month = pd.to_datetime(df["Date"]).min().strftime("%Y-%m")
            try:
                rows = fmh.sheet_rows(df)
                with engine.begin() as conn:
                    upsert(conn, ErcotFuelMix, dedupe(rows, ["interval_start", "fuel"]))
                log.info("fuel mix %s: %s rows", month, len(rows))
            except Exception as exc:  # noqa: BLE001
                _gap(engine, f"fuel_mix {month}", exc)


def snapshot_days_done(engine: Engine, start: date, end: date) -> set[date]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT operating_day FROM ercot_forecast_snapshot "
                "WHERE operating_day >= :a AND operating_day < :b "
                "GROUP BY operating_day HAVING count(DISTINCT target) = 3"
            ),
            {"a": start, "b": end},
        ).scalars()
        return set(rows)


def backfill_ercot(engine: Engine, api, start: date, end: date) -> None:
    """For each operating day D: postings published on D-1 (snapshot) and on D (last
    forecast before each hour of D, and actuals)."""
    done = snapshot_days_done(engine, start, end)
    now = datetime.now(UTC)
    # Never snapshot a day before its issue time: that's the live issue job's moment,
    # and an earlier posting would pre-empt it (snapshots are append-only).
    todo = [d for d in days(start, end) if d not in done and issue_time(d) <= now]
    log.info("ercot: %s days to do, %s already stored", len(todo), len(done))
    cache: dict[tuple[str, date], object] = {}

    def postings(target: str, published_on: date):
        key = (target, published_on)
        if key not in cache:
            cache[key] = with_retries(eh.fetch_postings, api, target, published_on)
        return cache[key]

    today_ct = datetime.now(CT).date()
    for i, d in enumerate(todo, 1):
        try:
            snaps, latest, actuals = [], [], []
            for target in TARGETS:
                prev = postings(target, d - timedelta(days=1))
                prev_p = (
                    eh.load_postings(prev)
                    if target == "load"
                    else eh.renewable_postings(prev, target)
                )
                snaps += eh.day_ahead_snapshot(prev_p, target, d)
                if d < today_ct:  # day D's own postings exist only once D has happened
                    same = postings(target, d)
                    same_p = (
                        eh.load_postings(same)
                        if target == "load"
                        else eh.renewable_postings(same, target)
                    )
                    both = pd.concat([prev_p, same_p], ignore_index=True)
                    latest += eh.last_before_each_hour(both, target, d)
                    if target != "load":
                        actuals += eh.renewable_actuals(same, target)
            with engine.begin() as conn:
                if snaps:
                    conn.execute(
                        pg_insert(ErcotForecastSnapshot).values(snaps).on_conflict_do_nothing()
                    )
                upsert(conn, ErcotForecastLatest, dedupe(latest, ["target", "interval_start"]))
                upsert(conn, ErcotRenewables, dedupe(actuals, ["target", "interval_start"]))
                _resolve(conn, f"ercot_postings {d}")
            if i % 10 == 0 or i == len(todo):
                log.info("ercot: %s/%s days (through %s)", i, len(todo), d)
        except Exception as exc:  # noqa: BLE001
            _gap(engine, f"ercot_postings {d}", exc)
        # Each day's postings are reused for the next day's snapshot; drop older ones.
        for key in [k for k in cache if k[1] < d - timedelta(days=1)]:
            del cache[key]


# --- HRRR ------------------------------------------------------------------


def hrrr_day(day: date) -> tuple[date, datetime, list[dict]]:
    """Worker: download and extract the HRRR run used for ``day`` (runs in a subprocess)."""
    run = weather.hrrr_run_for_issue(day)
    fxx = weather.fxx_for_hours(run, operating_day_hours(day))
    rows: list[dict] = []
    for f in fxx:
        rows.extend(with_retries(weather.hrrr_rows_for_fxx, run, f))
    return day, run, rows


def stored_hrrr_runs_between(engine: Engine, start: date, end: date) -> set[datetime]:
    """HRRR runs already stored for these days, in Postgres or in the bucket archive."""
    a = operating_day_hours(start - timedelta(days=2))[0]
    b = operating_day_hours(end)[0]
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT DISTINCT run_time FROM weather_forecast WHERE source = 'hrrr' "
                "AND run_time >= :a AND run_time < :b"
            ),
            {"a": a, "b": b},
        ).scalars()
        runs = {r.astimezone(UTC) for r in rows}
    if os.environ.get("ARCHIVE_BUCKET"):
        cold = archive.read_archive("weather_forecast", a, b + timedelta(days=2))
        if len(cold):
            cold = cold[
                (cold["source"] == "hrrr") & (cold["run_time"] >= a) & (cold["run_time"] < b)
            ]
            runs |= {
                pd.Timestamp(r).to_pydatetime().astimezone(UTC) for r in cold["run_time"].unique()
            }
    return runs


def live_weather_running(engine: Engine) -> bool:
    with engine.connect() as conn:
        return bool(
            conn.execute(
                text(
                    "SELECT 1 FROM job_run WHERE job = 'weather_hourly' AND status = 'running' "
                    "AND started_at > now() - interval '30 minutes' LIMIT 1"
                )
            ).first()
        )


def backfill_hrrr(
    engine: Engine, start: date, end: date, parallel: int, yield_to_live: bool
) -> None:
    stored = stored_hrrr_runs_between(engine, start, end)
    todo = [d for d in days(start, end) if weather.hrrr_run_for_issue(d) not in stored]
    log.info("hrrr: %s days to do, %s parallel", len(todo), parallel)
    if not todo:
        return
    t0, finished = time.time(), 0
    with ProcessPoolExecutor(max_workers=parallel) as pool:
        pending = iter(todo)
        futures = {}

        def submit_next() -> None:
            d = next(pending, None)
            if d is None:
                return
            while yield_to_live and live_weather_running(engine):
                log.info("hrrr: live weather job running, waiting")
                time.sleep(60)
            futures[pool.submit(hrrr_day, d)] = d

        for _ in range(parallel):
            submit_next()
        while futures:
            fut = next(as_completed(futures))
            d = futures.pop(fut)
            try:
                _, run, rows = fut.result()
                with engine.begin() as conn:
                    upsert(
                        conn,
                        WeatherForecast,
                        dedupe(rows, ["source", "run_time", "point", "valid_time"]),
                    )
                    _resolve(conn, f"hrrr {d}")
                finished += 1
                rate = (time.time() - t0) / finished
                log.info(
                    "hrrr %s (run %s): %s rows, %s/%s, ~%.0f min left",
                    d,
                    f"{run:%m-%d %HZ}",
                    len(rows),
                    finished,
                    len(todo),
                    rate * (len(todo) - finished) / 60,
                )
            except Exception as exc:  # noqa: BLE001
                _gap(engine, f"hrrr {d}", exc)
            submit_next()


# --- CLI -------------------------------------------------------------------


def main() -> None:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    today = datetime.now(CT).date()
    p.add_argument("--start", type=date.fromisoformat, default=today - timedelta(days=183))
    p.add_argument(
        "--end",
        type=date.fromisoformat,
        default=today + timedelta(days=1),
        help="exclusive; default tomorrow (today's operating day included)",
    )
    p.add_argument("--load-start", type=date.fromisoformat, default=date(2022, 1, 1))
    p.add_argument("--parallel", type=int, default=1, help="HRRR days downloaded at once")
    p.add_argument("--skip-load", action="store_true")
    p.add_argument("--skip-ercot", action="store_true")
    p.add_argument("--skip-hrrr", action="store_true")
    p.add_argument("--prices", action="store_true", help="also backfill RT and DA prices")
    p.add_argument("--fuel-mix", action="store_true", help="also backfill fuel mix")
    p.add_argument(
        "--yield-to-live",
        action="store_true",
        help="pause HRRR work while the live weather job runs (use on the server)",
    )
    a = p.parse_args()
    setup_logging()
    engine = get_engine()
    with job_run(engine, JOB):
        if not (a.skip_load and a.skip_ercot):
            api = eh.api_client()
            if not a.skip_load:
                backfill_load(engine, api, a.load_start, min(a.end, today))
            if not a.skip_ercot:
                backfill_ercot(engine, api, a.start, a.end)
        if a.prices:
            backfill_prices(engine, a.start, a.end)
        if a.fuel_mix:
            backfill_fuel_mix(engine, a.start, a.end)
        if not a.skip_hrrr:
            backfill_hrrr(engine, a.start, a.end, a.parallel, a.yield_to_live)


if __name__ == "__main__":
    main()
