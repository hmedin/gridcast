import pandas as pd


def test_potential_is_max_of_actual_and_hsl_and_falls_back_to_actual():
    from model.metrics import potential

    idx = pd.date_range("2026-07-15", periods=4, freq="h", tz="UTC")
    actual = pd.Series([100.0, 500.0, 300.0, None], index=idx)
    hsl = pd.Series([150.0, 480.0, None, None], index=idx)
    out = potential(actual, hsl)
    assert out.iloc[:3].tolist() == [150.0, 500.0, 300.0]
    assert pd.isna(out.iloc[3])


def test_coverage_counts_hours_inside_the_range():
    from model.metrics import coverage

    actual = pd.Series([10.0, 20.0, 30.0, 40.0, None])
    lo = pd.Series([5.0, 21.0, 25.0, 40.0, 0.0])
    hi = pd.Series([15.0, 25.0, 35.0, 45.0, 1.0])
    assert coverage(actual, lo, hi) == 75.0  # 3 of 4 known hours, edges count as inside


def test_predict_range_sorts_crossed_quantiles():
    import numpy as np

    from model import train

    class M:
        def __init__(self, v):
            self.v = v

        def predict(self, x):
            return np.array(self.v)

    df = pd.DataFrame({"f": [0, 0], "cap": [100.0, 100.0]})
    lo, hi = train.predict_range(([M([0.2, 0.6]), M([0.5, 0.4])], ["f"]), df, "wind")
    assert list(lo) == [20.0, 40.0] and list(hi) == [50.0, 60.0]


def test_conformal_scale_widens_ranges_that_miss():
    import numpy as np

    from model.train import conformal_scale

    y = np.arange(10, dtype=float)
    lo, hi = y - 1, y + 1  # every actual inside: no stretch needed
    assert conformal_scale(y, lo, hi) <= 0
    rng = np.random.default_rng(0)
    y2 = rng.normal(0, 3, 2000)
    lo2, hi2 = np.full(2000, -1.0), np.full(2000, 1.0)  # far too narrow
    s = conformal_scale(y2, lo2, hi2)
    pad = s * 2.1  # matches the padding predict_range applies (width + 5% of median)
    inside = ((y2 >= -1 - pad) & (y2 <= 1 + pad)).mean()
    assert 0.78 <= inside <= 0.83
