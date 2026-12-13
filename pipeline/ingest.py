"""ERCOT ingest. Idempotent: every write is an upsert, so re-running is safe.

    uv run python -m pipeline.ingest            # the 5-minute job
    uv run python -m pipeline.ingest --hourly   # hourly settled load + day-ahead prices

5-minute: real-time load, fuel mix, real-time prices, and reserves (PRC) + frequency.
ERCOT's posted reports (load/solar/wind forecasts, solar/wind actuals + HSL, outages,
hourly load, day-ahead prices) are fetched by pipeline.postings as soon as they post.
Hourly: ERCOT's hourly actual load (used for grading) and day-ahead prices, which
only change once a day, so polling them every 5 minutes would be wasted work.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from datetime import date, datetime, timedelta

import pandas as pd
from sqlalchemy import Engine

from db.models import (
    ErcotForecastLatest,
    ErcotFuelMix,
    ErcotGridConditions,
    ErcotLoad,
    ErcotLoadZone,
    ErcotRenewables,
    ErcotSpp,
    ErcotSupplyOutlook,
)
from db.session import get_engine
from db.upsert import dedupe, upsert
from pipeline import ercot
from pipeline.config import CT, UTC
from pipeline.jobs import job_run, run_step, setup_logging

RT_WINDOW_MIN = 45


def _writer(engine: Engine, model, fetch: Callable[[], list]) -> Callable[[], int]:
    keys = [c.name for c in model.__table__.primary_key.columns]

    def step() -> int:
        rows = dedupe(fetch(), keys)
        if not rows:
            return 0
        with engine.begin() as conn:
            return upsert(conn, model, rows)

    return step


def days_to_pull(now_utc: datetime) -> list[date]:
    """Today in Central time, plus yesterday during the first hour so its tail isn't missed."""
    local = now_utc.astimezone(CT)
    days = [local.date()]
    if local.hour == 0:
        days.insert(0, local.date() - timedelta(days=1))
    return days


def run_5min(engine: Engine, now_utc: datetime | None = None) -> None:
    now_utc = now_utc or datetime.now(UTC)
    with job_run(engine, "ingest_5min") as problems:
        for day in days_to_pull(now_utc):
            run_step(
                engine,
                "ingest_5min",
                f"load_5min {day}",
                problems,
                _writer(engine, ErcotLoad, lambda d=day: ercot.fetch_load_5min(d)),
            )
            run_step(
                engine,
                "ingest_5min",
                f"fuel_mix {day}",
                problems,
                _writer(engine, ErcotFuelMix, lambda d=day: ercot.fetch_fuel_mix(d)),
            )

        # Only the last 45 minutes of real-time prices; the hourly job re-pulls whole days.
        now = pd.Timestamp(now_utc).tz_convert(CT)
        run_step(
            engine,
            "ingest_5min",
            "spp_rt recent",
            problems,
            _writer(
                engine,
                ErcotSpp,
                lambda: ercot.fetch_spp(now - pd.Timedelta(minutes=RT_WINDOW_MIN), "RT", end=now),
            ),
        )

        run_step(
            engine,
            "ingest_5min",
            "grid_conditions",
            problems,
            _writer(engine, ErcotGridConditions, ercot.fetch_grid_conditions),
        )


def load_hourly_step(engine: Engine, day: date) -> Callable[[], int]:
    """System total and per-zone hourly load from one download."""

    def step() -> int:
        total, zones = ercot.fetch_load_hourly_both(day)
        with engine.begin() as conn:
            n = upsert(conn, ErcotLoad, dedupe(total, ["interval_start", "resolution_min"]))
            n += upsert(conn, ErcotLoadZone, dedupe(zones, ["interval_start", "zone"]))
        return n

    return step


def _renewables_step(engine: Engine, target: str) -> Callable[[], int]:
    def step() -> int:
        actuals, forecasts = ercot.fetch_renewables_latest(target)
        with engine.begin() as conn:
            n = upsert(conn, ErcotRenewables, dedupe(actuals, ["target", "interval_start"]))
            n += upsert(conn, ErcotForecastLatest, dedupe(forecasts, ["target", "interval_start"]))
        return n

    return step


def run_hourly(engine: Engine, now_utc: datetime | None = None) -> None:
    now_utc = now_utc or datetime.now(UTC)
    today = now_utc.astimezone(CT).date()
    with job_run(engine, "ingest_hourly") as problems:
        # Hourly actual load is published the next day; re-pull the last 3 days
        # so late postings and revisions are picked up.
        for back in (1, 2, 3):
            day = today - timedelta(days=back)
            run_step(
                engine,
                "ingest_hourly",
                f"load_hourly {day}",
                problems,
                load_hourly_step(engine, day),
            )
        for day in days_to_pull(now_utc):
            run_step(
                engine,
                "ingest_hourly",
                f"spp_rt {day}",
                problems,
                _writer(engine, ErcotSpp, lambda d=day: ercot.fetch_spp(d, "RT")),
            )
        run_step(
            engine,
            "ingest_hourly",
            "supply_outlook",
            problems,
            _writer(engine, ErcotSupplyOutlook, ercot.fetch_supply_outlook),
        )
        # Day-ahead prices for tomorrow appear early afternoon; today's are settled.
        for day in (today, today + timedelta(days=1)):
            run_step(
                engine,
                "ingest_hourly",
                f"spp_da {day}",
                problems,
                _writer(engine, ErcotSpp, lambda d=day: _da_or_empty(d)),
            )


DA_PUBLISHED_BY_LOCAL_HOUR = 14  # ERCOT posts next-day DAM prices around 13:30 CT


def _da_or_empty(day: date) -> list:
    """Tomorrow's day-ahead prices don't exist before ~13:30 CT; that's not a gap."""
    now_local = datetime.now(CT)
    if day > now_local.date() and now_local.hour < DA_PUBLISHED_BY_LOCAL_HOUR:
        return []
    return ercot.fetch_spp(day, "DA")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hourly", action="store_true", help="run the hourly ERCOT pulls")
    args = parser.parse_args()
    setup_logging()
    engine = get_engine()
    if args.hourly:
        run_hourly(engine)
    else:
        run_5min(engine)


if __name__ == "__main__":
    main()
