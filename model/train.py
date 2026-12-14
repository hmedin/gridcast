"""Train the LightGBM model for one target.

    uv run python -m model.train --target load|solar|wind

Load is modelled in MW. Solar and wind are modelled as capacity factors (output ÷
the capacity proxy) and scaled back to MW, so fleet growth doesn't look like a
trend the model has to learn. Saves to artifacts/ (gitignored).
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from model import baselines, features
from pipeline.config import ARTIFACTS_DIR, CT

CALENDAR = ["hour", "dow", "weekend", "holiday", "doy_sin", "doy_cos"]
PARAMS = {
    "objective": "regression_l1",  # MAE, the metric we're graded on
    "learning_rate": 0.03,
    "num_leaves": 31,
    "min_data_in_leaf": 30,
    "feature_fraction": 0.8,
    "bagging_fraction": 0.8,
    "bagging_freq": 1,
    "lambda_l2": 1.0,
    "verbose": -1,
    "seed": 7,
}
ROUNDS = 600
# Recency weighting: a training day's weight halves every HALF_LIFE_DAYS of age
# (None = all days equal). Lets the model lean toward current demand and fleet levels.
HALF_LIFE_DAYS: dict[str, float] = {"wind": 120.0}  # backtest: helps wind, not solar
# Load target: "mw" learns load itself; "delta" learns the change from the same hour a
# week earlier (y_lag168, known at issue time), so growth carries through.
LOAD_TARGET = "mw"
# 80% range: separate models for the 10th and 90th percentile (quantile loss).
RANGE_QUANTILES = (0.1, 0.9)
RANGE_ROUNDS = 300
TRAIN_WINDOW = timedelta(days=365)
# Grid balance: give solar the wind and demand drivers, and wind the sun and demand
# drivers, so each model can tell when supply will outrun demand (curtailment).
# Only our own weather forecasts, nothing from ERCOT. Backtest switch --balance.
# v4: solar only (wind's full-year gain didn't hold on the 2025-11/12 holdout).
BALANCE_TARGETS: set[str] = {"solar"}
# Load as the average of the plain model and a ridge + LightGBM-residual hybrid with
# a time trend (model.load_hybrid). v5. Backtest switches --load-hybrid / --no-load-hybrid.
LOAD_HYBRID = True
BALANCE_LOAD = ["dow", "weekend", "holiday", "t_w", "cdh", "hdh"]
# v7: load averages plain LightGBM, per-hour curves and the hybrid (2026-12-13);
# v7: load = plain LightGBM, per-hour curves and ridge hybrid in equal thirds;
# v6: NBM grid drivers for solar (2026-12-13); v5: load blend with a ridge+trend
# hybrid (2026-12-13); v4: grid-balance features for
# solar (2026-12-13); v3: ECMWF wind + regional wind
# models (2026-12-13); v2: NBM for load
# v12: Huber-robust ridge fits for the two linear load members (2026-12-14);
# v11: graded holidays (2026-12-14)
VERSION = "lgbm-v12"
# v11 (2026-12-14): graded holidays (features.HOLIDAY_SET): the holiday flag only for
# days most businesses close (New Year's, Memorial, July 4, Labor, Thanksgiving + Friday,
# Christmas Eve/Day/26th), a holiday_minor flag for federal/bank and observed days, and
# nothing for Texas-only observances. Backtest: holidays 1,355 -> 1,089 MW, other days
# unchanged, full year 1,052 -> 1,043 (-9.6, interval -24.4 to +4.4: below the bar,
# switched on with the owner's OK before Christmas).
# v10 (2026-12-14): before re-weighting, the plain LightGBM member is shifted by minus
# its mean error per Central hour over the 28 days through D-2 (model.aggregate.DEBIAS):
# trees can't extrapolate load growth, so it ran ~700 MW low. Backtest -21 MW vs v9.
# v8 (2026-12-13): load blend members re-weighted per Central hour by inverse squared
# error over the last 28 days ending D-2 (model.aggregate); equal thirds until enough
# member history exists. Members are stored as forecast rows m_plain/m_curves/m_hybrid.
AGGREGATE = True


def feature_columns(target: str, columns: list[str]) -> list[str]:
    def pref(*ps: str) -> list[str]:
        return [c for c in columns if c.startswith(ps)]

    lags = ["y_lag48", "y_lag168"]
    morning = [c for c in ("y_morn_mean", "y_morn_last") if c in columns]
    if target == "load":
        weather = pref("t_", "td_") + ["cdh", "hdh", "cdh_lag168", "hdh_lag168"] + pref("nbm_")
        weather += pref("heat_")  # with t_prev24 (via "t_"), only when features.USE_HEAT
        weather += pref("g_t_", "g_td_", "g_cdh", "g_hdh", "e_t_", "e_td_", "e_cdh", "e_hdh")
        extra = LOAD_EXTRA + [c for g in sorted(LOAD_FEATS) for c in LOAD_FEAT_COLS.get(g, [])]
        if "zonecloud" in LOAD_FEATS:
            extra += [c for c in columns if c.startswith("cc_z_")]
        if features.HOLIDAY_SET == "graded":
            extra = ["holiday_minor", *extra]
        out = CALENDAR + weather + lags + [c for c in extra if c in columns]
        return [c for c in out if not dropped(c)]
    if target == "solar":
        cols = (
            ["hour", "doy_sin", "doy_cos", "sun_elev"]
            + pref("ghi_", "cc_", "g_ghi", "g_cc", "e_ghi", "e_cc")
            + lags
            + morning
        )
        other = ["ws3_cap", "ws3_mean"]
    else:
        cols = (
            ["hour", "doy_sin", "doy_cos"]
            + [c for c in pref("ws_", "wd_") if "_cap_" not in c]  # per-region: region models only
            + ["ws3_mean"]
            + [c for c in ("ws3_cap",) if c in columns]
            + pref("g_ws", "g_wd", "e_ws", "e_wd")
            + lags
            + morning
        )
        other = ["ghi_cap", "ghi_mean"]
    if target in BALANCE_TARGETS:
        extra = [c for c in other + BALANCE_LOAD if c in columns and c not in cols]
        cols += list(dict.fromkeys(extra))
    return cols


def with_target(df: pd.DataFrame, target: str) -> pd.DataFrame:
    """Adds ``yn``, the value the models learn: capacity factor for solar and wind;
    for load, load over its recent level (``cap``), or MW when no level is set."""
    df = df.copy()
    if target == "load":
        df["yn"] = df["y"] / df["cap"].fillna(1.0)
        if LOAD_TARGET == "delta":
            df["yn"] = df["yn"] - df["y_lag168"]
    else:
        df["yn"] = df["y"] / df["cap"]
    return df


def to_mw(pred: np.ndarray | pd.Series, df: pd.DataFrame, target: str) -> pd.Series:
    p = pd.Series(np.asarray(pred, dtype=float), index=df.index)
    if target == "load":
        if LOAD_TARGET == "delta":
            p = p + df["y_lag168"].to_numpy()
        return p * df["cap"].fillna(1.0)
    return p.clip(lower=0) * df["cap"]


# Targets whose prediction gets a held-out bias correction (backtest --bias-correct).
BIAS_CORRECT: set[str] = set()
# held-out bias per 4-hour block of the day instead of one line (backtest --bias-by-hour)
BIAS_BY_HOUR = False
LOAD_EXTRA: list[str] = []  # experiment: e.g. ["sun_elev"] (backtest --load-sun)
# Experiment (backtest --load-drop): input groups left out of the load models.
LOAD_DROP: set[str] = set()  # of {"stations", "lags", "season", "weekend", "clock"}
# Experiment (backtest --load-feats): extra engineered load inputs.
LOAD_FEATS: set[str] = set()  # of {"holidays", "cold", "sun", "thermal", "zonecloud"}
LOAD_FEAT_COLS = {
    # backtest only (features.ALT_LINEAR = "ercot"): ERCOT's own zone temperatures
    "ercot": ["ercot_t_w", "ercot_cdh", "ercot_hdh"]
    + [
        f"ercot_t_{z}"
        for z in ("coast", "east", "far_west", "north", "north_c", "south_c", "southern", "west")
    ],
    "holidays": ["xmas_period", "near_holiday", "spring_break"],
    "4cp": ["cp_tmax", "cp_tmax_gap", "cp_mtd_peak", "cp_season"],
    "cold": ["ws_load", "chill"],
    "sun": ["ghi_load", "cc_load"],
    "thermal": ["enth_w", "enth_cool", "tsm3", "tsm12", "tsm24"],
    "wind10": ["ws10_load", "u10_load", "v10_load", "chill10"],
    "feels": [
        "hi_w",
        "wb_w",
        "rh_w",
        "q_w",
        "thi_w",
        "hi_cdh",
        "thi_cdh",
        "hi_excess",
        "hi_prev2d",
    ],
}


def dropped(c: str) -> bool:
    if "stations" in LOAD_DROP and c.startswith(("t_", "td_")) and c not in ("t_w", "td_w"):
        return True  # single-city temperatures/dewpoints; weighted averages stay
    if "lags" in LOAD_DROP and c in ("y_lag48", "y_lag168"):
        return True
    if "weekend" in LOAD_DROP and c == "weekend":
        return True
    if "clock" in LOAD_DROP and c in ("hour", "dow"):
        return True  # the ridge and curves keep their own hour/day-type terms
    return "season" in LOAD_DROP and c in ("doy_sin", "doy_cos")


BIAS_DAYS = 30


def _fit_model(rows: pd.DataFrame, target: str, cols: list[str], init_score=None):
    import lightgbm as lgb

    w = recency_weights(rows, target)
    ds = lgb.Dataset(rows[cols], rows["yn"], weight=w, init_score=init_score, free_raw_data=False)
    return lgb.train(params_for(target, cols), ds, num_boost_round=ROUNDS)


# Experiment (backtest --load-monotone): load may only rise with degree-hours, so the
# trees keep climbing at peak heat instead of flattening.
LOAD_MONOTONE = False
# L1 can't take monotone constraints, so the constrained run uses squared error (L2);
# LOAD_HUBER (L2 alone, name kept for old run records) is its control. Huber with a
# 1 MW threshold underfit badly: gradients capped at 1 MW per step (7.8% MAPE).
LOAD_HUBER = False
MONO_UP = ("cdh", "hdh", "nbm_cdh", "nbm_hdh", "g_cdh", "g_hdh", "e_cdh", "e_hdh")


def params_for(target: str, cols: list[str]) -> dict:
    if target != "load" or not (LOAD_MONOTONE or LOAD_HUBER):
        return PARAMS
    p = {**PARAMS, "objective": "regression"}
    if LOAD_MONOTONE:
        p["monotone_constraints"] = [1 if c in MONO_UP else 0 for c in cols]
    return p


def bias_line(pred: np.ndarray, actual: np.ndarray) -> tuple[float, float]:
    """Least-squares (a, b) with actual - pred ~ a + b * pred: the miss, and how it
    grows with the predicted level (e.g. too low at peaks)."""
    if len(pred) < 48:
        return 0.0, 0.0
    b, a = np.polyfit(pred, actual - pred, 1)
    return float(a), float(b)


def hour_bias(pred: np.ndarray, late: pd.DataFrame) -> tuple[str, np.ndarray]:
    """Mean held-out miss per 4-hour block of the day (0-3, 4-7, ... 20-23)."""
    miss = late["yn"].to_numpy(float) - pred
    g = late["hour"].to_numpy(int) // 4
    return "hour", np.array([np.nanmean(miss[g == k]) if (g == k).any() else 0.0 for k in range(6)])


# Leave likely 4CP peak-avoidance hours out of load training (experiment): large users
# cut load on the hottest weekday afternoons, and how much changes year to year (about
# 1.5 GW in summer 2025, 0.5 GW in 2026), so those hours can teach a stale peak shape.
FOURCP_DROP = False
FOURCP_TOP_DAYS = 5


def fourcp_mask(rows: pd.DataFrame) -> np.ndarray:
    """Jun-Sep weekday (non-holiday) hours 14-19 CT on each month's FOURCP_TOP_DAYS
    highest daily peaks. Uses training labels only (all known by D-2)."""
    day = pd.to_datetime(rows["day"])
    hol = rows["holiday"].to_numpy(bool) if "holiday" in rows else np.zeros(len(rows), bool)
    workday = (rows["dow"].to_numpy(int) < 5) & ~hol
    peak = rows.groupby(rows["day"])["yn"].transform("max")
    month = day.dt.to_period("M")
    daily = pd.DataFrame(
        {"day": rows["day"].to_numpy(), "m": month.to_numpy(), "p": peak.to_numpy()}
    )[workday].drop_duplicates("day")
    top = set(daily.sort_values("p", ascending=False).groupby("m").head(FOURCP_TOP_DAYS)["day"])
    return (
        day.dt.month.isin([6, 7, 8, 9]).to_numpy()
        & workday
        & rows["hour"].between(14, 19).to_numpy()
        & rows["day"].isin(top).to_numpy()
    )


def fit(train: pd.DataFrame, target: str):
    rows = train[train["yn"].notna()]
    if target == "load" and FOURCP_DROP:
        rows = rows[~fourcp_mask(rows)]
    cols = feature_columns(target, list(rows.columns))
    growth = target == "load" and features.GROWTH_LEVEL and LOAD_HYBRID
    if growth:  # plain member learns load over its trailing-year level
        rows = rows[rows["lvl365"].notna()]
        model = _fit_model(rows.assign(yn=rows["yn"] / rows["lvl365"]), target, cols)
    else:
        model = _fit_model(rows, target, cols)
    if target == "load" and LOAD_HYBRID and rows["cap"].isna().all():
        from model import load_hybrid

        def fit_blend(r, plain):
            return load_hybrid.fit(
                r, cols, plain, lambda rr, c, init: _fit_model(rr, target, c, init_score=init)
            )

        blend = fit_blend(rows, model)
        blend.plain_level = growth
        if target not in BIAS_CORRECT:
            return blend, cols
        cut = rows["day"].max() - timedelta(days=BIAS_DAYS)
        early, late = rows[rows["day"] <= cut], rows[rows["day"] > cut]
        if early["day"].nunique() < 60 or late.empty:
            return blend, cols
        held = np.asarray(fit_blend(early, _fit_model(early, target, cols)).predict(late), float)
        if BIAS_BY_HOUR:
            return blend, cols, hour_bias(held, late)
        return blend, cols, bias_line(held, late["yn"].to_numpy(float))
    if target not in BIAS_CORRECT:
        return model, cols
    # A copy trained without the newest BIAS_DAYS forecasts them; its misses on days
    # it never saw (all with actuals known at issue time) set the correction.
    cut = rows["day"].max() - timedelta(days=BIAS_DAYS)
    early, late = rows[rows["day"] <= cut], rows[rows["day"] > cut]
    if early["day"].nunique() < 60 or late.empty:
        return model, cols
    held = _fit_model(early, target, cols).predict(late[cols])
    return model, cols, bias_line(held, late["yn"].to_numpy(float))


# Experiment (backtest --peak-weight K): load rows weighted by (load / its mean) ** K,
# so high-load hours count more and the trees stop rounding off the daily peak.
PEAK_WEIGHT = 0.0


def recency_weights(rows: pd.DataFrame, target: str) -> np.ndarray | None:
    """Per-row weights from each row's age relative to the newest training day (and,
    for load with PEAK_WEIGHT, its level)."""
    w = None
    hl = HALF_LIFE_DAYS.get(target)
    if hl is not None and not rows.empty:
        age = (pd.to_datetime(rows["day"].max()) - pd.to_datetime(rows["day"])).dt.days
        w = 0.5 ** (age.to_numpy() / hl)
    if target == "load" and PEAK_WEIGHT and not rows.empty:
        y = rows["yn"].to_numpy(float)
        lvl = np.nan_to_num((y / np.nanmean(y)) ** PEAK_WEIGHT, nan=1.0)
        w = lvl if w is None else w * lvl
    return w


def conformal_scale(y, lo, hi, target_coverage: float = 0.8) -> float:
    """How much to stretch each hour's range so ``target_coverage`` of held-out
    actuals fall inside (normalized conformalized quantile regression).

    Each hour scores how far the actual fell outside its range, relative to that
    range's width; the stretch is the matching quantile of those scores. Scaling by
    width keeps ranges that should be near zero (solar at night) near zero."""
    y, lo, hi = (np.asarray(v, dtype=float) for v in (y, lo, hi))
    width = hi - lo
    eps = 0.05 * float(np.nanmedian(width)) + 1e-9
    score = np.maximum(lo - y, y - hi) / (width + eps)
    ok = np.isfinite(score)
    if not ok.any():
        return 0.0
    n = int(ok.sum())
    q = min(1.0, np.ceil((n + 1) * target_coverage) / n)
    return float(np.quantile(score[ok], q))


def fit_range(train: pd.DataFrame, target: str, calib_days: int = 30):
    """Two quantile models giving an 80% range, calibrated on the last
    ``calib_days`` of the training window (which those models don't see)."""
    import lightgbm as lgb

    rows = train[train["yn"].notna()]
    cols = feature_columns(target, list(rows.columns))
    cut = rows["day"].max() - timedelta(days=calib_days)
    fit_rows, cal = rows[rows["day"] <= cut], rows[rows["day"] > cut]
    if len(cal) == 0 or len(fit_rows) == 0:
        fit_rows, cal = rows, rows.iloc[0:0]
    ds = lgb.Dataset(fit_rows[cols], fit_rows["yn"], free_raw_data=False)
    models = [
        lgb.train({**PARAMS, "objective": "quantile", "alpha": q}, ds, num_boost_round=RANGE_ROUNDS)
        for q in RANGE_QUANTILES
    ]
    scale = 0.0
    if len(cal):
        lo, hi = (m.predict(cal[cols]) for m in models)
        lo, hi = np.minimum(lo, hi), np.maximum(lo, hi)
        scale = conformal_scale(cal["yn"], lo, hi)
    return models, cols, scale


def predict_range(
    models_cols, df: pd.DataFrame, target: str, point=None
) -> tuple[pd.Series, pd.Series]:
    """(p10, p90) in MW. The two models are fitted separately and can cross on a few
    hours, so each pair is sorted, then stretched by the calibrated scale. ``point``:
    the fitted point model; a load blend moves the range with its forecast."""
    models, cols, *rest = models_cols
    scale = rest[0] if rest else 0.0
    a, b = (m.predict(df[cols]) for m in models)
    if point is not None and hasattr(point[0], "shift"):
        move = point[0].shift(df)
        a, b = a + move, b + move
    lo, hi = np.minimum(a, b), np.maximum(a, b)
    pad = scale * (hi - lo + 0.05 * np.median(hi - lo) + 1e-9)
    return to_mw(lo - pad, df, target), to_mw(hi + pad, df, target)


def predict(model_cols, df: pd.DataFrame, target: str) -> pd.Series:
    model, cols, *rest = model_cols
    p = model.predict(df) if hasattr(model, "shift") else model.predict(df[cols])
    if rest:  # held-out bias correction
        if rest[0][0] == "hour":
            p = p + rest[0][1][df["hour"].to_numpy(int) // 4]
        else:
            a, b = rest[0]
            p = p + a + b * p
    return to_mw(p, df, target)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--target", choices=["load", "solar", "wind"], required=True)
    a = p.parse_args()

    from db.session import get_engine
    from model.data import load_history

    today = datetime.now(CT).date()
    last = today - timedelta(days=2)  # newest day whose actuals are complete
    first = last - TRAIN_WINDOW
    days = [first + timedelta(days=k) for k in range((last - first).days + 1)]
    h = load_history(get_engine(), first, last + timedelta(days=1))
    df = with_target(features.build(h, a.target, days, baselines.DRIVERS[a.target]), a.target)
    model, cols, *bias = fit(df, a.target)
    b = baselines.fit(df, a.target)
    ARTIFACTS_DIR.mkdir(exist_ok=True)
    getattr(model, "plain", model).save_model(str(ARTIFACTS_DIR / f"{a.target}.txt"))
    meta = {
        "target": a.target,
        "version": VERSION,
        "trained_through": last.isoformat(),
        "train_days": int(df["day"].nunique()),
        "features": cols,
        "bias_line": list(bias[0]) if bias else None,
        "baseline_coef": [float(x) for x in b],
        "trained_at": datetime.now(CT).isoformat(timespec="seconds"),
    }
    (ARTIFACTS_DIR / f"{a.target}.json").write_text(json.dumps(meta, indent=2))
    print(json.dumps({k: v for k, v in meta.items() if k != "features"}, indent=2))


if __name__ == "__main__":
    main()
