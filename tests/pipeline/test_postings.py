from datetime import UTC, date, datetime, timedelta

import pytest

from pipeline import postings
from pipeline.postings import REPORTS, Watcher, is_overdue, operating_day, parse_list, plan

BY_NAME = {r.name: r for r in REPORTS}
T0 = datetime(2026, 7, 15, 14, 55, tzinfo=UTC)


def doc(i: int, published: str) -> dict:
    return {"Document": {"DocID": str(i), "PublishDate": published, "FriendlyName": "x_csv"}}


def test_parse_list_reads_ids_and_publish_times_in_utc_oldest_first():
    payload = {
        "ListDocsByRptTypeRes": {
            "DocumentList": [
                doc(2, "2026-07-15T09:55:13-05:00"),
                doc(1, "2026-07-15T08:55:10-05:00"),
                {"Document": {}},
            ]
        }
    }
    assert parse_list(payload) == [
        (1, datetime(2026, 7, 15, 13, 55, 10, tzinfo=UTC)),
        (2, datetime(2026, 7, 15, 14, 55, 13, tzinfo=UTC)),
    ]
    assert parse_list({}) == []


def test_plan_fetches_only_the_newest_hourly_posting_after_an_outage():
    new = [(1, T0), (2, T0 + timedelta(hours=1)), (3, T0 + timedelta(hours=2))]
    assert plan(new, daily=False, first_run=False) == ([new[-1]], new[:-1])


def test_plan_fetches_every_missed_daily_posting_in_order():
    new = [(1, T0), (2, T0 + timedelta(days=1))]
    assert plan(new, daily=True, first_run=False) == (new, [])


def test_plan_first_run_fetches_newest_and_baselines_the_rest():
    new = [(1, T0), (2, T0 + timedelta(days=1))]
    assert plan(new, daily=True, first_run=True) == ([new[-1]], new[:-1])
    assert plan([], daily=True, first_run=False) == ([], [])


def test_operating_day_of_daily_postings():
    published = datetime(2026, 7, 15, 18, 30, tzinfo=UTC)  # 1:30 PM CDT
    assert operating_day(BY_NAME["load_hourly"], published) == date(2026, 7, 14)
    assert operating_day(BY_NAME["spp_da"], published) == date(2026, 7, 16)


def test_overdue_after_cadence_plus_grace():
    wind = BY_NAME["wind"]  # hourly, 25 min grace
    assert not is_overdue(T0, wind, T0 + timedelta(minutes=84))
    assert is_overdue(T0, wind, T0 + timedelta(minutes=86))
    assert not is_overdue(None, wind, T0)


class FakeWatcher(Watcher):
    def __init__(self, known: set[int]):
        self.known, self.recorded, self.gaps, self.resolved, self.fetched = known, [], [], [], []
        self.handlers = {"wind": lambda r, p, d: lambda: self.fetched.append(p) or 1}
        self.engine = None

    def _known(self, report):
        return self.known

    def _record(self, report, docs, status):
        self.recorded += [(i, status) for i, _ in docs]

    def _open_gap(self, dataset, error):
        self.gaps.append(dataset)

    def _resolve_gap(self, dataset):
        self.resolved.append(dataset)


@pytest.fixture
def no_job_run(monkeypatch):
    class Run:
        def __enter__(self):
            return []

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(postings, "job_run", lambda engine, job: Run())
    monkeypatch.setattr(postings, "run_step", lambda engine, job, ds, problems, step: step())


def test_catch_up_marks_skipped_hourly_postings_superseded(no_job_run):
    w = FakeWatcher(known={1})
    listed = [(1, T0), (2, T0 + timedelta(hours=1)), (3, T0 + timedelta(hours=2))]
    w.process(BY_NAME["wind"], listed, now=T0 + timedelta(hours=2, minutes=1))
    assert w.fetched == [T0 + timedelta(hours=2)]
    assert w.recorded == [(2, "superseded"), (3, "fetched")]
    assert w.gaps == [] and w.resolved == ["overdue wind"]


def test_nothing_new_fetches_nothing_and_flags_overdue(no_job_run):
    w = FakeWatcher(known={1})
    w.process(BY_NAME["wind"], [(1, T0)], now=T0 + timedelta(hours=2))
    assert w.fetched == [] and w.recorded == []
    assert w.gaps == ["overdue wind"]
