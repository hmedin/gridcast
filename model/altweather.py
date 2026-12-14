"""Other temperature forecasts for load, BACKTEST ONLY (read from the local cache).

- ``mos``: NWS GFS MOS station guidance (Iowa State archive, data/cache/mos), the 06Z
  run of D-1 (posted about 5 AM CT, before the 10:00 issue), 3-hourly, interpolated to
  hourly at the airports behind each load point.
- ``ercot``: ERCOT's own weather-zone temperature forecast (Grid Status,
  data/cache/gs_ercot_temp.parquet), the posting before each day's issue time.
  ERCOT's forecast is the benchmark's own input, so this is an experiment to measure
  how much of ERCOT's edge is its weather; it must never feed the live model.

Both give a load-zone-weighted temperature (and dewpoint for MOS) per hour.
"""

from __future__ import annotations

import os
from datetime import date
from functools import lru_cache

import numpy as np
import pandas as pd

from model.features import LOAD_ZONE_WEIGHTS, weighted_load_temp
from pipeline import mos

ERCOT_FILE = "data/cache/gs_ercot_temp.parquet"
ERCOT_ZONE = {
    "coast": "COAST", "east": "EAST", "far_west": "FAR_WEST", "north": "NORTH",
    "north_central": "NORTH_C", "south_central": "SOUTH_C", "southern": "SOUTHERN",
    "west": "WEST",
}  # fmt: skip


def f_to_c(x):
    return (np.asarray(x, float) - 32.0) * 5.0 / 9.0


def mos_frame(table: pd.DataFrame, day: date, hours: pd.DatetimeIndex) -> pd.DataFrame:
    """Hourly lin_alt_t_w / lin_alt_td_w for ``day`` from the 06Z MOS run of D-1.
    ``table``: rows of source gfsmos (run_time, point, valid_time, temp_c, dewpoint_c)."""
    out = pd.DataFrame(index=hours, columns=["lin_alt_t_w", "lin_alt_td_w"], dtype=float)
    if table is None or table.empty:
        return out
    r = table[table["run_time"] == pd.Timestamp(mos.run_for(day))]
    if r.empty:
        return out
    span = pd.date_range(
        hours[0] - pd.Timedelta(hours=3), hours[-1] + pd.Timedelta(hours=3), freq="h"
    )
    cols = {}
    for pt, s in r.groupby("point"):
        s = s.set_index("valid_time").sort_index()
        for var in ("temp_c", "dewpoint_c"):
            v = (
                s[var]
                .astype(float)
                .reindex(s.index.union(span))
                .interpolate(method="time", limit=3)
            )
            cols[(var, pt)] = v.reindex(hours)
    wx = pd.DataFrame(cols)
    out["run_gfsmos"] = pd.Timestamp(mos.run_for(day))  # recorded in the forecast's weather_run
    out["lin_alt_t_w"] = weighted_load_temp(wx, "temp_c")
    out["lin_alt_td_w"] = weighted_load_temp(wx, "dewpoint_c")
    return out


@lru_cache(maxsize=1)
def ercot_table() -> pd.DataFrame:
    if not os.path.exists(ERCOT_FILE):
        return pd.DataFrame()
    d = pd.read_parquet(ERCOT_FILE)
    d["valid_time"] = pd.to_datetime(d["interval_start_utc"], utc=True)
    d["day"] = pd.to_datetime(d["day"]).dt.date
    return d


def ercot_frame(table: pd.DataFrame, day: date, hours: pd.DatetimeIndex) -> pd.DataFrame:
    """ERCOT's pre-issue zone temperatures for ``day`` (C): lin_alt_t_w (zone-weighted)
    and, for the tree models, ercot_t_w, ercot_cdh, ercot_hdh and one column per zone.
    The fetch kept only the newest posting before each day's issue time."""
    cols = ["lin_alt_t_w", "lin_alt_td_w", "ercot_t_w", "ercot_cdh", "ercot_hdh"]
    zcols = [f"ercot_t_{z.lower()}" for z in ERCOT_ZONE.values()]
    out = pd.DataFrame(index=hours, columns=cols + zcols, dtype=float)
    if table.empty:
        return out
    r = table[table["day"] == day].set_index("valid_time").reindex(hours)
    tw, wsum = pd.Series(0.0, index=hours), 0.0
    for src, zone in ERCOT_ZONE.items():
        if src not in r:
            continue
        t = pd.Series(f_to_c(r[src]), index=hours)
        out[f"ercot_t_{zone.lower()}"] = t
        tw = tw + LOAD_ZONE_WEIGHTS[zone] * t
        wsum += LOAD_ZONE_WEIGHTS[zone]
    if wsum:
        tw = tw / wsum
        out["lin_alt_t_w"] = out["ercot_t_w"] = tw
        out["ercot_cdh"] = np.maximum(tw - 18.3, 0.0)
        out["ercot_hdh"] = np.maximum(18.3 - tw, 0.0)
    return out


OM_FILE = "data/cache/om_prev2.parquet"


@lru_cache(maxsize=1)
def om_table() -> pd.DataFrame:
    """Open-Meteo previous-runs forecasts, 2 days old (always issued before our issue
    time), at the load points; one row per model, point and valid hour. Backtest only."""
    if not os.path.exists(OM_FILE):
        return pd.DataFrame()
    return pd.read_parquet(OM_FILE)


def om_weighted(table: pd.DataFrame, hours: pd.DatetimeIndex) -> pd.DataFrame:
    """Load-weighted temperature and dewpoint per Open-Meteo model for ``hours``."""
    r = table[table["valid_time"].isin(hours)]
    out = {}
    for model, g in r.groupby("model"):
        wx = g.pivot_table(index="valid_time", columns="point", values=["temp_c", "dewpoint_c"])
        for var, key in (("temp_c", "t"), ("dewpoint_c", "td")):
            if var in wx.columns.get_level_values(0):  # a model can lack a variable some days
                out[(model, key)] = weighted_load_temp(wx, var).reindex(hours)
    return pd.DataFrame(out, index=hours)


def multi_frame(mos_rows: pd.DataFrame, om: pd.DataFrame, day: date, hours) -> pd.DataFrame:
    """lin_alt_t_w / lin_alt_td_w = mean of MOS and every Open-Meteo model available."""
    m = mos_frame(mos_rows, day, hours)
    o = om_weighted(om, hours) if not om.empty else pd.DataFrame(index=hours)
    t = pd.concat([m["lin_alt_t_w"]] + [o[c] for c in o.columns if c[1] == "t"], axis=1)
    td = pd.concat([m["lin_alt_td_w"]] + [o[c] for c in o.columns if c[1] == "td"], axis=1)
    return pd.DataFrame(
        {"lin_alt_t_w": t.mean(axis=1), "lin_alt_td_w": td.mean(axis=1)}, index=hours
    )
