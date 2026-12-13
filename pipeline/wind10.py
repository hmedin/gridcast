"""HRRR 10 m wind at the 40 weather points, for the HRRR run each forecast uses.

Load experiment input (wind chill, ventilation), kept in its own table so the main
weather rows, older months of which live in the archive, stay untouched. Same run
choice as the main HRRR backfill (weather.hrrr_run_for_issue), so no leakage: only
runs fully posted before issue time.

    uv run python -m pipeline.wind10 --start 2024-12-12 --end 2026-12-15 --parallel 6
"""

from __future__ import annotations

import argparse
import logging
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd

from db.models import WeatherWind10
from db.upsert import dedupe, upsert
from pipeline import weather
from pipeline.config import POINTS, operating_day_hours
from pipeline.jobs import setup_logging, with_retries

log = logging.getLogger("gridcast")
SEARCH = ":(UGRD|VGRD):10 m above"
KEYS = ["run_time", "point", "valid_time"]
_IDX: list[tuple] | None = None


def rows_for_fxx(run_time: datetime, fxx: int) -> list[dict]:
    global _IDX
    h = weather._herbie(run_time, fxx)
    if h.grib is None:
        raise FileNotFoundError(f"HRRR {run_time:%Y-%m-%d %HZ} f{fxx:02d} not available")
    ds = h.xarray(SEARCH, remove_grib=True)
    f = weather._field_by_shortname(ds if isinstance(ds, list) else [ds])
    u_name = next((n for n in ("10u", "u10", "u") if n in f), "10u")
    v_name = next((n for n in ("10v", "v10", "v") if n in f), "10v")
    if u_name not in f or v_name not in f:
        raise KeyError(f"HRRR 10 m wind missing: {sorted(f)}")
    if _IDX is None:
        da = f[u_name]
        _IDX = weather.nearest_indices(da.latitude.values, da.longitude.values, POINTS)
    lons = np.array([p.lon for p in POINTS])

    def at(name: str) -> np.ndarray:
        vals = f[name].values
        return np.array([vals[i] for i in _IDX], dtype=float)

    u, v = weather.rotate_to_earth(at(u_name), at(v_name), lons)
    speed, direction = weather.wind_speed_dir(u, v)
    run = pd.Timestamp(run_time).tz_convert("UTC")
    valid = (run + pd.Timedelta(hours=fxx)).to_pydatetime()
    return [
        {
            "run_time": run.to_pydatetime(),
            "point": p.name,
            "valid_time": valid,
            "wind_speed_10m": weather._f(speed[i]),
            "wind_dir_10m": weather._f(direction[i]),
        }
        for i, p in enumerate(POINTS)
    ]


def fetch_day(day: date) -> tuple[date, list[dict]]:
    run = weather.hrrr_run_for_issue(day)
    fxx = weather.fxx_for_hours(run, operating_day_hours(day)) or []
    rows: list[dict] = []
    for f in fxx:
        rows.extend(with_retries(rows_for_fxx, run, f))
    return day, rows


def stored_runs(engine) -> set:
    from sqlalchemy import text

    with engine.connect() as conn:
        return {
            pd.Timestamp(r).tz_convert("UTC")
            for r in conn.execute(text("SELECT DISTINCT run_time FROM weather_wind10")).scalars()
        }


def backfill(engine, start: date, end: date, parallel: int = 4) -> None:
    have = stored_runs(engine)
    days = [start + timedelta(days=k) for k in range((end - start).days)]
    todo = [d for d in days if pd.Timestamp(weather.hrrr_run_for_issue(d)) not in have]
    log.info("wind10: %d days to fetch (%d stored)", len(todo), len(days) - len(todo))
    with ProcessPoolExecutor(parallel) as pool:
        futures = {pool.submit(fetch_day, d): d for d in todo}
        for i, fut in enumerate(as_completed(futures), 1):
            d = futures[fut]
            try:
                _, rows = fut.result()
            except Exception as exc:  # noqa: BLE001 - logged; a rerun picks the day up again
                log.warning("wind10 %s failed: %s", d, exc)
                continue
            if rows:
                with engine.begin() as conn:
                    upsert(conn, WeatherWind10, dedupe(rows, KEYS))
            if i % 10 == 0:
                log.info("wind10 %s: %d rows (%d/%d)", d, len(rows), i, len(todo))


def run_live(engine) -> None:
    """Store 10 m wind for tomorrow's HRRR run. Idempotent; scheduled before the issue."""
    from pipeline.config import CT
    from pipeline.jobs import job_run, run_step

    day = datetime.now(UTC).astimezone(CT).date() + timedelta(days=1)

    def step() -> int:
        _, rows = fetch_day(day)
        if not rows:
            raise RuntimeError(f"no HRRR 10 m wind for {day} yet")
        with engine.begin() as conn:
            return upsert(conn, WeatherWind10, dedupe(rows, KEYS))

    with job_run(engine, "wind10") as problems:
        run_step(engine, "wind10", f"wind10 {day}", problems, step)


def main() -> None:
    from db.session import get_engine

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--start", type=date.fromisoformat, required=True)
    p.add_argument("--end", type=date.fromisoformat, required=True)
    p.add_argument("--parallel", type=int, default=4)
    a = p.parse_args()
    setup_logging()
    backfill(get_engine(), a.start, a.end, a.parallel)


if __name__ == "__main__":
    main()
