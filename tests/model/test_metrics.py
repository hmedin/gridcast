import pandas as pd


def test_potential_is_max_of_actual_and_hsl_and_falls_back_to_actual():
    from model.metrics import potential

    idx = pd.date_range("2026-07-15", periods=4, freq="h", tz="UTC")
    actual = pd.Series([100.0, 500.0, 300.0, None], index=idx)
    hsl = pd.Series([150.0, 480.0, None, None], index=idx)
    out = potential(actual, hsl)
    assert out.iloc[:3].tolist() == [150.0, 500.0, 300.0]
    assert pd.isna(out.iloc[3])
