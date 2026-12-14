"""History the model needs, loaded once from Postgres. Everything is UTC."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

import pandas as pd
from sqlalchemy import Engine, text

from pipeline import archive
from pipeline.config import issue_time, operating_day_hours
from pipeline.weather import HRRR_AVAILABLE_AFTER

WEATHER_VARS = ("temp_c", "dewpoint_c", "wind_speed_80m", "wind_dir_80m", "ghi_wm2", "cloud_pct")
WARMUP_DAYS = 40  # lags look back 7 days, solar/wind capacity 30 days
LOAD_EXTRA_DAYS = 0  # extra hourly-load history (features.GROWTH_LEVEL needs ~370)


@dataclass
class History:
    load: pd.Series  # hourly actual system load (MW), UTC hour start
    renew: dict[str, pd.DataFrame]  # target -> actual_mw, hsl_mw by UTC hour
    weather: pd.DataFrame  # HRRR rows: run_time, point, valid_time, WEATHER_VARS
    ercot: pd.DataFrame  # ERCOT day-ahead snapshots: operating_day, target, interval_start, mw
    plants: pd.DataFrame = field(default_factory=pd.DataFrame)  # EIA-860M wind/solar generators
    zone_load: pd.DataFrame = field(default_factory=pd.DataFrame)  # hourly MW, one column per zone
    nbm: pd.DataFrame = field(default_factory=pd.DataFrame)  # NBM station rows (pipeline.nbm)
    wind_region: pd.DataFrame = field(default_factory=pd.DataFrame)  # region, actual_mw, hsl_mw
    nbm_grid: pd.DataFrame = field(default_factory=pd.DataFrame)  # like weather, source nbmgrid
    ecmwf: pd.DataFrame = field(default_factory=pd.DataFrame)  # like weather, source ECMWF_SOURCE
    wind10: pd.DataFrame = field(default_factory=pd.DataFrame)  # HRRR 10 m wind (pipeline.wind10)
    mos: pd.DataFrame = field(default_factory=pd.DataFrame)  # GFS MOS rows (pipeline.mos)
    # airport observations (station, obs_time, temp_c, dewpoint_c), for forecast-bias
    # correction only (features.OBS_CORRECT; the warm-up covers its 28-day window)
    obs: pd.DataFrame = field(default_factory=pd.DataFrame)
    cache: dict = field(default_factory=dict, repr=False, compare=False)  # per-History memo


def _q(engine: Engine, sql: str, **params) -> pd.DataFrame:
    with engine.connect() as conn:
        return pd.read_sql(text(sql), conn, params=params)


def _utc(df: pd.DataFrame, *cols: str) -> pd.DataFrame:
    for c in cols:
        df[c] = pd.to_datetime(df[c], utc=True)
    return df


# Experimental weather sources, loaded only when a backtest switch asks for them
# (they're large; the live issue on the small server must not pull them).
# subset of {"nbmgrid", "ecmwf_om", "ecmwf"}; v3 uses ecmwf (wind), v6 nbmgrid (solar)
LOAD_WIND10 = False  # set by the backtest's --load-feats wind10
EXTRA_SOURCES: set[str] = {"ecmwf", "nbmgrid"}
# which ECMWF copy fills History.ecmwf: "ecmwf_om" (Open-Meteo screen) or "ecmwf" (open data)
ECMWF_SOURCE = "ecmwf"


def _extra(engine: Engine, source: str, a, b) -> pd.DataFrame:
    cols = ["run_time", "point", "valid_time", *WEATHER_VARS]
    if source not in EXTRA_SOURCES:
        return pd.DataFrame(columns=cols)
    df = archive.read(engine, "weather_forecast", a, b, "source = :source", source=source)
    return _utc(df.reindex(columns=cols), "run_time", "valid_time")


def load_history(engine: Engine, start: date, end: date) -> History:
    """Everything needed to build features for operating days [start, end)."""
    a = operating_day_hours(start - timedelta(days=WARMUP_DAYS))[0]
    b = operating_day_hours(end)[0]
    load = _utc(
        _q(
            engine,
            "SELECT interval_start, load_mw FROM ercot_load "
            "WHERE resolution_min = 60 AND interval_start >= :a AND interval_start < :b",
            a=a - timedelta(days=LOAD_EXTRA_DAYS),
            b=b,
        ),
        "interval_start",
    )
    renew_df = _utc(
        _q(
            engine,
            "SELECT target, interval_start, actual_mw, hsl_mw FROM ercot_renewables "
            "WHERE interval_start >= :a AND interval_start < :b",
            a=a,
            b=b,
        ),
        "interval_start",
    )
    # HRRR history lives partly in the bucket archive, partly in Postgres
    weather = archive.read(engine, "weather_forecast", a, b, "source = :source", source="hrrr")
    weather = _utc(
        weather.reindex(columns=["run_time", "point", "valid_time", *WEATHER_VARS]),
        "run_time",
        "valid_time",
    )
    nbm_grid = _extra(engine, "nbmgrid", a, b)
    wind10 = pd.DataFrame()
    if LOAD_WIND10:
        wind10 = _utc(archive.read(engine, "weather_wind10", a, b), "run_time", "valid_time")
    ecmwf = _extra(engine, ECMWF_SOURCE, a, b)
    mos = archive.read(engine, "weather_forecast", a, b, "source = :source", source="gfsmos")
    mos = _utc(
        mos.reindex(columns=["run_time", "point", "valid_time", "temp_c", "dewpoint_c"]),
        "run_time",
        "valid_time",
    )
    obs = _utc(
        archive.read(engine, "weather_obs", a, b).reindex(
            columns=["station", "obs_time", "temp_c", "dewpoint_c"]
        ),
        "obs_time",
    )
    nbm = archive.read(engine, "weather_forecast", a, b, "source = :source", source="nbm")
    nbm = _utc(
        nbm.reindex(
            columns=["run_time", "point", "valid_time", "temp_c", "dewpoint_c", "cloud_pct"]
        ),
        "run_time",
        "valid_time",
    )
    wind_region = _utc(
        _q(
            engine,
            "SELECT interval_start, region, actual_mw, hsl_mw FROM ercot_wind_region "
            "WHERE interval_start >= :a AND interval_start < :b",
            a=a,
            b=b,
        ),
        "interval_start",
    )
    ercot = _utc(
        _q(
            engine,
            "SELECT operating_day, target, interval_start, forecast_mw AS mw "
            "FROM ercot_forecast_snapshot WHERE operating_day >= :s AND operating_day < :e",
            s=start,
            e=end,
        ),
        "interval_start",
    )
    plants = _q(
        engine,
        "SELECT target, capacity_mw, lat, lon, online_month, retired_month FROM eia_generator",
    )
    zl = _utc(
        _q(
            engine,
            "SELECT interval_start, zone, load_mw FROM ercot_load_zone "
            "WHERE interval_start >= :a AND interval_start < :b",
            a=a,
            b=b,
        ),
        "interval_start",
    )
    zone_load = (
        zl.pivot_table(index="interval_start", columns="zone", values="load_mw").sort_index()
        if not zl.empty
        else pd.DataFrame()
    )
    return History(
        plants=plants,
        load=load.set_index("interval_start")["load_mw"].sort_index(),
        renew={
            t: g.set_index("interval_start")[["actual_mw", "hsl_mw"]].sort_index()
            for t, g in renew_df.groupby("target")
        },
        weather=weather,
        ercot=ercot,
        zone_load=zone_load,
        nbm=nbm,
        wind_region=wind_region,
        nbm_grid=nbm_grid,
        ecmwf=ecmwf,
        wind10=wind10,
        mos=mos,
        obs=obs,
    )


def weather_for_day(
    weather: pd.DataFrame, day: date, available_after: timedelta = HRRR_AVAILABLE_AFTER
) -> tuple[pd.Timestamp, pd.DataFrame] | None:
    """The HRRR run a live forecast for ``day`` could have used, pivoted to
    index = UTC hour, columns = (variable, point).

    That is the newest run posted before issue time (run time + 2h30) that covers
    every hour of the day. None if no such run is stored.
    """
    hours = operating_day_hours(day)
    cutoff = pd.Timestamp(issue_time(day)) - available_after
    w = weather[(weather["run_time"] <= cutoff) & weather["valid_time"].isin(hours)]
    if w.empty:
        return None
    coverage = w.groupby("run_time")["valid_time"].nunique()
    full = coverage[coverage == len(hours)]
    if full.empty:
        return None
    run = full.index.max()
    sel = w[w["run_time"] == run]
    piv = sel.pivot_table(
        index="valid_time", columns="point", values=list(WEATHER_VARS), dropna=False
    )
    # keep every (variable, point) even when a source left one entirely empty
    full = pd.MultiIndex.from_product([list(WEATHER_VARS), sorted(sel["point"].unique())])
    return run, piv.reindex(index=hours, columns=full)
