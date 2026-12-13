from datetime import UTC, date, datetime

import pandas as pd

from pipeline.backfill import days, in_window, month_starts
from pipeline.config import issue_time, operating_day_hours
from pipeline.ercot_history import (
    day_ahead_snapshot,
    last_before_each_hour,
    load_postings,
    renewable_actuals,
)
from pipeline.weather import HRRR_AVAILABLE_AFTER, hrrr_run_for_issue

DAY = date(2026, 1, 16)  # issue time: 10:00 CST Jan 15 = 16:00 UTC
HOURS = operating_day_hours(DAY)


def postings(published: list[str], value_for=lambda pub_i, h_i: 1000 * pub_i + h_i) -> pd.DataFrame:
    rows = []
    for pi, pub in enumerate(published):
        for hi, h in enumerate(HOURS):
            rows.append(
                {
                    "interval_start": h,
                    "published_at": pd.Timestamp(pub, tz="UTC"),
                    "value": float(value_for(pi, hi)),
                }
            )
    return pd.DataFrame(rows)


def test_snapshot_uses_newest_posting_strictly_before_issue_time():
    df = postings(["2026-01-15 14:30", "2026-01-15 15:30", "2026-01-15 16:00", "2026-01-15 16:30"])
    rows = day_ahead_snapshot(df, "load", DAY)
    assert len(rows) == 24
    # 15:30 is the newest before 16:00; the 16:00 posting is not strictly before.
    assert {r["published_at"] for r in rows} == {datetime(2026, 1, 15, 15, 30, tzinfo=UTC)}
    assert rows[0]["forecast_mw"] == 1000.0
    assert all(r["published_at"] < issue_time(DAY) for r in rows)
    assert rows[0]["source"] == "backfill"


def test_snapshot_is_empty_when_nothing_was_published_in_time():
    df = postings(["2026-01-15 17:00"])
    assert day_ahead_snapshot(df, "solar", DAY) == []


def test_last_before_each_hour_never_uses_a_posting_after_the_hour_started():
    # Postings every hour through the operating day.
    pubs = [str(h - pd.Timedelta(minutes=5)) for h in HOURS]
    df = postings([p.replace("+00:00", "") for p in pubs])
    rows = last_before_each_hour(df, "wind", DAY)
    assert len(rows) == 24
    for r in rows:
        assert r["published_at"] < r["interval_start"]
        # The 5-minutes-before posting is the newest valid one.
        assert r["interval_start"] - r["published_at"] == pd.Timedelta(minutes=5)


def test_load_postings_keep_only_the_model_in_use():
    raw = pd.DataFrame(
        {
            "Interval Start": [pd.Timestamp("2026-01-16 00:00", tz="US/Central")] * 2,
            "Publish Time": [pd.Timestamp("2026-01-15 09:30", tz="US/Central")] * 2,
            "Model": ["A3", "E"],
            "System Total": [50000.0, 51000.0],
            "In Use Flag": [False, True],
        }
    )
    out = load_postings(raw)
    assert out["value"].tolist() == [51000.0]


def test_renewable_actuals_come_from_the_newest_posting():
    t = pd.Timestamp("2026-01-15 12:00", tz="US/Central")
    raw = pd.DataFrame(
        {
            "Interval Start": [t, t],
            "Publish Time": [t + pd.Timedelta(hours=1), t + pd.Timedelta(hours=2)],
            "GEN SYSTEM WIDE": [100.0, 110.0],  # revised in the later posting
            "HSL SYSTEM WIDE": [120.0, 120.0],
            "STPPF SYSTEM WIDE": [None, None],
        }
    )
    rows = renewable_actuals(raw, "solar")
    assert [r["actual_mw"] for r in rows] == [110.0]


def test_hrrr_run_for_issue_is_12z_the_day_before_in_winter_and_summer():
    assert hrrr_run_for_issue(date(2026, 1, 16)) == datetime(2026, 1, 15, 12, tzinfo=UTC)
    assert hrrr_run_for_issue(date(2026, 7, 16)) == datetime(2026, 7, 15, 12, tzinfo=UTC)


def test_hrrr_run_for_issue_was_posted_before_issue_time_and_covers_the_day():
    for d in (date(2026, 3, 8), date(2026, 11, 1), date(2026, 12, 13)):
        run = hrrr_run_for_issue(d)
        assert pd.Timestamp(run) + HRRR_AVAILABLE_AFTER <= pd.Timestamp(issue_time(d))
        hours = operating_day_hours(d)
        assert pd.Timestamp(run) < hours[0]
        assert (hours[-1] - pd.Timestamp(run)) <= pd.Timedelta(hours=48)


def test_days_and_month_starts():
    assert days(date(2026, 1, 30), date(2026, 2, 2)) == [
        date(2026, 1, 30),
        date(2026, 1, 31),
        date(2026, 2, 1),
    ]
    assert month_starts(date(2025, 12, 15), date(2026, 2, 1)) == [
        date(2025, 12, 1),
        date(2026, 1, 1),
    ]


def test_in_window_uses_central_operating_days_including_dst():
    # 2026-11-01 is the 25-hour fall-back day; window [Nov 1, Nov 2) in CT.
    hours = operating_day_hours(date(2026, 11, 1))
    before = hours[0] - pd.Timedelta(minutes=15)
    after = operating_day_hours(date(2026, 11, 2))[0]
    rows = [{"interval_start": t} for t in [before, *hours, after]]
    kept = in_window(rows, date(2026, 11, 1), date(2026, 11, 2))
    assert len(kept) == 25
    assert kept[0]["interval_start"] == hours[0]
