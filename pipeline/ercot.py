"""ERCOT data via gridstatus: fetchers (network) and pure transforms (tested offline).

Every transform returns plain row dicts in UTC, ready for ``db.upsert.upsert``.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

import pandas as pd

from pipeline.config import fall_back_hours
from pipeline.schema import require

Row = dict[str, Any]

# Settlement points we keep: hubs and load zones only (never all nodes).
SPP_LOCATION_TYPES = ("Trading Hub", "Load Zone")

RENEWABLE_COLS = {
    "solar": {"forecast": "STPPF SYSTEM WIDE"},
    "wind": {"forecast": "STWPF SYSTEM WIDE"},
}


def _client():  # imported lazily so offline tests don't need network libs warmed up
    from gridstatus import Ercot

    return Ercot()


def _utc(s: pd.Series) -> pd.Series:
    return pd.to_datetime(s).dt.tz_convert("UTC")


def _ts(x: pd.Timestamp) -> pd.Timestamp:
    return x.to_pydatetime()


def snake(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


# --- Transforms ------------------------------------------------------------


def load_rows(df: pd.DataFrame, resolution_min: int, column: str = "Load") -> list[Row]:
    starts = _utc(df["Interval Start"])
    return [
        {"interval_start": _ts(t), "resolution_min": resolution_min, "load_mw": float(v)}
        for t, v in zip(starts, df[column], strict=True)
        if pd.notna(v)
    ]


# ERCOT weather-zone columns -> our zone codes (pipeline.config POINTS).
LOAD_ZONES = {
    "Coast": "COAST",
    "East": "EAST",
    "Far West": "FAR_WEST",
    "North": "NORTH",
    "North Central": "NORTH_C",
    "South Central": "SOUTH_C",
    "Southern": "SOUTHERN",
    "West": "WEST",
}


def load_zone_rows(df: pd.DataFrame) -> list[Row]:
    require(df.columns, ["Interval Start", *LOAD_ZONES], "ERCOT load by weather zone")
    starts = _utc(df["Interval Start"])
    return [
        {"interval_start": _ts(t), "zone": code, "load_mw": float(v)}
        for col, code in LOAD_ZONES.items()
        for t, v in zip(starts, df[col], strict=True)
        if pd.notna(v)
    ]


def fuel_mix_rows(df: pd.DataFrame) -> list[Row]:
    starts = _utc(df["Time"])
    fuels = [c for c in df.columns if c not in ("Time", "Interval Start", "Interval End")]
    rows = []
    for fuel in fuels:
        key = snake(fuel)
        for t, v in zip(starts, df[fuel], strict=True):
            if pd.notna(v):
                rows.append({"interval_start": _ts(t), "fuel": key, "mw": float(v)})
    return rows


def spp_rows(df: pd.DataFrame, market: str) -> list[Row]:
    df = df[df["Location Type"].astype(str).isin(SPP_LOCATION_TYPES)]
    starts = _utc(df["Interval Start"])
    ends = _utc(df["Interval End"])
    minutes = ((ends - starts).dt.total_seconds() // 60).astype(int)
    return [
        {
            "market": market,
            "location": str(loc),
            "interval_start": _ts(t),
            "interval_min": int(m),
            "price": float(p),
        }
        for loc, t, m, p in zip(df["Location"], starts, minutes, df["SPP"], strict=True)
        if pd.notna(p)
    ]


def renewables_rows(df: pd.DataFrame, target: str) -> tuple[list[Row], list[Row]]:
    """Split one ERCOT solar/wind posting into (actuals, forecasts still ahead).

    Actuals: hours with reported generation, with HSL for the curtailment estimate.
    Forecasts: ERCOT's STPPF/STWPF for hours that start after the posting time; these
    feed ``ercot_forecast_latest``.
    """
    fc_col = RENEWABLE_COLS[target]["forecast"]
    starts = _utc(df["Interval Start"])
    published = _utc(df["Publish Time"])
    # HSL and forecasts around the fall-back hour are unreliable at the source
    # (pipeline.config.fall_back_hours); actual generation is reported correctly
    odd = fall_back_hours(starts)
    hsl_col = df["HSL SYSTEM WIDE"].where(~odd)
    fc_vals = df[fc_col].where(~odd)
    actuals, forecasts = [], []
    for t, pub, gen, hsl, fc in zip(
        starts, published, df["GEN SYSTEM WIDE"], hsl_col, fc_vals, strict=True
    ):
        if pd.notna(gen):
            actuals.append(
                {
                    "target": target,
                    "interval_start": _ts(t),
                    "actual_mw": float(gen),
                    "hsl_mw": float(hsl) if pd.notna(hsl) else None,
                }
            )
        if pd.notna(fc) and t >= pub:
            forecasts.append(
                {
                    "target": target,
                    "interval_start": _ts(t),
                    "forecast_mw": float(fc),
                    "published_at": _ts(pub),
                }
            )
    return actuals, forecasts


def load_forecast_rows(df: pd.DataFrame) -> list[Row]:
    """ERCOT's system load forecast for hours that start after the posting time."""
    starts = _utc(df["Interval Start"])
    published = _utc(df["Publish Time"])
    return [
        {
            "target": "load",
            "interval_start": _ts(t),
            "forecast_mw": float(v),
            "published_at": _ts(pub),
        }
        for t, pub, v in zip(starts, published, df["System Total"], strict=True)
        if pd.notna(v) and t >= pub
    ]


# --- Fetchers --------------------------------------------------------------


def _num(v) -> float | None:
    return None if v is None or pd.isna(v) else float(v)


CONDITION_FIELDS = (
    "Current Frequency",
    "Current System Inertia",
    "Total System Capacity excluding Ancillary Services",
    "Actual System Demand",
)


def grid_conditions_row(monitor: pd.DataFrame, conditions: pd.DataFrame) -> list[Row]:
    """One row from ERCOT's capacity monitor (PRC) and system conditions snapshots.

    The two are published separately a few seconds apart; the row is stamped with the
    capacity monitor's time, floored to 5 minutes so re-pulls within a slot upsert."""
    if monitor.empty:
        return []
    m = monitor.iloc[-1]
    require(m.index, ["Time", "PRC"], "ERCOT capacity monitor")
    c = conditions.iloc[-1] if len(conditions) else pd.Series(dtype=object)
    if len(conditions):
        require(c.index, CONDITION_FIELDS, "ERCOT system conditions")
    t = pd.Timestamp(m["Time"]).tz_convert("UTC").floor("5min")
    return [
        {
            "interval_start": t.to_pydatetime(),
            "prc_mw": _num(m.get("PRC")),
            "frequency_hz": _num(c.get("Current Frequency")),
            "inertia_mw_s": _num(c.get("Current System Inertia")),
            "capacity_mw": _num(c.get("Total System Capacity excluding Ancillary Services")),
            "demand_mw": _num(c.get("Actual System Demand")),
        }
    ]


def supply_outlook_rows(capacity: pd.DataFrame, outages: pd.DataFrame) -> list[Row]:
    """Join ERCOT's hourly available-capacity forecast with its outage report, by hour.

    Hours present in only one report keep the other's fields as None; only hours that
    start at or after the capacity forecast's first hour are kept (the outage report
    also repeats the past day)."""
    cap = pd.DataFrame(
        {
            "interval_start": _utc(capacity["Interval Start"]),
            "available_capacity_mw": capacity["Available Capacity"].astype(float),
            "load_forecast_mw": capacity["Load Forecast"].astype(float),
            "published_at": _utc(capacity["Publish Time"]),
        }
    )
    out = pd.DataFrame(
        {
            "interval_start": _utc(outages["Interval Start"]),
            "outage_mw": outages["Total Resource MW"].astype(float),
            "outage_irr_mw": outages["Total IRR MW"].astype(float),
        }
    ).drop_duplicates("interval_start", keep="last")
    df = cap.merge(out, on="interval_start", how="left")
    rows = []
    for r in df.itertuples(index=False):
        rows.append(
            {
                "interval_start": _ts(r.interval_start),
                "available_capacity_mw": _num(r.available_capacity_mw),
                "load_forecast_mw": _num(r.load_forecast_mw),
                "outage_mw": _num(r.outage_mw),
                "outage_irr_mw": _num(r.outage_irr_mw),
                "published_at": _ts(r.published_at),
            }
        )
    return rows


def fetch_supply_outlook() -> list[Row]:
    e = _client()
    return supply_outlook_rows(
        e.get_available_seasonal_capacity_forecast("latest"),
        e.get_hourly_resource_outage_capacity("latest"),
    )


def fetch_grid_conditions() -> list[Row]:
    e = _client()
    return grid_conditions_row(
        e.get_system_as_capacity_monitor("latest"), e.get_real_time_system_conditions("latest")
    )


def fetch_load_5min(day: date | str = "today") -> list[Row]:
    return load_rows(_client().get_load(day), resolution_min=5)


def fetch_load_hourly(day: date | str) -> list[Row]:
    """ERCOT's hourly actual system load (by weather zone report); used for grading."""
    return fetch_load_hourly_both(day)[0]


def fetch_load_hourly_both(day: date | str) -> tuple[list[Row], list[Row]]:
    """(system total rows, per-zone rows) from one download of the hourly load report."""
    df = _client().get_load_by_weather_zone(day)
    return load_rows(df, resolution_min=60, column="System Total"), load_zone_rows(df)


def fetch_fuel_mix(day: date | str = "today") -> list[Row]:
    return fuel_mix_rows(_client().get_fuel_mix(day))


def fetch_spp(
    day: date | str | pd.Timestamp, market: str, end: pd.Timestamp | None = None
) -> list[Row]:
    """market: 'RT' (15-min real-time) or 'DA' (day-ahead hourly).

    Pass ``end`` with a timestamp ``day`` to fetch only that window (fast: real-time
    prices are one file per 15 minutes, so a whole day is ~100 downloads).
    """
    gs_market = {"RT": "REAL_TIME_15_MIN", "DA": "DAY_AHEAD_HOURLY"}[market]
    c = _client()
    frames = [
        c.get_spp(date=day, end=end, market=gs_market, location_type=lt)
        for lt in SPP_LOCATION_TYPES
    ]
    return spp_rows(pd.concat(frames, ignore_index=True), market)


def fetch_renewables_latest(target: str) -> tuple[list[Row], list[Row]]:
    c = _client()
    fn = {
        "solar": c.get_solar_actual_and_forecast_hourly,
        "wind": c.get_wind_actual_and_forecast_hourly,
    }[target]
    return renewables_rows(fn("latest"), target)


def fetch_load_forecast_latest() -> list[Row]:
    return load_forecast_rows(_client().get_load_forecast("latest"))
