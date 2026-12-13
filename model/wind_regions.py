"""Wind as the sum of per-region models (ERCOT's five wind regions, NP4-742-CD).

Each region is modelled as its own capacity factor (output over its highest HSL in
the 30 days before issue time) from the 80 m wind at that region's own farms, plus
its output 2 and 7 days earlier; the system forecast is the sum in MW.
"""

from __future__ import annotations

from datetime import timedelta

import numpy as np
import pandas as pd

from model import train
from pipeline.config import issue_time

REGIONS = ("PANHANDLE", "COASTAL", "SOUTH", "WEST", "NORTH")
CAPACITY_WINDOW = timedelta(days=30)
USE_REGION_HSL = False


def region_capacity(hsl: pd.Series, day) -> float | None:
    end = pd.Timestamp(issue_time(day)) - pd.Timedelta(hours=2)  # not yet posted after this
    m = hsl[(hsl.index >= end - CAPACITY_WINDOW) & (hsl.index < end)].max()
    return float(m) if pd.notna(m) and m > 0 else None


def region_frame(state: pd.DataFrame, wr: pd.DataFrame, region: str) -> pd.DataFrame:
    f = state.copy()
    g = (
        wr[wr["region"] == region].set_index("interval_start").sort_index()
        if not wr.empty
        else pd.DataFrame()
    )
    y = g["actual_mw"] if "actual_mw" in g else pd.Series(dtype=float)
    hsl = g["hsl_mw"] if "hsl_mw" in g else pd.Series(dtype=float)
    # capacity scale: the region's highest actual output (or, with USE_REGION_HSL,
    # ERCOT's COP HSL) in the 30 days before issue time. COP HSL history is complete
    # from 2024-11 (refetched 2026-12-13); backtest --region-hsl compares the two.
    scale = hsl if USE_REGION_HSL else y
    caps = {d: region_capacity(scale, d) for d in f["day"].unique()}
    f["rcap"] = f["day"].map(caps).astype(float)
    idx = f.index
    f["y"] = y.reindex(idx).to_numpy()
    f["yn"] = f["y"] / f["rcap"]
    for lag in (48, 168):
        f[f"y_lag{lag}"] = y.reindex(idx - pd.Timedelta(hours=lag)).to_numpy() / f["rcap"]
    return f


def region_columns(f: pd.DataFrame, region: str) -> list[str]:
    own = [c for c in (f"ws_cap_{region}", f"ws3_cap_{region}") if c in f]
    shared = [c for c in f.columns if c.startswith(("ws_", "wd_"))] + ["ws3_mean"]
    shared += [c for c in ("ws3_cap",) if c in f]
    shared += [c for c in f.columns if c.startswith(("g_ws", "g_wd", "e_ws", "e_wd"))]
    if "wind" in train.BALANCE_TARGETS:  # sun and demand drivers, as for the statewide model
        shared += [c for c in ("ghi_cap", "ghi_mean", *train.BALANCE_LOAD) if c in f]
    return ["hour", "doy_sin", "doy_cos", *own, *dict.fromkeys(shared), "y_lag48", "y_lag168"]


def fit(state_train: pd.DataFrame, wr: pd.DataFrame) -> dict:
    import lightgbm as lgb

    models = {}
    for r in REGIONS:
        f = region_frame(state_train, wr, r)
        f = f[f["yn"].notna()]
        if f["day"].nunique() < 60:
            continue
        cols = list(dict.fromkeys(region_columns(f, r)))
        w = train.recency_weights(f, "wind")
        models[r] = (
            lgb.train(
                train.PARAMS, lgb.Dataset(f[cols], f["yn"], weight=w), num_boost_round=train.ROUNDS
            ),
            cols,
        )
    return models


def predict(models: dict, state_test: pd.DataFrame, wr: pd.DataFrame) -> pd.Series:
    if set(models) != set(REGIONS):
        return pd.Series(np.nan, index=state_test.index)
    total = pd.Series(0.0, index=state_test.index)
    for r, (m, cols) in models.items():
        f = region_frame(state_test, wr, r)
        total += np.clip(m.predict(f[cols]), 0, None) * f["rcap"].to_numpy()
    return total
