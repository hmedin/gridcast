from datetime import date, timedelta

import numpy as np
import pandas as pd

from model import feedback
from pipeline.config import operating_day_hours


def _res(days: int, bias: float = -500.0, start: date = date(2026, 1, 1), seed: int = 0):
    rng = np.random.default_rng(seed)
    parts = []
    for k in range(days):
        d = start + timedelta(days=k)
        idx = operating_day_hours(d)
        actual = 50_000 + 5_000 * np.sin(np.arange(len(idx)) / 24 * 2 * np.pi)
        actual = actual + rng.normal(0, 300, len(idx))
        parts.append(
            pd.DataFrame(
                {
                    "day": d,
                    "actual": actual,
                    "gridcast": actual + bias + rng.normal(0, 300, len(idx)),
                },
                index=idx,
            )
        )
    return pd.concat(parts)


def test_inputs_need_min_days_and_stop_at_d_minus_2():
    res = _res(30)
    e = pd.DataFrame(
        {
            "day": res["day"],
            "hour": feedback.local_hour(res.index),
            "err": res["gridcast"] - res["actual"],
        }
    )
    assert feedback.inputs(e, date(2026, 1, 10), 0.0) is None  # only 8 days before D-1
    d = date(2026, 1, 25)
    # poison D-1 and D: inputs must not change
    e2 = e.copy()
    e2.loc[e2["day"] >= d - timedelta(days=1), "err"] = 1e9
    a, b = feedback.inputs(e, d, 0.0), feedback.inputs(e2, d, 0.0)
    assert np.allclose(a[0], b[0])
    assert np.all(a[0] < -300)  # picks up the -500 MW bias in every block


def test_morning_error_uses_only_hours_before_8_ct():
    d = date(2026, 1, 5)
    idx = operating_day_hours(d)
    fc = pd.Series(100.0, index=idx)
    load = pd.Series(0.0, index=idx)
    load[feedback.local_hour(idx) >= 8] = 1e6  # later hours must be ignored
    assert feedback.morning_error(fc, load) == 100.0


def test_backtest_correction_removes_a_steady_bias_walk_forward():
    res = _res(120)
    out, coef = feedback.apply_backtest(res)
    assert coef is not None and coef[0] > 0.5
    late = out[out["day"] >= date(2026, 4, 1)]
    raw = (late["raw"] - late["actual"]).abs().mean()
    fixed = (late["gridcast"] - late["actual"]).abs().mean()
    assert fixed < raw - 150
    early = out[out["day"] < date(2026, 1, 20)]  # before enough history: untouched
    assert np.allclose(early["gridcast"], early["raw"])
