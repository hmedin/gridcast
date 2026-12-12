from datetime import UTC, date, datetime

import pandas as pd

from pipeline.config import POINTS, TARGETS, issue_time, next_operating_day, operating_day_hours


def test_normal_day_has_24_hours():
    hours = operating_day_hours(date(2026, 7, 15))
    assert len(hours) == 24
    # Midnight CDT is 05:00 UTC.
    assert hours[0] == pd.Timestamp("2026-07-15 05:00", tz="UTC")


def test_spring_forward_day_has_23_hours():
    assert len(operating_day_hours(date(2026, 3, 8))) == 23


def test_fall_back_day_has_25_hours():
    assert len(operating_day_hours(date(2026, 11, 1))) == 25


def test_days_tile_without_gaps_across_dst():
    for d in (date(2026, 3, 8), date(2026, 11, 1)):
        today = operating_day_hours(d)
        tomorrow = operating_day_hours(date.fromordinal(d.toordinal() + 1))
        assert tomorrow[0] == today[-1] + pd.Timedelta(hours=1)


def test_issue_time_is_10am_central_the_day_before():
    # Winter: 10:00 CST = 16:00 UTC.
    assert issue_time(date(2026, 1, 16)) == datetime(2026, 1, 15, 16, 0, tzinfo=UTC)
    # Summer: 10:00 CDT = 15:00 UTC.
    assert issue_time(date(2026, 7, 16)) == datetime(2026, 7, 15, 15, 0, tzinfo=UTC)


def test_issue_time_precedes_the_operating_day():
    d = date(2026, 3, 8)
    assert issue_time(d) < operating_day_hours(d)[0]


def test_next_operating_day_uses_central_date():
    # 03:00 UTC on Jan 16 is still Jan 15 in Texas, so we forecast Jan 16.
    assert next_operating_day(datetime(2026, 1, 16, 3, 0, tzinfo=UTC)) == date(2026, 1, 16)


def test_points_cover_every_role_and_names_are_unique():
    assert {p.role for p in POINTS} == set(TARGETS)
    assert len({p.name for p in POINTS}) == len(POINTS)
