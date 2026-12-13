from datetime import UTC, date, datetime

import numpy as np
import pandas as pd
import pytest

from pipeline.config import POINTS, operating_day_hours
from pipeline.ecmwf import file_url, needed_steps, to_hourly


def test_needed_steps_cover_the_operating_day_3_hourly():
    run = datetime(2026, 7, 14, 0, tzinfo=UTC)
    assert needed_steps(run, operating_day_hours(date(2026, 7, 15))) == list(range(27, 55, 3))
    run = datetime(2026, 1, 14, 0, tzinfo=UTC)  # CST day: 06Z..05Z
    assert needed_steps(run, operating_day_hours(date(2026, 1, 15))) == list(range(30, 55, 3))


def test_file_url():
    run = datetime(2026, 7, 10, 0, tzinfo=UTC)
    assert file_url(run, 30, "index").endswith(
        "/20260710/00z/ifs/0p25/oper/20260710000000-30h-oper-fc.index"
    )


def test_to_hourly_interpolates_wind_components():
    run = datetime(2026, 7, 14, 0, tzinfo=UTC)
    n = len(POINTS)
    by_step = {30: (np.zeros(n), np.full(n, -6.0)), 33: (np.zeros(n), np.full(n, -9.0))}
    hours = pd.date_range("2026-07-15 06:00", periods=4, freq="h", tz="UTC")
    rows = [r for r in to_hourly(run, by_step, hours) if r["point"] == POINTS[0].name]
    assert [r["wind_speed_80m"] for r in rows] == pytest.approx([6.0, 7.0, 8.0, 9.0])
    assert all(r["wind_dir_80m"] == pytest.approx(0.0) for r in rows)  # from the north
