from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from model import aggregate
from pipeline.config import operating_day_hours


def _res(days: int = 90, seed: int = 0) -> pd.DataFrame:
    """Member A is right in the afternoon, member B is right at night, C is noisy."""
    rng = np.random.default_rng(seed)
    parts = []
    for k in range(days):
        d = date(2026, 6, 1) + timedelta(days=k)
        idx = operating_day_hours(d)
        h = idx.tz_convert("America/Chicago").hour.to_numpy()
        y = 50_000 + 8_000 * np.sin((h - 9) / 24 * 2 * np.pi)
        day_hours = (h >= 10) & (h < 20)
        a = y + np.where(day_hours, 0, 1_500) + rng.normal(0, 100, len(h))
        b = y + np.where(day_hours, -1_500, 0) + rng.normal(0, 100, len(h))
        c = y + rng.normal(0, 2_000, len(h))
        m = np.column_stack([a, b, c])
        parts.append(
            pd.DataFrame(
                {"day": d, "actual": y, "m_a": a, "m_b": b, "m_c": c, "gridcast": m.mean(axis=1)},
                index=idx,
            )
        )
    return pd.concat(parts)


def _mae(df: pd.DataFrame, col: str) -> float:
    late = df[df["day"] >= date(2026, 7, 15)]
    return float((late[col] - late["actual"]).abs().mean())


def test_equal_reproduces_the_average():
    res = _res(20)
    out, _ = aggregate.apply_backtest(res, "equal")
    assert np.allclose(out["gridcast"], res["gridcast"])


@pytest.mark.parametrize("method", ["invmse", "ls", "mlpoly"])
def test_methods_learn_which_member_to_trust_by_hour(method):
    out, w = aggregate.apply_backtest(_res(), method, window=28)
    assert _mae(out, "gridcast") < 0.6 * _mae(out, "blend")
    late = w[w["day"] >= date(2026, 8, 1)]
    aft, night = late[late["hour"] == 15], late[late["hour"] == 3]
    assert aft["m_a"].mean() > aft["m_b"].mean() and night["m_b"].mean() > night["m_a"].mean()
    s = w[["m_a", "m_b", "m_c"]].sum(axis=1)
    assert np.allclose(s, 1.0) and (w[["m_a", "m_b", "m_c"]] >= -1e-12).all().all()


@pytest.mark.parametrize("method", ["invmse", "ls", "mlpoly"])
def test_weights_never_use_d_minus_1_or_later(method):
    res = _res(60)
    d = date(2026, 7, 20)
    poisoned = res.copy()
    poisoned.loc[poisoned["day"] >= d - timedelta(days=1), "actual"] = 1e9
    _, w1 = aggregate.apply_backtest(res, method, window=28)
    _, w2 = aggregate.apply_backtest(poisoned, method, window=28)
    a = w1[w1["day"] == d].drop(columns="day").to_numpy()
    b = w2[w2["day"] == d].drop(columns="day").to_numpy()
    assert np.allclose(a, b)


def test_project_onto_simplex():
    p = aggregate._project(np.array([0.9, 0.5, -0.2]))
    assert np.isclose(p.sum(), 1.0) and (p >= 0).all() and p[2] == 0.0
