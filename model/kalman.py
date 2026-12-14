"""Kalman-filter (state-space) adaptation of the load blend (docs/BACKTEST.md).

The forecast for hour h is ``theta_h . x`` with ``x = [1, m_plain, m_curves, m_hybrid]``
(each scaled by SCALE MW). The coefficients ``theta_h`` follow a random walk,
``theta_t = theta_{t-1} + w`` (covariance Q = q * I), observed through
``y = theta . x + v`` (variance 1). This is the dynamic-linear-model approach of the
2021 IEEE DataPort winner (de Vilmarest & Goude): the level (intercept) and the trust in
each member drift with the data instead of being refitted on a fixed window.

Information at issue time (10:00 CT on D-1): all hours of D-2 and, optionally, D-1's
hours before 09:00 CT (real-time load). Holidays never update the state.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np
import pandas as pd

from model.features import _TX_HOLIDAYS
from pipeline.config import CT

MEMBERS = ("m_plain", "m_curves", "m_hybrid")
SHADOW = True  # issue stores the Kalman blend as model "shadow_kalman" (unscored, not locked)
Q = 1e-4  # drift per update, chosen on the 2026 backtest (flat from 1e-5 to 1e-4)
SHADOW_DAYS = 365  # member history fed to the live filter
SCALE = 50_000.0  # MW; keeps the state near 1
MORNING_END = 9  # CT hour: D-1 hours before this are known at issue
TX_HOLIDAYS = _TX_HOLIDAYS  # the same Texas calendar as the features


@dataclass
class Filter:
    """One Kalman filter per CT hour of day (24) or one shared (key 0)."""

    q: float
    q_level: float | None = None  # drift of the intercept; None: same as q
    p0: float = 1e-2
    by_hour: bool = True
    theta: dict[int, np.ndarray] = field(default_factory=dict)
    cov: dict[int, np.ndarray] = field(default_factory=dict)

    def _state(self, k: int) -> tuple[np.ndarray, np.ndarray]:
        if k not in self.theta:
            n = len(MEMBERS) + 1
            self.theta[k] = np.r_[0.0, np.full(n - 1, 1.0 / (n - 1))]
            self.cov[k] = np.eye(n) * self.p0
        return self.theta[k], self.cov[k]

    def key(self, hour: int) -> int:
        return int(hour) if self.by_hour else 0

    def predict(self, x: np.ndarray, hour: int) -> float:
        th, _ = self._state(self.key(hour))
        return float(th @ x)

    def update(self, x: np.ndarray, y: float, hour: int) -> None:
        k = self.key(hour)
        th, p = self._state(k)
        drift = np.full(len(th), self.q)
        drift[0] = self.q if self.q_level is None else self.q_level
        p = p + np.diag(drift)
        s = float(x @ p @ x) + 1.0
        gain = p @ x / s
        self.theta[k] = th + gain * (y - th @ x)
        self.cov[k] = p - np.outer(gain, x @ p)


def design(df: pd.DataFrame) -> np.ndarray:
    m = df[list(MEMBERS)].to_numpy(float) / SCALE
    return np.c_[np.ones(len(m)), m]


def _hours(index: pd.DatetimeIndex) -> np.ndarray:
    return index.tz_convert(CT).hour.to_numpy()


def apply_backtest(
    res: pd.DataFrame,
    q: float,
    by_hour: bool = True,
    morning: bool = True,
    q_level: float | None = None,
) -> pd.Series:
    """Walk-forward Kalman forecast (MW) for every row of a load backtest with member
    columns. Before forecasting day D the filter is fed D-2 (all hours not fed yet) and,
    with ``morning``, D-1's hours before MORNING_END CT; holidays are never fed."""
    res = res.sort_index()
    f = Filter(q=q, by_hour=by_hour, q_level=q_level)
    x_all, hours = design(res), _hours(res.index)
    y_all = res["actual"].to_numpy(float) / SCALE
    day_of = pd.to_datetime(res["day"]).dt.date.to_numpy()
    pos = {d: np.flatnonzero(day_of == d) for d in sorted(set(day_of))}
    used: set[int] = set()
    out = np.full(len(res), np.nan)

    def feed(rows) -> None:
        for i in rows:
            if i in used or not np.isfinite(y_all[i]) or not np.isfinite(x_all[i]).all():
                continue
            used.add(i)
            f.update(x_all[i], y_all[i], hours[i])

    ordered, k = list(pos), 0
    for d in ordered:
        prev1 = d - timedelta(days=1)
        while k < len(ordered) and ordered[k] <= d - timedelta(days=2):  # every day up to D-2,
            if ordered[k] not in TX_HOLIDAYS:  # including ones next to a gap in the days
                feed(pos[ordered[k]])
            k += 1
        if morning and prev1 in pos and prev1 not in TX_HOLIDAYS:
            feed([i for i in pos[prev1] if hours[i] < MORNING_END])
        for i in pos[d]:
            if np.isfinite(x_all[i]).all():
                out[i] = f.predict(x_all[i], hours[i]) * SCALE
    return pd.Series(out, index=res.index)


def live_forecast(hist: pd.DataFrame, today: pd.DataFrame) -> pd.Series | None:
    """Kalman blend for the day being issued. ``hist``: past hours with day, actual and
    m_* columns (settled load through D-2, real-time load for D-1's morning);
    ``today``: the day's member forecasts (day, m_*). None unless every hour is finite."""
    if hist.empty or any(m not in hist or m not in today for m in MEMBERS):
        return None
    frame = pd.concat([hist, today.assign(actual=np.nan)]).sort_index()
    frame = frame[~frame.index.duplicated(keep="last")]
    out = apply_backtest(frame, Q).reindex(today.index)
    return out if out.notna().all() else None


def known_at_issue(row_day: date, row_ct_hour: int, issue_day: date) -> bool:
    """Whether an hour's actual is known when forecasting ``issue_day`` (for tests)."""
    if row_day <= issue_day - timedelta(days=2):
        return True
    return row_day == issue_day - timedelta(days=1) and row_ct_hour < MORNING_END
