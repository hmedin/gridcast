from datetime import date, timedelta

import numpy as np
import pandas as pd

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
    idx = pd.DatetimeIndex([issue - pd.Timedelta(days=40), issue - pd.Timedelta(hours=1), issue])
    hsl = pd.Series([99_999.0, 30_000.0, 50_000.0], index=idx)
    assert capacity(hsl, day) == 30_000.0  # too old and at/after issue are ignored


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
    load = pd.Series(50_000.0, index=hours)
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
    later = plant_weights(plants, "wind", date(2026, 10, 2))
    assert round(later["sweetwater"], 3) == round(600 / 900, 3)
    plants.loc[0, "retired_month"] = date(2026, 10, 1)
    assert "panhandle_n" not in plant_weights(plants, "wind", date(2026, 10, 2))


def test_weighted_mean_ignores_missing_points():
    import numpy as np
    import pandas as pd

    from model.features import weighted

    v = pd.DataFrame({"a": [10.0, np.nan], "b": [20.0, 30.0]})
    w = pd.Series({"a": 0.75, "b": 0.25})
    assert weighted(v, w).tolist() == [12.5, 30.0]
