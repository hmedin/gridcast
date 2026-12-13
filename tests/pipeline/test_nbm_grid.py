from datetime import UTC, date, datetime

import numpy as np
import pandas as pd
import pytest

from pipeline.config import POINTS, operating_day_hours
from pipeline.nbm_grid import needed_fxx, to_hourly


def test_needed_fxx_hourly_to_36_then_bracketing_3_hourly():
    run = datetime(2026, 7, 14, 12, tzinfo=UTC)
    fx = needed_fxx(run, operating_day_hours(date(2026, 7, 15)))  # CDT day: 05Z..04Z
    assert fx[0] == 17 and 36 in fx and 37 not in fx
    assert fx[-1] == 42 and 39 in fx and 41 not in fx


def test_to_hourly_interpolates_and_keeps_wind_direction():
    run = datetime(2026, 7, 14, 12, tzinfo=UTC)
    n = len(POINTS)

    def vals(t, ws, wdir):
        return {
            "temp_c": np.full(n, t),
            "dewpoint_c": np.full(n, 10.0),
            "ws": np.full(n, ws),
            "wdir": np.full(n, wdir),
            "ghi_wm2": np.zeros(n),
            "cloud_pct": np.zeros(n),
        }

    hours = pd.date_range("2026-07-16 00:00", periods=4, freq="h", tz="UTC")  # f36..f39
    rows = to_hourly(run, {36: vals(20.0, 8.0, 180.0), 39: vals(23.0, 8.0, 180.0)}, hours)
    p0 = [r for r in rows if r["point"] == POINTS[0].name]
    assert [r["temp_c"] for r in p0] == pytest.approx([20.0, 21.0, 22.0, 23.0])
    assert all(r["wind_dir_80m"] == pytest.approx(180.0) for r in p0)
    assert all(r["wind_speed_80m"] == pytest.approx(8.0) for r in p0)
