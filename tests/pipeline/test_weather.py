from datetime import UTC, date, datetime

import numpy as np
import pandas as pd
import pytest

from pipeline.config import Point, operating_day_hours
from pipeline.weather import (
    expand_series,
    fxx_for_hours,
    latest_extended_runs,
    nearest_indices,
    nws_grid_rows,
    nws_obs_rows,
    parse_valid_time,
    rotate_to_earth,
    wind_speed_dir,
)


def test_06z_run_covers_next_operating_day():
    # Operating day Dec 13 (CST) runs 06Z Dec 13 -> 06Z Dec 14.
    fxx = fxx_for_hours(
        datetime(2026, 12, 12, 6, tzinfo=UTC), operating_day_hours(date(2026, 12, 13))
    )
    assert fxx == list(range(24, 48))


def test_00z_run_does_not_reach_end_of_next_day():
    run = datetime(2026, 12, 12, 0, tzinfo=UTC)
    assert fxx_for_hours(run, operating_day_hours(date(2026, 12, 13))) is None


def test_fall_back_day_needs_25_forecast_hours():
    fxx = fxx_for_hours(
        datetime(2026, 10, 31, 12, tzinfo=UTC), operating_day_hours(date(2026, 11, 1))
    )
    assert fxx is not None and len(fxx) == 25


def test_latest_extended_runs_newest_first():
    runs = latest_extended_runs(datetime(2026, 12, 12, 13, 30, tzinfo=UTC), lookback_h=12)
    assert runs == [
        datetime(2026, 12, 12, 12, tzinfo=UTC),
        datetime(2026, 12, 12, 6, tzinfo=UTC),
    ]


def test_wind_rotation_is_identity_on_the_orientation_longitude():
    u, v = rotate_to_earth(np.array([3.0]), np.array([4.0]), np.array([-97.5]))
    assert u[0] == pytest.approx(3.0) and v[0] == pytest.approx(4.0)


def test_wind_rotation_preserves_speed():
    u, v = rotate_to_earth(np.array([3.0]), np.array([4.0]), np.array([-102.0]))
    assert np.hypot(u, v)[0] == pytest.approx(5.0)


@pytest.mark.parametrize(
    ("u", "v", "expected"),
    [(0.0, -5.0, 0.0), (-5.0, 0.0, 90.0), (0.0, 5.0, 180.0), (5.0, 0.0, 270.0)],
)
def test_wind_direction_is_where_it_blows_from(u, v, expected):
    speed, direction = wind_speed_dir(np.array([u]), np.array([v]))
    assert speed[0] == pytest.approx(5.0)
    assert direction[0] == pytest.approx(expected)


def test_nearest_indices_handles_0_360_longitudes():
    lat = np.array([[29.0, 29.0], [30.0, 30.0]])
    lon = np.array([[264.0, 265.0], [264.0, 265.0]])  # = -96, -95
    idx = nearest_indices(lat, lon, [Point("x", 29.9, -95.1, "Z", "load")])
    assert idx == [(1, 1)]


def test_parse_valid_time_durations():
    start, n = parse_valid_time("2026-12-12T15:00:00+00:00/PT2H")
    assert start == pd.Timestamp("2026-12-12 15:00", tz="UTC") and n == 2
    assert parse_valid_time("2026-12-12T15:00:00+00:00/P1DT3H")[1] == 27
    assert parse_valid_time("2026-12-12T15:00:00+00:00/P1D")[1] == 24


def test_expand_series_fills_each_hour_and_skips_nulls():
    out = expand_series(
        [
            {"validTime": "2026-12-12T15:00:00+00:00/PT2H", "value": 19.0},
            {"validTime": "2026-12-12T17:00:00+00:00/PT1H", "value": None},
        ]
    )
    assert list(out.values()) == [19.0, 19.0]
    assert min(out) == pd.Timestamp("2026-12-12 15:00", tz="UTC")


def test_nws_grid_rows_limit_horizon_and_tag_run_time():
    grid = {
        "properties": {
            "updateTime": "2026-12-12T21:47:39+00:00",
            "temperature": {
                "values": [{"validTime": "2026-12-12T20:00:00+00:00/P3D", "value": 20}]
            },
            "dewpoint": {"values": []},
            "skyCover": {"values": []},
        }
    }
    rows = nws_grid_rows(
        Point("x", 0, 0, "Z", "load"), grid, datetime(2026, 12, 12, 22, 10, tzinfo=UTC)
    )
    assert len(rows) == 49  # 22Z now through 22Z +48h
    assert rows[0]["valid_time"] == datetime(2026, 12, 12, 22, tzinfo=UTC)
    assert rows[0]["run_time"] == datetime(2026, 12, 12, 21, 47, 39, tzinfo=UTC)


def test_nws_obs_converts_wind_to_m_per_s():
    rows = nws_obs_rows(
        "KIAH",
        [
            {
                "properties": {
                    "timestamp": "2026-12-12T21:55:00+00:00",
                    "temperature": {"value": 22},
                    "dewpoint": {"value": 19},
                    "windSpeed": {"value": 36.0},
                }
            }
        ],
    )
    assert rows[0]["wind_speed_ms"] == pytest.approx(10.0)
    assert rows[0]["temp_c"] == 22
