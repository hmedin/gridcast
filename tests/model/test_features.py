from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from model import baselines, train
from model.data import WEATHER_VARS, History, weather_for_day
from model.features import (
    add_lags,
    calendar_features,
    capacity,
    day_frame,
    weighted_load_temp,
)
from pipeline.config import POINTS, issue_time, operating_day_hours

POINT_NAMES = [p.name for p in POINTS]


def hrrr_rows(run: pd.Timestamp, hours: pd.DatetimeIndex, temp: float = 20.0) -> pd.DataFrame:
    rows = []
    for t in hours:
        for p in POINT_NAMES:
            r = {"run_time": run, "point": p, "valid_time": t}
            r.update({v: 1.0 for v in WEATHER_VARS})
            r["temp_c"] = temp
            rows.append(r)
    return pd.DataFrame(rows)


def test_calendar_has_one_row_per_hour_on_dst_days():
    assert len(calendar_features(operating_day_hours(date(2026, 3, 8)))) == 23
    fall = calendar_features(operating_day_hours(date(2026, 11, 1)))
    assert len(fall) == 25
    assert list(fall["hour"][:4]) == [0, 1, 1, 2]  # the repeated 1 AM


def test_weather_for_day_takes_newest_run_posted_before_issue():
    day = date(2026, 7, 15)
    hours = operating_day_hours(day)
    issue = pd.Timestamp(issue_time(day))
    early = hrrr_rows(pd.Timestamp("2026-07-14 06:00", tz="UTC"), hours, temp=10)
    usable = hrrr_rows(pd.Timestamp("2026-07-14 12:00", tz="UTC"), hours, temp=20)
    too_late = hrrr_rows(issue - pd.Timedelta(hours=1), hours, temp=30)  # not posted yet
    run, wx = weather_for_day(pd.concat([early, usable, too_late]), day)
    assert run == pd.Timestamp("2026-07-14 12:00", tz="UTC")
    assert (wx["temp_c"].to_numpy() == 20).all()


def test_weather_for_day_rejects_runs_that_miss_hours():
    day = date(2026, 7, 15)
    hours = operating_day_hours(day)
    partial = hrrr_rows(pd.Timestamp("2026-07-14 12:00", tz="UTC"), hours[:20])
    assert weather_for_day(partial, day) is None


def test_weighted_temp_uses_zone_weights():
    hours = operating_day_hours(date(2026, 7, 15))[:1]
    wx = hrrr_rows(pd.Timestamp("2026-07-14 12:00", tz="UTC"), hours).pivot_table(
        index="valid_time", columns="point", values=list(WEATHER_VARS)
    )
    for p in POINTS:
        if p.role == "load":
            wx[("temp_c", p.name)] = 30.0 if p.zone == "COAST" else 20.0
    t = weighted_load_temp(wx, "temp_c").iloc[0]
    assert 20 < t < 30 and abs(t - (20 + 10 * 0.27 / 0.93)) < 1e-9


def test_capacity_only_uses_hsl_before_issue_time():
    day = date(2026, 7, 15)
    issue = pd.Timestamp(issue_time(day))
    idx = pd.DatetimeIndex(
        [
            issue - pd.Timedelta(days=40),
            issue - pd.Timedelta(hours=3),
            issue - pd.Timedelta(hours=1),  # not yet posted at issue time
            issue,
        ]
    )
    hsl = pd.Series([99_999.0, 30_000.0, 40_000.0, 50_000.0], index=idx)
    assert capacity(hsl, day) == 30_000.0  # too old, unposted and after issue are ignored


def test_lags_never_reach_past_issue_time():
    day = date(2026, 7, 15)
    hours = operating_day_hours(day)
    frame = pd.DataFrame({"cap": np.nan, "cdh": 1.0}, index=hours)
    y = pd.Series(1.0, index=pd.date_range(hours[0] - pd.Timedelta(days=8), hours[-1], freq="h"))
    h = History(load=y, renew={}, weather=pd.DataFrame(), ercot=pd.DataFrame())
    out = add_lags(frame, h, "load", ["cdh"])
    newest_lag_hour = hours[-1] - pd.Timedelta(hours=48)
    assert newest_lag_hour < pd.Timestamp(issue_time(day))
    assert out["y_lag48"].notna().all()


def test_day_frame_does_not_use_the_days_own_actuals_as_features():
    day = date(2026, 7, 15)
    hours = operating_day_hours(day)
    w = hrrr_rows(pd.Timestamp("2026-07-14 12:00", tz="UTC"), hours)
    span = pd.date_range(hours[0] - pd.Timedelta(days=35), hours[-1], freq="h")
    load = pd.Series(50_000.0, index=span)
    h = History(load=load, renew={}, weather=w, ercot=pd.DataFrame())
    f = day_frame(h, "load", day)
    cols = train.feature_columns("load", list(f.columns))
    assert "y" not in cols and "cap" not in cols
    assert len(f) == 24 and (f["y"] == 50_000.0).all()


def test_baseline_recovers_a_known_weather_slope():
    rng = np.random.default_rng(0)
    n = 500
    df = pd.DataFrame({"cdh": rng.uniform(0, 15, n), "cdh_lag168": rng.uniform(0, 15, n)})
    df["hdh"] = 0.0
    df["hdh_lag168"] = 0.0
    df["y_lag168"] = rng.uniform(40_000, 60_000, n)
    df["yn"] = df["y_lag168"] + 900 * (df["cdh"] - df["cdh_lag168"])
    b = baselines.fit(df, "load")
    assert abs(b[0] - 900) < 1e-6
    pred = baselines.predict(df, "load", b)
    assert np.allclose(pred, df["yn"])


def test_solar_and_wind_predictions_scale_back_to_mw_and_never_go_negative():
    df = pd.DataFrame({"cap": [30_000.0, 30_000.0]})
    mw = train.to_mw(np.array([0.5, -0.1]), df, "solar")
    assert list(mw) == [15_000.0, 0.0]


def test_training_days_end_two_days_before_the_test_day():
    # The backtest trains on days <= D-2: their actuals were complete at D's issue.
    d = date(2026, 7, 15)
    last_train = d - timedelta(days=2)
    assert operating_day_hours(last_train)[-1] < pd.Timestamp(issue_time(d))


def test_plant_weights_count_only_generators_operating_that_day():
    from datetime import date

    import pandas as pd

    from model.features import plant_weights

    plants = pd.DataFrame(
        {
            "target": ["wind", "wind", "wind", "solar"],
            "capacity_mw": [300.0, 100.0, 500.0, 50.0],
            "lat": [35.6, 32.47, 32.47, 31.3],  # panhandle_n, sweetwater, sweetwater
            "lon": [-101.4, -100.41, -100.41, -102.1],
            "online_month": [
                date(2020, 1, 1),
                date(2021, 1, 1),
                date(2026, 9, 1),
                date(2022, 1, 1),
            ],
            "retired_month": [None, None, None, None],
        }
    )
    w = plant_weights(plants, "wind", date(2026, 8, 15))  # the 500 MW farm isn't built yet
    assert w.round(2).to_dict() == {"panhandle_n": 0.75, "sweetwater": 0.25}
    # online Sep 2026, but EIA lists it ~2 months later: unknown at issue in October
    assert plant_weights(plants, "wind", date(2026, 10, 2)).round(2).to_dict() == {
        "panhandle_n": 0.75,
        "sweetwater": 0.25,
    }
    later = plant_weights(plants, "wind", date(2026, 12, 2))
    assert round(later["sweetwater"], 3) == round(600 / 900, 3)
    plants.loc[0, "retired_month"] = date(2026, 10, 1)
    assert "panhandle_n" not in plant_weights(plants, "wind", date(2026, 12, 2))


def test_weighted_mean_ignores_missing_points():
    import numpy as np
    import pandas as pd

    from model.features import weighted

    v = pd.DataFrame({"a": [10.0, np.nan], "b": [20.0, 30.0]})
    w = pd.Series({"a": 0.75, "b": 0.25})
    assert weighted(v, w).tolist() == [12.5, 30.0]


def test_morning_features_stop_two_hours_before_issue(monkeypatch):
    monkeypatch.setattr("model.features.USE_MORNING", True)
    from model.features import add_morning, morning_window

    day = date(2026, 7, 15)
    w = morning_window(day)
    assert len(w) == 8
    assert w[-1] + pd.Timedelta(hours=1) <= pd.Timestamp(issue_time(day)) - pd.Timedelta(hours=2)
    hours = operating_day_hours(day)
    span = pd.date_range(hours[0] - pd.Timedelta(days=2), hours[-1], freq="h")
    base = pd.Series(100.0, index=span)
    base.loc[w] = 300.0
    frame = pd.DataFrame({"cap": 1000.0, "day": day}, index=hours)
    renew = {"wind": pd.DataFrame({"actual_mw": base, "hsl_mw": base})}
    out1 = add_morning(
        frame.copy(),
        History(load=base, renew=renew, weather=pd.DataFrame(), ercot=pd.DataFrame()),
        "wind",
    )
    later = base.copy()
    later[later.index > w[-1]] = 9999.0  # anything after the window must not matter
    renew2 = {"wind": pd.DataFrame({"actual_mw": later, "hsl_mw": later})}
    out2 = add_morning(
        frame.copy(),
        History(load=later, renew=renew2, weather=pd.DataFrame(), ercot=pd.DataFrame()),
        "wind",
    )
    assert (out1["y_morn_mean"] == 0.3).all() and (out1["y_morn_last"] == 0.3).all()
    assert out1[["y_morn_mean", "y_morn_last"]].equals(out2[["y_morn_mean", "y_morn_last"]])


def test_load_level_uses_only_days_ending_at_d_minus_2():
    from model.features import LEVEL_DAYS, load_level

    day = date(2026, 7, 15)
    d1_start = operating_day_hours(date(2026, 7, 14))[0]
    span = pd.date_range(
        d1_start - pd.Timedelta(days=40), d1_start + pd.Timedelta(days=3), freq="h"
    )
    load = pd.Series(50_000.0, index=span)
    load[load.index >= d1_start] = 99_999.0  # D-1 onward is not known at issue time
    assert load_level(load, day) == 50_000.0
    load[load.index < d1_start - pd.Timedelta(days=LEVEL_DAYS)] = 1.0  # outside the window
    assert load_level(load, day) == 50_000.0


def test_load_round_trips_through_its_level():
    hours = operating_day_hours(date(2026, 7, 15))
    df = pd.DataFrame({"y": 60_000.0, "cap": 50_000.0}, index=hours)
    t = train.with_target(df, "load")
    assert (t["yn"] == 1.2).all()
    assert (train.to_mw(t["yn"].to_numpy(), df, "load") == 60_000.0).all()


def test_recency_weights_halve_every_half_life(monkeypatch):
    monkeypatch.setattr(train, "HALF_LIFE_DAYS", {"wind": 30.0})
    rows = pd.DataFrame({"day": [date(2026, 7, 15), date(2026, 6, 15), date(2026, 5, 16)]})
    assert np.allclose(train.recency_weights(rows, "wind"), [1.0, 0.5, 0.25])
    assert train.recency_weights(rows, "solar") is None


def test_load_delta_round_trips(monkeypatch):
    monkeypatch.setattr(train, "LOAD_TARGET", "delta")
    hours = operating_day_hours(date(2026, 7, 15))
    df = pd.DataFrame({"y": 60_000.0, "cap": np.nan, "y_lag168": 55_000.0}, index=hours)
    t = train.with_target(df, "load")
    assert (t["yn"] == 5_000.0).all()
    assert (train.to_mw(t["yn"].to_numpy(), df, "load") == 60_000.0).all()


def test_nbm_features_use_only_runs_posted_before_issue():
    from model.features import nbm_features

    day = date(2026, 7, 15)
    hours = operating_day_hours(day)
    cutoff = pd.Timestamp(issue_time(day))
    valid = pd.date_range(
        hours[0] - pd.Timedelta(hours=3), hours[-1] + pd.Timedelta(hours=3), freq="3h"
    )
    good = pd.DataFrame(
        {
            "run_time": cutoff - pd.Timedelta(hours=3),
            "point": "KDFW",
            "valid_time": valid,
            "temp_c": 30.0,
            "dewpoint_c": 20.0,
            "cloud_pct": 10.0,
        }
    )
    late = good.assign(run_time=cutoff + pd.Timedelta(minutes=1), temp_c=99.0)
    out = nbm_features(pd.concat([good, late]), day, hours)
    assert np.allclose(out["nbm_t_w"], 30.0) and np.allclose(out["nbm_cdh"], 30.0 - 18.3)
    assert nbm_features(late, day, hours)["nbm_t_w"].isna().all()


def test_wind_region_of_known_places():
    from model.features import wind_region_of

    lat = np.array(
        [35.2, 27.5, 27.8, 32.0, 32.8]
    )  # Amarillo, Laredo area, Corpus coast, Midland area, DFW
    lon = np.array([-101.8, -99.4, -97.2, -102.0, -97.0])
    assert list(wind_region_of(lat, lon)) == ["PANHANDLE", "SOUTH", "COASTAL", "WEST", "NORTH"]


def test_region_capacity_only_before_issue():
    from model.wind_regions import region_capacity

    day = date(2026, 7, 15)
    cutoff = pd.Timestamp(issue_time(day))
    idx = pd.date_range(cutoff - pd.Timedelta(days=40), cutoff + pd.Timedelta(days=2), freq="h")
    hsl = pd.Series(1000.0, index=idx)
    hsl[hsl.index >= cutoff] = 9999.0
    assert region_capacity(hsl, day) == 1000.0


def test_load_lag48_never_reads_d_minus_1_next_to_fall_back():
    from model.features import load_lag

    for day in (date(2026, 11, 1), date(2026, 11, 2)):  # D is 25 h; D-1 is 25 h
        hours = operating_day_hours(day)
        frame = pd.DataFrame({"day": day}, index=hours)
        span = pd.date_range(hours[0] - pd.Timedelta(days=3), hours[-1], freq="h")
        y = pd.Series(1.0, index=span)
        vals = load_lag(y, frame, 48)
        d1_start = operating_day_hours(day - timedelta(days=1))[0]
        reached = hours - pd.Timedelta(hours=48)
        assert np.isnan(vals[reached >= d1_start]).all()
        assert not np.isnan(vals[reached < d1_start]).any()
        assert (reached >= d1_start).any()  # the DST case really occurs


def test_weather_for_day_keeps_a_variable_that_is_empty_at_one_point():
    from model.data import WEATHER_VARS, weather_for_day

    day = date(2026, 7, 15)
    hours = operating_day_hours(day)
    run = pd.Timestamp(issue_time(day)) - pd.Timedelta(hours=6)
    rows = []
    for p in ("a", "b"):
        for t in hours:
            r = {"run_time": run, "point": p, "valid_time": t, **dict.fromkeys(WEATHER_VARS, 1.0)}
            if p == "b":
                r["cloud_pct"] = np.nan
            rows.append(r)
    _, piv = weather_for_day(pd.DataFrame(rows), day, pd.Timedelta(0))
    assert ("cloud_pct", "b") in piv.columns and piv[("cloud_pct", "b")].isna().all()
    assert len(piv) == len(hours)


def test_heat_index_matches_nws_examples():
    from model.features import heat_index_c

    # NWS table: 96 F with dewpoint ~75 F (about 50% RH) -> heat index ~108 F
    t = pd.Series([(96 - 32) * 5 / 9])
    td = pd.Series([(75.3 - 32) * 5 / 9])
    assert heat_index_c(t, td).iloc[0] * 9 / 5 + 32 == pytest.approx(108, abs=1.5)
    # mild air: heat index stays close to the temperature
    assert heat_index_c(pd.Series([20.0]), pd.Series([10.0])).iloc[0] == pytest.approx(20, abs=1.5)


def test_heat_features_use_only_the_days_run_and_look_back_24h():
    from model.features import heat_features
    from pipeline.config import POINTS

    day = date(2026, 7, 15)
    hours = operating_day_hours(day)
    run = hours[0] - pd.Timedelta(hours=23)
    span = pd.date_range(hours[0] - pd.Timedelta(hours=24), hours[-1], freq="h")
    rows = []
    for p in (q for q in POINTS if q.role == "load"):
        for k, t in enumerate(span):
            rows.append(
                {
                    "run_time": run,
                    "point": p.name,
                    "valid_time": t,
                    "temp_c": 20.0 + (k >= 24) * 10,
                    "dewpoint_c": 10.0,
                }
            )
            rows.append(
                {
                    "run_time": run - pd.Timedelta(hours=6),
                    "point": p.name,
                    "valid_time": t,
                    "temp_c": 99.0,
                    "dewpoint_c": 10.0,
                }
            )
    f = heat_features(pd.DataFrame(rows), run, hours)
    assert f["t_prev24"].iloc[0] == pytest.approx(20.0)  # the 24 hours before the day
    assert f["t_prev24"].max() < 99  # never the other run


def test_bias_line_recovers_a_level_dependent_miss():
    from model.train import bias_line

    pred = np.linspace(0.5, 1.5, 200)
    actual = pred + 0.02 + 0.1 * pred  # misses more at high predictions
    a, b = bias_line(pred, actual)
    assert a == pytest.approx(0.02) and b == pytest.approx(0.1)
    assert bias_line(pred[:10], actual[:10]) == (0.0, 0.0)  # too few hours: no correction


def test_region_frame_scales_by_recent_actual_when_hsl_is_missing():
    from model.wind_regions import region_frame

    day = date(2026, 7, 15)
    hours = operating_day_hours(day)
    past = pd.date_range(hours[0] - pd.Timedelta(days=20), hours[-1], freq="h")
    wr = pd.DataFrame(
        {
            "interval_start": past,
            "region": "WEST",
            "actual_mw": np.where(
                past < pd.Timestamp(issue_time(day)) - pd.Timedelta(hours=2), 500.0, 9999.0
            ),
            "hsl_mw": np.nan,
        }
    )
    state = pd.DataFrame({"day": day}, index=hours)
    f = region_frame(state, wr, "WEST")
    assert f["rcap"].iloc[0] == pytest.approx(500.0)  # not the hours after issue time


def test_region_columns_include_second_source_wind():
    from model.wind_regions import region_columns

    f = pd.DataFrame(
        columns=[
            "hour",
            "ws_cap_WEST",
            "ws_mean",
            "e_ws_cap",
            "e_wd_sin_cap",
            "g_t_w",
            "ws3_mean",
            "y_lag48",
            "y_lag168",
        ]
    )
    cols = region_columns(f, "WEST")
    assert "e_ws_cap" in cols and "e_wd_sin_cap" in cols and "g_t_w" not in cols


def test_holiday_period_flags(monkeypatch):
    from datetime import date as _d

    from model import features
    from model.features import holiday_period, near_holiday

    assert holiday_period(_d(2026, 12, 24)) and holiday_period(_d(2027, 1, 2))
    assert not holiday_period(_d(2026, 12, 19)) and not holiday_period(_d(2027, 1, 3))
    assert near_holiday(_d(2026, 9, 8))  # Tuesday after Labor Day
    assert not near_holiday(_d(2026, 1, 20))  # MLK is minor under graded holidays
    monkeypatch.setattr(features, "HOLIDAY_SET", "tx")
    assert near_holiday(_d(2026, 1, 20))  # Tuesday after MLK Day (v10 calendar)
    assert not near_holiday(_d(2026, 1, 19))  # the holiday itself
    assert not near_holiday(_d(2026, 11, 28))  # a weekend day


def test_load_feats_switch_adds_columns():
    from model import train

    cols = ["hour", "t_w", "xmas_period", "near_holiday", "spring_break", "ws_load", "chill"]
    cols += ["ghi_load", "cc_load"]
    saved = set(train.LOAD_FEATS)
    try:
        assert "chill" not in train.feature_columns("load", cols)
        train.LOAD_FEATS = {"holidays", "cold", "sun"}
        got = train.feature_columns("load", cols)
        assert {"xmas_period", "near_holiday", "spring_break", "ws_load", "chill"} <= set(got)
        assert {"ghi_load", "cc_load"} <= set(got)
    finally:
        train.LOAD_FEATS = saved


def test_enthalpy_rises_with_heat_and_humidity():
    import pandas as pd

    from model.features import enthalpy

    t = pd.Series([24.0, 24.0, 35.0])
    td = pd.Series([12.9, 20.0, 20.0])  # ~50% RH at 24 C, then muggy, then hot and muggy
    h = enthalpy(t, td)
    assert 44 < h[0] < 48  # ~45 kJ/kg: the comfort base
    assert h[0] < h[1] < h[2]


def test_drop_groups_for_time_features():
    from model import train

    cols = ["hour", "dow", "weekend", "holiday", "doy_sin", "doy_cos", "t_w"]
    saved = set(train.LOAD_DROP)
    try:
        train.LOAD_DROP = {"season", "weekend"}
        assert set(train.feature_columns("load", cols)) >= {"hour", "dow", "holiday"}
        assert "weekend" not in train.feature_columns("load", cols)
        train.LOAD_DROP = {"season", "weekend", "clock"}
        got = set(train.feature_columns("load", cols))
        assert "holiday" in got and not got & {"hour", "dow", "weekend", "doy_sin"}
    finally:
        train.LOAD_DROP = saved


def test_wind10_features_use_only_the_days_run():
    import pandas as pd

    from model.features import wind10_features
    from pipeline.config import POINTS, operating_day_hours

    hours = operating_day_hours(pd.Timestamp("2026-01-10").date())
    run = pd.Timestamp("2026-01-09 12:00", tz="UTC")
    pts = [p.name for p in POINTS if p.role == "load"]
    rows = []
    for r, speed in ((run, 5.0), (run - pd.Timedelta(hours=6), 50.0)):  # other run ignored
        for p in pts:
            for h in hours:
                rows.append((r, p, h, speed, 180.0))  # wind from the south
    w10 = pd.DataFrame(
        rows, columns=["run_time", "point", "valid_time", "wind_speed_10m", "wind_dir_10m"]
    )
    f = wind10_features(w10, run, hours)
    assert len(f) == len(hours)
    assert abs(f["ws10_load"].mean() - 5.0) < 1e-9
    assert abs(f["v10_load"].mean() - 5.0) < 1e-9 and abs(f["u10_load"].mean()) < 1e-9


def _wx(t: float, td: float):
    import pandas as pd

    from model.features import ROLE_POINTS

    idx = pd.date_range("2026-07-15 05:00", periods=3, freq="h", tz="UTC")
    cols = pd.MultiIndex.from_tuples(
        [(v, p) for v in ("temp_c", "dewpoint_c") for p in ROLE_POINTS["load"]]
    )
    vals = [t if v == "temp_c" else td for v, _ in cols]
    return pd.DataFrame([vals] * 3, index=idx, columns=cols)


def test_feels_like_measures():
    from model.features import feels_frame, rel_humidity, wet_bulb_c

    assert abs(rel_humidity(30.0, 30.0) - 100) < 1e-9
    assert abs(wet_bulb_c(20.0, 50.0) - 13.7) < 0.2  # Stull's worked example
    dry, muggy = feels_frame(_wx(35.0, 10.0)), feels_frame(_wx(35.0, 25.0))
    assert (muggy["hi_w"] > dry["hi_w"] + 5).all()  # same heat, much worse feel
    assert (muggy["wb_w"] > dry["wb_w"]).all() and (muggy["q_w"] > dry["q_w"]).all()
    assert (muggy["hi_cdh"] > dry["hi_cdh"]).all()
    assert (muggy["hi_excess"] > 0).all()


def test_feels_per_city_differs_from_feels_of_the_average():
    import pandas as pd

    from model.features import ROLE_POINTS, feels_frame, heat_index_c, weighted_load_temp

    wx = _wx(30.0, 15.0)
    hot = ROLE_POINTS["load"][0]
    wx[("temp_c", hot)] = 40.0
    wx[("dewpoint_c", hot)] = 27.0
    per_city = feels_frame(wx)["hi_w"]
    of_average = heat_index_c(
        weighted_load_temp(wx, "temp_c"), weighted_load_temp(wx, "dewpoint_c")
    )
    assert isinstance(per_city, pd.Series) and not per_city.equals(of_average)


def test_4cp_inputs_use_only_settled_load_and_earlier_forecasts():
    from datetime import date, timedelta

    import numpy as np
    import pandas as pd

    from model import features
    from model.data import History
    from pipeline.config import operating_day_hours

    days = [date(2026, 7, 1) + timedelta(days=k) for k in range(5)]
    hours = operating_day_hours(days[0]).append([operating_day_hours(d) for d in days[1:]])
    load = pd.Series(60_000.0, index=hours)
    d = days[-1]
    load[operating_day_hours(d - timedelta(days=1))] = 99_000.0  # D-1: not settled at issue
    load[operating_day_hours(d)] = 99_000.0  # D itself
    load[operating_day_hours(days[1])[17]] = 70_000.0  # a real month-to-date peak
    frame = pd.DataFrame(
        {
            "day": [x for x in days for _ in range(24)],
            "t_w": np.r_[[30.0] * 24, [33.0] * 24, [31.0] * 24, [32.0] * 24, [35.0] * 24],
            "dow": 2,
            "holiday": 0,
        },
        index=hours,
    )
    h = History(load=load, renew={}, weather=pd.DataFrame(), ercot=pd.DataFrame())
    out = features.add_4cp(frame, h)
    last = out[out["day"] == d].iloc[0]
    assert last["cp_mtd_peak"] == 70_000.0  # D-1 and D excluded
    assert last["cp_tmax_gap"] == 35.0 - 33.0  # vs the hottest earlier forecast this month
    assert np.isnan(out[out["day"] == days[0]].iloc[0]["cp_tmax_gap"])
    assert (out["cp_season"] == 1.0).all()


def test_holiday_safe_lag_reads_a_week_earlier_on_holidays():
    from datetime import date, timedelta

    import numpy as np
    import pandas as pd

    from model import features
    from pipeline.config import operating_day_hours

    days = [date(2026, 11, 12) + timedelta(days=k) for k in range(23)]  # Thanksgiving Nov 26
    hours = operating_day_hours(days[0]).append([operating_day_hours(d) for d in days[1:]])
    y = pd.Series(50_000.0, index=hours)
    y[operating_day_hours(date(2026, 11, 26))] = 35_000.0  # holiday-low
    y[operating_day_hours(date(2026, 11, 19))] = 51_000.0  # the week before
    d = date(2026, 12, 3)  # its 7-day lag is Thanksgiving
    frame = pd.DataFrame({"day": d}, index=operating_day_hours(d))
    plain = features.load_lag(y, frame, 168)
    safe = features.holiday_safe_lag(y, frame, 168)
    assert np.allclose(plain, 35_000.0) and np.allclose(safe, 51_000.0)
    d2 = date(2026, 12, 2)  # not a holiday lag: unchanged
    f2 = pd.DataFrame({"day": d2}, index=operating_day_hours(d2))
    assert np.allclose(features.holiday_safe_lag(y, f2, 168), features.load_lag(y, f2, 168))


def test_growth_level_is_the_trailing_year_through_d_minus_2():
    from datetime import date

    import numpy as np
    import pandas as pd

    from model import features

    idx = pd.date_range("2025-01-01T06:00Z", "2026-07-01T05:00Z", freq="h")
    load = pd.Series(
        np.where(idx < pd.Timestamp("2026-01-01T06:00Z"), 40_000.0, 50_000.0), index=idx
    )
    d = date(2026, 6, 1)
    lvl = features.growth_level(load, d)
    end = pd.Timestamp("2026-05-31T05:00Z")  # start of D-1 (CDT)
    w = load[(load.index >= end - pd.Timedelta(days=365)) & (load.index < end)]
    assert lvl == w.mean() and 40_000 < lvl < 50_000
    late = load.copy()
    late[late.index >= end] = 1e9  # D-1 onward never used
    assert features.growth_level(late, d) == lvl
    assert features.growth_level(load[load.index > end - pd.Timedelta(days=100)], d) is None


def test_graded_holidays_skip_texas_only_observances(monkeypatch):
    from datetime import date

    import pandas as pd

    from model import features

    k = features.holiday_kind
    assert k(date(2026, 11, 26)) == 2 and k(date(2026, 12, 26)) == 2  # Thanksgiving, Dec 26
    assert k(date(2026, 1, 19)) == 1  # MLK (shares the day with Confederate Memorial Day)
    assert k(date(2026, 7, 3)) == 1  # Independence Day (observed)
    assert k(date(2026, 3, 31)) == 0 and k(date(2026, 8, 27)) == 0  # Cesar Chavez, LBJ
    assert k(date(2026, 3, 10)) == 0
    hours = pd.date_range("2026-03-31T05:00Z", periods=24, freq="h")
    monkeypatch.setattr(features, "HOLIDAY_SET", "tx")
    assert features.calendar_features(hours)["holiday"].eq(1).all()  # "tx" (v10) unchanged
    monkeypatch.setattr(features, "HOLIDAY_SET", "graded")
    cal = features.calendar_features(hours)
    assert cal["holiday"].eq(0).all() and cal["holiday_minor"].eq(0).all()
    mlk = features.calendar_features(pd.date_range("2026-01-19T06:00Z", periods=24, freq="h"))
    assert mlk["holiday"].eq(0).all() and mlk["holiday_minor"].eq(1).all()


def test_major_holiday_set_has_no_minor_flag(monkeypatch):
    import pandas as pd

    from model import features

    monkeypatch.setattr(features, "HOLIDAY_SET", "major")
    mlk = features.calendar_features(pd.date_range("2026-01-19T06:00Z", periods=24, freq="h"))
    assert mlk["holiday"].eq(0).all() and mlk["holiday_minor"].eq(0).all()
    tg = features.calendar_features(pd.date_range("2026-11-26T06:00Z", periods=24, freq="h"))
    assert tg["holiday"].eq(1).all()


def _obs_history(day: date, n_obs_days: int, late_temp: float = 0.0) -> History:
    """HRRR at 20 C everywhere for D-40..D; Austin's airport reads 18 C on the last
    ``n_obs_days`` days up to D-2 and ``late_temp`` on D-1 and D."""
    from model import features

    days = [day - timedelta(days=k) for k in range(40, -1, -1)]
    w = pd.concat(
        hrrr_rows(pd.Timestamp(issue_time(d)) - pd.Timedelta(hours=4), operating_day_hours(d))
        for d in days
    )
    obs = []
    for d in days:
        if d > day - timedelta(days=2):
            temp = late_temp
        elif d > day - timedelta(days=2 + n_obs_days):
            temp = 18.0
        else:
            continue
        for t in operating_day_hours(d):
            obs.append({"station": "KAUS", "obs_time": t - pd.Timedelta(minutes=7),
                        "temp_c": temp, "dewpoint_c": 5.0})  # fmt: skip
    assert features.OBS_WINDOW == 28
    return History(load=pd.Series(dtype=float), renew={}, weather=w, ercot=pd.DataFrame(),
                   obs=pd.DataFrame(obs))  # fmt: skip


def test_obs_bias_uses_only_days_up_to_d_minus_2():
    from model import features

    day = date(2026, 3, 20)
    b = features.obs_bias(_obs_history(day, 28, late_temp=-30.0), day, "hrrr")
    assert np.allclose(b[("temp_c", "austin")], 2.0)  # D-1 / D readings (-30 C) unused
    assert ("temp_c", "dallas") not in b.columns  # no airport rows: nothing to correct


def test_obs_bias_needs_enough_days():
    from model import features

    day = date(2026, 3, 20)
    b = features.obs_bias(_obs_history(day, 10), day, "hrrr")
    assert np.allclose(b[("temp_c", "austin")], 0.0)


def test_obs_correction_in_day_frame(monkeypatch):
    from model import features

    day = date(2026, 3, 20)
    h = _obs_history(day, 28)
    monkeypatch.setattr(features, "ALT_LINEAR", None)
    monkeypatch.setattr(features, "USE_NBM", False)
    raw = day_frame(h, "load", day)
    monkeypatch.setattr(features, "OBS_CORRECT", "hrrr")
    fixed = day_frame(h, "load", day)
    assert np.allclose(raw["t_austin"], 20.0) and np.allclose(fixed["t_austin"], 18.0)
    assert np.allclose(fixed["t_dallas"], 20.0)
    assert (fixed["t_w"] < raw["t_w"]).all()


def test_obs_hourly_takes_the_report_nearest_the_hour():
    from model import features

    t = pd.Timestamp("2026-03-01 21:00", tz="UTC")
    obs = pd.DataFrame(
        {
            "station": ["KAUS", "KAUS", "KXYZ"],
            "obs_time": [t - pd.Timedelta(minutes=7), t + pd.Timedelta(minutes=12), t],
            "temp_c": [10.0, 99.0, 50.0],
            "dewpoint_c": [1.0, 1.0, 1.0],
        }
    )
    h = History(load=pd.Series(dtype=float), renew={}, weather=pd.DataFrame(),
                ercot=pd.DataFrame(), obs=obs)  # fmt: skip
    ob = features.obs_hourly(h)
    assert ob.loc[t, ("temp_c", "austin")] == 10.0 and len(ob.columns) == 2
