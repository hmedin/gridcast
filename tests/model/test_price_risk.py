import pandas as pd

from model import price_risk as pr


def _history():
    # 30 hours at ~20 GW net load, never spiking; 10 at ~62 GW, 4 above $100.
    idx = pd.date_range("2026-07-01", periods=40, freq="h", tz="UTC")
    net = pd.Series([20_000.0] * 30 + [62_000.0] * 10, index=idx)
    price = pd.Series([25.0] * 30 + [300.0, 150.0, 120.0, 110.0] + [60.0] * 6, index=idx)
    return pr.spike_table(net, price)


def test_spike_table_counts_hours_above_the_threshold_per_bin():
    t = _history()
    assert list(t.index) == [20_000.0, 60_000.0]
    assert t.loc[20_000.0, "n"] == 30 and t.loc[20_000.0, "spikes"] == 0
    assert t.loc[60_000.0, "n"] == 10 and t.loc[60_000.0, "spikes"] == 4


def test_similar_hours_pools_sparse_bins_until_enough_history():
    t = _history()
    s = pr.similar_hours(t, 21_000.0)
    assert s.n == 30 and s.share == 0.0 and (s.low_mw, s.high_mw) == (20_000.0, 25_000.0)
    # Only 10 hours at 60 GW: nothing higher, so it pools downward to reach 20.
    s = pr.similar_hours(t, 63_000.0)
    assert s.n == 40 and s.share == 4 / 40 and s.low_mw == 20_000.0
    # Above anything seen: uses the top of history rather than nothing.
    assert pr.similar_hours(t, 90_000.0).n == 40
    assert pr.similar_hours(t, None).share is None


def test_level_takes_the_worse_of_cushion_and_history():
    assert pr.level(40_000, 0.0) == ("normal", [])
    lv, why = pr.level(8_000, 0.01)
    assert lv == "elevated" and why == ["supply cushion under 10 GW"]
    lv, why = pr.level(30_000, 0.25)
    assert lv == "high" and "25% of similar hours" in why[0]
    assert pr.level(4_000, 0.06)[0] == "high"
    assert pr.level(None, None) == ("normal", [])
