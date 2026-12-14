"""The always-on worker: runs every job on its schedule (times in US/Central).

    uv run python -m pipeline.scheduler

Each job is also runnable on its own (see CLAUDE.md commands), so plain cron works too.
A job that is still running when its next turn comes is skipped, never doubled up.
"""

from __future__ import annotations

import logging

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from db.session import get_engine
from pipeline import ingest, postings, weather_job
from pipeline.config import CT
from pipeline.jobs import setup_logging

log = logging.getLogger("gridcast")


def build_scheduler() -> BlockingScheduler:
    engine = get_engine()
    sched = BlockingScheduler(
        timezone=CT,
        job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 120},
    )
    sched.add_job(
        lambda: ingest.run_5min(engine),
        CronTrigger(minute="*/5", second=30, timezone=CT),
        id="ingest_5min",
    )
    watcher = postings.Watcher(engine)
    sched.add_job(
        watcher.tick,
        CronTrigger(minute="*", second=10, timezone=CT),
        id="postings",
        misfire_grace_time=30,
    )
    # Lock tomorrow's forecast before 10:00 CT (three tries; a done day is skipped),
    # snapshot ERCOT's day-ahead forecast just after 10:00, grade hourly.
    from model import grade, issue
    from pipeline import asos, ecmwf, mos, nbm, nbm_grid, wind_region

    for hour, minute in ((8, 15), (9, 20)):
        sched.add_job(
            lambda: nbm.run_live(engine),
            CronTrigger(hour=hour, minute=minute, timezone=CT),
            id=f"nbm_{hour}{minute:02d}",
            misfire_grace_time=600,
        )
    # Airport observations of the last 3 days: per-city forecast bias (features.OBS_CORRECT).
    for hour, minute in ((7, 10), (9, 5)):
        sched.add_job(
            lambda: asos.run_live(engine),
            CronTrigger(hour=hour, minute=minute, timezone=CT),
            id=f"asos_{hour}{minute:02d}",
            misfire_grace_time=600,
        )
    # GFS MOS 06Z run of D-1 (posted ~4-5 AM CT): load linear models' temperature (v9).
    for hour, minute in ((8, 5), (9, 15)):
        sched.add_job(
            lambda: mos.run_live(engine),
            CronTrigger(hour=hour, minute=minute, timezone=CT),
            id=f"gfsmos_{hour}{minute:02d}",
            misfire_grace_time=600,
        )
    # NBM grid 12Z run of D-1 (posted ~7:10 AM CST): solar input (v6).
    for hour, minute in ((8, 40), (9, 28)):
        sched.add_job(
            lambda: nbm_grid.run_live(engine),
            CronTrigger(hour=hour, minute=minute, timezone=CT),
            id=f"nbmgrid_{hour}{minute:02d}",
            misfire_grace_time=600,
        )
    # ECMWF 00Z run (posted ~1:30 AM CT): wind input for models that use it.
    for hour, minute in ((4, 30), (8, 30), (9, 25)):
        sched.add_job(
            lambda: ecmwf.run_live(engine),
            CronTrigger(hour=hour, minute=minute, timezone=CT),
            id=f"ecmwf_{hour}{minute:02d}",
            misfire_grace_time=600,
        )
    # ERCOT regional wind actuals (NP4-742): lags and capacity for regional models.
    sched.add_job(
        lambda: wind_region.run_live(engine),
        CronTrigger(minute=25, timezone=CT),
        id="wind_region_hourly",
        misfire_grace_time=900,
    )
    # each try takes ~4.5 min with v3 (5 regional wind models); the last ends by ~9:56
    for minute in (40, 46, 51):
        sched.add_job(
            lambda: issue.run_job(engine),
            CronTrigger(hour=9, minute=minute, timezone=CT),
            id=f"issue_{minute}",
            misfire_grace_time=240,
        )
    sched.add_job(
        lambda: issue.run_snapshot_job(engine),
        CronTrigger(hour=10, minute=2, timezone=CT),
        id="ercot_snapshot",
        misfire_grace_time=900,
    )
    sched.add_job(
        lambda: grade.run_job(engine),
        CronTrigger(minute=45, timezone=CT),
        id="grade",
    )
    sched.add_job(
        lambda: ingest.run_hourly(engine),
        CronTrigger(minute=20, timezone=CT),
        id="ingest_hourly",
    )
    sched.add_job(
        lambda: weather_job.run(engine),
        CronTrigger(minute=10, timezone=CT),
        id="weather_hourly",
        misfire_grace_time=900,
    )
    # Extra pull just before the 10:00 issue time, so the 12Z HRRR run (the one the
    # backfill assumes, see weather.hrrr_run_for_issue) is stored in time, even in
    # summer when 9:10 CT can be too early for it.
    sched.add_job(
        lambda: weather_job.run(engine),
        CronTrigger(hour=9, minute=35, timezone=CT),
        id="weather_pre_issue",
        misfire_grace_time=600,
    )
    # Nightly: move whole months older than 90 days to the bucket archive. Logged
    # as a job run so a failure shows up as a gap, never crashes the worker.
    sched.add_job(
        lambda: _archive(engine),
        CronTrigger(hour=3, minute=40, timezone=CT),
        id="archive_nightly",
        misfire_grace_time=3600,
    )
    # Weekly: refresh the EIA-860M wind/solar generator list (published monthly).
    sched.add_job(
        lambda: _plants(engine),
        CronTrigger(day_of_week="mon", hour=4, minute=10, timezone=CT),
        id="eia_plants_weekly",
        misfire_grace_time=3600,
    )
    # Weekly: back up locked forecasts, ERCOT snapshots and grades to the bucket.
    sched.add_job(
        lambda: _backup(engine),
        CronTrigger(day_of_week="sun", hour=4, minute=30, timezone=CT),
        id="backup_weekly",
        misfire_grace_time=3600,
    )
    return sched


def _backup(engine) -> None:
    from pipeline import backup
    from pipeline.jobs import job_run

    with job_run(engine, "backup_weekly"):
        backup.run(engine)


def _plants(engine) -> None:
    from pipeline import plants
    from pipeline.jobs import job_run

    with job_run(engine, "eia_plants"):
        plants.run(engine)


def _archive(engine) -> None:
    from datetime import UTC, datetime

    from pipeline import archive
    from pipeline.jobs import job_run

    with job_run(engine, "archive_nightly"):
        archive.run(engine, datetime.now(UTC).date(), vacuum=True)


def main() -> None:
    setup_logging()
    sched = build_scheduler()
    for job in sched.get_jobs():
        log.info("scheduled %s: %s", job.id, job.trigger)
    sched.start()


if __name__ == "__main__":
    main()
