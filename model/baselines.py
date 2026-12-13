"""The permanent baseline per target: same hour last week, adjusted for weather.

    baseline(D, h) = y(D-7, h) + b · (driver(D, h) - driver(D-7, h))

with ``b`` fitted by least squares on training days. Drivers come from the HRRR
forecasts for both days. Load is in MW; solar and wind are capacity factors.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

DRIVERS: dict[str, list[str]] = {
    "load": ["cdh", "hdh"],
    "solar": ["ghi_mean"],
    "wind": ["ws3_mean"],
}


def _design(df: pd.DataFrame, target: str) -> np.ndarray:
    return np.column_stack([df[d] - df[f"{d}_lag168"] for d in DRIVERS[target]])


def fit(train: pd.DataFrame, target: str) -> np.ndarray:
    """Coefficients b. Rows missing any input are skipped."""
    yn = train["yn"] - train["y_lag168"]
    X = _design(train, target)
    ok = np.isfinite(X).all(axis=1) & np.isfinite(yn.to_numpy())
    if ok.sum() < 24:
        return np.zeros(len(DRIVERS[target]))
    b, *_ = np.linalg.lstsq(X[ok], yn.to_numpy()[ok], rcond=None)
    return b


def predict(df: pd.DataFrame, target: str, b: np.ndarray) -> pd.Series:
    """Prediction in the target's own units (MW for load, capacity factor otherwise)."""
    p = df["y_lag168"] + _design(df, target) @ b
    if target != "load":
        p = p.clip(lower=0, upper=1.05)
    return pd.Series(p, index=df.index)
