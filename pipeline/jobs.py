"""Retries, job-run bookkeeping and gap logging shared by every job.

CLAUDE.md: jobs are idempotent, retry API failures, and log gaps instead of crashing.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from sqlalchemy import Engine, insert, update
from tenacity import before_sleep_log, retry, stop_after_attempt, wait_exponential

from db.models import JobGap, JobRun
from pipeline.config import UTC

log = logging.getLogger("gridcast")


def with_retries[T](fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """Call ``fn`` up to 4 times with exponential backoff (2s, 4s, 8s)."""
    wrapped = retry(
        stop=stop_after_attempt(4),
        wait=wait_exponential(multiplier=2, min=2, max=30),
        reraise=True,
        before_sleep=before_sleep_log(log, logging.WARNING),
    )(fn)
    return wrapped(*args, **kwargs)


@contextmanager
def job_run(engine: Engine, job: str) -> Iterator[list[str]]:
    """Record a job run. Yields a list the job appends failure notes to.

    The run is 'ok' if no step failed, otherwise 'failed' with the notes as its message.
    An unexpected exception is recorded and re-raised.
    """
    with engine.begin() as conn:
        run_id = conn.execute(
            insert(JobRun).values(job=job, status="running").returning(JobRun.id)
        ).scalar_one()
    problems: list[str] = []
    status, message = "ok", None
    try:
        yield problems
        if problems:
            status, message = "failed", "; ".join(problems)
    except Exception as exc:
        status, message = "failed", f"{type(exc).__name__}: {exc}"
        raise
    finally:
        with engine.begin() as conn:
            conn.execute(
                update(JobRun)
                .where(JobRun.id == run_id)
                .values(status=status, message=message, finished_at=_now())
            )


def run_step(
    engine: Engine,
    job: str,
    dataset: str,
    problems: list[str],
    step: Callable[[], int],
    range_start: datetime | None = None,
    range_end: datetime | None = None,
) -> int:
    """Run one ingest step with retries. On final failure, log a gap and carry on."""
    try:
        n = with_retries(step)
        log.info("%s: %s rows", dataset, n)
        return n
    except Exception as exc:  # noqa: BLE001 - any failure becomes a logged gap
        err = f"{type(exc).__name__}: {exc}"[:2000]
        log.warning("%s failed: %s", dataset, err)
        problems.append(f"{dataset}: {err[:200]}")
        with engine.begin() as conn:
            conn.execute(
                insert(JobGap).values(
                    job=job,
                    dataset=dataset,
                    range_start=range_start,
                    range_end=range_end,
                    error=err,
                )
            )
        return 0


def _now() -> datetime:
    return datetime.now(UTC)


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # gridstatus and herbie are chatty at INFO.
    for name in ("gridstatus", "herbie", "urllib3", "cfgrib"):
        logging.getLogger(name).setLevel(logging.WARNING)
