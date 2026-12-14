from datetime import date, timedelta

import numpy as np
import pandas as pd

from model import kalman
from pipeline.config import operating_day_hours


def _frame(days: int, level: float, start: date = date(2026, 3, 2)) -> pd.DataFrame:
    rows = []
    for k in range(days):
        d = start + timedelta(days=k)
        for t in operating_day_hours(d):
            m = 50_000.0
            rows.append(
                {"ts": t, "day": d, "actual": m + level, "m_plain": m, "m_curves": m, "m_hybrid": m}
            )
    return pd.DataFrame(rows).set_index("ts")


def test_kalman_learns_a_steady_offset():
    res = _frame(60, level=-1_000.0)  # actual runs 1 GW below every member
    out = kalman.apply_backtest(res, q=1e-4)
    daily = out.groupby(res["day"]).mean()
    assert (daily.diff().dropna() <= 1e-6).all()  # moves steadily toward the actuals
    assert daily.iloc[-1] < 49_400.0  # most of the 1 GW offset learned in 60 days
    first = out[res["day"] == res["day"].min()]
    assert np.allclose(first, 50_000.0)  # nothing known yet: equal weights, no level


def test_kalman_uses_only_hours_known_at_issue():
    res = _frame(20, level=0.0)
    d = res["day"].iloc[-1]
    # a huge actual on D-1 after 09:00 CT and on D itself must not move D's forecast
    hrs = res.index.tz_convert("America/Chicago").hour
    late = ((res["day"] == d - timedelta(days=1)) & (hrs >= kalman.MORNING_END)) | (res["day"] == d)
    base = kalman.apply_backtest(res, q=1e-3)[res["day"] == d]
    bumped = res.assign(actual=res["actual"].where(~late, 90_000.0))
    assert np.allclose(kalman.apply_backtest(bumped, q=1e-3)[res["day"] == d], base)
    assert kalman.known_at_issue(d - timedelta(days=2), 23, d)
    assert kalman.known_at_issue(d - timedelta(days=1), 8, d)
    assert not kalman.known_at_issue(d - timedelta(days=1), 9, d)


def test_kalman_skips_holidays():
    res = _frame(10, level=0.0, start=date(2026, 11, 20))  # includes Thanksgiving, Nov 26
    hol = res["day"] == date(2026, 11, 26)
    bumped = res.assign(actual=res["actual"].where(~hol, 30_000.0))
    a = kalman.apply_backtest(res, q=1e-3)
    b = kalman.apply_backtest(bumped, q=1e-3)
    assert np.allclose(a[~hol], b[~hol])


def test_live_forecast_matches_the_backtest_filter_and_needs_every_hour():
    res = _frame(40, level=-500.0)
    d = res["day"].max()
    hist, today = res[res["day"] < d], res[res["day"] == d].drop(columns="actual")
    live = kalman.live_forecast(hist, today)
    back = kalman.apply_backtest(res, kalman.Q)[res["day"] == d]
    assert live is not None and np.allclose(live, back)
    broken = today.copy()
    broken.iloc[3, broken.columns.get_loc("m_plain")] = np.nan
    assert kalman.live_forecast(hist, broken) is None  # never a partial shadow day


def test_kalman_learns_from_days_next_to_a_gap():
    res = _frame(30, level=0.0)
    days = sorted(res["day"].unique())
    gap = days[20]
    holed = res[res["day"] != gap]  # no rows for one day (a missed issue)
    bumped = holed.assign(actual=holed["actual"].where(holed["day"] != days[18], 60_000.0))
    a = kalman.apply_backtest(holed, q=1e-3)
    b = kalman.apply_backtest(bumped, q=1e-3)
    after = holed["day"] >= days[21]
    assert not np.allclose(a[after], b[after])  # day 18 (= gap - 2) was still learned from
