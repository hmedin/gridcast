"""Hourly weather job. Idempotent: upserts only, and HRRR runs already stored are skipped.

    uv run python -m pipeline.weather_job
    uv run python -m pipeline.weather_job --skip-hrrr   # NWS only (fast)

- NWS gridpoint forecasts (next 48 h) for every point, and station observations.
- HRRR: every extended run from the last 24 h that covers tomorrow's whole operating
  day and isn't stored yet. Only the hours of tomorrow's operating day are kept.
- Prunes old NWS forecast pulls, keeping the last pull before each 10:00 CT issue time.
"""

from __future__ import annotations

import argparse
import time
from datetime import datetime

from sqlalchemy import Engine, text

from db.models import WeatherForecast, WeatherObs
from db.session import get_engine
from db.upsert import dedupe, upsert
from pipeline import weather
from pipeline.config import POINTS, STATIONS, UTC, next_operating_day, operating_day_hours
from pipeline.jobs import job_run, log, run_step, setup_logging, with_retries

JOB = "weather_hourly"
FC_KEYS = ["source", "run_time", "point", "valid_time"]

PRUNE_NWS_SQL = text(
    """
    DELETE FROM weather_forecast w
    WHERE w.source = 'nws'
      AND w.run_time < now() - interval '3 days'
      AND (w.point, w.run_time) NOT IN (
          SELECT point, max(run_time)
          FROM weather_forecast
          WHERE source = 'nws'
            AND (run_time AT TIME ZONE 'America/Chicago')::time < time '10:00'
          GROUP BY point, (run_time AT TIME ZONE 'America/Chicago')::date
      )
    """
)


def _write(engine: Engine, model, rows: list[dict], keys: list[str]) -> int:
    rows = dedupe(rows, keys)
    if not rows:
        return 0
    with engine.begin() as conn:
        return upsert(conn, model, rows)


def stored_hrrr_runs(engine: Engine) -> set[datetime]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT DISTINCT run_time FROM weather_forecast "
                "WHERE source = 'hrrr' AND run_time > now() - interval '2 days'"
            )
        ).scalars()
        return {r.astimezone(UTC) for r in rows}


def hrrr_runs_to_fetch(
    now_utc: datetime, stored: set[datetime]
) -> list[tuple[datetime, list[int]]]:
    """(run_time, fxx list) for runs that cover tomorrow's operating day and aren't stored."""
    hours = operating_day_hours(next_operating_day(now_utc))
    todo = []
    for run in weather.latest_extended_runs(now_utc):
        fxx = weather.fxx_for_hours(run, hours)
        if fxx is not None and run not in stored:
            todo.append((run, fxx))
    return todo


def fetch_hrrr_run(engine: Engine, run: datetime, fxx: list[int]) -> int:
    """All forecast hours of one run, written in one go so a run is never half-stored."""
    rows = []
    for f in fxx:
        rows.extend(weather.hrrr_rows_for_fxx(run, f))
    return _write(engine, WeatherForecast, rows, FC_KEYS)


def run(engine: Engine, now_utc: datetime | None = None, skip_hrrr: bool = False) -> None:
    now_utc = now_utc or datetime.now(UTC)
    with job_run(engine, JOB) as problems:
        # HRRR first: it feeds the 9:40 issue; NWS forecasts and observations can wait.
        if not skip_hrrr:
            for run_time, fxx in hrrr_runs_to_fetch(now_utc, stored_hrrr_runs(engine)):
                # Runs finish over ~2 hours; wait until the last hour we need is posted.
                if not weather.hrrr_available(run_time, fxx[-1]):
                    log.info("HRRR %s: f%02d not posted yet, skipping", run_time, fxx[-1])
                    continue
                log.info("HRRR %s: fetching f%02d-f%02d", run_time, fxx[0], fxx[-1])
                run_step(
                    engine,
                    JOB,
                    f"hrrr {run_time:%Y-%m-%d %HZ}",
                    problems,
                    lambda r=run_time, f=fxx: fetch_hrrr_run(engine, r, f),
                )

        nws_rows: list[dict] = []
        for p in POINTS:
            try:
                nws_rows.extend(with_retries(weather.fetch_nws_forecast, p, now_utc))
            except Exception as exc:  # noqa: BLE001 - logged as a gap below
                problems.append(f"nws {p.name}: {type(exc).__name__}")
        run_step(
            engine,
            JOB,
            "nws_forecast",
            problems,
            lambda: _write(engine, WeatherForecast, nws_rows, FC_KEYS),
        )

        obs_rows: list[dict] = []
        for s in STATIONS:
            try:
                obs_rows.extend(with_retries(weather.fetch_nws_obs, s, now_utc))
            except Exception as exc:  # noqa: BLE001
                problems.append(f"obs {s}: {type(exc).__name__}")
        run_step(
            engine,
            JOB,
            "nws_obs",
            problems,
            lambda: _write(engine, WeatherObs, obs_rows, ["station", "obs_time"]),
        )

        with engine.begin() as conn:
            pruned = conn.execute(PRUNE_NWS_SQL).rowcount
        log.info("pruned %s old NWS rows", pruned)
        clean_hrrr_cache()


def clean_hrrr_cache(max_age_h: int = 48) -> None:
    """Herbie leaves small index files behind; delete ones older than ``max_age_h``."""
    cutoff = time.time() - max_age_h * 3600
    for f in weather.HRRR_DIR.rglob("*"):
        if f.is_file() and f.stat().st_mtime < cutoff:
            f.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-hrrr", action="store_true")
    args = parser.parse_args()
    setup_logging()
    run(get_engine(), skip_hrrr=args.skip_hrrr)


if __name__ == "__main__":
    main()
