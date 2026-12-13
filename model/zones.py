"""Load by ERCOT weather zone: one model per zone on that zone's own weather, summed.

ERCOT forecasts load zone by zone; a statewide temperature blend can miss a zone
running hotter than the rest (the backtest's peak-hour under-forecast). Each zone
model uses the same calendar features as the system model plus that zone's own
temperature points, its degree-hours and its own load 2 and 7 days earlier (known
at issue time). The system forecast is the sum of the zone forecasts.
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from model import train
from model.features import BALANCE_C
from pipeline.config import POINTS

ZONES = ("COAST", "EAST", "FAR_WEST", "NORTH", "NORTH_C", "SOUTHERN", "SOUTH_C", "WEST")
ZONE_POINTS = {z: [p.name for p in POINTS if p.role == "load" and p.zone == z] for z in ZONES}


def zone_frame(state: pd.DataFrame, zone_load: pd.DataFrame, zone: str) -> pd.DataFrame:
    """The system feature frame re-targeted at one zone: y, lags and zone weather."""
    f = state.copy()
    y = zone_load[zone] if zone in zone_load else pd.Series(dtype=float)
    idx = f.index
    f["y"] = y.reindex(idx).to_numpy()
    f["yn"] = f["y"]
    for lag in (48, 168):
        f[f"y_lag{lag}"] = y.reindex(idx - pd.Timedelta(hours=lag)).to_numpy()
    pts = [p for p in ZONE_POINTS[zone] if f"t_{p}" in f]
    tz = f[[f"t_{p}" for p in pts]].mean(axis=1) if pts else f["t_w"]
    f["t_z"] = tz
    f["cdh_z"] = (tz - BALANCE_C).clip(lower=0)
    f["hdh_z"] = (BALANCE_C - tz).clip(lower=0)
    if pts:
        f["td_z"] = f[[f"td_{p}" for p in pts]].mean(axis=1)
    return f


def zone_columns(f: pd.DataFrame, zone: str) -> list[str]:
    pts = [p for p in ZONE_POINTS[zone] if f"t_{p}" in f]
    own = [c for p in pts for c in (f"t_{p}", f"td_{p}")]
    extra = [c for c in ("td_z",) if c in f]
    return (
        train.CALENDAR
        + own
        + ["t_z", "cdh_z", "hdh_z", *extra, "t_w", "cdh", "hdh", "y_lag48", "y_lag168"]
    )


def fit(state_train: pd.DataFrame, zone_load: pd.DataFrame) -> dict:
    import lightgbm as lgb

    models = {}
    for z in ZONES:
        f = zone_frame(state_train, zone_load, z)
        f = f[f["yn"].notna()]
        if f["day"].nunique() < 60:
            continue
        cols = zone_columns(f, z)
        models[z] = (
            lgb.train(train.PARAMS, lgb.Dataset(f[cols], f["yn"]), num_boost_round=train.ROUNDS),
            cols,
        )
    return models


def predict(models: dict, state_test: pd.DataFrame, zone_load: pd.DataFrame) -> pd.Series:
    """System load forecast in MW: the sum of every zone's forecast (NaN if a zone is missing)."""
    if set(models) != set(ZONES):
        return pd.Series(np.nan, index=state_test.index)
    total = pd.Series(0.0, index=state_test.index)
    for z, (m, cols) in models.items():
        f = zone_frame(state_test, zone_load, z)
        total += m.predict(f[cols])
    return total


def train_days(day: date) -> tuple[date, date]:
    return day - train.TRAIN_WINDOW, day - timedelta(days=2)
