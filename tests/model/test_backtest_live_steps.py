from datetime import date, timedelta

import numpy as np
import pandas as pd

from model import aggregate, backtest, kalman
from pipeline.config import operating_day_hours


def _res(days: int = 50) -> pd.DataFrame:
    rng = np.random.default_rng(0)
    rows = []
    for k in range(days):
        d = date(2026, 3, 2) + timedelta(days=k)
        for t in operating_day_hours(d):
            a = 50_000.0 + rng.normal(0, 500)
            m = {"m_plain": a + 300, "m_curves": a - 900, "m_hybrid": a + rng.normal(0, 200)}
            rows.append({"ts": t, "day": d, "actual": a, **m, "ercot": a + 100})
    res = pd.DataFrame(rows).set_index("ts")
    res["gridcast"] = res[["m_plain", "m_curves", "m_hybrid"]].mean(axis=1)
    res["p10"], res["p90"] = res["gridcast"] - 1000, res["gridcast"] + 1000
    res["baseline"] = res["actual"]
    return res


def test_live_steps_match_the_live_helpers_in_order():
    res = _res()
    out = backtest.live_steps(res, "load")
    want, _ = aggregate.apply_backtest(
        aggregate.debias_frame(res), aggregate.LIVE_METHOD, window=aggregate.LIVE_WINDOW
    )
    assert np.allclose(out["m_plain"], res["m_plain"])  # members kept raw, as stored live
    assert np.allclose(out["gridcast"], want["gridcast"])
    assert np.allclose(out["equal_blend"], res["gridcast"])  # the equal thirds kept
    assert np.allclose(out["p90"] - out["gridcast"], 1000)  # the range moves with the blend
    assert np.allclose(out["shadow_kalman"], kalman.apply_backtest(res, kalman.Q))
    late = out["day"] >= date(2026, 4, 10)  # once weights are learned, the bad member fades
    err = lambda c: (out.loc[late, c] - out.loc[late, "actual"]).abs().mean()  # noqa: E731
    assert err("gridcast") < err("equal_blend")


def test_live_steps_leave_solar_and_wind_alone():
    res = _res(5)
    assert backtest.live_steps(res, "solar") is res


def test_summary_hours_ignore_side_model_gaps():
    res = _res(5).assign(cap=1.0)
    res.iloc[:10, res.columns.get_loc("baseline")] = np.nan
    s = backtest.summary(res, "load")
    assert s.attrs["hours"] == len(res)
    assert s.loc["gridcast", "MAE_MW"] == np.mean(np.abs(res["gridcast"] - res["actual"]))
