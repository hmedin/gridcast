import numpy as np
import pandas as pd
import pytest

from model.compare import bootstrap_diff, diagnostics


def _res(gc_offset: float, n_days: int = 40) -> pd.DataFrame:
    idx = pd.date_range("2026-01-01", periods=24 * n_days, freq="h", tz="UTC")
    actual = 100 + 10 * np.sin(np.arange(len(idx)))
    return pd.DataFrame(
        {
            "day": idx.date.astype(str),
            "actual": actual,
            "gridcast": actual + gc_offset,
            "ercot": actual + 5.0,
            "baseline": actual - 20.0,
        },
        index=idx,
    )


def test_diagnostics_bias_rmse_and_windows():
    d = diagnostics(_res(-3.0), "load")
    assert d.loc["gridcast", "bias"] == pytest.approx(-3.0)
    assert d.loc["gridcast", "RMSE"] == pytest.approx(3.0)
    assert d.loc["baseline", "worst_30d"] == pytest.approx(20.0)


def test_bootstrap_detects_a_clear_gain_and_no_difference():
    r = _res(2.0)
    d, lo, hi = bootstrap_diff(r, "gridcast", r, "ercot")
    assert d == pytest.approx(-3.0) and hi < 0
    d, lo, hi = bootstrap_diff(r, "ercot", r, "ercot")
    assert d == 0 and lo == 0 and hi == 0
