"""Load as a two-part model, averaged with the plain LightGBM model.

Trees can't predict above the range they were trained on, so a growing grid's
peaks come out low. Part 1 is a ridge regression on hand-built terms (temperature
splines by time of day, hour x day type, daily mean temperature, humid heat,
season and a linear trend in time); its trend carries the load level to the
newest end of the training window and its splines extrapolate linearly. Part 2 is
LightGBM (same features and settings as the plain model) fitted on what part 1
misses. The forecast is the average of that hybrid and the plain model.

Temperatures are clipped to the training window's range before the ridge sees
them, so a cold snap colder than anything in training doesn't run a spline off a
cliff. Pure numpy; no new dependency.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd

KNOTS = np.array([0, 5, 10, 15, 20, 25, 28, 31, 34, 37], dtype=float)  # deg C
TREND_ORIGIN = date(2020, 1, 1)
RIDGE_LAMBDA = 1.0


def blended_temp(df: pd.DataFrame) -> np.ndarray:
    """Load-weighted temperature: HRRR and NBM averaged (HRRR alone if NBM missing)."""
    t = df["t_w"].astype(float)
    if "nbm_t_w" in df:
        nbm = df["nbm_t_w"].astype(float)
        t = 0.5 * (t + nbm.where(nbm.notna(), t))
    return t.to_numpy()


def hinges(t: np.ndarray) -> np.ndarray:
    """Piecewise-linear spline basis: t plus max(t - knot, 0) per knot."""
    return np.column_stack([t] + [np.maximum(t - k, 0.0) for k in KNOTS])


def day_type(df: pd.DataFrame) -> np.ndarray:
    """0 weekday, 1 Saturday, 2 Sunday, 3 holiday."""
    dow = df["dow"].to_numpy()
    return np.where(
        df["holiday"].to_numpy() == 1, 3, np.where(dow == 5, 1, np.where(dow == 6, 2, 0))
    )


# Experiments (backtest switches): growth that differs by time of day, and the share
# of the hybrid in the blend.
TREND_BY_HOUR = False
HYBRID_WEIGHT = 0.5
# Experiment (backtest --load-curves): replace the plain LightGBM half of the blend
# with smooth per-hour curves (a ridge per hour of day), which keep rising past the
# hottest hours seen in training where trees flatten. The plain model is still fitted:
# the 80% range models are trained like it.
CURVES = True  # v7
CURVES_THIRD = True  # v7: plain, curves and hybrid averaged equally
LAG_COLS = ["y_lag48", "y_lag168", "cdh_lag168", "hdh_lag168"]


def curve_design(df: pd.DataFrame, t_range: tuple[float, float]) -> np.ndarray:
    """Terms for one hour's curve: temperature and daily-mean splines, humid heat,
    dewpoint, day type, season, trend and the load/weather lags."""
    n = len(df)
    t = np.clip(blended_temp(df), *t_range)
    day_mean = pd.Series(t).groupby(df["day"].to_numpy()).transform("mean").to_numpy()
    td = df["td_w"].to_numpy(float)
    dt = np.eye(4)[day_type(df)][:, 1:]
    season = df[["doy_sin", "doy_cos"]].to_numpy(float)
    trend = np.array([(d - TREND_ORIGIN).days / 365.0 for d in df["day"]])
    lags = np.column_stack(
        [df[c].to_numpy(float) if c in df else np.full(n, np.nan) for c in LAG_COLS]
    )
    humid = np.maximum(t - 20.0, 0.0) * td
    return np.column_stack(
        [np.ones(n), hinges(t), hinges(day_mean), humid, td, dt, season, trend, lags]
    )


@dataclass
class Curves:
    """A ridge per hour of day (falls back to all hours pooled if an hour is thin)."""

    by_hour: dict
    pooled: Ridge
    t_range: tuple[float, float]

    def predict(self, df: pd.DataFrame) -> np.ndarray:
        x = curve_design(df, self.t_range)
        hour = df["hour"].to_numpy(int)
        out = self.pooled.predict(x)
        for h, m in self.by_hour.items():
            k = hour == h
            if k.any():
                out[k] = m.predict(x[k])
        return out


def fit_curves(rows: pd.DataFrame, t_range: tuple[float, float]) -> Curves:
    x, y = curve_design(rows, t_range), rows["yn"].to_numpy(float)
    # a missing input (e.g. no lag yet) sits at its column mean, 0 if never seen, as
    # Ridge.predict does, so a gap can't empty the training set
    with np.errstate(all="ignore"):
        mean = np.nan_to_num(np.nanmean(np.where(np.isfinite(x), x, np.nan), axis=0))
    x = np.where(np.isfinite(x), x, mean)
    hour = rows["hour"].to_numpy(int)
    by_hour = {
        h: fit_ridge(x[hour == h], y[hour == h]) for h in range(24) if (hour == h).sum() > 60
    }
    return Curves(by_hour, fit_ridge(x, y), t_range)


def design(df: pd.DataFrame, t_range: tuple[float, float]) -> np.ndarray:
    n = len(df)
    t = np.clip(blended_temp(df), *t_range)
    td = df["td_w"].to_numpy(float)
    hour = df["hour"].to_numpy(int)
    h = np.eye(24)[hour]
    hd = (h[:, :, None] * np.eye(4)[day_type(df)][:, None, 1:]).reshape(n, -1)
    groups = np.eye(6)[hour // 4]  # temperature response by time of day
    tg = (hinges(t)[:, :, None] * groups[:, None, :]).reshape(n, -1)
    day_mean = pd.Series(t).groupby(df["day"].to_numpy()).transform("mean").to_numpy()
    humid = np.maximum(t - 20.0, 0.0) * td
    season = df[["doy_sin", "doy_cos"]].to_numpy(float)
    trend = np.array([(d - TREND_ORIGIN).days / 365.0 for d in df["day"]])[:, None]
    cols = [np.ones(n), h, hd, tg, hinges(day_mean), humid, td, season, trend]
    if TREND_BY_HOUR:
        cols.append(trend * groups)
    return np.column_stack(cols)


@dataclass
class Ridge:
    mu: np.ndarray
    sd: np.ndarray
    coef: np.ndarray

    def predict(self, x: np.ndarray) -> np.ndarray:
        x = np.where(np.isfinite(x), x, self.mu)  # a missing input sits at its mean
        return ((x - self.mu) / self.sd) @ self.coef


def fit_ridge(x: np.ndarray, y: np.ndarray, lam: float = RIDGE_LAMBDA) -> Ridge:
    ok = np.isfinite(x).all(axis=1) & np.isfinite(y)
    mu, sd = x[ok].mean(axis=0), x[ok].std(axis=0)
    sd[sd == 0] = 1.0
    mu[0], sd[0] = 0.0, 1.0  # intercept column stays 1 and unpenalized
    z = (x[ok] - mu) / sd
    a = z.T @ z + lam * np.eye(z.shape[1])
    a[0, 0] -= lam
    return Ridge(mu, sd, np.linalg.solve(a, z.T @ y[ok]))


@dataclass
class LoadBlend:
    """Average of the plain LightGBM model and the ridge + LightGBM-residual hybrid.
    Predicts load in MW (load's ``yn`` is MW when no load level is set)."""

    plain: object
    ridge: Ridge
    residual: object
    cols: list[str]
    t_range: tuple[float, float]
    curves: Curves | None = None  # replaces the plain half when set

    def parts(self, df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
        if self.curves is not None:
            plain = self.curves.predict(df)
        else:
            plain = self.plain.predict(df[self.cols])
        hybrid = self.ridge.predict(design(df, self.t_range)) + self.residual.predict(df[self.cols])
        return plain, hybrid

    def predict(self, df: pd.DataFrame) -> np.ndarray:
        plain, hybrid = self.parts(df)
        if self.curves is not None and CURVES_THIRD:
            return (self.plain.predict(df[self.cols]) + plain + hybrid) / 3.0
        return (1 - HYBRID_WEIGHT) * plain + HYBRID_WEIGHT * hybrid

    def shift(self, df: pd.DataFrame) -> np.ndarray:
        """How far the blend moves the plain model's forecast; the 80% range
        (quantile models trained like the plain model) is moved by the same amount."""
        return self.predict(df) - self.plain.predict(df[self.cols])


def fit(rows: pd.DataFrame, cols: list[str], plain, fit_lgbm) -> LoadBlend:
    """``rows``: training rows with ``yn`` (load MW); ``plain``: the fitted plain
    model; ``fit_lgbm(rows, cols, init_score)``: trains LightGBM like the plain one."""
    t = blended_temp(rows)
    t_range = (float(np.nanmin(t)), float(np.nanmax(t)))
    y = rows["yn"].to_numpy(float)
    ridge = fit_ridge(design(rows, t_range), y)
    base = ridge.predict(design(rows, t_range))
    residual = fit_lgbm(rows, cols, base)
    curves = fit_curves(rows, t_range) if CURVES else None
    return LoadBlend(plain, ridge, residual, cols, t_range, curves)
