"""Walk-forward backtest: ours vs ERCOT day-ahead vs the baseline, same hours.

    uv run python -m model.backtest --target load --start 2026-08-01

For each test day D the model is trained only on days whose actuals were complete
at D's issue time (D-2 and earlier), retrained every ``--retrain-days``. ERCOT's
number is its day-ahead snapshot (newest posting before our issue time).
"""

from __future__ import annotations

import argparse
import json
import subprocess
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd

from model import baselines, features, train, wind_regions, zones
from model.metrics import coverage, mae, mape, potential
from pipeline.config import CT, DATA_DIR

MIN_TRAIN_DAYS = 60
# Frozen holdout: never scored while choosing features or settings. A finalist is run
# on it once (--holdout) before going live; see docs/BACKTEST.md.
HOLDOUT = (date(2025, 11, 1), date(2026, 1, 1))
RANGES = True  # fit the 80% range models (off with --no-range for quicker A/B runs)
USE_ZONES = False  # load as the sum of per-zone models (A/B with --zones)
USE_WIND_REGIONS = False  # wind as the sum of per-region models (--wind-regions)


def run(h, target: str, test_days: list[date], retrain_days: int = 7) -> pd.DataFrame:
    """Hourly results for ``test_days``: actual, gridcast, ercot, baseline, cap."""
    drivers = baselines.DRIVERS[target]
    first_train = test_days[0] - train.TRAIN_WINDOW
    all_days = [
        first_train + timedelta(days=k) for k in range((test_days[-1] - first_train).days + 1)
    ]
    df = train.with_target(features.build(h, target, all_days, drivers), target)
    ercot = h.ercot[h.ercot["target"] == target].set_index("interval_start")["mw"]
    out, model, b, trained_for = [], None, None, None
    for d in test_days:
        test = df[df["day"] == d]
        if test.empty:
            continue
        if model is None or (d - trained_for).days >= retrain_days:
            tr = df[(df["day"] <= d - timedelta(days=2)) & (df["day"] >= d - train.TRAIN_WINDOW)]
            if tr["day"].nunique() < MIN_TRAIN_DAYS:
                continue
            model, b, trained_for = train.fit(tr, target), baselines.fit(tr, target), d
            rng = train.fit_range(tr, target) if RANGES else None
            zmodels = zones.fit(tr, h.zone_load) if target == "load" and USE_ZONES else None
            rmodels = (
                wind_regions.fit(tr, h.wind_region)
                if target == "wind" and features.USE_WIND_REGIONS
                else None
            )
        res = pd.DataFrame(index=test.index)
        res["day"] = d
        res["actual"] = test["y"]
        res["gridcast"] = (
            zones.predict(zmodels, test, h.zone_load)
            if zmodels
            else train.predict(model, test, target)
        )
        if rmodels:
            res["gridcast"] = wind_regions.predict(rmodels, test, h.wind_region)
        if rng is not None:
            res["p10"], res["p90"] = train.predict_range(rng, test, target, model)
        blend = model[0] if isinstance(model, tuple) else None
        if target == "load" and hasattr(blend, "members") and not zmodels:
            for k, v in blend.members(test).items():  # for model.aggregate
                res[f"m_{k}"] = v
        res["baseline"] = train.to_mw(baselines.predict(test, target, b), test, target)
        res["ercot"] = ercot.reindex(test.index)
        res["cap"] = test["cap"]
        if target != "load":
            r = h.renew[target]
            res["potential"] = potential(
                r["actual_mw"].reindex(test.index), r["hsl_mw"].reindex(test.index)
            )
        out.append(res)
    return pd.concat(out) if out else pd.DataFrame()


def live_steps(res: pd.DataFrame, target: str, use_feedback: bool = False) -> pd.DataFrame:
    """The live steps after the models, in model.issue.forecast_rows' order: per-hour
    re-weighting of the load members, the optional recent-misses correction on that,
    and the Kalman shadow (from the members) as its own column, never in ``gridcast``."""
    from model import aggregate, feedback, kalman

    if target != "load" or res.empty or not aggregate.member_cols(res):
        return res
    if train.AGGREGATE:  # members stay raw (as stored live); debiased only for the blend
        use = aggregate.debias_frame(res) if aggregate.DEBIAS else res
        agg, _ = aggregate.apply_backtest(use, aggregate.LIVE_METHOD, window=aggregate.LIVE_WINDOW)
        res = res.assign(equal_blend=res["gridcast"], gridcast=agg["gridcast"])
        for c in ("p10", "p90"):
            if c in agg:
                res[c] = agg[c]
    if kalman.SHADOW:
        res["shadow_kalman"] = kalman.apply_backtest(res, kalman.Q)
    if use_feedback:
        res, coef = feedback.apply_backtest(res)
        print(f"feedback: last fitted a, b = {coef}")
    return res


SIDE_MODELS = ("baseline", "shadow_kalman")


def summary(res: pd.DataFrame, target: str) -> pd.DataFrame:
    """One row per forecaster. The hours are those where the actual, gridcast and ERCOT
    all exist (as in grading); side models are scored on those minus their own gaps."""
    common = res.dropna(subset=["actual", "gridcast", "ercot"])
    rows = []
    for who in ("gridcast", "ercot", *(m for m in SIDE_MODELS if m in common)):
        f = common.dropna(subset=[who])
        if f.empty:
            continue
        r = {"forecaster": who, "MAE_MW": mae(f["actual"], f[who])}
        if target == "load":
            r["MAPE_%"] = mape(f["actual"], f[who])
        else:
            r["nMAE_%"] = 100 * r["MAE_MW"] / f["cap"].mean()
            if "potential" in f:  # graded against what the fleet could have produced
                r["MAE_vs_potential_MW"] = mae(f["potential"], f[who])
                r["nMAE_vs_potential_%"] = 100 * r["MAE_vs_potential_MW"] / f["cap"].mean()
        rows.append(r)
    daily = common.groupby("day").apply(
        lambda g: pd.Series(
            {w: np.mean(np.abs(g[w] - g["actual"])) for w in ("gridcast", "ercot")}
        ),
        include_groups=False,
    )
    s = pd.DataFrame(rows).set_index("forecaster")
    s.attrs["days"] = len(daily)
    s.attrs["hours"] = len(common)
    if "p10" in common:
        s.attrs["range80_coverage_%"] = round(
            coverage(common["actual"], common["p10"], common["p90"]), 1
        )
        s.attrs["range80_mean_width_MW"] = round(float((common["p90"] - common["p10"]).mean()), 0)
    s.attrs["days_beating_ercot"] = int((daily["gridcast"] <= daily["ercot"]).sum())
    # 30 calendar days, not 30 scored rows: missing days must not stretch a window
    cal = daily.set_axis(pd.to_datetime(daily.index))
    cal = cal.reindex(pd.date_range(cal.index.min(), cal.index.max(), freq="D"))
    roll = cal.rolling(30, min_periods=20).mean().dropna()
    s.attrs["rolling30_windows_won"] = (
        f"{int((roll['gridcast'] <= roll['ercot']).sum())}/{len(roll)}" if len(roll) else "n/a"
    )
    return s


def overlaps_holdout(start: date, end: date | None) -> bool:
    return start < HOLDOUT[1] and (end or date.max) > HOLDOUT[0]


def code_version() -> str:
    try:
        sha = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=no"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        return sha + ("+uncommitted" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def run_record(args: argparse.Namespace, s: pd.DataFrame) -> dict:
    """What produced a backtest result, saved next to its CSV."""
    return {
        "ran_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "code": code_version(),
        "model_version": train.VERSION,
        "args": vars(args),
        "switches": {
            "BALANCE_TARGETS": sorted(train.BALANCE_TARGETS),
            "LOAD_HYBRID": train.LOAD_HYBRID,
            "BIAS_CORRECT": sorted(train.BIAS_CORRECT),
            "BIAS_BY_HOUR": train.BIAS_BY_HOUR,
            "LOAD_EXTRA": train.LOAD_EXTRA,
            "LOAD_DROP": sorted(train.LOAD_DROP),
            "LOAD_FEATS": sorted(train.LOAD_FEATS),
            "FEEDBACK": bool(getattr(args, "feedback", False)),
            "AGGREGATE": train.AGGREGATE,
            "DEBIAS": list(__import__("model.aggregate").aggregate.DEBIAS),
            "KALMAN_SHADOW": __import__("model.kalman").kalman.SHADOW,
            "PEAK_WEIGHT": train.PEAK_WEIGHT,
            "RIDGE_ENTHALPY": __import__("model.load_hybrid").load_hybrid.ENTHALPY,
            "RIDGE_FEELS": __import__("model.load_hybrid").load_hybrid.FEELS,
            "RIDGE_CLOUD": __import__("model.load_hybrid").load_hybrid.CLOUD,
            "FOURCP_DROP": train.FOURCP_DROP,
            "ALT_LINEAR": features.ALT_LINEAR,
            "CLEAN_HOLIDAY_LAGS": features.CLEAN_HOLIDAY_LAGS,
            "GROWTH_LEVEL": features.GROWTH_LEVEL,
            "HOLIDAY_SET": features.HOLIDAY_SET,
            "OBS_CORRECT": [features.OBS_CORRECT, list(features.OBS_VARS)],
            "CURVE_LAGS": list(__import__("model.load_hybrid").load_hybrid.LAG_COLS),
            "LINEAR_HALF_LIFE": __import__("model.load_hybrid").load_hybrid.LINEAR_HALF_LIFE,
            "GAM": [
                __import__("model.load_hybrid").load_hybrid.GAM,
                __import__("model.gam").gam.LAM_T,
                __import__("model.gam").gam.LAM_H,
            ],
            "ROBUST_LINEAR": [
                __import__("model.load_hybrid").load_hybrid.ROBUST_ITERS,
                __import__("model.load_hybrid").load_hybrid.HUBER_K,
            ],
            "NBM_SOURCE": __import__("model.load_hybrid").load_hybrid.NBM_SOURCE,
            "NBM_WEIGHT": __import__("model.load_hybrid").load_hybrid.NBM_WEIGHT,
            "THIRD_NBM": __import__("model.load_hybrid").load_hybrid.THIRD_NBM,
            "RIDGE_RECENCY": __import__("model.load_hybrid").load_hybrid.RECENCY,
            "USE_FEELS": features.USE_FEELS,
            "LOAD_MONOTONE": train.LOAD_MONOTONE,
            "LOAD_HUBER": train.LOAD_HUBER,
            "CURVES": __import__("model.load_hybrid").load_hybrid.CURVES,
            "CURVES_THIRD": __import__("model.load_hybrid").load_hybrid.CURVES_THIRD,
            "TREND_BY_HOUR": __import__("model.load_hybrid").load_hybrid.TREND_BY_HOUR,
            "HYBRID_WEIGHT": __import__("model.load_hybrid").load_hybrid.HYBRID_WEIGHT,
            "USE_WIND_REGIONS": features.USE_WIND_REGIONS,
            "USE_REGION_HSL": wind_regions.USE_REGION_HSL,
            "HALF_LIFE_DAYS": train.HALF_LIFE_DAYS,
            "RANGES": RANGES,
            "params": train.PARAMS,
            "rounds": train.ROUNDS,
        },
        "train_window_days": train.TRAIN_WINDOW.days,
        "holdout": bool(args.holdout),
        "summary": s.round(2).to_dict(),
        "summary_extra": dict(s.attrs),
    }


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--target", choices=["load", "solar", "wind"], required=True)
    p.add_argument("--start", type=date.fromisoformat, help="required unless --holdout")
    p.add_argument("--end", type=date.fromisoformat, help="exclusive; default 2 days ago")
    p.add_argument("--retrain-days", type=int, default=7)
    p.add_argument("--no-range", action="store_true", help="skip the 80%% range models (faster)")
    p.add_argument(
        "--holdout",
        action="store_true",
        help=f"score the frozen holdout {HOLDOUT[0]}..{HOLDOUT[1]} (finalists only, once)",
    )
    p.add_argument(
        "--no-plants", action="store_true", help="leave out the fleet-weighted features (A/B)"
    )
    p.add_argument("--tag", default="", help="suffix for the results CSV, to keep A/B runs apart")
    p.add_argument(
        "--morning", action="store_true", help="add the D-1 morning actuals (A/B; off by default)"
    )
    p.add_argument(
        "--no-load-level", action="store_true", help="learn load in MW, not relative to its level"
    )
    p.add_argument("--half-life", type=float, help="recency weighting half-life in days")
    p.add_argument("--no-half-life", action="store_true", help="no recency weighting (A/B)")
    p.add_argument("--load-delta", action="store_true", help="learn load as change from D-7")
    p.add_argument("--linear-tree", action="store_true", help="linear models in tree leaves")
    p.add_argument("--zones", action="store_true", help="load as the sum of per-zone models")
    p.add_argument("--wind-regions", action="store_true", help="wind as the sum of region models")
    p.add_argument("--no-nbm", action="store_true", help="leave NBM out of load (A/B)")
    p.add_argument("--nbm-grid", action="store_true", help="add NBM gridded drivers (g_*)")
    p.add_argument("--no-nbm-grid", action="store_true", help="drop NBM grid drivers (v5)")
    p.add_argument("--trend-by-hour", action="store_true", help="load: growth per time of day")
    p.add_argument("--hybrid-weight", type=float, help="load: hybrid share of the blend")
    p.add_argument("--bias-by-hour", action="store_true", help="bias correction per 4-hour block")
    p.add_argument("--load-sun", action="store_true", help="load: add sun elevation")
    p.add_argument("--load-monotone", action="store_true", help="load rises with degree-hours")
    p.add_argument("--load-huber", action="store_true", help="load: L2 objective (control)")
    p.add_argument("--load-curves", action="store_true", help="load: per-hour curves")
    p.add_argument("--curves-third", action="store_true", help="load: 3-way plain/curves/hybrid")
    p.add_argument("--train-days", type=int, help="training window in days (default 365)")
    p.add_argument("--load-drop", default="", help="load: comma list of stations,lags,season")
    p.add_argument("--load-feats", default="", help="load: comma list of holidays,cold,sun")
    p.add_argument("--feedback", action="store_true", help="load: recent-misses correction")
    p.add_argument("--ridge-enthalpy", action="store_true", help="load: enthalpy in ridge/curves")
    p.add_argument("--ridge-feels", action="store_true", help="load: heat-index curves (+feels)")
    p.add_argument("--ridge-cloud", action="store_true", help="load: sun x heat in ridge/curves")
    p.add_argument("--clean-holiday-lags", action="store_true", help="load: skip holiday lags")
    p.add_argument(
        "--alt-linear", choices=["mos", "ercot", "multi"], help="load: other temps (cache)"
    )
    p.add_argument(
        "--nbm-grid-linear", action="store_true", help="load: hourly NBM grid in linear models"
    )
    p.add_argument("--nbm-weight", type=float, help="load: NBM share of linear-model temps")
    p.add_argument("--third-nbm", type=float, help="load: NBM station share as a 3rd source")
    p.add_argument("--no-debias", action="store_true", help="load: no member debias (as v9)")
    p.add_argument("--robust-linear", type=float, help="load: Huber k for the linear models")
    p.add_argument(
        "--obs-correct", choices=["hrrr", "both"], help="load: airport-observed bias correction"
    )
    p.add_argument("--obs-dew", action="store_true", help="load: also correct dewpoint")
    p.add_argument("--curve-lags", help="load: comma list of the curves' lag inputs, or none")
    p.add_argument("--gam", action="store_true", help="load: add a GAM as a 4th member")
    p.add_argument("--gam-lam", help="load: GAM penalties LAM_T,LAM_H")
    p.add_argument("--linear-half-life", type=float, help="load: recency half-life, linear members")
    p.add_argument("--growth-level", action="store_true", help="load: plain on load/365d level")
    p.add_argument(
        "--holiday-set", choices=["tx", "graded", "major"], help="load: which days are holidays"
    )
    p.add_argument("--fourcp-drop", action="store_true", help="load: train without 4CP hours")
    p.add_argument(
        "--ridge-recency", action="store_true", help="load: lagged temperatures in ridge/curves"
    )
    p.add_argument("--peak-weight", type=float, help="load: weight rows by (load/mean)^K")
    p.add_argument("--ecmwf", action="store_true", help="add ECMWF screening drivers (e_*)")
    p.add_argument("--heat", action="store_true", help="load: previous-24h temp and heat index")
    p.add_argument(
        "--balance", action="store_true", help="solar/wind: the other source's and demand drivers"
    )
    p.add_argument("--no-balance", action="store_true", help="drop the balance features (as v3)")
    p.add_argument("--load-hybrid", action="store_true", help="load: blend with ridge+trend hybrid")
    p.add_argument("--no-load-hybrid", action="store_true", help="load: plain model (as v4)")
    p.add_argument("--no-ecmwf", action="store_true", help="drop ECMWF wind (as lgbm-v2)")
    p.add_argument(
        "--no-wind-regions", action="store_true", help="statewide wind model (as lgbm-v2)"
    )
    p.add_argument(
        "--region-hsl", action="store_true", help="regional capacity from ERCOT's COP HSL"
    )
    p.add_argument(
        "--bias-correct", action="store_true", help="correct the target by its held-out bias"
    )
    p.add_argument(
        "--ecmwf-open", action="store_true", help="add ECMWF open-data wind drivers (e_*)"
    )
    p.add_argument("--leaves", type=int, help="override num_leaves (tuning)")
    p.add_argument("--lr", type=float, help="override learning_rate (tuning)")
    p.add_argument("--rounds", type=int, help="override boosting rounds (tuning)")
    p.add_argument("--min-leaf", type=int, help="override min_data_in_leaf (tuning)")
    a = p.parse_args()
    if a.holdout:
        a.start, a.end = HOLDOUT
        a.tag = f"holdout-{a.tag}" if a.tag else "holdout"
    elif a.start is None:
        p.error("--start is required (or --holdout)")
    elif overlaps_holdout(a.start, a.end):
        p.error(f"{a.start}..{a.end} overlaps the frozen holdout {HOLDOUT}; use --holdout")
    if a.no_range:
        global RANGES
        RANGES = False

    from db.session import get_engine
    from model.data import load_history

    end = a.end or datetime.now(CT).date() - timedelta(days=1)
    test_days = [a.start + timedelta(days=k) for k in range((end - a.start).days)]
    from model import data as model_data

    if a.nbm_grid:
        features.USE_NBM_GRID = True
        features.NBM_GRID_TARGETS = features.NBM_GRID_TARGETS | {a.target}
        model_data.EXTRA_SOURCES.add("nbmgrid")
    if a.no_nbm_grid:
        features.NBM_GRID_TARGETS = features.NBM_GRID_TARGETS - {a.target}
    if a.heat:
        features.USE_HEAT = True
    if a.balance:
        train.BALANCE_TARGETS = train.BALANCE_TARGETS | {a.target}
    if a.load_hybrid:
        train.LOAD_HYBRID = True
    if a.no_load_hybrid:
        train.LOAD_HYBRID = False
    if a.no_balance:
        train.BALANCE_TARGETS = train.BALANCE_TARGETS - {a.target}
    if a.bias_correct or a.bias_by_hour:
        train.BIAS_CORRECT.add(a.target)
    if a.bias_by_hour:
        train.BIAS_BY_HOUR = True
    from model import load_hybrid

    if a.trend_by_hour:
        load_hybrid.TREND_BY_HOUR = True
    if a.hybrid_weight is not None:
        load_hybrid.HYBRID_WEIGHT = a.hybrid_weight
    if a.load_sun:
        train.LOAD_EXTRA = ["sun_elev"]
    if a.load_monotone:
        train.LOAD_MONOTONE = True
    if a.load_huber:
        train.LOAD_HUBER = True
    if a.load_curves or a.curves_third:
        load_hybrid.CURVES = True
    if a.curves_third:
        load_hybrid.CURVES_THIRD = True
    if a.no_ecmwf:
        features.USE_ECMWF = False
        model_data.EXTRA_SOURCES.discard("ecmwf")
    if a.no_wind_regions:
        features.USE_WIND_REGIONS = False
    if a.region_hsl:
        wind_regions.USE_REGION_HSL = True
    if a.ecmwf:
        features.ECMWF_TARGETS = {"load", "solar", "wind"}
    if a.ecmwf or a.ecmwf_open:
        features.USE_ECMWF = True
        model_data.ECMWF_SOURCE = "ecmwf" if a.ecmwf_open else "ecmwf_om"
        model_data.EXTRA_SOURCES.add(model_data.ECMWF_SOURCE)
    if a.ridge_enthalpy:
        load_hybrid.ENTHALPY = True
    if a.clean_holiday_lags:
        features.CLEAN_HOLIDAY_LAGS = True
    if a.alt_linear:
        from model import load_hybrid as _lh

        _lh.NBM_SOURCE = "alt"
        features.ALT_LINEAR = a.alt_linear
    if a.nbm_grid_linear:
        from model import load_hybrid as _lh

        _lh.NBM_SOURCE = "grid"
        features.LINEAR_NBM_GRID = True
    if a.linear_half_life:
        load_hybrid.LINEAR_HALF_LIFE = a.linear_half_life
    if a.gam:
        load_hybrid.GAM = True
    if a.gam_lam:
        from model import gam as _gam

        _gam.LAM_T, _gam.LAM_H = (float(v) for v in a.gam_lam.split(","))
    if a.curve_lags:
        load_hybrid.LAG_COLS = [] if a.curve_lags == "none" else a.curve_lags.split(",")
    if a.obs_correct:
        features.OBS_CORRECT = a.obs_correct
    if a.obs_dew:
        features.OBS_VARS = ("temp_c", "dewpoint_c")
    if a.robust_linear is not None:  # 0 = plain least squares (as v11)
        load_hybrid.ROBUST_ITERS = 3 if a.robust_linear > 0 else 0
        load_hybrid.HUBER_K = a.robust_linear or load_hybrid.HUBER_K
    if a.holiday_set:
        features.HOLIDAY_SET = a.holiday_set
    if a.growth_level:
        features.GROWTH_LEVEL = True
        model_data.LOAD_EXTRA_DAYS = features.GROWTH_DAYS + 5
    if a.no_debias:
        from model import aggregate as _ag

        _ag.DEBIAS = ()
    if a.third_nbm is not None:
        load_hybrid.THIRD_NBM = a.third_nbm
    if a.nbm_weight is not None:
        from model import load_hybrid as _lh

        _lh.NBM_WEIGHT = a.nbm_weight
    if a.fourcp_drop:
        train.FOURCP_DROP = True
    if a.ridge_recency:
        from model import load_hybrid as _lh

        _lh.RECENCY = True
        features.USE_RECENCY = True
    if a.ridge_cloud:
        load_hybrid.CLOUD = True
    if a.ridge_feels:
        load_hybrid.FEELS = True
        features.USE_FEELS = True
    if a.peak_weight is not None:
        train.PEAK_WEIGHT = a.peak_weight
    if a.load_feats:
        train.LOAD_FEATS = set(a.load_feats.split(","))
        features.USE_THERMAL = "thermal" in train.LOAD_FEATS
        features.USE_FEELS = "feels" in train.LOAD_FEATS
        from model import data as model_data

        model_data.LOAD_WIND10 = "wind10" in train.LOAD_FEATS
    if a.load_drop:
        train.LOAD_DROP = set(a.load_drop.split(","))
    if a.train_days:
        train.TRAIN_WINDOW = timedelta(days=a.train_days)
    h = load_history(get_engine(), a.start - train.TRAIN_WINDOW, end)
    if a.no_plants:
        h.plants = h.plants.iloc[0:0]
    if a.morning:
        features.USE_MORNING = True
    if a.no_load_level:
        features.LOAD_LEVEL = False
    for key, val in (
        ("num_leaves", a.leaves),
        ("learning_rate", a.lr),
        ("min_data_in_leaf", a.min_leaf),
    ):
        if val is not None:
            train.PARAMS[key] = val
    if a.rounds is not None:
        train.ROUNDS = a.rounds
    if a.half_life is not None:
        train.HALF_LIFE_DAYS = {**train.HALF_LIFE_DAYS, a.target: a.half_life}
    if a.no_half_life:
        train.HALF_LIFE_DAYS = {}
    if a.no_nbm:
        features.USE_NBM = False

    global USE_ZONES, USE_WIND_REGIONS
    if a.zones:
        USE_ZONES = True
    if a.wind_regions:
        USE_WIND_REGIONS = True
        features.USE_WIND_REGIONS = True
    if a.load_delta:
        train.LOAD_TARGET = "delta"
    if a.linear_tree:
        train.PARAMS["linear_tree"] = True
        train.PARAMS["objective"] = "huber"  # L1 is not allowed with linear trees
    res = live_steps(run(h, a.target, test_days, a.retrain_days), a.target, a.feedback)
    if res.empty:
        print("no testable days (need weather, actuals and 60 training days)")
        return
    s = summary(res, a.target)
    DATA_DIR.mkdir(exist_ok=True)
    name = f"backtest_{a.target}{'_' + a.tag if a.tag else ''}"
    res.to_csv(DATA_DIR / f"{name}.csv")
    (DATA_DIR / f"{name}.json").write_text(json.dumps(run_record(a, s), indent=1, default=str))
    print(f"\n{a.target}: {s.attrs['days']} days, {s.attrs['hours']} hours scored")
    print(s.round(2).to_string())
    print(f"days gridcast <= ERCOT: {s.attrs['days_beating_ercot']}/{s.attrs['days']}")
    print(f"rolling 30-day windows won: {s.attrs['rolling30_windows_won']}")
    if "range80_coverage_%" in s.attrs:
        print(
            f"80% range: actual inside {s.attrs['range80_coverage_%']}% of hours "
            f"(aim ~80), average width {s.attrs['range80_mean_width_MW']:,.0f} MW"
        )


if __name__ == "__main__":
    main()
