"""Watch ERCOT's posting lists and fetch each report as soon as a new posting appears.

ERCOT posts reports at drifting times (the hourly solar/wind forecasts usually land
near :55, the load forecast near :30, but either can slip or skip). Instead of
polling the data itself on a fixed clock, this checks ERCOT's public document list
for each watched report every minute (a small JSON list, no key needed) and runs
that report's fetch only when a posting newer than the last one seen exists.

* Catch-up: every posting is recorded in ``ercot_posting``. After an outage, the
  newest posting of an hourly report is fetched and the older missed ones are
  marked ``superseded`` (ERCOT's archive still holds them for grading); each missed
  posting of a daily report is fetched in turn, since each covers a different day.
* Overdue alerts: if a report's newest posting is older than its usual cadence plus
  a grace period, an ``overdue`` gap is logged (once) and resolved when it posts.

    uv run python -m pipeline.postings          # one pass, for testing
"""

from __future__ import annotations

import argparse
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import pandas as pd
import requests
from sqlalchemy import Engine, insert, select, update

from db.models import (
    ErcotForecastLatest,
    ErcotPosting,
    ErcotSpp,
    ErcotSupplyOutlook,
    JobGap,
)
from db.session import get_engine
from pipeline import ercot
from pipeline.config import CT, UTC
from pipeline.jobs import job_run, run_step, setup_logging

log = logging.getLogger("gridcast")

LIST_URL = "https://www.ercot.com/misapp/servlets/IceDocListJsonWS?reportTypeId={}"
JOB = "postings"
LIST_FAILS_BEFORE_GAP = 10  # consecutive listing failures before a gap is logged


@dataclass(frozen=True)
class Report:
    name: str
    rtid: int  # ERCOT report type id
    cadence: timedelta  # how often ERCOT normally posts it
    grace: timedelta  # slack before a missing posting counts as overdue
    daily: bool  # True: each posting covers its own day (fetch every one)
    every_min: int  # how often to check its list, in minutes
    handler: str  # name of the fetch in HANDLERS


REPORTS: tuple[Report, ...] = (
    Report(
        "load_forecast", 14837, timedelta(hours=1), timedelta(minutes=25), False, 1, "load_forecast"
    ),
    Report("solar", 13483, timedelta(hours=1), timedelta(minutes=25), False, 1, "solar"),
    Report("wind", 13028, timedelta(hours=1), timedelta(minutes=25), False, 1, "wind"),
    Report("outages", 13103, timedelta(hours=1), timedelta(minutes=30), False, 5, "supply_outlook"),
    Report("load_hourly", 13101, timedelta(days=1), timedelta(hours=3), True, 5, "load_hourly"),
    Report("spp_da", 12331, timedelta(days=1), timedelta(hours=3), True, 5, "spp_da"),
    Report(
        "weather_assumptions", 12325, timedelta(days=1), timedelta(hours=3), True, 5, "wx_assume"
    ),
)


def parse_list(payload: dict) -> list[tuple[int, datetime]]:
    """(doc_id, published_at in UTC) for each posting in ERCOT's document list."""
    docs = payload.get("ListDocsByRptTypeRes", {}).get("DocumentList", []) or []
    out = []
    for d in docs:
        doc = d.get("Document", {})
        try:
            out.append(
                (
                    int(doc["DocID"]),
                    pd.Timestamp(doc["PublishDate"]).tz_convert(UTC).to_pydatetime(),
                )
            )
        except (KeyError, ValueError, TypeError):
            continue
    return sorted(out, key=lambda x: x[1])


def fetch_list(rtid: int) -> list[tuple[int, datetime]]:
    r = requests.get(LIST_URL.format(rtid), timeout=20, headers={"User-Agent": "gridcast"})
    r.raise_for_status()
    return parse_list(r.json())


def plan(new: list[tuple[int, datetime]], daily: bool, first_run: bool) -> tuple[list, list]:
    """Split new postings into (to fetch, to mark without fetching).

    First run: only the newest is fetched, the rest are the baseline. Hourly
    reports: only the newest is fetched; older new ones were superseded by it.
    Daily reports: every new posting is fetched, oldest first.
    """
    if not new:
        return [], []
    if first_run or not daily:
        return [new[-1]], new[:-1]
    return list(new), []


def operating_day(report: Report, published_at: datetime) -> date:
    """The day a daily posting covers: actual load posts the morning after,
    day-ahead prices post the afternoon before."""
    local = published_at.astimezone(CT).date()
    return local - timedelta(days=1) if report.name == "load_hourly" else local + timedelta(days=1)


def is_overdue(newest: datetime | None, report: Report, now: datetime) -> bool:
    return newest is not None and now - newest > report.cadence + report.grace


def _handlers(engine: Engine) -> dict[str, Callable[[Report, datetime], Callable[[], int]]]:
    from pipeline import weather_assumptions
    from pipeline.ingest import _renewables_step, _writer, load_hourly_step

    return {
        "load_forecast": lambda r, p, d: _writer(
            engine, ErcotForecastLatest, ercot.fetch_load_forecast_latest
        ),
        "solar": lambda r, p, d: _renewables_step(engine, "solar"),
        "wind": lambda r, p, d: _renewables_step(engine, "wind"),
        "supply_outlook": lambda r, p, d: _writer(
            engine, ErcotSupplyOutlook, ercot.fetch_supply_outlook
        ),
        "load_hourly": lambda r, p, d: load_hourly_step(engine, operating_day(r, p)),
        "spp_da": lambda r, p, d: _writer(
            engine, ErcotSpp, lambda: ercot.fetch_spp(operating_day(r, p), "DA")
        ),
        "wx_assume": lambda r, p, d: lambda: weather_assumptions.store(engine, d, p),
    }


class Watcher:
    """Holds per-report listing-failure counts between ticks (the worker keeps one)."""

    def __init__(self, engine: Engine):
        self.engine = engine
        self.fails: dict[str, int] = {}
        self.handlers = _handlers(engine)

    def tick(self, now: datetime | None = None) -> None:
        now = now or datetime.now(UTC)
        minute = now.astimezone(CT).minute
        for report in REPORTS:
            if minute % report.every_min:
                continue
            try:
                listed = fetch_list(report.rtid)
                self.fails[report.name] = 0
            except Exception as exc:  # noqa: BLE001 - a failed check is retried next minute
                n = self.fails.get(report.name, 0) + 1
                self.fails[report.name] = n
                log.warning("postings %s: list failed (%d in a row): %s", report.name, n, exc)
                if n == LIST_FAILS_BEFORE_GAP:
                    self._open_gap(
                        f"list {report.name}", f"{n} failed checks in a row: {exc}"[:2000]
                    )
                continue
            self._resolve_gap(f"list {report.name}")
            self.process(report, listed, now)

    def process(self, report: Report, listed: list[tuple[int, datetime]], now: datetime) -> None:
        known = self._known(report)
        first_run = not known
        new = [d for d in listed if d[0] not in known]
        fetch, skip = plan(new, report.daily, first_run)
        if skip:
            status = "baseline" if first_run else "superseded"
            self._record(report, skip, status)
        if fetch:
            with job_run(self.engine, JOB) as problems:
                for doc_id, published in fetch:
                    before = len(problems)
                    run_step(
                        self.engine,
                        JOB,
                        f"{report.name} {published:%Y-%m-%d %H:%M}Z",
                        problems,
                        self.handlers[report.handler](report, published, doc_id),
                    )
                    self._record(
                        report,
                        [(doc_id, published)],
                        "fetched" if len(problems) == before else "failed",
                    )
        newest = listed[-1][1] if listed else None
        if is_overdue(newest, report, now):
            late = int((now - newest).total_seconds() // 60)
            self._open_gap(
                f"overdue {report.name}",
                f"no new posting for {late} min (usual every {report.cadence})",
            )
        else:
            self._resolve_gap(f"overdue {report.name}")

    def _known(self, report: Report) -> set[int]:
        with self.engine.begin() as conn:
            return set(
                conn.execute(
                    select(ErcotPosting.doc_id).where(ErcotPosting.report == report.name)
                ).scalars()
            )

    def _record(self, report: Report, docs: list[tuple[int, datetime]], status: str) -> None:
        from db.upsert import upsert

        rows = [
            {
                "report": report.name,
                "doc_id": i,
                "published_at": p,
                "status": status,
                "seen_at": datetime.now(UTC),
            }
            for i, p in docs
        ]
        with self.engine.begin() as conn:
            upsert(conn, ErcotPosting, rows)

    def _open_gap(self, dataset: str, error: str) -> None:
        with self.engine.begin() as conn:
            exists = conn.execute(
                select(JobGap.id).where(
                    JobGap.job == JOB, JobGap.dataset == dataset, JobGap.resolved_at.is_(None)
                )
            ).first()
            if not exists:
                log.warning("postings: %s: %s", dataset, error)
                conn.execute(insert(JobGap).values(job=JOB, dataset=dataset, error=error))

    def _resolve_gap(self, dataset: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                update(JobGap)
                .where(JobGap.job == JOB, JobGap.dataset == dataset, JobGap.resolved_at.is_(None))
                .values(resolved_at=datetime.now(UTC))
            )


def main() -> None:
    argparse.ArgumentParser(description=__doc__).parse_args()
    setup_logging()
    w = Watcher(get_engine())
    now = datetime.now(UTC).replace(minute=0)  # minute 0 so every report is checked
    w.tick(now)


if __name__ == "__main__":
    main()
