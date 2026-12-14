from model import train


def test_balance_adds_the_other_source_and_demand_drivers_only_when_on():
    cols = [
        "hour",
        "doy_sin",
        "doy_cos",
        "sun_elev",
        "ghi_a",
        "cc_a",
        "y_lag48",
        "y_lag168",
        "ws3_cap",
        "ws3_mean",
        "ghi_cap",
        "ghi_mean",
        "dow",
        "weekend",
        "holiday",
        "t_w",
        "cdh",
        "hdh",
    ]
    saved = train.BALANCE_TARGETS
    train.BALANCE_TARGETS = set()
    base = train.feature_columns("solar", cols)
    assert "ws3_cap" not in base and "t_w" not in base
    train.BALANCE_TARGETS = {"solar", "wind"}
    try:
        solar = train.feature_columns("solar", cols)
        wind = train.feature_columns("wind", cols)
    finally:
        train.BALANCE_TARGETS = saved
    assert {"ws3_cap", "t_w", "cdh", "dow"} <= set(solar)
    assert {"ghi_cap", "hdh", "holiday"} <= set(wind)
    assert len(solar) == len(set(solar)) and len(wind) == len(set(wind))
    assert "ghi_cap" in solar  # its own driver stays (via the ghi_ prefix)


def test_balance_reaches_the_regional_wind_models():
    import pandas as pd

    from model import wind_regions

    f = pd.DataFrame(
        columns=[
            "hour",
            "doy_sin",
            "doy_cos",
            "ws_cap_WEST",
            "ws3_mean",
            "ghi_cap",
            "t_w",
            "cdh",
            "dow",
            "y_lag48",
            "y_lag168",
        ]
    )
    saved = train.BALANCE_TARGETS
    train.BALANCE_TARGETS = {"solar"}
    try:
        assert "ghi_cap" not in wind_regions.region_columns(f, "WEST")
        train.BALANCE_TARGETS = {"solar", "wind"}
        cols = wind_regions.region_columns(f, "WEST")
    finally:
        train.BALANCE_TARGETS = saved
    assert {"ghi_cap", "t_w", "cdh", "dow"} <= set(cols)


def test_v4_uses_balance_for_solar_only():
    assert train.BALANCE_TARGETS == {"solar"}


def test_v6_nbm_grid_only_for_solar():
    from model import data, features

    assert int(train.VERSION.removeprefix("lgbm-v")) >= 6
    assert features.USE_NBM_GRID and features.NBM_GRID_TARGETS == {"solar"}
    assert "nbmgrid" in data.EXTRA_SOURCES


def test_load_monotone_constrains_only_degree_hours():
    cols = ["hour", "cdh", "hdh", "cdh_lag168", "nbm_cdh", "t_w"]
    assert "monotone_constraints" not in train.params_for("load", cols)
    saved = train.LOAD_MONOTONE
    try:
        train.LOAD_MONOTONE = True
        p = train.params_for("load", cols)
        assert p["monotone_constraints"] == [0, 1, 1, 0, 1, 0] and p["objective"] == "regression"
        assert "monotone_constraints" not in train.params_for("solar", cols)
    finally:
        train.LOAD_MONOTONE = saved


def test_load_drop_groups():
    cols = ["hour", "doy_sin", "doy_cos", "t_w", "td_w", "t_houston", "td_pecos", "nbm_t_w"]
    cols += ["cdh", "hdh", "cdh_lag168", "hdh_lag168", "y_lag48", "y_lag168"]
    saved = set(train.LOAD_DROP)
    try:
        assert {"t_houston", "y_lag48", "doy_sin"} <= set(train.feature_columns("load", cols))
        train.LOAD_DROP = {"stations", "lags", "season"}
        got = set(train.feature_columns("load", cols))
        assert not got & {"t_houston", "td_pecos", "y_lag48", "y_lag168", "doy_sin", "doy_cos"}
        assert {"t_w", "td_w", "nbm_t_w", "hour"} <= got
    finally:
        train.LOAD_DROP = saved


def test_peak_weight_favours_high_load_rows():
    import pandas as pd

    rows = pd.DataFrame({"day": [pd.Timestamp("2026-01-01").date()] * 3, "yn": [40e3, 50e3, 60e3]})
    assert train.recency_weights(rows, "load") is None
    saved = train.PEAK_WEIGHT
    try:
        train.PEAK_WEIGHT = 2.0
        w = train.recency_weights(rows, "load")
        assert w[0] < w[1] < w[2] and abs(w[1] - 1.0) < 1e-9
        assert train.recency_weights(rows.assign(yn=1.0), "solar") is None
    finally:
        train.PEAK_WEIGHT = saved


def test_fourcp_mask_picks_top_summer_weekday_afternoons():
    from datetime import date, timedelta

    import numpy as np
    import pandas as pd

    rows = []
    for k in range(30):  # June 2026
        d = date(2026, 6, 1) + timedelta(days=k)
        for h in range(24):
            rows.append(
                {
                    "day": d,
                    "hour": h,
                    "dow": d.weekday(),
                    "holiday": False,
                    "yn": 60_000 + 100 * k + (5_000 if 14 <= h <= 19 else 0),
                }
            )
    df = pd.DataFrame(rows)
    m = train.fourcp_mask(df)
    hit = df[m]
    # the 5 highest-peak days are the last weekdays; only their 14-19 CT hours
    assert set(hit["hour"]) == set(range(14, 20)) and (hit["dow"] < 5).all()
    assert hit["day"].nunique() == train.FOURCP_TOP_DAYS
    assert hit["day"].min() >= date(2026, 6, 20)
    # outside Jun-Sep nothing is dropped
    df["day"] = df["day"].map(lambda d: d.replace(month=3))
    assert not train.fourcp_mask(df).any()
    assert np.isfinite(df["yn"]).all()
