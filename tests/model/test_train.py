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
    base = train.feature_columns("solar", cols)
    assert "ws3_cap" not in base and "t_w" not in base
    train.USE_BALANCE = True
    try:
        solar = train.feature_columns("solar", cols)
        wind = train.feature_columns("wind", cols)
    finally:
        train.USE_BALANCE = False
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
    assert "ghi_cap" not in wind_regions.region_columns(f, "WEST")
    train.USE_BALANCE = True
    try:
        cols = wind_regions.region_columns(f, "WEST")
    finally:
        train.USE_BALANCE = False
    assert {"ghi_cap", "t_w", "cdh", "dow"} <= set(cols)
