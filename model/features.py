"""Features for one operating day, built only from what was known at issue time.

The same code builds training rows and live rows, so the model never sees a
feature in training that it couldn't have had at 10:00 CT on D-1.
"""

from __future__ import annotations

from datetime import date, timedelta

import holidays
import numpy as np
import pandas as pd

from model.data import History, weather_for_day
from pipeline.config import CT, POINTS, issue_time, operating_day_hours

# Approximate share of ERCOT energy by weather zone, used to weight the load points'
# temperatures (CLAUDE.md: weight stations by load zone). Rounded from ERCOT's
# annual demand by weather zone; normalised below, so only the ratios matter.
LOAD_ZONE_WEIGHTS = {
    "COAST": 0.27,
    "NORTH_C": 0.27,
    "SOUTH_C": 0.13,
    "FAR_WEST": 0.09,
    "SOUTHERN": 0.07,
    "EAST": 0.05,
    "WEST": 0.03,
    "NORTH": 0.02,
}
BALANCE_C = 18.3  # 65 °F, the usual base for heating/cooling degree-hours
WIND_CAP_MS = 25.0  # turbines cut out around here
CAPACITY_WINDOW = timedelta(days=30)
SUN_LAT, SUN_LON = 31.5, -100.0  # centre of ERCOT, for sun position

_TX_HOLIDAYS = holidays.country_holidays("US", subdiv="TX", years=range(2020, 2031))

ROLE_POINTS = {
    role: [p.name for p in POINTS if p.role == role] for role in ("load", "solar", "wind")
}


def calendar_features(hours: pd.DatetimeIndex) -> pd.DataFrame:
    local = hours.tz_convert(CT)
    doy = local.dayofyear.to_numpy()
    return pd.DataFrame(
        {
            "hour": local.hour,
            "dow": local.dayofweek,
            "weekend": (local.dayofweek >= 5).astype(int),
            "holiday": [int(d in _TX_HOLIDAYS) for d in local.date],
            "doy_sin": np.sin(2 * np.pi * doy / 365.25),
            "doy_cos": np.cos(2 * np.pi * doy / 365.25),
        },
        index=hours,
    )


def sun_elevation(hours: pd.DatetimeIndex) -> pd.Series:
    """Sun elevation (degrees) at the middle of each hour."""
    import pvlib

    mid = hours + pd.Timedelta(minutes=30)
    pos = pvlib.solarposition.get_solarposition(mid, SUN_LAT, SUN_LON)
    return pd.Series(pos["apparent_elevation"].to_numpy(), index=hours, name="sun_elev")


def weighted_load_temp(wx: pd.DataFrame, var: str) -> pd.Series:
    """Load-zone-weighted mean of a variable over the load points."""
    zone_of = {p.name: p.zone for p in POINTS if p.role == "load"}
    cols = [c for c in ROLE_POINTS["load"] if (var, c) in wx.columns]
    by_zone = wx[var][cols].T.groupby(lambda c: zone_of[c]).mean().T
    w = pd.Series({z: LOAD_ZONE_WEIGHTS[z] for z in by_zone.columns})
    return (by_zone * w).sum(axis=1, min_count=1) / w.sum()


def weather_features(wx: pd.DataFrame) -> pd.DataFrame:
    """Per-point values plus the aggregate drivers, for all three targets."""
    out: dict[str, pd.Series] = {}
    for p in ROLE_POINTS["load"]:
        out[f"t_{p}"] = wx[("temp_c", p)]
        out[f"td_{p}"] = wx[("dewpoint_c", p)]
    t = weighted_load_temp(wx, "temp_c")
    out["t_w"] = t
    out["td_w"] = weighted_load_temp(wx, "dewpoint_c")
    out["cdh"] = (t - BALANCE_C).clip(lower=0)
    out["hdh"] = (BALANCE_C - t).clip(lower=0)
    for p in ROLE_POINTS["solar"]:
        out[f"ghi_{p}"] = wx[("ghi_wm2", p)]
        out[f"cc_{p}"] = wx[("cloud_pct", p)]
    out["ghi_mean"] = wx["ghi_wm2"][ROLE_POINTS["solar"]].mean(axis=1)
    out["cc_mean"] = wx["cloud_pct"][ROLE_POINTS["solar"]].mean(axis=1)
    speeds = wx["wind_speed_80m"][ROLE_POINTS["wind"]]
    for p in ROLE_POINTS["wind"]:
        out[f"ws_{p}"] = speeds[p]
    out["ws_mean"] = speeds.mean(axis=1)
    out["ws3_mean"] = (speeds.clip(upper=WIND_CAP_MS) ** 3).mean(axis=1)
    rad = np.deg2rad(wx["wind_dir_80m"][ROLE_POINTS["wind"]])
    out["wd_sin"] = np.sin(rad).mean(axis=1)
    out["wd_cos"] = np.cos(rad).mean(axis=1)
    return pd.DataFrame(out)


def capacity(hsl: pd.Series, day: date) -> float | None:
    """Fleet capacity proxy for solar/wind: the highest hourly HSL ERCOT reported in
    the 30 days before issue time. Grows with new plants; never looks past issue."""
    end = pd.Timestamp(issue_time(day))
    window = hsl[(hsl.index >= end - CAPACITY_WINDOW) & (hsl.index < end)]
    m = window.max()
    return float(m) if pd.notna(m) and m > 0 else None


def actual_series(h: History, target: str) -> pd.Series:
    return h.load if target == "load" else h.renew[target]["actual_mw"]


def day_frame(h: History, target: str, day: date) -> pd.DataFrame | None:
    """One row per hour of ``day``: features, the actual (``y``, NaN if not yet known),
    and ``cap`` for solar/wind. None if the day's weather run isn't stored."""
    picked = weather_for_day(h.weather, day)
    if picked is None:
        return None
    run, wx = picked
    hours = operating_day_hours(day)
    f = pd.concat([calendar_features(hours), weather_features(wx)], axis=1)
    f["sun_elev"] = sun_elevation(hours)
    y = actual_series(h, target)
    f["y"] = y.reindex(hours).to_numpy()
    if target == "load":
        f["cap"] = np.nan
    else:
        cap = capacity(h.renew[target]["hsl_mw"], day)
        if cap is None:
            return None
        f["cap"] = cap
    f["day"] = day
    f["weather_run"] = run
    return f


def add_lags(frame: pd.DataFrame, h: History, target: str, drivers: list[str]) -> pd.DataFrame:
    """Same-hour values 2 and 7 days earlier, all known before issue time.

    D-2 ends at midnight before D-1, ten hours before the 10:00 issue time. The
    D-7 drivers come from the forecast frame built for D-7 (a forecast, never obs).
    For solar/wind the lags are capacity factors on today's capacity.
    """
    y = actual_series(h, target)
    idx = frame.index
    scale = 1.0 if target == "load" else frame["cap"]
    for lag in (48, 168):
        frame[f"y_lag{lag}"] = y.reindex(idx - pd.Timedelta(hours=lag)).to_numpy() / scale
    for d in drivers:
        frame[f"{d}_lag168"] = frame[d].reindex(idx - pd.Timedelta(hours=168)).to_numpy()
    return frame


def build(h: History, target: str, days: list[date], drivers: list[str]) -> pd.DataFrame:
    """Feature rows for ``days`` (plus a week of warm-up so D-7 drivers exist)."""
    if not days:
        return pd.DataFrame()
    warm = [days[0] - timedelta(days=k) for k in range(7, 0, -1)]
    frames = [f for d in warm + days if (f := day_frame(h, target, d)) is not None]
    if not frames:
        return pd.DataFrame()
    frame = add_lags(pd.concat(frames), h, target, drivers)
    return frame[frame["day"].isin(set(days))]
