"""Weather: NOAA HRRR forecasts (model inputs) and NWS forecasts/observations.

HRRR archives every past run, so training and backtests use exactly the kind of
forecast the live model sees. NWS forecasts are a fallback input; NWS observations
are for labels and analysis only.
"""

from __future__ import annotations

import json
import logging
import math
import re
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import requests

from pipeline.config import DATA_DIR, POINTS, UTC, Point, issue_time, operating_day_hours
from pipeline.schema import require

log = logging.getLogger("gridcast")
Row = dict[str, Any]

# --- HRRR ------------------------------------------------------------------

HRRR_EXTENDED_RUNS = (0, 6, 12, 18)  # these runs go out 48 hours
HRRR_MAX_FXX = 48
HRRR_SEARCH = ":(TMP|DPT):2 m above|:(UGRD|VGRD):80 m above|:DSWRF:surface|:TCDC:entire atmosphere"
HRRR_DIR = DATA_DIR / "cache" / "hrrr"

# HRRR's Lambert conformal grid: winds are grid-relative and must be rotated.
HRRR_LOV = -97.5  # orientation longitude
HRRR_CONE = math.sin(math.radians(38.5))  # true latitude 38.5N


def fxx_for_hours(run_time: datetime, hours: pd.DatetimeIndex) -> list[int] | None:
    """Forecast hours of ``run_time`` that cover ``hours``, or None if the run can't."""
    run = pd.Timestamp(run_time).tz_convert("UTC")
    fxx = [int((h - run) / pd.Timedelta(hours=1)) for h in hours]
    if min(fxx) < 0 or max(fxx) > HRRR_MAX_FXX:
        return None
    return fxx


def latest_extended_runs(now_utc: datetime, lookback_h: int = 24) -> list[datetime]:
    """Extended-run start times in the last ``lookback_h`` hours, newest first."""
    t = pd.Timestamp(now_utc).tz_convert("UTC").floor("h")
    out = []
    for back in range(lookback_h + 1):
        c = t - pd.Timedelta(hours=back)
        if c.hour in HRRR_EXTENDED_RUNS:
            out.append(c.to_pydatetime())
    return out


# An extended run is fully posted roughly 1h45m after it starts; allow 2h30m.
HRRR_AVAILABLE_AFTER = pd.Timedelta(hours=2, minutes=30)


def hrrr_run_for_issue(day: date) -> datetime:
    """The HRRR run a live forecast for ``day`` would have used: the newest extended run
    that was fully posted by issue time and covers the whole operating day.

    Normally the 12Z run on D-1 (posted by ~14:30Z, before the 15Z/16Z issue time).
    Backfill uses this so training sees the same kind of forecast as live runs.
    """
    hours = operating_day_hours(day)
    cutoff = pd.Timestamp(issue_time(day))
    for run in latest_extended_runs(cutoff.to_pydatetime(), lookback_h=36):
        if pd.Timestamp(run) + HRRR_AVAILABLE_AFTER <= cutoff and fxx_for_hours(run, hours):
            return run
    raise ValueError(f"no HRRR extended run covers {day}")


def rotate_to_earth(u: np.ndarray, v: np.ndarray, lon: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Rotate grid-relative HRRR winds to earth-relative (east, north) components."""
    angle = np.radians(HRRR_CONE * (np.asarray(lon) - HRRR_LOV))
    cos, sin = np.cos(angle), np.sin(angle)
    return cos * u + sin * v, -sin * u + cos * v


def wind_speed_dir(u: np.ndarray, v: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Speed (same units) and meteorological direction (degrees the wind blows FROM)."""
    speed = np.hypot(u, v)
    direction = (270.0 - np.degrees(np.arctan2(v, u))) % 360.0
    return speed, direction


def nearest_indices(lat2d: np.ndarray, lon2d: np.ndarray, points: Sequence[Point]) -> list[tuple]:
    """Index of the nearest grid cell to each point (good enough at 3 km spacing)."""
    lon2d = np.where(lon2d > 180, lon2d - 360, lon2d)
    out = []
    for p in points:
        d2 = (lat2d - p.lat) ** 2 + ((lon2d - p.lon) * math.cos(math.radians(p.lat))) ** 2
        out.append(np.unravel_index(np.argmin(d2), d2.shape))
    return out


# Nearest-cell indices per point set; the HRRR grid never changes, so compute once.
_INDEX_CACHE: dict[tuple[str, ...], list[tuple]] = {}


def _field_by_shortname(datasets: list) -> dict[str, Any]:
    fields = {}
    for ds in datasets:
        for name, da in ds.data_vars.items():
            fields[da.attrs.get("GRIB_shortName", name)] = da
    return fields


def _herbie(run_time: datetime, fxx: int):
    from herbie import Herbie

    run_naive = pd.Timestamp(run_time).tz_convert("UTC").tz_localize(None)
    return Herbie(run_naive, model="hrrr", product="sfc", fxx=fxx, save_dir=HRRR_DIR, verbose=False)


def hrrr_available(run_time: datetime, fxx: int) -> bool:
    """Whether forecast hour ``fxx`` of ``run_time`` has been posted."""
    try:
        return _herbie(run_time, fxx).grib is not None
    except Exception:  # noqa: BLE001 - Herbie raises when nothing is found
        return False


def hrrr_rows_for_fxx(run_time: datetime, fxx: int, points: Sequence[Point] = POINTS) -> list[Row]:
    """Download one HRRR forecast hour (6 fields only) and extract values at ``points``."""
    h = _herbie(run_time, fxx)
    if h.grib is None:
        raise FileNotFoundError(f"HRRR {run_time:%Y-%m-%d %HZ} f{fxx:02d} not available")
    ds = h.xarray(HRRR_SEARCH, remove_grib=True)
    datasets = ds if isinstance(ds, list) else [ds]
    f = _field_by_shortname(datasets)
    require(f, ["u", "v", "2t", "2d", "tcc"], "HRRR fields")
    if "dswrf" not in f and "sdswrf" not in f:
        require(f, ["dswrf"], "HRRR fields")

    key = tuple(p.name for p in points)
    if key not in _INDEX_CACHE:
        any_da = next(iter(f.values()))
        _INDEX_CACHE[key] = nearest_indices(any_da.latitude.values, any_da.longitude.values, points)
    idx = _INDEX_CACHE[key]
    lons = np.array([p.lon for p in points])

    def at(name: str) -> np.ndarray:
        vals = f[name].values
        return np.array([vals[i] for i in idx], dtype=float)

    u, v = rotate_to_earth(at("u"), at("v"), lons)
    speed, direction = wind_speed_dir(u, v)
    ghi = at("dswrf") if "dswrf" in f else at("sdswrf")
    valid = pd.Timestamp(run_time).tz_convert("UTC") + pd.Timedelta(hours=fxx)
    temp, dew, cloud = at("2t") - 273.15, at("2d") - 273.15, at("tcc")

    return [
        {
            "source": "hrrr",
            "run_time": pd.Timestamp(run_time).tz_convert("UTC").to_pydatetime(),
            "point": p.name,
            "valid_time": valid.to_pydatetime(),
            "temp_c": _f(temp[i]),
            "dewpoint_c": _f(dew[i]),
            "wind_speed_80m": _f(speed[i]),
            "wind_dir_80m": _f(direction[i]),
            "ghi_wm2": _f(ghi[i]),
            "cloud_pct": _f(cloud[i]),
        }
        for i, p in enumerate(points)
    ]


def _f(x: float) -> float | None:
    return None if x is None or not np.isfinite(x) else float(x)


# --- NWS -------------------------------------------------------------------

NWS = "https://api.weather.gov"
NWS_HEADERS = {
    "User-Agent": "gridcast/0.1 (ERCOT forecasting research)",
    "Accept": "application/geo+json",
}
NWS_HORIZON_H = 48
NWS_POINTS_CACHE = DATA_DIR / "cache" / "nws_points.json"
_DURATION = re.compile(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?)?")


def parse_valid_time(valid_time: str) -> tuple[pd.Timestamp, int]:
    """'2026-12-12T15:00:00+00:00/PT2H' -> (start in UTC, number of hours)."""
    start_s, dur = valid_time.split("/")
    m = _DURATION.fullmatch(dur)
    if not m:
        raise ValueError(f"unexpected NWS duration {dur!r}")
    hours = int(m.group(1) or 0) * 24 + int(m.group(2) or 0)
    return pd.Timestamp(start_s).tz_convert("UTC"), max(hours, 1)


def expand_series(values: list[dict]) -> dict[pd.Timestamp, float]:
    """Expand NWS interval values into one value per UTC hour."""
    out: dict[pd.Timestamp, float] = {}
    for item in values:
        if item.get("value") is None:
            continue
        start, n = parse_valid_time(item["validTime"])
        for k in range(n):
            out[start + pd.Timedelta(hours=k)] = float(item["value"])
    return out


def nws_grid_rows(point: Point, grid: dict, now_utc: datetime) -> list[Row]:
    """Rows for one NWS gridpoint forecast, limited to the next 48 hours."""
    props = grid["properties"]
    run_time = pd.Timestamp(props["updateTime"]).tz_convert("UTC")
    temp = expand_series(props["temperature"]["values"])
    dew = expand_series(props["dewpoint"]["values"])
    sky = expand_series(props["skyCover"]["values"])
    start = pd.Timestamp(now_utc).tz_convert("UTC").floor("h")
    end = start + pd.Timedelta(hours=NWS_HORIZON_H)
    return [
        {
            "source": "nws",
            "run_time": run_time.to_pydatetime(),
            "point": point.name,
            "valid_time": t.to_pydatetime(),
            "temp_c": temp.get(t),
            "dewpoint_c": dew.get(t),
            "cloud_pct": sky.get(t),
        }
        for t in sorted(set(temp) | set(dew) | set(sky))
        if start <= t <= end
    ]


def nws_obs_rows(station: str, features: list[dict]) -> list[Row]:
    rows = []
    for f in features:
        p = f["properties"]
        wind_kmh = (p.get("windSpeed") or {}).get("value")
        rows.append(
            {
                "station": station,
                "obs_time": pd.Timestamp(p["timestamp"]).tz_convert("UTC").to_pydatetime(),
                "temp_c": (p.get("temperature") or {}).get("value"),
                "dewpoint_c": (p.get("dewpoint") or {}).get("value"),
                "wind_speed_ms": None if wind_kmh is None else wind_kmh / 3.6,
            }
        )
    return rows


def _get(url: str, params: dict | None = None) -> dict:
    r = requests.get(url, headers=NWS_HEADERS, params=params, timeout=30)
    r.raise_for_status()
    return r.json()


def nws_grid_url(point: Point, cache_path: Path = NWS_POINTS_CACHE) -> str:
    """The point's gridpoint URL; looked up once and cached on disk."""
    cache_ = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    if point.name not in cache_:
        props = _get(f"{NWS}/points/{point.lat:.4f},{point.lon:.4f}")["properties"]
        cache_[point.name] = props["forecastGridData"]
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cache_, indent=1))
    return cache_[point.name]


def fetch_nws_forecast(point: Point, now_utc: datetime) -> list[Row]:
    return nws_grid_rows(point, _get(nws_grid_url(point)), now_utc)


def fetch_nws_obs(station: str, now_utc: datetime, hours: int = 6) -> list[Row]:
    start = (now_utc - timedelta(hours=hours)).astimezone(UTC).isoformat()
    data = _get(f"{NWS}/stations/{station}/observations", params={"start": start})
    return nws_obs_rows(station, data["features"])
