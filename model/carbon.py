"""Carbon intensity of ERCOT generation from the fuel mix (see emission_factors.py)."""

from __future__ import annotations

import pandas as pd

from model.emission_factors import KG_CO2_PER_MWH


def intensity(fuel_mix: pd.DataFrame) -> pd.Series:
    """kg CO2 per MWh for each timestamp.

    ``fuel_mix`` is long format with columns interval_start, fuel, mw. Unknown fuels
    are treated like "other"; negative output (batteries charging) is ignored.
    """
    df = fuel_mix[fuel_mix["mw"] > 0].copy()
    default = KG_CO2_PER_MWH["other"]
    df["kg"] = df["mw"] * df["fuel"].map(KG_CO2_PER_MWH).fillna(default)
    g = df.groupby("interval_start")
    return (g["kg"].sum() / g["mw"].sum()).rename("kg_per_mwh")


def hourly_intensity(fuel_mix: pd.DataFrame, tz: str = "America/Chicago") -> pd.DataFrame:
    """Hourly mean intensity, labelled by local hour start."""
    s = intensity(fuel_mix)
    s.index = pd.to_datetime(s.index, utc=True).tz_convert(tz)
    hourly = s.resample("h").mean().dropna()
    return hourly.rename("kg_per_mwh").reset_index().rename(columns={"interval_start": "hour"})
