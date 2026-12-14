from datetime import date, timedelta

import numpy as np
import pandas as pd

from model import aggregate
from pipeline.config import operating_day_hours


def _frame(days: int = 40, offset: float = -800.0) -> pd.DataFrame:
    rows = []
    for k in range(days):
        d = date(2026, 3, 2) + timedelta(days=k)
        for t in operating_day_hours(d):
            a = 50_000.0 + 1_000 * np.sin(t.hour)
            rows.append({"ts": t, "day": d, "actual": a, "m_plain": a + offset, "m_curves": a})
    return pd.DataFrame(rows).set_index("ts")


def test_debias_removes_a_steady_miss_once_a_week_is_known():
    f = _frame()
    out = aggregate.debias_frame(f)
    early = f["day"] < date(2026, 3, 2) + timedelta(days=9)  # < 7 days known through D-2
    assert np.allclose(out.loc[early, "m_plain"], f.loc[early, "m_plain"])
    late = f["day"] >= date(2026, 3, 20)
    assert np.allclose(out.loc[late, "m_plain"], f.loc[late, "actual"])
    assert np.allclose(out["m_curves"], f["m_curves"])  # only DEBIAS members move


def test_debias_uses_nothing_after_d_minus_2():
    f = _frame()
    d = date(2026, 4, 1)
    g = f.copy()
    late = g["day"] >= d - timedelta(days=1)  # change D-1 and later
    g.loc[late, "actual"] += 5_000.0
    a, b = aggregate.debias_frame(f), aggregate.debias_frame(g)
    on_d = f["day"] == d
    assert np.allclose(a.loc[on_d, "m_plain"], b.loc[on_d, "m_plain"])


def test_live_debias_matches_the_backtest_path():
    f = _frame(30, offset=-500.0)
    d = date(2026, 3, 31)
    hist = f[f["day"] < d - timedelta(days=1)].assign(
        hour=lambda x: x.index.tz_convert("America/Chicago").hour
    )
    today = f[f["day"] == d]
    hours = today.index.tz_convert("America/Chicago").hour.to_numpy()
    members = {"m_plain": today["m_plain"].to_numpy(), "m_curves": today["m_curves"].to_numpy()}
    used, h2 = aggregate.debias_live(members, hours, hist.reset_index(drop=True), d)
    assert np.allclose(used["m_plain"], today["actual"])  # the -500 learned and removed
    assert np.allclose(used["m_curves"], members["m_curves"])
    assert len(h2) == len(hist)
