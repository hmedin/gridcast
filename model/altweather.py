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
