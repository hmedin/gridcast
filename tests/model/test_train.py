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
