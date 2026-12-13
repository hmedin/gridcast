"""Recent-misses correction for load (docs/BACKTEST.md, load round 2).

The model's daily errors carry over (lag-1 autocorrelation ~0.5), and its level runs
low. So the issued load forecast for day D is corrected by two numbers, both known at
issue time (10:00 CT on D-1):

- ``block``: the mean error of our *uncorrected* forecasts over the last ``DAYS`` days
  ending D-2, per 4-hour block of the day (00-03, 04-07, ... 20-23 CT);
- ``morning``: the mean error of our uncorrected forecast for D-1 over D-1 00:00-08:00
  CT, against real-time load (live: ERCOT's 5-minute system load).

corrected = forecast - a * block[hour // 4] - b * morning

``a`` and ``b`` are least-squares fits of past days' errors on those two numbers
(walk-forward in the backtest; live uses the values in COEF, fitted that way on 2026).
The correction is skipped until ``MIN_DAYS`` days of uncorrected errors exist. Errors
are always taken from the uncorrected forecast (stored live as model
``gridcast_raw``), so the correction never feeds on itself.
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from pipeline.config import CT

DAYS = 14
MIN_DAYS = 14  # days of uncorrected errors needed before correcting
MORNING_END_HOUR = 8
FIT_MIN_DAYS = 60  # backtest: days of history before a and b are refitted
# Live coefficients (a, b): set from the walk-forward backtest (model.backtest
# --feedback prints its final fit). Used once MIN_DAYS days of live errors exist.
# Refitted on the v8 full-year backtest (2026-12-13; v7's fit was (0.7, 0.4)).
COEF = (0.17, 0.30)
LIVE = True  # issue applies it once MIN_DAYS days of v8+ uncorrected errors exist


def live_errors(raw: pd.DataFrame, actual: pd.Series) -> pd.DataFrame:
    """Hourly errors (day, hour, err) of past uncorrected forecasts. ``raw``: rows with
    operating_day, interval_start, forecast_mw; ``actual``: hourly load, UTC index."""
    if raw is None or raw.empty:
        return pd.DataFrame(columns=["day", "hour", "err"])
    s = raw.set_index(pd.to_datetime(raw["interval_start"], utc=True))
    err = (s["forecast_mw"] - actual.reindex(s.index)).dropna()
    return pd.DataFrame(
        {
            "day": s.loc[err.index, "operating_day"].to_numpy(),
            "hour": local_hour(err.index),
            "err": err,
        }
    )


def local_hour(index: pd.DatetimeIndex) -> np.ndarray:
    return index.tz_convert(CT).hour.to_numpy()


def inputs(errors: pd.DataFrame, day: date, morning: float | None) -> tuple | None:
    """(block means [6], morning) for ``day`` from hourly ``errors`` (columns: day,
    hour (local), err = forecast - actual) of uncorrected forecasts; None if too few days."""
    past = errors[
        (errors["day"] <= day - timedelta(days=2))
        & (errors["day"] > day - timedelta(days=2 + DAYS))
    ]
    if past["day"].nunique() < MIN_DAYS:
        return None
    by = past.groupby(past["hour"] // 4)["err"].mean()
    block = np.array([float(by.get(k, 0.0)) for k in range(6)])
    return block, (0.0 if morning is None or not np.isfinite(morning) else float(morning))


def adjustment(hours_local: np.ndarray, inp: tuple, coef: tuple[float, float]) -> np.ndarray:
    block, morning = inp
    a, b = coef
    return -(a * block[hours_local // 4] + b * morning)


def morning_error(fc: pd.Series, load: pd.Series) -> float | None:
    """Mean of forecast - load over the hours before MORNING_END_HOUR CT that both have
    (``fc`` and ``load`` hourly, UTC-indexed, for D-1)."""
    both = pd.concat([fc, load], axis=1, keys=["f", "l"]).dropna()
    both = both[local_hour(both.index) < MORNING_END_HOUR]
    return float((both["f"] - both["l"]).mean()) if len(both) else None


def fit(rows: pd.DataFrame) -> tuple[float, float] | None:
    """Least-squares (a, b) from rows with columns block_in, morning_in, err; None if
    there is too little history."""
    ok = rows.dropna(subset=["block_in", "morning_in", "err"])
    if ok["day"].nunique() < FIT_MIN_DAYS:
        return None
    x = ok[["block_in", "morning_in"]].to_numpy(float)
    coef = np.linalg.lstsq(x, ok["err"].to_numpy(float), rcond=None)[0]
    return float(coef[0]), float(coef[1])


def apply_backtest(res: pd.DataFrame) -> tuple[pd.DataFrame, tuple[float, float] | None]:
    """Walk-forward correction of a backtest's hourly results (UTC index; columns day,
    actual, gridcast, optional p10/p90). For each day D: inputs from uncorrected errors
    through D-2 and D-1's morning; (a, b) refitted on days up to D-2 only. D-1's
    morning uses the settled hourly load as a stand-in for the real-time load used
    live (the two differ by small revisions). Returns the corrected frame and the
    last fitted (a, b)."""
    out = res.copy()
    out["raw"] = out["gridcast"]
    e = pd.DataFrame(
        {"day": out["day"], "hour": local_hour(out.index), "err": out["gridcast"] - out["actual"]},
        index=out.index,
    ).dropna(subset=["err"])
    days = sorted(out["day"].unique())
    by_day = {d: g for d, g in out.groupby("day")}
    feats: dict[date, tuple] = {}
    for d in days:
        prev = by_day.get(d - timedelta(days=1))
        morn = morning_error(prev["raw"], prev["actual"]) if prev is not None else None
        inp = inputs(e, d, morn)
        if inp is not None:
            feats[d] = inp
    hist = []
    for d in days:
        g = by_day[d]
        if d in feats:
            block, morn = feats[d]
            h = local_hour(g.index)
            hist.append(
                pd.DataFrame(
                    {
                        "day": d,
                        "block_in": block[h // 4],
                        "morning_in": morn,
                        "err": (g["raw"] - g["actual"]).to_numpy(),
                    }
                )
            )
    hist_df = (
        pd.concat(hist) if hist else pd.DataFrame(columns=["day", "block_in", "morning_in", "err"])
    )
    coef = None
    for d in days:
        if d not in feats:
            continue
        coef = fit(hist_df[hist_df["day"] <= d - timedelta(days=2)]) or coef
        if coef is None:
            continue
        g = by_day[d]
        adj = adjustment(local_hour(g.index), feats[d], coef)
        out.loc[g.index, "gridcast"] = g["raw"].to_numpy() + adj
        for c in ("p10", "p90"):
            if c in out:
                out.loc[g.index, c] = g[c].to_numpy() + adj
    return out, coef
