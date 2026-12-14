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


# Share of NBM in the linear models' temperature and dewpoint (the rest HRRR). NBM is
# bias-corrected at the airports and scores about a third better than HRRR on summer
# afternoons (docs/BACKTEST.md, 2026-12-13); v7/v8 use 0.5.
NBM_WEIGHT = 0.5
# Which NBM: "station" (3-hourly airport bulletins, interpolated; v7/v8) or "grid"
# (hourly grid at the load points, lin_g_* columns from features.LINEAR_NBM_GRID)
NBM_SOURCE = "alt"  # v9: GFS MOS (features.ALT_LINEAR); v8 used "station" (NBM)
_SRC = {"station": "nbm_t_w", "grid": "lin_g_t_w", "alt": "lin_alt_t_w"}  # alt: altweather


# Share of NBM station temperature mixed in as a third source next to HRRR and the
# NBM_SOURCE one (MOS in v9); taken from HRRR's share. 0 = v9.
THIRD_NBM = 0.0


def _blend(df: pd.DataFrame, hrrr: str, nbm: str) -> np.ndarray:
    h = df[hrrr].astype(float)
    t = h
    if nbm in df:
        n = df[nbm].astype(float)
        t = (1 - NBM_WEIGHT) * h + NBM_WEIGHT * n.where(n.notna(), h)
    third = hrrr.replace("t_w", "nbm_t_w").replace("td_w", "nbm_td_w")
    if THIRD_NBM and third in df and third != nbm:
        x = df[third].astype(float)
        t = t + THIRD_NBM * (x.where(x.notna(), h) - h)
    return t.to_numpy()


def blended_temp(df: pd.DataFrame) -> np.ndarray:
    """Load-weighted temperature: HRRR and NBM mixed by NBM_WEIGHT (HRRR if NBM missing)."""
    return _blend(df, "t_w", _SRC.get(NBM_SOURCE, "nbm_t_w"))


def blended_dew(df: pd.DataFrame) -> np.ndarray:
    """Dewpoint mixed like the temperature, only when NBM_WEIGHT moves off v7's 0.5
    (v7/v8 use HRRR's dewpoint alone)."""
    if NBM_WEIGHT == 0.5 and NBM_SOURCE == "station":
        return df["td_w"].to_numpy(float)
    return _blend(df, "td_w", _SRC.get(NBM_SOURCE, "nbm_t_w").replace("_t_w", "_td_w"))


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
# Experiment (backtest --gam): a penalized-spline GAM as a 4th member (model.gam).
GAM = False
# Experiment (backtest --ridge-enthalpy): moist-air enthalpy terms in the two linear
# models, which (unlike the trees) can't combine temperature and dewpoint themselves.
ENTHALPY = False
# Experiment (backtest --ridge-feels): heat-index curves (per-city heat index, weighted;
# needs LOAD_FEATS "feels") next to the temperature curves in both linear models.
FEELS = False
# Experiment (backtest --ridge-cloud): sun x heat in both linear models, which can't
# build interactions themselves. Hot clear afternoons heat buildings (and run hotter
# than forecast); v7 under-forecasts sunny hot evenings by ~1.3 GW, cloudy ones barely.
CLOUD = False
# Recency (Wang, Liu & Hong 2016): the last 1-3 hours' and the last 6 hours' mean
# temperature, and the previous 24 hours' mean and max (rec_* columns)
RECENCY = False


def recency_terms(df: pd.DataFrame, t: np.ndarray) -> np.ndarray:
    """Cooling and heating parts of lagged temperatures. Lags stay inside the day (the
    first hours reuse their own temperature), so training and live rows match."""
    s = pd.Series(t, index=range(len(t)))
    day = df["day"].to_numpy()
    g = s.groupby(day)
    lags = [g.shift(k).fillna(s).to_numpy() for k in (1, 2, 3)]
    mean6 = g.transform(lambda x: x.rolling(6, min_periods=1).mean()).to_numpy()
    n = len(df)
    prev = [
        df[c].to_numpy(float) if c in df else np.full(n, np.nan)
        for c in ("rec_tprev24", "rec_tmaxprev24")
    ]
    cols = []
    for v in [*lags, mean6, *prev]:
        cols += [np.maximum(v - 18.3, 0.0), np.maximum(18.3 - v, 0.0)]
    return np.column_stack(cols)


def cloud_terms(df: pd.DataFrame, t: np.ndarray) -> np.ndarray:
    """Clear fraction, cooling degree-hours x clear fraction (sunny heat), and the
    afternoon (12-17 CT) mean of that for the whole day (heat stored into the evening)."""
    n = len(df)
    cc = df["cc_load"].to_numpy(float) if "cc_load" in df else np.full(n, np.nan)
    clear = 1.0 - np.clip(cc, 0.0, 100.0) / 100.0
    sunny_heat = np.maximum(t - 18.3, 0.0) * clear
    ct_hour = df["hour"].to_numpy(int)  # calendar_features: Central time
    aft = pd.Series(np.where((ct_hour >= 12) & (ct_hour <= 17), sunny_heat, np.nan))
    stored = aft.groupby(df["day"].to_numpy()).transform("mean").to_numpy()
    return np.column_stack([clear, sunny_heat, stored])


def feels_terms(df: pd.DataFrame) -> np.ndarray:
    hi = df["hi_w"].to_numpy(float) if "hi_w" in df else np.full(len(df), np.nan)
    return np.column_stack([np.maximum(hi - k, 0.0) for k in (24.0, 30.0, 36.0)])


def enthalpy_terms(t: np.ndarray, td: np.ndarray, day: np.ndarray) -> np.ndarray:
    """Enthalpy above two comfort bases (kJ/kg), and the day's mean of the first."""
    from model.features import enthalpy

    h = enthalpy(pd.Series(t), pd.Series(td)).to_numpy()
    cool = np.maximum(h - 45.0, 0.0)
    day_cool = pd.Series(cool).groupby(day).transform("mean").to_numpy()
    return np.column_stack([cool, np.maximum(h - 60.0, 0.0), day_cool])


def curve_design(df: pd.DataFrame, t_range: tuple[float, float]) -> np.ndarray:
    """Terms for one hour's curve: temperature and daily-mean splines, humid heat,
    dewpoint, day type, season, trend and the load/weather lags."""
    n = len(df)
    t = np.clip(blended_temp(df), *t_range)
    day_mean = pd.Series(t).groupby(df["day"].to_numpy()).transform("mean").to_numpy()
    td = blended_dew(df)
    dt = np.eye(4)[day_type(df)][:, 1:]
    season = df[["doy_sin", "doy_cos"]].to_numpy(float)
    trend = np.array([(d - TREND_ORIGIN).days / 365.0 for d in df["day"]])
    lags = np.column_stack(
        [df[c].to_numpy(float) if c in df else np.full(n, np.nan) for c in LAG_COLS]
        or [np.empty((n, 0))]
    )
    humid = np.maximum(t - 20.0, 0.0) * td
    cols = [np.ones(n), hinges(t), hinges(day_mean), humid, td, dt, season, trend, lags]
    if ENTHALPY:
        cols.append(enthalpy_terms(t, td, df["day"].to_numpy()))
    if FEELS:
        cols.append(feels_terms(df))
    if CLOUD:
        cols.append(cloud_terms(df, t))
    if RECENCY:
        cols.append(recency_terms(df, t))
    return np.column_stack(cols)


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
    w = recency(rows)
    w = np.ones(len(rows)) if w is None else w
    by_hour = {
        h: fit_ridge(x[hour == h], y[hour == h], w0=w[hour == h])
        for h in range(24)
        if (hour == h).sum() > 60
    }
    return Curves(by_hour, fit_ridge(x, y, w0=w), t_range)


def design(df: pd.DataFrame, t_range: tuple[float, float]) -> np.ndarray:
    n = len(df)
    t = np.clip(blended_temp(df), *t_range)
    td = blended_dew(df)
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
    if ENTHALPY:
        cols.append(enthalpy_terms(t, td, df["day"].to_numpy()))
    if FEELS:
        cols.append(feels_terms(df))
    if CLOUD:
        cols.append(cloud_terms(df, t))
    if RECENCY:
        cols.append(recency_terms(df, t))
    return np.column_stack(cols)


@dataclass
class Ridge:
    mu: np.ndarray
    sd: np.ndarray
    coef: np.ndarray

    def predict(self, x: np.ndarray) -> np.ndarray:
        x = np.where(np.isfinite(x), x, self.mu)  # a missing input sits at its mean
        return ((x - self.mu) / self.sd) @ self.coef


# Robust linear fits (backtest --robust-linear): Huber reweighting, ROBUST_ITERS rounds,
# hours whose residual exceeds HUBER_K robust standard deviations get weight k*s/|r|.
# Days the weather can't explain (e.g. 2026-01-25..28, demand far below what the
# cold implied) otherwise drag least squares' cold response down for weeks. 0 = off.
# Experiment (backtest --linear-half-life D): recency weights for the two linear
# members (a training day's weight halves every D days of age; None = equal).
LINEAR_HALF_LIFE: float | None = None


def recency(rows: pd.DataFrame) -> np.ndarray | None:
    """Weights by age relative to the newest training day, mean 1 (None if off)."""
    if LINEAR_HALF_LIFE is None or rows.empty:
        return None
    day = pd.to_datetime(rows["day"])
    w = 0.5 ** ((day.max() - day).dt.days.to_numpy() / LINEAR_HALF_LIFE)
    return w / w.mean()


ROBUST_ITERS = 3  # lgbm-v12 (2026-12-14): K=1.0, -16.8 MW vs v11 (docs/BACKTEST.md)
HUBER_K = 1.0


def fit_ridge(
    x: np.ndarray, y: np.ndarray, lam: float = RIDGE_LAMBDA, w0: np.ndarray | None = None
) -> Ridge:
    """Ridge with an unpenalized intercept; ``w0`` optional sample weights."""
    ok = np.isfinite(x).all(axis=1) & np.isfinite(y)
    mu, sd = x[ok].mean(axis=0), x[ok].std(axis=0)
    sd[sd == 0] = 1.0
    mu[0], sd[0] = 0.0, 1.0  # intercept column stays 1 and unpenalized
    z, yy = (x[ok] - mu) / sd, y[ok]
    base = np.ones(len(yy)) if w0 is None else np.asarray(w0, float)[ok]
    pen = lam * np.eye(z.shape[1])
    pen[0, 0] = 0.0
    zw = z * base[:, None]
    coef = np.linalg.solve(zw.T @ z + pen, zw.T @ yy)
    for _ in range(ROBUST_ITERS):
        r = yy - z @ coef
        s = 1.4826 * np.median(np.abs(r - np.median(r)))
        if s <= 0:
            break
        w = base * np.minimum(1.0, HUBER_K * s / np.maximum(np.abs(r), 1e-9))
        zw = z * w[:, None]
        coef = np.linalg.solve(zw.T @ z + pen, zw.T @ yy)
    return Ridge(mu, sd, coef)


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
    plain_level: bool = False  # plain model learned load / lvl365 (features.GROWTH_LEVEL)
    gam: object | None = None  # 4th member (GAM experiment, model.gam)

    def _plain(self, df: pd.DataFrame) -> np.ndarray:
        p = np.asarray(self.plain.predict(df[self.cols]), float)
        return p * df["lvl365"].to_numpy(float) if self.plain_level else p

    def parts(self, df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
        if self.curves is not None:
            plain = self.curves.predict(df)
        else:
            plain = self._plain(df)
        hybrid = self.ridge.predict(design(df, self.t_range)) + self.residual.predict(df[self.cols])
        return plain, hybrid

    def predict(self, df: pd.DataFrame) -> np.ndarray:
        plain, hybrid = self.parts(df)
        if self.curves is not None and CURVES_THIRD:
            if self.gam is not None:
                return (self._plain(df) + plain + hybrid + self.gam.predict(df)) / 4.0
            return (self._plain(df) + plain + hybrid) / 3.0
        return (1 - HYBRID_WEIGHT) * plain + HYBRID_WEIGHT * hybrid

    def members(self, df: pd.DataFrame) -> dict[str, np.ndarray]:
        """Each model's own forecast (MW), before averaging: plain LightGBM, the
        per-hour curves (when on) and the ridge + residual hybrid."""
        plain, hybrid = self.parts(df)
        out = {"plain": self._plain(df), "hybrid": hybrid}
        if self.curves is not None:
            out["curves"] = plain
        if self.gam is not None:
            out["gam"] = self.gam.predict(df)
        return out

    def shift(self, df: pd.DataFrame) -> np.ndarray:
        """How far the blend moves the plain model's forecast; the 80% range
        (quantile models trained like the plain model) is moved by the same amount."""
        return self.predict(df) - self._plain(df)


def fit(rows: pd.DataFrame, cols: list[str], plain, fit_lgbm) -> LoadBlend:
    """``rows``: training rows with ``yn`` (load MW); ``plain``: the fitted plain
    model; ``fit_lgbm(rows, cols, init_score)``: trains LightGBM like the plain one."""
    t = blended_temp(rows)
    t_range = (float(np.nanmin(t)), float(np.nanmax(t)))
    y = rows["yn"].to_numpy(float)
    ridge = fit_ridge(design(rows, t_range), y, w0=recency(rows))
    base = ridge.predict(design(rows, t_range))
    residual = fit_lgbm(rows, cols, base)
    curves = fit_curves(rows, t_range) if CURVES else None
    gam = None
    if GAM:
        from model import gam as gam_model

        gam = gam_model.fit(rows)
    return LoadBlend(plain, ridge, residual, cols, t_range, curves, gam=gam)
