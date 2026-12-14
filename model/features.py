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
# Which days count as holidays for load (backtest --holiday-set). "tx": every day in
# the Texas calendar (v10 and earlier), including state observances nobody takes off
# (Cesar Chavez, LBJ, San Jacinto, ...). "graded": ``holiday`` only for days most
# businesses close, ``holiday_minor`` for federal/bank holidays and observed days,
# nothing for Texas-only observances. "major": as graded but no minor flag at all.
HOLIDAY_SET = "graded"  # lgbm-v11 (2026-12-14); "tx" before
MAJOR_HOLIDAYS = frozenset(
    {
        "New Year's Day",
        "Memorial Day",
        "Independence Day",
        "Labor Day",
        "Thanksgiving Day",
        "Friday After Thanksgiving",
        "Christmas Eve",
        "Christmas Day",
        "Day After Christmas",
    }
)
MINOR_HOLIDAYS = frozenset(
    {
        "Martin Luther King Jr. Day",
        "Presidents' Day",
        "Good Friday",
        "Juneteenth National Independence Day",
        "Veterans Day",
    }
)


def holiday_kind(d) -> int:
    """2 major holiday, 1 minor (federal/bank, or any observed day), 0 otherwise."""
    names = _TX_HOLIDAYS.get(d)
    if not names:
        return 0
    parts = [p.strip() for p in names.split(";")]
    if any(p in MAJOR_HOLIDAYS for p in parts):
        return 2
    if any(p in MINOR_HOLIDAYS or p.endswith("(observed)") for p in parts):
        return 1
    return 0


def is_holiday(d) -> bool:
    """The ``holiday`` flag under the active HOLIDAY_SET."""
    if HOLIDAY_SET in ("graded", "major"):
        return holiday_kind(d) == 2
    return d in _TX_HOLIDAYS


ROLE_POINTS = {
    role: [p.name for p in POINTS if p.role == role] for role in ("load", "solar", "wind")
}


def nearest_point(lat: np.ndarray, lon: np.ndarray, points=POINTS) -> np.ndarray:
    """Name of the closest weather point (great-circle distance) for each location."""
    la1, lo1 = np.radians(lat)[:, None], np.radians(lon)[:, None]
    la2 = np.radians([p.lat for p in points])[None, :]
    lo2 = np.radians([p.lon for p in points])[None, :]
    a = np.sin((la2 - la1) / 2) ** 2 + np.cos(la1) * np.cos(la2) * np.sin((lo2 - lo1) / 2) ** 2
    names = np.array([p.name for p in points])
    return names[np.argmin(a, axis=1)]


EIA_LAG_MONTHS = 2


def plant_weights(plants: pd.DataFrame, target: str, day: date) -> pd.Series:
    """Share of the ``target`` fleet nearest each weather point, counting only
    generators operating on ``day`` (online before that month, not yet retired).
    Online dates are history, so this uses nothing unknown at issue time."""
    if plants.empty:
        return pd.Series(dtype=float)
    month = pd.Timestamp(day.replace(day=1))
    p = plants[plants["target"] == target]
    # EIA-860M is published ~2 months after the month it covers: at issue time a plant
    # that came online in the last 2 months isn't in any file yet.
    listed = month - pd.DateOffset(months=EIA_LAG_MONTHS)
    online = pd.to_datetime(p["online_month"]) < listed
    retired = pd.to_datetime(p["retired_month"])
    alive = online & (retired.isna() | (retired > month))
    p = p[alive.to_numpy()]
    if p.empty:
        return pd.Series(dtype=float)
    pts = nearest_point(p["lat"].to_numpy(float), p["lon"].to_numpy(float))
    w = p["capacity_mw"].groupby(pts).sum()
    return w / w.sum()


# Per-region wind weather (only for the region models; backtest --wind-regions).
USE_WIND_REGIONS = True  # v3: wind as the sum of ERCOT's 5 regional models


def wind_region_of(lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    """Approximate ERCOT wind region (NP4-742-CD) of each plant from its location."""
    lat, lon = np.asarray(lat, float), np.asarray(lon, float)
    return np.select(
        [
            (lat >= 33.9) & (lon <= -99.5),
            ((lat < 28.9) & (lon > -97.9)) | ((lat < 29.9) & (lon > -96.5)),
            lat < 29.5,
            lon < -99.0,
        ],
        ["PANHANDLE", "COASTAL", "SOUTH", "WEST"],
        default="NORTH",
    )


def weighted(values: pd.DataFrame, weights: pd.Series) -> pd.Series:
    """Weighted mean across points; points with missing values drop out per hour."""
    cols = [c for c in weights.index if c in values]
    v, w = values[cols], weights[cols]
    num = v.mul(w, axis=1).sum(axis=1, min_count=1)
    den = v.notna().mul(w, axis=1).sum(axis=1)
    return num / den.where(den > 0)


def calendar_features(hours: pd.DatetimeIndex) -> pd.DataFrame:
    local = hours.tz_convert(CT)
    doy = local.dayofyear.to_numpy()
    return pd.DataFrame(
        {
            "hour": local.hour,
            "dow": local.dayofweek,
            "weekend": (local.dayofweek >= 5).astype(int),
            "holiday": [int(is_holiday(d)) for d in local.date],
            "holiday_minor": [
                int(HOLIDAY_SET == "graded" and holiday_kind(d) == 1) for d in local.date
            ],
            "doy_sin": np.sin(2 * np.pi * doy / 365.25),
            "doy_cos": np.cos(2 * np.pi * doy / 365.25),
            # holiday periods (load experiment, used only with train.LOAD_FEATS "holidays")
            "xmas_period": [int(holiday_period(d)) for d in local.date],
            "near_holiday": [int(near_holiday(d)) for d in local.date],
            "spring_break": [int(d.month == 3 and 8 <= d.day <= 21) for d in local.date],
        },
        index=hours,
    )


def holiday_period(d) -> bool:
    """Dec 20 - Jan 2: offices and schools thin out around Christmas and New Year."""
    return (d.month == 12 and d.day >= 20) or (d.month == 1 and d.day <= 2)


def near_holiday(d) -> bool:
    """A non-holiday weekday next to a holiday (bridge days, e.g. the Friday after
    Thanksgiving)."""
    if is_holiday(d) or d.weekday() >= 5:
        return False
    return any(is_holiday(d + timedelta(days=k)) for k in (-1, 1))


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


def weather_features(wx: pd.DataFrame, weights: dict[str, pd.Series] | None = None) -> pd.DataFrame:
    """Per-point values plus the aggregate drivers, for all three targets.

    ``weights`` (target -> share of fleet per point) adds fleet-weighted drivers:
    the weather where the wind and solar farms operating that day actually are."""
    out: dict[str, pd.Series] = {}
    for p in ROLE_POINTS["load"]:
        out[f"t_{p}"] = wx[("temp_c", p)]
        out[f"td_{p}"] = wx[("dewpoint_c", p)]
    t = weighted_load_temp(wx, "temp_c")
    out["t_w"] = t
    out["td_w"] = weighted_load_temp(wx, "dewpoint_c")
    out["cdh"] = (t - BALANCE_C).clip(lower=0)
    out["hdh"] = (BALANCE_C - t).clip(lower=0)
    # wind over the load centres x cold: wind chill drives heating load (load experiment,
    # used only with train.LOAD_FEATS "cold")
    if ("wind_speed_80m", ROLE_POINTS["load"][0]) in wx.columns:
        ws_load = weighted_load_temp(wx, "wind_speed_80m")
        out["ws_load"] = ws_load
        out["chill"] = out["hdh"] * ws_load
    # sunlight and cloud over the load centres: rooftop solar lowers the load ERCOT
    # sees on sunny middays (load experiment, train.LOAD_FEATS "sun")
    if ("ghi_wm2", ROLE_POINTS["load"][0]) in wx.columns:
        out["ghi_load"] = weighted_load_temp(wx, "ghi_wm2")
        out["cc_load"] = weighted_load_temp(wx, "cloud_pct")
        # cloud cover by ERCOT weather zone (load experiment, LOAD_FEATS "zonecloud")
        zone_of = {p.name: p.zone for p in POINTS if p.role == "load"}
        cc = wx["cloud_pct"][[c for c in ROLE_POINTS["load"] if ("cloud_pct", c) in wx.columns]]
        for z, g in cc.T.groupby(lambda c: zone_of[c]):
            out[f"cc_z_{z}"] = g.T.mean(axis=1)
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
    weights = weights or {}
    if len(w := weights.get("wind", ())):
        ws = wx["wind_speed_80m"]
        out["ws_cap"] = weighted(ws, w)
        out["ws3_cap"] = weighted(ws.clip(upper=WIND_CAP_MS) ** 3, w)
        r = np.deg2rad(wx["wind_dir_80m"])
        out["wd_sin_cap"] = weighted(np.sin(r), w)
        out["wd_cos_cap"] = weighted(np.cos(r), w)
    for key, w in weights.items():
        if key.startswith("wind_") and len(w):
            r = key.removeprefix("wind_")
            ws = wx["wind_speed_80m"]
            out[f"ws_cap_{r}"] = weighted(ws, w)
            out[f"ws3_cap_{r}"] = weighted(ws.clip(upper=WIND_CAP_MS) ** 3, w)
    if len(w := weights.get("solar", ())):
        out["ghi_cap"] = weighted(wx["ghi_wm2"], w)
        out["cc_cap"] = weighted(wx["cloud_pct"], w)
    return pd.DataFrame(out)


def capacity(hsl: pd.Series, day: date) -> float | None:
    """Fleet capacity proxy for solar/wind: the highest hourly HSL ERCOT reported in
    the 30 days before issue time. Grows with new plants; never looks past issue."""
    # hours ending after issue - 2h aren't posted yet at issue time
    end = pd.Timestamp(issue_time(day)) - pd.Timedelta(hours=2)
    window = hsl[(hsl.index >= end - CAPACITY_WINDOW) & (hsl.index < end)]
    m = window.max()
    return float(m) if pd.notna(m) and m > 0 else None


def actual_series(h: History, target: str) -> pd.Series:
    return h.load if target == "load" else h.renew[target]["actual_mw"]


# Load is learned as a ratio to its recent level (mean of the LEVEL_DAYS ending at the
# end of D-2, known at issue time), so demand growth carries through: tree models can't
# extrapolate above the loads they trained on. Off: the full-year backtest found it
# worse (3.18% vs 2.57% MAPE; docs/BACKTEST.md). Kept switchable.
LOAD_LEVEL = False
LEVEL_DAYS = 28
# Growth level (backtest --growth-level): the plain LightGBM member learns load over
# its trailing 365-day mean through D-2 and is scaled back, so it needn't extrapolate
# load growth. A full year cancels the seasons, unlike LOAD_LEVEL's 28 days.
GROWTH_LEVEL = False
GROWTH_DAYS = 365


def growth_level(load: pd.Series, day: date) -> float | None:
    end = operating_day_hours(day - timedelta(days=1))[0]  # start of D-1 = end of D-2
    w = load[(load.index >= end - timedelta(days=GROWTH_DAYS)) & (load.index < end)]
    return float(w.mean()) if w.notna().sum() >= 24 * 300 else None


def load_level(load: pd.Series, day: date) -> float | None:
    end = operating_day_hours(day - timedelta(days=1))[0]  # start of D-1 = end of D-2
    w = load[(load.index >= end - timedelta(days=LEVEL_DAYS)) & (load.index < end)]
    return float(w.mean()) if w.notna().sum() >= 24 * LEVEL_DAYS // 2 else None


# NBM (National Blend of Models) station forecasts as extra load features. On since
# lgbm-v2: full-year load MAPE 2.57% -> 2.38% (docs/BACKTEST.md). Off with backtest
# --no-nbm. Only runs posted before issue time are stored (pipeline.nbm).
USE_NBM = True


def nbm_features(nbm: pd.DataFrame, day: date, hours: pd.DatetimeIndex) -> pd.DataFrame:
    """Zone-weighted NBM temperature and dewpoint for ``day``, interpolated to hourly.
    All NaN if no NBM run from before issue time covers the day."""
    from pipeline.nbm import STATIONS

    out = pd.DataFrame(
        index=hours, columns=["nbm_t_w", "nbm_td_w", "nbm_cdh", "nbm_hdh"], dtype=float
    )
    if nbm.empty:
        return out
    cutoff = pd.Timestamp(issue_time(day))
    runs = nbm.loc[nbm["run_time"] < cutoff, "run_time"]
    if runs.empty:
        return out
    run = runs.max()
    if cutoff - run > pd.Timedelta(hours=30):  # stale: not this day's run
        return out
    g = nbm[nbm["run_time"] == run]
    out["run_nbm"] = run  # provenance only; "run_" columns are never model inputs
    span = pd.date_range(
        hours[0] - pd.Timedelta(hours=3), hours[-1] + pd.Timedelta(hours=3), freq="h"
    )
    for var, col in (("temp_c", "nbm_t_w"), ("dewpoint_c", "nbm_td_w")):
        wide = g.pivot_table(index="valid_time", columns="point", values=var).reindex(span)
        wide = wide.interpolate(limit=3, limit_area="inside").reindex(hours)
        by_zone = wide.T.groupby(lambda c: STATIONS[c]).mean().T
        w = pd.Series({z: LOAD_ZONE_WEIGHTS[z] for z in by_zone.columns})
        out[col] = (by_zone * w).sum(axis=1, min_count=1) / w.sum()
        if var == "temp_c":
            for z in by_zone.columns:
                out[f"nbm_t_{z}"] = by_zone[z]
    out["nbm_cdh"] = (out["nbm_t_w"] - BALANCE_C).clip(lower=0)
    out["nbm_hdh"] = (BALANCE_C - out["nbm_t_w"]).clip(lower=0)
    return out


# NBM gridded forecasts (pipeline.nbm_grid) as a second model's aggregate drivers,
# prefixed g_ (A/B with backtest --nbm-grid). The backfill stores only runs whose last
# needed hour was posted before issue time, so no extra delay is applied here.
USE_NBM_GRID = True  # v6: NBM grid drivers for solar
NBM_GRID_TARGETS = {"solar"}  # backtests: clearly better for solar and wind, holdout only for solar
# ECMWF screening data (pipeline.ecmwf_screen), same drivers prefixed e_ (--ecmwf).
USE_ECMWF = True  # v3: ECMWF open-data wind (pipeline.ecmwf)
ECMWF_TARGETS = {"wind"}  # the screen helped only wind
GRID_KEEP = (
    "t_w",
    "td_w",
    "cdh",
    "hdh",
    "ghi_mean",
    "cc_mean",
    "ghi_cap",
    "cc_cap",
    "ws_mean",
    "ws3_mean",
    "ws_cap",
    "ws3_cap",
    "wd_sin_cap",
    "wd_cos_cap",
)


RUN_NAMES = {"g_": "nbmgrid", "e_": "ecmwf"}


def grid_features(
    wx_all: pd.DataFrame, day: date, hours: pd.DatetimeIndex, weights: dict, prefix: str = "g_"
) -> pd.DataFrame:
    """Aggregate drivers from a second weather source, prefixed. Only stored runs are
    used, and each source's downloader stores only runs available before issue time."""
    picked = weather_for_day(wx_all, day, timedelta(0)) if not wx_all.empty else None
    if picked is None:
        return pd.DataFrame(index=hours, columns=[f"{prefix}{c}" for c in GRID_KEEP], dtype=float)
    base = {k: v for k, v in weights.items() if k in ("wind", "solar")}
    g = weather_features(picked[1], base)
    g = g.reindex(columns=list(GRID_KEEP)).add_prefix(prefix).set_index(hours)
    g[f"run_{RUN_NAMES.get(prefix, prefix.rstrip('_'))}"] = picked[0]  # provenance only
    return g


# Heat build-up for load (backtest --heat): off until a backtest shows it helps.
USE_HEAT = False
# Recency for the linear load models (Wang, Liu & Hong 2016): previous-24h mean and
# max temperature as rec_* columns, which the tree models never pick up
USE_RECENCY = False
# Hourly NBM grid temperature/dewpoint for the linear load models (lin_g_* columns,
# never tree inputs); load_hybrid.NBM_SOURCE = "grid" uses them
LINEAR_NBM_GRID = False
# Another temperature forecast for the load linear models: "mos" (GFS MOS, stored
# by pipeline.mos; live from lgbm-v9) or "ercot" (BACKTEST ONLY, local cache: ERCOT's
# own temperatures; never live). See model.altweather.
ALT_LINEAR: str | None = "mos"


def heat_index_c(t_c: pd.Series, td_c: pd.Series) -> pd.Series:
    """NWS heat index (Rothfusz, with the simple formula below 80 F), in C."""
    rh = 100 * np.exp(17.625 * td_c / (243.04 + td_c)) / np.exp(17.625 * t_c / (243.04 + t_c))
    t = t_c * 9 / 5 + 32
    simple = 0.5 * (t + 61.0 + (t - 68.0) * 1.2 + rh * 0.094)
    full = (
        -42.379
        + 2.04901523 * t
        + 10.14333127 * rh
        - 0.22475541 * t * rh
        - 6.83783e-3 * t**2
        - 5.481717e-2 * rh**2
        + 1.22874e-3 * t**2 * rh
        + 8.5282e-4 * t * rh**2
        - 1.99e-6 * t**2 * rh**2
    )
    hi = np.where((simple + t) / 2 >= 80, full, simple)
    return pd.Series((hi - 32) * 5 / 9, index=t_c.index)


USE_FEELS = False  # load experiment (train.LOAD_FEATS "feels"), set by the backtest


def rel_humidity(t_c, td_c):
    """Relative humidity (%) from temperature and dewpoint (Magnus)."""
    return 100 * np.exp(17.625 * td_c / (243.04 + td_c)) / np.exp(17.625 * t_c / (243.04 + t_c))


def heat_index_frame(t_c: pd.DataFrame, td_c: pd.DataFrame) -> pd.DataFrame:
    """heat_index_c applied column by column (one column per city)."""
    return pd.DataFrame({c: heat_index_c(t_c[c], td_c[c]) for c in t_c.columns})


def wet_bulb_c(t_c, rh):
    """Wet-bulb temperature (C) from temperature and relative humidity (Stull 2011)."""
    return (
        t_c * np.arctan(0.151977 * np.sqrt(rh + 8.313659))
        + np.arctan(t_c + rh)
        - np.arctan(rh - 1.676331)
        + 0.00391838 * rh**1.5 * np.arctan(0.023101 * rh)
        - 4.686035
    )


def feels_frame(wx: pd.DataFrame) -> pd.DataFrame:
    """Feels-like measures computed at each load city, then load-weighted. Averaging
    first would understate muggy heat: heat index is strongly nonlinear."""
    pts = [p for p in ROLE_POINTS["load"] if ("temp_c", p) in wx.columns]
    t, td = wx["temp_c"][pts], wx["dewpoint_c"][pts]
    rh = rel_humidity(t, td).clip(upper=100)
    e = 6.112 * np.exp(17.67 * td / (td + 243.5))
    per_city = {
        "hi": heat_index_frame(t, td),
        "wb": wet_bulb_c(t, rh),
        "rh": rh,
        "q": 1000 * 0.622 * e / (1013.25 - e),  # g water per kg dry air
        "thi": t - (0.55 - 0.0055 * rh) * (t - 14.5),  # Thom's discomfort index
    }
    stacked = pd.concat(per_city, axis=1)
    out = pd.DataFrame(index=wx.index)
    for k in per_city:
        out[f"{k}_w"] = weighted_load_temp(stacked, k)
    out["hi_cdh"] = (out["hi_w"] - BALANCE_C).clip(lower=0)
    out["thi_cdh"] = (out["thi_w"] - BALANCE_C).clip(lower=0)
    out["hi_excess"] = out["hi_w"] - weighted_load_temp(wx, "temp_c")
    return out


def feels_buildup(h: History, day: date, hours: pd.DatetimeIndex) -> pd.Series:
    """Mean load-weighted heat index over the two previous days, each from the run its
    own forecast used (both posted before this day's issue time): a muggy streak."""
    vals = []
    for k in (1, 2):
        got = weather_for_day(h.weather, day - timedelta(days=k))
        if got is not None:
            vals.append(feels_frame(got[1])["hi_w"].mean())
    return pd.Series(np.mean(vals) if vals else np.nan, index=hours)


def heat_features(
    weather: pd.DataFrame, run: pd.Timestamp, hours: pd.DatetimeIndex
) -> pd.DataFrame:
    """Previous-24h mean load-weighted temperature, from the same forecast run the day
    uses (published before issue time, so no leakage), and the heat index."""
    span = pd.date_range(hours[0] - pd.Timedelta(hours=24), hours[-1], freq="h")
    w = weather[(weather["run_time"] == run) & weather["valid_time"].isin(span)]
    piv = w.pivot_table(index="valid_time", columns="point", values=["temp_c", "dewpoint_c"])
    piv = piv.reindex(span)
    t = weighted_load_temp(piv, "temp_c")
    td = weighted_load_temp(piv, "dewpoint_c")
    out = pd.DataFrame(index=hours)
    out["t_prev24"] = t.rolling(24, min_periods=12).mean().shift(1).reindex(hours)
    out["heat_idx"] = heat_index_c(t, td).reindex(hours)
    return out


def recent_max(weather: pd.DataFrame, run: pd.Timestamp, hours: pd.DatetimeIndex) -> pd.Series:
    """Highest load-weighted temperature over the previous 24 hours, from the day's run."""
    span = pd.date_range(hours[0] - pd.Timedelta(hours=24), hours[-1], freq="h")
    w = weather[(weather["run_time"] == run) & weather["valid_time"].isin(span)]
    piv = w.pivot_table(index="valid_time", columns="point", values=["temp_c"]).reindex(span)
    t = weighted_load_temp(piv, "temp_c")
    return t.rolling(24, min_periods=12).max().shift(1).reindex(hours)


def wind10_features(w10: pd.DataFrame, run: pd.Timestamp, hours: pd.DatetimeIndex) -> pd.DataFrame:
    """Load-weighted 10 m wind speed and its u/v parts, from the day's own HRRR run."""
    out = pd.DataFrame(index=hours)
    if w10 is None or w10.empty:
        return out
    w = w10[(w10["run_time"] == run) & w10["valid_time"].isin(hours)]
    if w.empty:
        return out
    rad = np.radians(w["wind_dir_10m"])
    w = w.assign(u=-w["wind_speed_10m"] * np.sin(rad), v=-w["wind_speed_10m"] * np.cos(rad))
    piv = w.pivot_table(index="valid_time", columns="point", values=["wind_speed_10m", "u", "v"])
    piv = piv.reindex(hours)
    out["ws10_load"] = weighted_load_temp(piv, "wind_speed_10m")
    out["u10_load"] = weighted_load_temp(piv, "u")
    out["v10_load"] = weighted_load_temp(piv, "v")
    return out


USE_THERMAL = False  # load experiment (train.LOAD_FEATS "thermal"), set by the backtest
ENTHALPY_BASE = 45.0  # kJ/kg dry air: roughly 24 C at 50% relative humidity


def enthalpy(t_c: pd.Series, td_c: pd.Series) -> pd.Series:
    """Moist-air enthalpy (kJ per kg of dry air) from temperature and dewpoint at sea
    level: the heat plus moisture an air conditioner has to remove."""
    e = 6.112 * np.exp(17.67 * td_c / (td_c + 243.5))  # vapour pressure, hPa
    w = 0.622 * e / (1013.25 - e)  # humidity ratio, kg water per kg dry air
    return 1.006 * t_c + w * (2501.0 + 1.86 * t_c)


def thermal_features(
    weather: pd.DataFrame, run: pd.Timestamp, hours: pd.DatetimeIndex
) -> pd.DataFrame:
    """Building response from the day's own forecast run (published before issue
    time): load-weighted enthalpy, enthalpy above a comfort base, and temperature
    smoothed over 3, 12 and 24 hours (thermal mass: a hot afternoon keeps loading the
    evening). Smoothing starts at the run's first hour, all of it forecast."""
    span = pd.date_range(min(pd.Timestamp(run), hours[0]), hours[-1], freq="h")
    w = weather[(weather["run_time"] == run) & weather["valid_time"].isin(span)]
    piv = w.pivot_table(index="valid_time", columns="point", values=["temp_c", "dewpoint_c"])
    piv = piv.reindex(span)
    t = weighted_load_temp(piv, "temp_c")
    td = weighted_load_temp(piv, "dewpoint_c")
    h = enthalpy(t, td)
    out = pd.DataFrame(index=hours)
    out["enth_w"] = h.reindex(hours)
    out["enth_cool"] = (h - ENTHALPY_BASE).clip(lower=0).reindex(hours)
    for hl in (3, 12, 24):
        out[f"tsm{hl}"] = t.ewm(halflife=hl, ignore_na=True).mean().reindex(hours)
    return out


# Experiment (backtest --obs-correct): remove each city's recent forecast bias, measured
# against its airport's observations (pipeline.asos). For day D, the bias per Central
# hour is the mean (forecast - observed) over days D-29..D-2, each past day using the
# run its own forecast used. Observations end with day D-2, so nothing from D-1 or D
# is used. "" off; "hrrr" the HRRR load points (every load weather feature is built
# from them); "both" also the MOS temperature/dewpoint of the linear models.
OBS_CORRECT = ""
OBS_WINDOW = 28  # days
OBS_MIN_DAYS = 14  # fewer days with an observation for an hour/point: no correction
OBS_VARS: tuple[str, ...] = ("temp_c",)  # + "dewpoint_c" with --obs-dew


def _ct_hour(idx: pd.DatetimeIndex) -> np.ndarray:
    return np.asarray(idx.tz_convert(CT).hour)


def obs_hourly(h: History) -> pd.DataFrame:
    """Airport observations by UTC hour, columns (variable, load point): the report
    nearest each hour (normally the routine :5x report)."""
    if "obs_hourly" in h.cache:
        return h.cache["obs_hourly"]
    from pipeline.mos import POINT_OF

    o = h.obs
    out = pd.DataFrame()
    if o is not None and not o.empty:
        o = o[o["station"].isin(POINT_OF)].copy()
        o["hour"] = o["obs_time"].dt.round("h")
        o["off"] = (o["obs_time"] - o["hour"]).abs()
        o = o.sort_values("off").drop_duplicates(["station", "hour"])
        o["point"] = o["station"].map(POINT_OF)
        out = o.pivot_table(index="hour", columns="point", values=["temp_c", "dewpoint_c"])
    h.cache["obs_hourly"] = out
    return out


def _day_errors(h: History, day: date, kind: str) -> pd.DataFrame | None:
    """Forecast minus observed for one past day, indexed by Central hour: columns
    (variable, point) for "hrrr", the weighted MOS columns for "mos"."""
    memo = h.cache.setdefault(f"obs_err_{kind}", {})
    if day in memo:
        return memo[day]
    ob, out = obs_hourly(h), None
    if not ob.empty:
        hours = operating_day_hours(day)
        obd = ob.reindex(hours)
        if kind == "hrrr":
            picked = weather_for_day(h.weather, day)
            if picked is not None:
                cols = [c for c in ob.columns if c in picked[1].columns]
                out = picked[1][cols] - obd[cols]
        elif not h.mos.empty:
            from model import altweather

            m = altweather.mos_frame(h.mos, day, hours)
            seen = pd.DataFrame(
                {
                    "lin_alt_t_w": weighted_load_temp(obd, "temp_c"),
                    "lin_alt_td_w": weighted_load_temp(obd, "dewpoint_c"),
                }
            )
            out = m[["lin_alt_t_w", "lin_alt_td_w"]].astype(float) - seen
        if out is not None:
            out.index = _ct_hour(hours)
    memo[day] = out
    return out


def obs_bias(h: History, day: date, kind: str) -> pd.DataFrame | None:
    """Mean forecast error per Central hour (0-23) over days D-29..D-2; 0 where an
    hour/point has fewer than OBS_MIN_DAYS observed days."""
    errs = [
        e
        for k in range(2, OBS_WINDOW + 2)
        if (e := _day_errors(h, day - timedelta(days=k), kind)) is not None
    ]
    if not errs:
        return None
    g = pd.concat(errs).groupby(level=0)
    return g.mean().where(g.count() >= OBS_MIN_DAYS, 0.0).reindex(range(24)).fillna(0.0)


def correct_points(wx: pd.DataFrame, bias: pd.DataFrame) -> pd.DataFrame:
    """Subtract the per-hour bias from the OBS_VARS of each point that has one."""
    wx, hrs = wx.copy(), _ct_hour(wx.index)
    for c in bias.columns:
        if c[0] in OBS_VARS and c in wx.columns:
            wx[c] = wx[c].to_numpy(float) - bias[c].reindex(hrs).to_numpy(float)
    return wx


def day_frame(h: History, target: str, day: date) -> pd.DataFrame | None:
    """One row per hour of ``day``: features, the actual (``y``, NaN if not yet known),
    and ``cap`` for solar/wind. None if the day's weather run isn't stored."""
    picked = weather_for_day(h.weather, day)
    if picked is None:
        return None
    run, wx = picked
    hours = operating_day_hours(day)
    if OBS_CORRECT and target == "load" and (b := obs_bias(h, day, "hrrr")) is not None:
        wx = correct_points(wx, b)
    weights = {t: plant_weights(h.plants, t, day) for t in ("wind", "solar")}
    if target == "wind" and USE_WIND_REGIONS and not h.plants.empty:
        reg = wind_region_of(h.plants["lat"], h.plants["lon"])
        for r in np.unique(reg):
            weights[f"wind_{r}"] = plant_weights(h.plants[reg == r], "wind", day)
    f = pd.concat([calendar_features(hours), weather_features(wx, weights)], axis=1)
    f["sun_elev"] = sun_elevation(hours)
    if USE_RECENCY and target == "load":
        hf = heat_features(h.weather, run, hours)
        f["rec_tprev24"] = hf["t_prev24"]
        f["rec_tmaxprev24"] = recent_max(h.weather, run, hours)
    if USE_HEAT and target == "load":
        f = pd.concat([f, heat_features(h.weather, run, hours)], axis=1)
    if USE_FEELS and target == "load":
        f = pd.concat([f, feels_frame(wx)], axis=1)
        f["hi_prev2d"] = feels_buildup(h, day, hours)
    if USE_THERMAL and target == "load":
        f = pd.concat([f, thermal_features(h.weather, run, hours)], axis=1)
    if target == "load" and not h.wind10.empty:
        f = pd.concat([f, wind10_features(h.wind10, run, hours)], axis=1)
        if "ws10_load" in f and "hdh" in f:
            f["chill10"] = f["hdh"] * f["ws10_load"]
    if ALT_LINEAR and target == "load":
        from model import altweather

        if ALT_LINEAR == "mos":
            f = pd.concat([f, altweather.mos_frame(h.mos, day, hours)], axis=1)
            if OBS_CORRECT == "both" and (b := obs_bias(h, day, "mos")) is not None:
                hrs = _ct_hour(hours)
                for col, var in (("lin_alt_t_w", "temp_c"), ("lin_alt_td_w", "dewpoint_c")):
                    if var in OBS_VARS:
                        f[col] = f[col].to_numpy(float) - b[col].reindex(hrs).to_numpy(float)
        elif ALT_LINEAR == "multi":  # backtest only: MOS + Open-Meteo models (cache)
            alt = altweather.multi_frame(h.mos, altweather.om_table(), day, hours)
            f = pd.concat([f, alt], axis=1)
        else:
            f = pd.concat([f, altweather.ercot_frame(altweather.ercot_table(), day, hours)], axis=1)
    if LINEAR_NBM_GRID and target == "load":  # hourly NBM grid for the linear models only
        g = grid_features(h.nbm_grid, day, hours, weights, "g_")
        f["lin_g_t_w"], f["lin_g_td_w"] = g["g_t_w"], g["g_td_w"]
    if USE_NBM_GRID and target in NBM_GRID_TARGETS:
        f = pd.concat([f, grid_features(h.nbm_grid, day, hours, weights, "g_")], axis=1)
    if USE_ECMWF and target in ECMWF_TARGETS:
        f = pd.concat([f, grid_features(h.ecmwf, day, hours, weights, "e_")], axis=1)
    if USE_NBM and target == "load":
        f = pd.concat([f, nbm_features(h.nbm, day, hours)], axis=1)
    y = actual_series(h, target)
    f["y"] = y.reindex(hours).to_numpy()
    if target == "load":
        lvl = load_level(h.load, day) if LOAD_LEVEL else None
        if LOAD_LEVEL and lvl is None:
            return None
        f["cap"] = lvl if lvl is not None else np.nan
        g = growth_level(h.load, day) if GROWTH_LEVEL else None
        f["lvl365"] = g if g is not None else np.nan
    else:
        cap = capacity(h.renew[target]["hsl_mw"], day)
        if cap is None:
            return None
        f["cap"] = cap
    f["day"] = day
    f["weather_run"] = run
    return f


def load_lag(y: pd.Series, frame: pd.DataFrame, lag: int) -> np.ndarray:
    """``y`` ``lag`` hours before each row, blanked where that hour falls on D-1 or
    later: settled load for D-1 is only published the morning after issue time. A
    fixed 48 h can reach into D-1 next to a 25-hour (fall-back) day."""
    idx = frame.index
    vals = y.reindex(idx - pd.Timedelta(hours=lag)).to_numpy(dtype=float)
    days = pd.Index(idx.tz_convert(CT).date)  # each hour's operating day
    starts = {d: operating_day_hours(d - timedelta(days=1))[0] for d in set(days)}
    d1_start = pd.DatetimeIndex([starts[d] for d in days])
    late = (idx - pd.Timedelta(hours=lag)) >= d1_start
    vals[np.asarray(late)] = np.nan
    return vals


# Load experiment: a lag that lands on a holiday reads the same hour one week earlier
# instead (holiday-low load would otherwise look like a normal day). Set by the backtest.
CLEAN_HOLIDAY_LAGS = False


def holiday_safe_lag(y: pd.Series, frame: pd.DataFrame, lag: int) -> np.ndarray:
    """load_lag, but where the lagged hour's Central day is a holiday, the value from
    one more week back (NaN if that is a holiday too). Never reaches past D-2."""
    vals = load_lag(y, frame, lag)
    src = (frame.index - pd.Timedelta(hours=lag)).tz_convert(CT).date
    hol = np.array([d in _TX_HOLIDAYS for d in src])
    if hol.any():
        back = load_lag(y, frame, lag + 168)
        src2 = (frame.index - pd.Timedelta(hours=lag + 168)).tz_convert(CT).date
        hol2 = np.array([d in _TX_HOLIDAYS for d in src2])
        vals = np.where(hol, np.where(hol2, np.nan, back), vals)
    return vals


def add_lags(frame: pd.DataFrame, h: History, target: str, drivers: list[str]) -> pd.DataFrame:
    """Same-hour values 2 and 7 days earlier, all known before issue time.

    D-2 ends at midnight before D-1, ten hours before the 10:00 issue time. The
    D-7 drivers come from the forecast frame built for D-7 (a forecast, never obs).
    For solar/wind the lags are capacity factors on today's capacity.
    """
    y = actual_series(h, target)
    idx = frame.index
    # Lags in the target's learned units: capacity factor, or load over its level.
    scale = frame["cap"].fillna(1.0)
    for lag in (48, 168):
        if target == "load":
            lagged = holiday_safe_lag if CLEAN_HOLIDAY_LAGS else load_lag
            frame[f"y_lag{lag}"] = lagged(y, frame, lag) / scale
        else:  # solar/wind hourly actuals post within the hour, long before issue
            frame[f"y_lag{lag}"] = y.reindex(idx - pd.Timedelta(hours=lag)).to_numpy() / scale
    for d in drivers:
        frame[f"{d}_lag168"] = frame[d].reindex(idx - pd.Timedelta(hours=168)).to_numpy()
    return frame


# Issue-time features for solar and wind: the morning of D-1, up to MORNING_END_HOUR
# Central. ERCOT posts hourly actuals within minutes; ending at 08:00 leaves a two-hour
# margin before the 10:00 issue time. Load has no equivalent (settled hourly load is
# published the next day). Off: the full-year backtest found it made solar and wind
# slightly worse (docs/BACKTEST.md). Kept switchable for later experiments.
USE_MORNING = False
MORNING_END_HOUR = 8


def morning_window(day: date) -> pd.DatetimeIndex:
    """UTC hour starts on D-1 from local midnight up to (not including) MORNING_END_HOUR."""
    prev = operating_day_hours(day - timedelta(days=1))
    local = prev.tz_convert(CT)
    return prev[local.hour < MORNING_END_HOUR]


def add_morning(frame: pd.DataFrame, h: History, target: str) -> pd.DataFrame:
    """Mean and last-hour capacity factor on the morning of D-1, known at issue time."""
    if target == "load" or not USE_MORNING:
        return frame
    y = actual_series(h, target)
    mean, last = {}, {}
    for d, g in frame.groupby("day"):
        w = morning_window(d)
        v = y.reindex(w)
        cap = g["cap"].iloc[0]
        mean[d] = v.mean() / cap if v.notna().any() else np.nan
        last[d] = v.iloc[-1] / cap if len(v) and pd.notna(v.iloc[-1]) else np.nan
    frame["y_morn_mean"] = frame["day"].map(mean)
    frame["y_morn_last"] = frame["day"].map(last)
    return frame


def add_4cp(frame: pd.DataFrame, h: History) -> pd.DataFrame:
    """4CP-expectation inputs for load (used with train.LOAD_FEATS "4cp").

    In June-September large users cut load at the expected monthly peak (4CP). Known at
    issue: D's forecast daily max temperature, how it compares with the hottest
    forecast earlier in the month (forecasts issued before, never observations), and
    the month's highest settled load through D-2 relative to the load level."""
    if "t_w" not in frame or "day" not in frame:
        return frame
    tmax = frame.groupby("day")["t_w"].max()
    days = sorted(tmax.index)
    y = h.load
    gap, peak = {}, {}
    for d in days:
        earlier = [tmax[x] for x in days if x.month == d.month and x.year == d.year and x < d]
        gap[d] = tmax[d] - max(earlier) if earlier else np.nan
        a = operating_day_hours(date(d.year, d.month, 1))[0]
        b = operating_day_hours(d - timedelta(days=1))[0]  # D-1 settles after issue
        v = y[(y.index >= a) & (y.index < b)] if len(y) else y
        peak[d] = float(v.max()) if len(v) else np.nan
    frame["cp_tmax"] = frame["day"].map(tmax)
    frame["cp_tmax_gap"] = frame["day"].map(gap)
    level = frame["cap"].fillna(1.0) if "cap" in frame else 1.0
    frame["cp_mtd_peak"] = frame["day"].map(peak) / level
    summer = frame["day"].map(lambda d: 6 <= d.month <= 9)
    frame["cp_season"] = (summer & (frame["dow"] < 5) & (frame["holiday"] == 0)).astype(float)
    return frame


def build(h: History, target: str, days: list[date], drivers: list[str]) -> pd.DataFrame:
    """Feature rows for ``days`` (plus a week of warm-up so D-7 drivers exist)."""
    if not days:
        return pd.DataFrame()
    warm = [days[0] - timedelta(days=k) for k in range(7, 0, -1)]
    frames = [f for d in warm + days if (f := day_frame(h, target, d)) is not None]
    if not frames:
        return pd.DataFrame()
    frame = add_morning(add_lags(pd.concat(frames), h, target, drivers), h, target)
    if target == "load":
        frame = add_4cp(frame, h)
    return frame[frame["day"].isin(set(days))]
