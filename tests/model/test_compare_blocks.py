from datetime import date, timedelta

import numpy as np
import pandas as pd

from model import backtest, compare


def _res(days: int, err_a: float, err_b: float) -> pd.DataFrame:
    d = [date(2026, 1, 1) + timedelta(days=k) for k in range(days) for _ in range(24)]
    actual = np.full(len(d), 1000.0)
    return pd.DataFrame(
        {
            "day": d,
            "actual": actual,
            "potential": actual + 100,
            "gridcast": actual + err_a,
            "ercot": actual + err_b,
        }
    )


def test_blocks_group_consecutive_days_by_week():
    days = pd.Index([date(2026, 1, 1) + timedelta(days=k) for k in range(15)])
    assert list(compare.blocks(days)) == [0] * 7 + [1] * 7 + [2]


def test_bootstrap_diff_on_both_truths():
    res = _res(28, 50.0, 80.0)
    d, lo, hi = compare.bootstrap_diff(res, "gridcast", res, "ercot")
    assert d == -30.0 and lo == hi == -30.0
    d, _, _ = compare.bootstrap_diff(res, "gridcast", res, "ercot", truth="potential")
    assert d == 50.0 - 20.0  # |50-100| - |80-100|


def test_interval_score_rewards_narrow_ranges_and_penalizes_misses():
    y = pd.Series([10.0, 10.0])
    assert compare.interval_score(y, y - 1, y + 1) == 2.0
    # missed by 1 above: width 2 + (2/0.2) * 1
    assert compare.interval_score(pd.Series([12.0]), pd.Series([9.0]), pd.Series([11.0])) == 12.0


def test_holdout_overlap():
    assert backtest.overlaps_holdout(date(2025, 12, 1), date(2026, 3, 1))
    assert not backtest.overlaps_holdout(date(2026, 1, 1), date(2026, 12, 12))
    assert backtest.overlaps_holdout(date(2025, 6, 1), None)
