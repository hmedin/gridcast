from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest

from model.grade import complete, score
from model.issue import Refused, check_can_issue, snapshot_rows, tomorrow
from pipeline.config import issue_time, operating_day_hours

DAY = date(2026, 7, 15)


def test_tomorrow_is_the_next_central_day():
    assert tomorrow(datetime(2026, 7, 15, 4, 30, tzinfo=UTC)) == date(
        2026, 7, 15
    )  # 11:30 PM CDT on the 14th
    assert tomorrow(datetime(2026, 7, 15, 14, 0, tzinfo=UTC)) == date(2026, 7, 16)


def test_issue_refused_if_already_issued_or_past_issue_time():
    before = issue_time(DAY) - timedelta(minutes=5)
    check_can_issue(DAY, before, already=False)
    with pytest.raises(Refused):
        check_can_issue(DAY, before, already=True)
    with pytest.raises(Refused):
        check_can_issue(DAY, issue_time(DAY), already=False)


def test_snapshot_takes_only_postings_published_before_issue_time():
    hours = operating_day_hours(DAY)
    cutoff = pd.Timestamp(issue_time(DAY))
    latest = pd.DataFrame(
        {
            "target": ["wind"] * 24 + ["solar"] * 24,
            "interval_start": list(hours) * 2,
            "forecast_mw": 1000.0,
            "published_at": [cutoff - pd.Timedelta(minutes=5)] * 24
            + [cutoff + pd.Timedelta(minutes=1)] * 24,
        }
    )
    rows = snapshot_rows(latest, DAY, datetime(2026, 7, 14, 15, 2, tzinfo=UTC))
    assert len(rows) == 24 and {r["target"] for r in rows} == {"wind"}
    assert all(r["source"] == "live" for r in rows)


def test_score_uses_common_hours_and_coverage():
    idx = pd.date_range("2026-07-15 05:00", periods=4, freq="h", tz="UTC")
    actual = pd.Series([100.0, 200.0, 300.0, 400.0], index=idx)
    ours = pd.Series([110.0, 190.0, 330.0, None], index=idx)
    ercot = pd.Series([100.0, 220.0, 300.0, 400.0], index=idx)
    lo, hi = ours - 15, ours + 15
    s = score(actual, {"gridcast": ours, "ercot_da": ercot}, "load", None, (lo, hi))
    assert s["gridcast"]["n_hours"] == 3 and s["ercot_da"]["n_hours"] == 3
    assert s["gridcast"]["mae_mw"] == pytest.approx(50 / 3)
    assert s["ercot_da"]["mae_mw"] == pytest.approx(20 / 3)
    assert s["gridcast"]["coverage"] == pytest.approx(2 / 3)
    w = score(actual, {"gridcast": ours}, "wind", 1000.0)
    assert w["gridcast"]["mape"] is None and w["gridcast"]["nmae"] == pytest.approx(50 / 3 / 10)


def test_day_is_complete_only_with_every_hour():
    hours = operating_day_hours(date(2026, 11, 1))  # fall back: 25 hours
    assert len(hours) == 25
    full = pd.Series(1.0, index=hours)
    assert complete(full, date(2026, 11, 1))
    assert not complete(full.iloc[:-1], date(2026, 11, 1))


def test_capacity_for_nmae_reads_hsl_not_potential():
    from app.queries import renewable_value_sql

    assert renewable_value_sql("hsl") == "hsl_mw AS mw"
    assert "GREATEST" in renewable_value_sql("potential")
    assert renewable_value_sql("output") == "actual_mw AS mw"
