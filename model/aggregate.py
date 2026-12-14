"""Per-hour, day-by-day re-weighting of the load blend's members (experiment).

The live blend averages plain LightGBM, the per-hour curves and the ridge + residual
hybrid equally. Each member is better at different hours and seasons, so these
methods learn a weight per member for each hour of the day (Central time), updated
every day from how each member did recently.

Walk-forward and leak-free: the weights for day D use only days up to D-2 (the newest
complete day at the 10:00 CT issue on D-1). Weights are non-negative and sum to 1, so
re-weighting changes shape and which member leads, never the overall level beyond
what the members span.

Methods:
- ``equal``: equal thirds (reproduces the live blend; a check).
- ``invmse``: weight proportional to 1 / mean squared error over the last ``window``
  days at that hour.
- ``ls``: least-squares weights (non-negative, summing to 1) over the last ``window``
  days at that hour.
- ``mlpoly``: ML-Poly (Gaillard, Stoltz & van Erven 2014), the parameter-free online
  aggregation used for French national load (R package opera), on squared loss with
  the gradient trick.
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

LAG_DAYS = 2  # results through D-2 are known when issuing D


def member_cols(res: pd.DataFrame) -> list[str]:
    return sorted(c for c in res.columns if c.startswith("m_"))


# --- lgbm-v10: remove the tree model's recent bias before weighting ------------------
# Trees can't forecast above their training range, so with load growing the plain
# LightGBM member runs ~700 MW low (worst at peaks). Each day its mean error per
# Central hour over the 28 days through D-2 is subtracted, before re-weighting.
DEBIAS = ("m_plain",)
DEBIAS_WINDOW = 28
DEBIAS_MIN_HOURS = 24 * 7  # less history than a week: no adjustment


def _hours(frame: pd.DataFrame) -> np.ndarray:
    if "hour" in frame:
        return frame["hour"].to_numpy(int)
    return pd.DatetimeIndex(frame.index).tz_convert("America/Chicago").hour.to_numpy()


def debias_frame(frame: pd.DataFrame, cols: tuple[str, ...] = DEBIAS) -> pd.DataFrame:
    """``frame`` (columns day, actual, m_*; one row per hour) with each ``cols`` member
    shifted, day by day, by minus its mean error per Central hour over days
    D-LAG_DAYS-DEBIAS_WINDOW+1 .. D-LAG_DAYS (known at issue). Rows without an actual
    (e.g. the day being forecast) are adjusted but never used for the adjustment."""
    out = frame.copy()
    hrs = _hours(frame)
    day = frame["day"].to_numpy()
    for c in cols:
        if c not in frame:
            continue
        err = (frame[c] - frame["actual"]).to_numpy(float)
        adj = np.zeros(len(frame))
        for d in sorted(set(day)):
            lo = d - timedelta(days=LAG_DAYS + DEBIAS_WINDOW - 1)
            hi = d - timedelta(days=LAG_DAYS)
            past = (day >= lo) & (day <= hi) & np.isfinite(err)
            if past.sum() < DEBIAS_MIN_HOURS:
                continue
            by_h = pd.Series(err[past]).groupby(hrs[past]).mean()
            now = day == d
            adj[now] = pd.Series(hrs[now]).map(by_h).fillna(0.0).to_numpy()
        out[c] = frame[c] - adj
    return out


def debias_live(
    members: dict[str, np.ndarray], hours: np.ndarray, hist: pd.DataFrame, day: date
) -> tuple[dict[str, np.ndarray], pd.DataFrame]:
    """Debiased members for ``day`` and the debiased member history (for the weights).
    ``hist``: past hours with day, hour, actual and m_* (raw, as stored)."""
    if not DEBIAS or hist.empty:
        return members, hist
    today = pd.DataFrame(members).assign(day=day, hour=hours, actual=np.nan)
    both = debias_frame(pd.concat([hist, today], ignore_index=True))
    new = both.iloc[len(hist) :]
    return {k: new[k].to_numpy(float) for k in members}, both.iloc[: len(hist)]


def _simplex_ls(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Least squares with weights >= 0 summing to 1 (small k: projected gradient)."""
    k = x.shape[1]
    w = np.full(k, 1.0 / k)
    if len(y) < k + 2:
        return w
    # weights sum to 1, so x @ w - y == e @ w with e the members' errors: same
    # problem, but on errors (small, well scaled) instead of 50 GW levels
    e = x - y[:, None]
    lip = np.linalg.norm(e, 2) ** 2 or 1.0
    for _ in range(2000):
        w = _project(w - e.T @ (e @ w) / lip)
    return w


def _project(v: np.ndarray) -> np.ndarray:
    """Euclidean projection onto the probability simplex."""
    u = np.sort(v)[::-1]
    css = np.cumsum(u) - 1
    ind = np.arange(1, len(v) + 1)
    rho = ind[u - css / ind > 0][-1]
    return np.maximum(v - css[rho - 1] / rho, 0.0)


def weights_static(hist: pd.DataFrame, cols: list[str], method: str) -> np.ndarray:
    """Weights for one hour of day from that hour's history rows."""
    k = len(cols)
    ok = hist.dropna(subset=[*cols, "actual"])
    if len(ok) < 7:
        return np.full(k, 1.0 / k)
    x, y = ok[cols].to_numpy(float), ok["actual"].to_numpy(float)
    if method == "invmse":
        inv = 1.0 / np.maximum(((x - y[:, None]) ** 2).mean(axis=0), 1.0)
        return inv / inv.sum()
    if method == "ls":
        return _simplex_ls(x, y)
    raise ValueError(method)


def apply_backtest(
    res: pd.DataFrame, method: str = "mlpoly", window: int = 60
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Re-weighted ``gridcast`` column (original kept as ``blend``), and the weights
    used per day and hour (for reporting)."""
    cols = member_cols(res)
    if not cols:
        raise ValueError("no member columns (m_*): rerun the backtest with the load blend")
    out = res.copy()
    out["blend"] = out["gridcast"]
    out["_h"] = (
        out["hour"]
        if "hour" in out
        else pd.DatetimeIndex(out.index).tz_convert("America/Chicago").hour
    )
    days = sorted(out["day"].unique())
    by_day = {d: g for d, g in out.groupby("day")}
    k = len(cols)
    log = []
    # ML-Poly state per hour: cumulative regrets and squared regrets
    reg = {h: np.zeros(k) for h in range(24)}
    reg2 = {h: np.zeros(k) for h in range(24)}
    used: dict[date, dict[int, np.ndarray]] = {}
    for d in days:
        if method == "mlpoly":
            # fold in day D-2 (forecast with the weights used then)
            old = d - timedelta(days=LAG_DAYS)
            if old in by_day and old in used:
                g = by_day[old].dropna(subset=[*cols, "actual"])
                for _, r in g.iterrows():
                    h = int(r["_h"])
                    x = r[cols].to_numpy(float)
                    w = used[old].get(h, np.full(k, 1.0 / k))
                    yhat = float(w @ x)
                    grad = 2.0 * (yhat - r["actual"])
                    rk = grad * (yhat - x)  # linearised regret of not following each member
                    reg[h] += rk
                    reg2[h] += rk**2
        g = by_day[d]
        wd = {}
        for h in range(24):
            if method == "equal":
                w = np.full(k, 1.0 / k)
            elif method == "mlpoly":
                eta = 1.0 / (1.0 + reg2[h])
                pos = eta * np.maximum(reg[h], 0.0)
                w = pos / pos.sum() if pos.sum() > 0 else np.full(k, 1.0 / k)
            else:
                lo = d - timedelta(days=LAG_DAYS + window - 1)
                hi = d - timedelta(days=LAG_DAYS)
                hist = out[(out["day"] >= lo) & (out["day"] <= hi) & (out["_h"] == h)]
                w = weights_static(hist, cols, method)
            wd[h] = w
            log.append({"day": d, "hour": h, **dict(zip(cols, w, strict=True))})
        used[d] = wd
        hh = g["_h"].to_numpy(int)
        x = g[cols].to_numpy(float)
        wmat = np.stack([wd[h] for h in hh])
        ok = np.isfinite(x).all(axis=1)
        new = g["blend"].to_numpy(float).copy()
        new[ok] = (wmat[ok] * x[ok]).sum(axis=1)
        out.loc[g.index, "gridcast"] = new
        for c in ("p10", "p90"):
            if c in out:
                out.loc[g.index, c] = g[c].to_numpy(float) + (new - g["blend"].to_numpy(float))
    return out.drop(columns="_h"), pd.DataFrame(log)


# --- live use (lgbm-v8): inverse-MSE weights per Central-time hour ----------------
LIVE_METHOD = "invmse"
LIVE_WINDOW = 28
MEMBERS = ("m_curves", "m_hybrid", "m_plain")


def live_weights(
    hist: pd.DataFrame, day: date, window: int = LIVE_WINDOW
) -> dict[int, dict[str, float]]:
    """Weights per Central hour for issuing ``day``. ``hist``: one row per past hour with
    ``day``, ``hour`` (Central), ``actual`` and an ``m_*`` column per member. Only days
    from day-LAG_DAYS-window+1 through day-LAG_DAYS are used (all complete at issue)."""
    lo = day - timedelta(days=LAG_DAYS + window - 1)
    hi = day - timedelta(days=LAG_DAYS)
    cols = [c for c in MEMBERS if c in hist.columns]
    if not cols or hist.empty:
        return {}  # combine() then averages equally
    k = len(cols)
    use = hist[(hist["day"] >= lo) & (hist["day"] <= hi)] if len(hist) else hist
    out = {}
    for h in range(24):
        rows = use[use["hour"] == h] if len(use) else use
        w = weights_static(rows, cols, LIVE_METHOD) if len(rows) else np.full(k, 1.0 / k)
        out[h] = dict(zip(cols, (float(x) for x in w), strict=True))
    return out


def combine(members: dict[str, np.ndarray], hours: np.ndarray, weights: dict) -> np.ndarray:
    """Weighted forecast; a member missing from ``weights`` gets none, and an hour whose
    members don't match the weights falls back to the equal average."""
    names = sorted(members)
    x = np.column_stack([np.asarray(members[n], float) for n in names])
    out = x.mean(axis=1)
    for i, h in enumerate(np.asarray(hours, int)):
        w = weights.get(int(h), {})
        if sorted(w) == names:
            out[i] = sum(w[n] * x[i, j] for j, n in enumerate(names))
    return out
