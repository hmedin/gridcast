from datetime import date

import numpy as np
import pandas as pd

from model import altweather, load_hybrid
from pipeline import mos
from pipeline.config import operating_day_hours


def test_mos_uses_only_the_06z_run_of_the_day_before_and_interpolates():
    day = date(2026, 7, 22)
    run = pd.Timestamp("2026-07-21T06:00Z")
    late = pd.Timestamp("2026-07-21T18:00Z")  # posted after issue time: must be ignored
    rows = []
    for pt in mos.STATION:
        for k in range(0, 60, 3):
            vt = run + pd.Timedelta(hours=k)
            rows.append(
                {
                    "run_time": run,
                    "point": pt,
                    "valid_time": vt,
                    "temp_c": 30.0 + (k % 6 == 3),
                    "dewpoint_c": 20.0,
                }
            )
            rows.append(
                {
                    "run_time": late,
                    "point": pt,
                    "valid_time": vt,
                    "temp_c": 99.0,
                    "dewpoint_c": 99.0,
                }
            )
    out = altweather.mos_frame(pd.DataFrame(rows), day, operating_day_hours(day))
    assert out["lin_alt_t_w"].notna().all()
    assert out["lin_alt_t_w"].between(30.0, 31.0 + 1e-9).all()  # interpolated 3-hourly values
    assert np.allclose(out["lin_alt_td_w"], 20.0)


def test_mos_rows_keep_06z_runs_covering_the_next_day_in_celsius():
    df = pd.DataFrame(
        {
            "station": ["KAUS", "KAUS", "KAUS", "KXXX"],
            "runtime": [
                "2026-07-21 06:00",
                "2026-07-21 06:00",
                "2026-07-21 12:00",
                "2026-07-21 06:00",
            ],
            "ftime": [
                "2026-07-22 06:00",
                "2026-07-21 12:00",
                "2026-07-22 06:00",
                "2026-07-22 06:00",
            ],
            "tmp": [95, 80, 95, 95],
            "dpt": [68, 60, 68, 68],
        }
    )
    rows = mos.to_rows(df)
    assert len(rows) == 1 and rows[0]["point"] == "austin"  # 06Z only, lead 18-54 h, known airports
    assert abs(rows[0]["temp_c"] - 35.0) < 1e-9 and rows[0]["source"] == "gfsmos"


def test_ercot_frame_weights_zones_and_converts_to_celsius():
    day = date(2026, 7, 22)
    hours = operating_day_hours(day)
    t = pd.DataFrame({"valid_time": hours, "day": day, **{z: 95.0 for z in altweather.ERCOT_ZONE}})
    out = altweather.ercot_frame(t, day, hours)
    assert np.allclose(out["ercot_t_w"], 35.0) and np.allclose(out["ercot_cdh"], 35.0 - 18.3)
    assert np.allclose(out["lin_alt_t_w"], 35.0)


def test_alt_source_feeds_the_linear_models():
    df = pd.DataFrame(
        {"t_w": [30.0], "lin_alt_t_w": [34.0], "td_w": [20.0], "lin_alt_td_w": [np.nan]}
    )
    saved = (load_hybrid.NBM_SOURCE, load_hybrid.NBM_WEIGHT)
    try:
        load_hybrid.NBM_SOURCE, load_hybrid.NBM_WEIGHT = "alt", 1.0
        assert np.allclose(load_hybrid.blended_temp(df), [34.0])
        assert np.allclose(load_hybrid.blended_dew(df), [20.0])  # no alt dewpoint: HRRR's
    finally:
        load_hybrid.NBM_SOURCE, load_hybrid.NBM_WEIGHT = saved


def test_multi_frame_averages_mos_and_open_meteo_models():
    day = date(2026, 7, 22)
    hours = operating_day_hours(day)
    run = pd.Timestamp("2026-07-21T06:00Z")
    mos_rows = pd.DataFrame(
        [
            {"run_time": run, "point": pt, "valid_time": t, "temp_c": 30.0, "dewpoint_c": 20.0}
            for pt in mos.STATION
            for t in pd.date_range(
                hours[0] - pd.Timedelta(hours=3), hours[-1] + pd.Timedelta(hours=3), freq="3h"
            )
        ]
    )
    om = pd.DataFrame(
        [
            {"valid_time": t, "point": pt, "model": m, "temp_c": v, "dewpoint_c": 22.0}
            for m, v in (("gfs_seamless", 32.0), ("icon_seamless", 34.0))
            for pt in mos.STATION
            for t in hours
        ]
    )
    out = altweather.multi_frame(mos_rows, om, day, hours)
    assert np.allclose(out["lin_alt_t_w"], 32.0)  # mean of 30, 32, 34
    assert np.allclose(out["lin_alt_td_w"], (20.0 + 22.0 + 22.0) / 3)
