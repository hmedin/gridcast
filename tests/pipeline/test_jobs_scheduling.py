from datetime import UTC, date, datetime

from pipeline.ingest import days_to_pull
from pipeline.weather_job import hrrr_runs_to_fetch


def test_days_to_pull_adds_yesterday_just_after_midnight():
    # 06:10 UTC = 00:10 CST on Dec 12.
    assert days_to_pull(datetime(2026, 12, 12, 6, 10, tzinfo=UTC)) == [
        date(2026, 12, 11),
        date(2026, 12, 12),
    ]
    assert days_to_pull(datetime(2026, 12, 12, 18, 0, tzinfo=UTC)) == [date(2026, 12, 12)]


def test_hrrr_runs_to_fetch_skips_stored_and_too_short_runs():
    now = datetime(2026, 12, 12, 13, 0, tzinfo=UTC)  # 07:00 CST; tomorrow = Dec 13
    stored = {datetime(2026, 12, 12, 6, tzinfo=UTC)}
    todo = hrrr_runs_to_fetch(now, stored)
    runs = [r for r, _ in todo]
    # 12Z is new; 06Z is stored; 00Z and earlier can't reach the end of Dec 13.
    assert runs == [datetime(2026, 12, 12, 12, tzinfo=UTC)]
    assert todo[0][1][0] == 18 and len(todo[0][1]) == 24


def test_airport_observations_are_fetched_before_the_issue(monkeypatch):
    from pipeline import scheduler

    monkeypatch.setattr(scheduler, "get_engine", lambda: None)
    monkeypatch.setattr(
        scheduler.postings,
        "Watcher",
        lambda engine: type("W", (), {"tick": staticmethod(lambda: None)}),
    )
    jobs = {j.id: j for j in scheduler.build_scheduler().get_jobs()}
    asos = [j for k, j in jobs.items() if k.startswith("asos_")]
    issue = [j for k, j in jobs.items() if k.startswith("issue")]
    assert len(asos) == 2 and issue
    when = lambda j: str(j.trigger)  # noqa: E731
    assert all("hour='7'" in when(j) or "hour='9'" in when(j) for j in asos)
