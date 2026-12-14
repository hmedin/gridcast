"""A penalized-spline GAM for load (experiment: backtest --gam; a 4th load member).

load ~ te(temperature, hour) + s(daily mean temperature) + day type x hour
       + season x hour + humid heat + dewpoint + trend + load lags

Smooth terms are cubic B-splines (temperature, daily mean) and Fourier series
(hour of day, day of year), joined into a tensor product for temperature x hour, so
neighbouring hours share strength instead of each hour being fitted alone (the
per-hour curves member). Smoothness comes from difference / frequency penalties in
one weighted ridge solve, with the same Huber reweighting as the linear members.
Inputs are the linear members' temperature and dewpoint (HRRR/MOS mix). Outside the
training temperature range every temperature term holds its edge value (as the trees
do), so the GAM can't run away in record cold or heat.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.interpolate import BSpline

from model import load_hybrid as lh

T_BASIS = 10  # cubic B-splines over the training temperature range
MEAN_BASIS = 8  # ... over the daily-mean temperature range
HOUR_HARM = 4  # Fourier harmonics of the hour of day
DOY_HARM = 2  # ... of the day of year (interacting with HOUR_HARM_SEASON)
HOUR_HARM_SEASON = 3
LAM_T = 1.0  # second-difference penalty along temperature (per 1,000 rows)
LAM_H = 0.3  # frequency penalty along the hour of day
LAM_LIN = 1.0  # plain ridge on the linear and day-type terms


def bspline(x: np.ndarray, lo: float, hi: float, k: int) -> np.ndarray:
    """``k`` cubic B-splines with equally spaced knots over [lo, hi]; x clipped."""
    h = (hi - lo) / (k - 3)
    knots = lo + h * np.arange(-3, k + 1)
    xc = np.clip(np.nan_to_num(x, nan=(lo + hi) / 2), lo, hi)
    return BSpline.design_matrix(xc, knots, 3, extrapolate=False).toarray()


def fourier(angle: np.ndarray, k: int, const: bool = True) -> np.ndarray:
    cols = [np.ones_like(angle)] if const else []
    for j in range(1, k + 1):
        cols += [np.sin(j * angle), np.cos(j * angle)]
    return np.column_stack(cols)


def freq_pen(k: int, const: bool = True) -> np.ndarray:
    f = [0.0] if const else []
    for j in range(1, k + 1):
        f += [j**2, j**2]
    return np.diag(f)


def row_kron(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return (a[:, :, None] * b[:, None, :]).reshape(len(a), -1)


def d2(k: int) -> np.ndarray:
    d = np.diff(np.eye(k), n=2, axis=0)
    return d.T @ d


@dataclass
class GAM:
    t_range: tuple[float, float]
    m_range: tuple[float, float]
    mu: np.ndarray  # linear block standardization
    sd: np.ndarray
    lag_fill: np.ndarray
    coef: np.ndarray

    def predict(self, df: pd.DataFrame) -> np.ndarray:
        x, _ = design(df, self.t_range, self.m_range, self.mu, self.sd, self.lag_fill)
        return x @ self.coef


def _inputs(df: pd.DataFrame) -> dict[str, np.ndarray]:
    t = lh.blended_temp(df)
    n = len(df)
    lags = np.column_stack(
        [df[c].to_numpy(float) if c in df else np.full(n, np.nan) for c in lh.LAG_COLS]
        or [np.empty((n, 0))]
    )
    return {
        "t": t,
        "mean": pd.Series(t).groupby(df["day"].to_numpy()).transform("mean").to_numpy(),
        "td": lh.blended_dew(df),
        "hour": 2 * np.pi * df["hour"].to_numpy(float) / 24.0,
        "doy": np.arctan2(df["doy_sin"].to_numpy(float), df["doy_cos"].to_numpy(float)),
        "dtype": lh.day_type(df),
        "trend": np.array([(d - lh.TREND_ORIGIN).days / 365.0 for d in df["day"]]),
        "lags": lags,
    }


def design(df, t_range, m_range, mu=None, sd=None, lag_fill=None):
    """The model matrix and, when fitting (mu None), its standardization."""
    v = _inputs(df)
    n = len(df)
    fh = fourier(v["hour"], HOUR_HARM)  # 1 + 2*HOUR_HARM columns
    bt = bspline(v["t"], *t_range, T_BASIS)
    lags = v["lags"]
    if lag_fill is None:
        with np.errstate(all="ignore"):
            lag_fill = np.nan_to_num(np.nanmean(lags, axis=0)) if lags.shape[1] else np.zeros(0)
    lags = np.where(np.isfinite(lags), lags, lag_fill)
    t = np.clip(np.nan_to_num(v["t"], nan=float(np.mean(t_range))), *t_range)
    td = np.nan_to_num(v["td"], nan=0.0)
    lin = np.column_stack([t[:, None] * fh, np.maximum(t - 20.0, 0.0) * td, td, v["trend"], lags])
    if mu is None:
        mu, sd = lin.mean(axis=0), lin.std(axis=0)
        sd[sd == 0] = 1.0
    lin = (lin - mu) / sd
    dt = np.eye(4)[v["dtype"]][:, 1:]  # Saturday, Sunday, holiday
    season = row_kron(
        fourier(v["doy"], DOY_HARM, const=False), fourier(v["hour"], HOUR_HARM_SEASON)
    )
    blocks = [
        np.ones((n, 1)),
        row_kron(bt, fh),  # temperature x hour surface
        bspline(v["mean"], *m_range, MEAN_BASIS),  # daily mean temperature
        row_kron(dt, fh),  # day-type shape over the day
        season,  # seasonal shape over the day
        lin,
    ]
    return np.column_stack(blocks), (mu, sd, lag_fill)


def penalty(n_rows: int, n_lin: int) -> np.ndarray:
    kh = 1 + 2 * HOUR_HARM
    scale = n_rows / 1000.0
    te = scale * (
        LAM_T * np.kron(d2(T_BASIS), np.eye(kh))
        + LAM_H * np.kron(np.eye(T_BASIS), freq_pen(HOUR_HARM))
    )
    te += 1e-3 * np.eye(te.shape[0])  # B-splines x constant duplicate the intercept
    sm = scale * LAM_T * d2(MEAN_BASIS) + 1e-3 * np.eye(MEAN_BASIS)
    dty = np.kron(np.eye(3), scale * LAM_H * freq_pen(HOUR_HARM) + LAM_LIN * np.eye(kh))
    ks = 2 * DOY_HARM * (1 + 2 * HOUR_HARM_SEASON)
    sea = LAM_LIN * np.eye(ks)
    lin = LAM_LIN * np.eye(n_lin)
    blocks = [np.zeros((1, 1)), te, sm, dty, sea, lin]
    size = sum(b.shape[0] for b in blocks)
    p, i = np.zeros((size, size)), 0
    for b in blocks:
        p[i : i + b.shape[0], i : i + b.shape[0]] = b
        i += b.shape[0]
    return p


def fit(rows: pd.DataFrame) -> GAM:
    t = lh.blended_temp(rows)
    t_range = (float(np.nanmin(t)), float(np.nanmax(t)))
    mean = pd.Series(t).groupby(rows["day"].to_numpy()).transform("mean").to_numpy()
    m_range = (float(np.nanmin(mean)), float(np.nanmax(mean)))
    x, (mu, sd, lag_fill) = design(rows, t_range, m_range)
    y = rows["yn"].to_numpy(float)
    ok = np.isfinite(x).all(axis=1) & np.isfinite(y)
    x, y = x[ok], y[ok]
    base = lh.recency(rows)
    base = np.ones(len(y)) if base is None else base[ok]
    pen = penalty(len(y), len(mu))
    w = base
    coef = np.linalg.solve((x * w[:, None]).T @ x + pen, (x * w[:, None]).T @ y)
    for _ in range(lh.ROBUST_ITERS):
        r = y - x @ coef
        s = 1.4826 * np.median(np.abs(r - np.median(r)))
        if s <= 0:
            break
        w = base * np.minimum(1.0, lh.HUBER_K * s / np.maximum(np.abs(r), 1e-9))
        coef = np.linalg.solve((x * w[:, None]).T @ x + pen, (x * w[:, None]).T @ y)
    return GAM(t_range, m_range, mu, sd, lag_fill, coef)
