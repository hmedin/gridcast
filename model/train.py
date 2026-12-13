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
TRAIN_WINDOW = timedelta(days=365)
VERSION = "lgbm-v1"


def feature_columns(target: str, columns: list[str]) -> list[str]:
    def pref(*ps: str) -> list[str]:
        return [c for c in columns if c.startswith(ps)]

    lags = ["y_lag48", "y_lag168"]
    if target == "load":
        weather = pref("t_", "td_") + ["cdh", "hdh", "cdh_lag168", "hdh_lag168"]
        return CALENDAR + weather + lags
    if target == "solar":
        return ["hour", "doy_sin", "doy_cos", "sun_elev"] + pref("ghi_", "cc_") + lags
    return (
        ["hour", "doy_sin", "doy_cos"]
        + pref("ws_", "wd_")
        + ["ws3_mean"]
        + [c for c in ("ws3_cap",) if c in columns]
        + lags
    )


def with_target(df: pd.DataFrame, target: str) -> pd.DataFrame:
    """Adds ``yn``, the value the models learn: MW for load, capacity factor otherwise."""
    df = df.copy()
    df["yn"] = df["y"] if target == "load" else df["y"] / df["cap"]
    return df


def to_mw(pred: np.ndarray | pd.Series, df: pd.DataFrame, target: str) -> pd.Series:
    p = pd.Series(np.asarray(pred, dtype=float), index=df.index)
    return p if target == "load" else p.clip(lower=0) * df["cap"]


def fit(train: pd.DataFrame, target: str):
    import lightgbm as lgb

    rows = train[train["yn"].notna()]
    cols = feature_columns(target, list(rows.columns))
    ds = lgb.Dataset(rows[cols], rows["yn"], free_raw_data=False)
    return lgb.train(PARAMS, ds, num_boost_round=ROUNDS), cols


def predict(model_cols, df: pd.DataFrame, target: str) -> pd.Series:
    model, cols = model_cols
    return to_mw(model.predict(df[cols]), df, target)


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
    model, cols = fit(df, a.target)
    b = baselines.fit(df, a.target)
    ARTIFACTS_DIR.mkdir(exist_ok=True)
    model.save_model(str(ARTIFACTS_DIR / f"{a.target}.txt"))
    meta = {
        "target": a.target,
        "version": VERSION,
        "trained_through": last.isoformat(),
        "train_days": int(df["day"].nunique()),
        "features": cols,
        "baseline_coef": [float(x) for x in b],
        "trained_at": datetime.now(CT).isoformat(timespec="seconds"),
    }
    (ARTIFACTS_DIR / f"{a.target}.json").write_text(json.dumps(meta, indent=2))
    print(json.dumps({k: v for k, v in meta.items() if k != "features"}, indent=2))


if __name__ == "__main__":
    main()
