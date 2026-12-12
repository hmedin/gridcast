"""Forecast error metrics (CLAUDE.md: don't change metrics without asking).

- load:        MAPE (%) and MAE (MW)
- solar, wind: MAE (MW) and nMAE = MAE / installed capacity (%); MAPE breaks near zero.

Every metric is computed on the hours where both the forecast and the actual exist,
so two forecasts are only compared on the same hours.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def aligned(actual: pd.Series, forecast: pd.Series) -> tuple[np.ndarray, np.ndarray]:
    """Values on the hours (index) where both series have data."""
    both = pd.concat([actual.rename("a"), forecast.rename("f")], axis=1).dropna()
    return both["a"].to_numpy(float), both["f"].to_numpy(float)


def mae(actual: pd.Series, forecast: pd.Series) -> float | None:
    a, f = aligned(actual, forecast)
    return float(np.mean(np.abs(f - a))) if len(a) else None


def mape(actual: pd.Series, forecast: pd.Series) -> float | None:
    """Mean absolute percentage error in percent. Hours with zero actual are skipped."""
    a, f = aligned(actual, forecast)
    keep = a != 0
    if not keep.any():
        return None
    return float(np.mean(np.abs(f[keep] - a[keep]) / np.abs(a[keep])) * 100)


def nmae(actual: pd.Series, forecast: pd.Series, capacity_mw: float | None) -> float | None:
    """MAE as a percentage of installed capacity."""
    m = mae(actual, forecast)
    if m is None or not capacity_mw:
        return None
    return m / capacity_mw * 100


def n_hours(actual: pd.Series, forecast: pd.Series) -> int:
    return len(aligned(actual, forecast)[0])
