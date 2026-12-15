"""All dashboard data access, used by the FastAPI app in api/. Every function
returns a DataFrame; times are UTC unless a column says otherwise.
"""

from __future__ import annotations

from datetime import date

import pandas as pd
from sqlalchemy import Engine, text

from model.carbon import hourly_intensity
from model.metrics import mae, mape
from pipeline.config import operating_day_hours

CT = "America/Chicago"


def _df(engine: Engine, sql: str, **params) -> pd.DataFrame:
    with engine.connect() as conn:
        return pd.read_sql(text(sql), conn, params=params)


def freshness(engine: Engine) -> pd.DataFrame:
    """Last successful run and last failure per job."""
    return _df(
        engine,
        """
        SELECT job,
               max(finished_at) FILTER (WHERE status = 'ok') AS last_ok,
               max(finished_at) FILTER (WHERE status = 'failed') AS last_failed
        FROM job_run
        WHERE started_at > now() - interval '7 days'
        GROUP BY job
        """,
    )


def open_gaps(engine: Engine) -> int:
    return int(
        _df(
            engine,
            # Live jobs only: a backfill gap is a hole in old history, not a
            # problem with today's data.
            "SELECT count(*) AS n FROM job_gap WHERE resolved_at IS NULL "
            "AND job <> 'backfill' AND logged_at > now() - interval '2 days'",
        )["n"].iloc[0]
    )


def renewable_value_sql(basis: str) -> str:
    """Column expression per basis: delivered output, potential (max of output and
    HSL, before curtailment) or HSL alone (ERCOT's capacity limit, used for nMAE)."""
    return {
        "output": "actual_mw AS mw",
        "potential": "GREATEST(actual_mw, hsl_mw) AS mw",  # GREATEST ignores NULLs in Postgres
        "hsl": "hsl_mw AS mw",
    }[basis]


def actuals(engine: Engine, target: str, start, end, basis: str = "output") -> pd.Series:
    """Hourly actuals in MW for [start, end), indexed by UTC hour start.

    For solar/wind, ``basis="potential"`` returns max(actual, HSL): what the fleet
    could have produced before curtailment (see model.metrics)."""
    if target == "load":
        df = _df(
            engine,
            "SELECT interval_start, load_mw AS mw FROM ercot_load "
            "WHERE resolution_min = 60 AND interval_start >= :a AND interval_start < :b",
            a=start,
            b=end,
        )
    else:
        df = _df(
            engine,
            "SELECT interval_start, "
            + renewable_value_sql(basis)
            + " FROM ercot_renewables WHERE target = :t"
            " AND interval_start >= :a AND interval_start < :b",
            t=target,
            a=start,
            b=end,
        )
    return df.set_index(pd.to_datetime(df["interval_start"], utc=True))["mw"]


def ercot_day_ahead(engine: Engine, target: str, start_day: date, end_day: date) -> pd.DataFrame:
    """ERCOT's day-ahead snapshots for operating days in [start_day, end_day]."""
    df = _df(
        engine,
        "SELECT operating_day, interval_start, forecast_mw, published_at "
        "FROM ercot_forecast_snapshot WHERE target = :t "
        "AND operating_day >= :a AND operating_day <= :b",
        t=target,
        a=start_day,
        b=end_day,
    )
    df["interval_start"] = pd.to_datetime(df["interval_start"], utc=True)
    return df


def our_forecast(engine: Engine, target: str, start_day: date, end_day: date) -> pd.DataFrame:
    df = _df(
        engine,
        "SELECT operating_day, interval_start, forecast_mw, issued_at, model_version FROM forecast "
        "WHERE target = :t AND model = 'gridcast' "
        "AND operating_day >= :a AND operating_day <= :b",
        t=target,
        a=start_day,
        b=end_day,
    )
    df["interval_start"] = pd.to_datetime(df["interval_start"], utc=True)
    return df


def grades(engine: Engine, start_day: date, end_day: date, basis: str = "output") -> pd.DataFrame:
    return _df(
        engine,
        "SELECT * FROM grade WHERE operating_day >= :a AND operating_day <= :b AND basis = :basis",
        a=start_day,
        b=end_day,
        basis=basis,
    )


def issued_days(engine: Engine, target: str, start_day: date, end_day: date) -> set[date]:
    """Operating days with a locked gridcast forecast for ``target``."""
    df = _df(
        engine,
        "SELECT DISTINCT operating_day FROM forecast WHERE target = :t AND model = 'gridcast' "
        "AND operating_day >= :a AND operating_day <= :b",
        t=target,
        a=start_day,
        b=end_day,
    )
    return {pd.Timestamp(d).date() for d in df["operating_day"]}


def locked_versions(engine: Engine, target: str, start_day: date, end_day: date) -> pd.DataFrame:
    """One row per operating day with a locked gridcast forecast: its model version and
    lock time (operating_day, model_version, issued_at)."""
    return _df(
        engine,
        "SELECT operating_day, min(model_version) AS model_version, min(issued_at) AS issued_at "
        "FROM forecast WHERE target = :t AND model = 'gridcast' "
        "AND operating_day >= :a AND operating_day <= :b GROUP BY operating_day",
        t=target,
        a=start_day,
        b=end_day,
    )


def first_issued_day(engine: Engine, target: str) -> date | None:
    """Our first-ever locked forecast day for ``target`` (missed days count from here)."""
    df = _df(
        engine,
        "SELECT MIN(operating_day) AS d FROM forecast WHERE target = :t AND model = 'gridcast'",
        t=target,
    )
    d = df["d"].iloc[0] if len(df) else None
    return None if d is None or pd.isna(d) else pd.Timestamp(d).date()


def ercot_daily_error(
    engine: Engine, target: str, start_day: date, end_day: date, basis: str = "output"
) -> pd.DataFrame:
    """Daily error of ERCOT's day-ahead forecast (MAPE for load, MAE otherwise).

    Computed from snapshots and actuals so it is available before our own grading runs.
    """
    snaps = ercot_day_ahead(engine, target, start_day, end_day)
    if snaps.empty:
        return pd.DataFrame(columns=["operating_day", "mape", "mae_mw", "n_hours"])
    act = actuals(
        engine,
        target,
        operating_day_hours(start_day)[0],
        operating_day_hours(end_day)[-1] + pd.Timedelta(hours=1),
        basis,
    )
    rows = []
    for day, g in snaps.groupby("operating_day"):
        fc = g.set_index("interval_start")["forecast_mw"]
        a = act.reindex(fc.index)
        if a.notna().sum() < len(fc) - 1:  # skip days whose actuals aren't in yet
            continue
        rows.append(
            {
                "operating_day": day,
                "mape": mape(a, fc) if target == "load" else None,
                "mae_mw": mae(a, fc),
                "n_hours": int(a.notna().sum()),
            }
        )
    return pd.DataFrame(rows)


def forecast_vs_actual(engine: Engine, target: str, day: date) -> pd.DataFrame:
    """One operating day, hourly: actual, ERCOT day-ahead and our forecast (local time)."""
    hours = operating_day_hours(day)
    out = pd.DataFrame(index=hours)
    end = hours[-1] + pd.Timedelta(hours=1)
    out["actual"] = actuals(engine, target, hours[0], end)
    if target != "load":
        out["potential"] = actuals(engine, target, hours[0], end, "potential")
    e = ercot_day_ahead(engine, target, day, day)
    out["ercot_day_ahead"] = e.set_index("interval_start")["forecast_mw"]
    o = our_forecast(engine, target, day, day)
    out["gridcast"] = o.set_index("interval_start")["forecast_mw"]
    out.index = out.index.tz_convert(CT)
    out.index.name = "hour"
    return out.reset_index()


def curtailment_daily(engine: Engine, days: int = 90) -> pd.DataFrame:
    """Estimated daily curtailment in MWh: sum over hours of max(HSL - actual, 0)."""
    return _df(
        engine,
        """
        SELECT target,
               (interval_start AT TIME ZONE 'America/Chicago')::date AS day,
               sum(greatest(hsl_mw - actual_mw, 0)) AS curtailed_mwh,
               sum(actual_mw) AS generated_mwh,
               count(*) AS n_hours
        FROM ercot_renewables
        WHERE interval_start > now() - make_interval(days => :d)
          AND hsl_mw IS NOT NULL AND actual_mw IS NOT NULL
        GROUP BY 1, 2
        HAVING count(*) >= 20
        ORDER BY 2
        """,
        d=days,
    )


def price_locations(engine: Engine) -> list[str]:
    return _df(engine, "SELECT DISTINCT location FROM ercot_spp ORDER BY 1")["location"].tolist()


def carbon_by_hour(engine: Engine, day: date) -> pd.DataFrame:
    """Estimated hourly carbon intensity for one local day, from the 5-minute fuel mix."""
    hours = operating_day_hours(day)
    df = _df(
        engine,
        "SELECT interval_start, fuel, mw FROM ercot_fuel_mix "
        "WHERE interval_start >= :a AND interval_start < :b",
        a=hours[0],
        b=hours[-1] + pd.Timedelta(hours=1),
    )
    if df.empty:
        return pd.DataFrame(columns=["hour", "kg_per_mwh"])
    df["interval_start"] = pd.to_datetime(df["interval_start"], utc=True)
    return hourly_intensity(df, tz=CT)


def fuel_mix_days(engine: Engine) -> list[date]:
    df = _df(
        engine,
        "SELECT DISTINCT (interval_start AT TIME ZONE 'America/Chicago')::date AS day "
        "FROM ercot_fuel_mix ORDER BY 1 DESC LIMIT 60",
    )
    return df["day"].tolist()


PRELIM_MIN_SAMPLES = 11  # of 12 five-minute readings: an hour counts once nearly complete


def preliminary_hourly(five_min: pd.DataFrame) -> pd.Series:
    """Hourly means of live 5-minute readings (columns interval_start, mw), indexed by
    UTC hour start; hours with fewer than PRELIM_MIN_SAMPLES readings are left out."""
    if five_min.empty:
        return pd.Series(dtype=float)
    t = pd.to_datetime(five_min["interval_start"], utc=True).dt.floor("h")
    g = five_min["mw"].astype(float).groupby(t.to_numpy())
    mean, n = g.mean(), g.count()
    out = mean[n >= PRELIM_MIN_SAMPLES]
    out.index = pd.DatetimeIndex(out.index, tz="UTC") if out.index.tz is None else out.index
    return out


def preliminary(engine: Engine, target: str, start, end) -> pd.Series:
    """Preliminary hourly actuals from the live 5-minute data (system load, or solar /
    wind from the fuel mix), for display until ERCOT's official hourly report posts.
    Never used for grading."""
    if target == "load":
        sql = (
            "SELECT interval_start, load_mw AS mw FROM ercot_load "
            "WHERE resolution_min = 5 AND interval_start >= :a AND interval_start < :b"
        )
        df = _df(engine, sql, a=start, b=end)
    else:
        df = _df(
            engine,
            "SELECT interval_start, mw FROM ercot_fuel_mix "
            "WHERE fuel = :f AND interval_start >= :a AND interval_start < :b",
            f=target,
            a=start,
            b=end,
        )
    return preliminary_hourly(df)


def forecast_range(engine: Engine, target: str, start_day: date, end_day: date) -> pd.DataFrame:
    """Hourly actual, ERCOT day-ahead and our forecast for operating days
    [start_day, end_day], indexed by UTC hour start."""
    hours = pd.DatetimeIndex(
        [h for d in pd.date_range(start_day, end_day).date for h in operating_day_hours(d)]
    )
    out = pd.DataFrame(index=hours)
    end = hours[-1] + pd.Timedelta(hours=1)
    out["actual"] = actuals(engine, target, hours[0], end)
    # live 5-minute data, shown only for hours whose official actual hasn't posted
    recent = max(hours[0], pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=3))
    prelim = preliminary(engine, target, recent, end).reindex(out.index)
    out["preliminary"] = prelim.where(out["actual"].isna())
    if target != "load":
        out["potential"] = actuals(engine, target, hours[0], end, "potential")
    e = ercot_day_ahead(engine, target, start_day, end_day)
    out["ercot"] = e.set_index("interval_start")["forecast_mw"] if len(e) else None
    o = our_forecast(engine, target, start_day, end_day)
    out["gridcast"] = o.set_index("interval_start")["forecast_mw"] if len(o) else None
    # which model locked each hour, and when (the record mixes versions over time)
    oi = o.set_index("interval_start")
    out["gridcast_version"] = oi["model_version"] if len(o) else None
    out["gridcast_issued"] = pd.to_datetime(oi["issued_at"], utc=True) if len(o) else None
    return out


def latest_load(engine: Engine) -> pd.DataFrame:
    """Newest 5-minute system load, plus ERCOT's latest forecast for that hour."""
    return _df(
        engine,
        """
        SELECT l.interval_start, l.load_mw,
               (SELECT forecast_mw FROM ercot_forecast_latest f
                 WHERE f.target = 'load' AND f.interval_start = date_trunc('hour', l.interval_start)
               ) AS ercot_latest_mw
        FROM ercot_load l
        WHERE l.resolution_min = 5
        ORDER BY l.interval_start DESC LIMIT 1
        """,
    )


def fuel_mix_recent(engine: Engine, hours: int = 24) -> pd.DataFrame:
    """Generation by fuel for the last ``hours``, averaged to 15 minutes."""
    return _df(
        engine,
        """
        SELECT to_timestamp(floor(extract(epoch FROM interval_start) / 900) * 900) AS t,
               fuel, avg(mw) AS mw
        FROM ercot_fuel_mix
        WHERE interval_start > (SELECT max(interval_start) FROM ercot_fuel_mix)
                               - make_interval(hours => :h)
        GROUP BY 1, 2
        ORDER BY 1
        """,
        h=hours,
    )


def latest_price(engine: Engine, location: str = "HB_HUBAVG") -> pd.DataFrame:
    return _df(
        engine,
        "SELECT interval_start, price FROM ercot_spp WHERE market = 'RT' AND location = :loc "
        "ORDER BY interval_start DESC LIMIT 1",
        loc=location,
    )


def price_trace(engine: Engine, location: str, start, end) -> pd.DataFrame:
    """Real-time (15-min) and day-ahead (hourly) prices for one location in [start, end)."""
    df = _df(
        engine,
        "SELECT market, interval_start, price FROM ercot_spp "
        "WHERE location = :loc AND interval_start >= :a AND interval_start < :b "
        "ORDER BY interval_start",
        loc=location,
        a=start,
        b=end,
    )
    df["interval_start"] = pd.to_datetime(df["interval_start"], utc=True)
    return df


def hub_prices(engine: Engine) -> pd.DataFrame:
    """Latest two real-time prices at each trading hub (for value + change)."""
    return _df(
        engine,
        """
        SELECT location, interval_start, price FROM (
            SELECT location, interval_start, price,
                   row_number() OVER (PARTITION BY location ORDER BY interval_start DESC) AS rn
            FROM ercot_spp
            WHERE market = 'RT' AND location LIKE 'HB\\_%%'
              AND interval_start > now() - interval '1 day'
        ) x WHERE rn <= 2
        """,
    )


def load_hourly_live(engine: Engine, start, end) -> pd.Series:
    """Hourly mean of the 5-minute system load in [start, end), by UTC hour start.

    The settled hourly series lags; this one is current to the last 5 minutes."""
    df = _df(
        engine,
        "SELECT date_trunc('hour', interval_start) AS h, avg(load_mw) AS mw FROM ercot_load "
        "WHERE resolution_min = 5 AND interval_start >= :a AND interval_start < :b "
        "GROUP BY 1",
        a=start,
        b=end,
    )
    return df.set_index(pd.to_datetime(df["h"], utc=True))["mw"]


def ercot_latest_forecasts(engine: Engine, start, end) -> pd.DataFrame:
    """ERCOT's most recent forecast per target for hours in [start, end), wide by target."""
    df = _df(
        engine,
        "SELECT target, interval_start, forecast_mw FROM ercot_forecast_latest "
        "WHERE interval_start >= :a AND interval_start < :b",
        a=start,
        b=end,
    )
    if df.empty:
        return pd.DataFrame(columns=["load", "solar", "wind"])
    df["interval_start"] = pd.to_datetime(df["interval_start"], utc=True)
    return df.pivot_table(index="interval_start", columns="target", values="forecast_mw")


def grid_conditions(engine: Engine, hours: int = 48) -> pd.DataFrame:
    df = _df(
        engine,
        "SELECT interval_start, prc_mw, frequency_hz, capacity_mw, demand_mw "
        "FROM ercot_grid_conditions WHERE interval_start > now() - make_interval(hours => :h) "
        "ORDER BY interval_start",
        h=hours,
    )
    df["interval_start"] = pd.to_datetime(df["interval_start"], utc=True)
    return df


def hrrr_temps_for_day(engine: Engine, day: date) -> pd.DataFrame:
    """Temperature (°C) from the HRRR run a live forecast for ``day`` would have used:
    the newest run posted before issue time that covers every hour. Index UTC hour,
    columns point name. Empty if no such run is stored."""
    from pipeline.config import issue_time
    from pipeline.weather import HRRR_AVAILABLE_AFTER

    hours = operating_day_hours(day)
    df = _df(
        engine,
        "SELECT run_time, point, valid_time, temp_c FROM weather_forecast "
        "WHERE source = 'hrrr' AND valid_time >= :a AND valid_time < :b AND run_time <= :cut",
        a=hours[0],
        b=hours[-1] + pd.Timedelta(hours=1),
        cut=pd.Timestamp(issue_time(day)) - HRRR_AVAILABLE_AFTER,
    )
    if df.empty:
        return pd.DataFrame()
    for c in ("run_time", "valid_time"):
        df[c] = pd.to_datetime(df[c], utc=True)
    cover = df.groupby("run_time")["valid_time"].nunique()
    full = cover[cover == len(hours)]
    if full.empty:
        return pd.DataFrame()
    run = df[df["run_time"] == full.index.max()]
    return run.pivot_table(index="valid_time", columns="point", values="temp_c")


def obs_temps_hourly(engine: Engine, start, end) -> pd.DataFrame:
    """Observed temperature (°C), hourly mean per NWS station. Index UTC hour."""
    df = _df(
        engine,
        "SELECT station, date_trunc('hour', obs_time) AS h, avg(temp_c) AS t FROM weather_obs "
        "WHERE obs_time >= :a AND obs_time < :b AND temp_c IS NOT NULL GROUP BY 1, 2",
        a=start,
        b=end,
    )
    if df.empty:
        return pd.DataFrame()
    df["h"] = pd.to_datetime(df["h"], utc=True)
    return df.pivot_table(index="h", columns="station", values="t")


def da_prices(engine: Engine, start, end) -> pd.DataFrame:
    """Day-ahead prices at every stored location for hours in [start, end)."""
    return _df(
        engine,
        "SELECT location, interval_start, price FROM ercot_spp "
        "WHERE market = 'DA' AND interval_start >= :a AND interval_start < :b",
        a=start,
        b=end,
    )


def supply_outlook(engine: Engine, start, end) -> pd.DataFrame:
    """ERCOT's available capacity, load forecast and outages per hour in [start, end)."""
    df = _df(
        engine,
        "SELECT interval_start, available_capacity_mw, load_forecast_mw, outage_mw, "
        "outage_irr_mw, published_at FROM ercot_supply_outlook "
        "WHERE interval_start >= :a AND interval_start < :b ORDER BY interval_start",
        a=start,
        b=end,
    )
    if len(df):
        df["interval_start"] = pd.to_datetime(df["interval_start"], utc=True)
    return df.set_index("interval_start")


def net_load_and_price_history(engine: Engine, start, end, location: str = "HB_HUBAVG"):
    """Hourly actual net load (load minus wind and solar output) and mean real-time price."""
    from pipeline import archive

    load = _df(
        engine,
        "SELECT interval_start, load_mw FROM ercot_load "
        "WHERE resolution_min = 60 AND interval_start >= :a AND interval_start < :b",
        a=start,
        b=end,
    )
    ren = _df(
        engine,
        "SELECT target, interval_start, actual_mw FROM ercot_renewables "
        "WHERE interval_start >= :a AND interval_start < :b",
        a=start,
        b=end,
    )
    p = archive.read(engine, "ercot_spp", start, end, "market = 'RT' AND location = :l", l=location)
    idx = lambda s: pd.to_datetime(s, utc=True)  # noqa: E731
    load_s = load.set_index(idx(load["interval_start"]))["load_mw"]
    ren["interval_start"] = idx(ren["interval_start"])
    wide = ren.pivot_table(index="interval_start", columns="target", values="actual_mw")
    net = load_s - wide.get("solar", 0) - wide.get("wind", 0)
    rt = p.assign(h=idx(p["interval_start"]).dt.floor("h")).groupby("h")["price"].mean()
    return net.dropna(), rt


def operating_plants(engine: Engine, on: date) -> pd.DataFrame:
    """Wind and solar plants operating on ``on`` (EIA-860M), one row per plant and type."""
    return _df(
        engine,
        "SELECT plant_id, max(plant_name) AS name, target, sum(capacity_mw) AS mw, "
        "avg(lat) AS lat, avg(lon) AS lon FROM eia_generator "
        "WHERE lat IS NOT NULL AND (online_month IS NULL OR online_month <= :d) "
        "AND (retired_month IS NULL OR retired_month > :d) "
        "GROUP BY plant_id, target ORDER BY mw DESC",
        d=on,
    )


def hrrr_for_hours(engine: Engine, start, end) -> pd.DataFrame:
    """Newest HRRR value per weather point and hour in [start, end)."""
    return _df(
        engine,
        "SELECT DISTINCT ON (point, valid_time) point, valid_time, run_time, temp_c, "
        "wind_speed_80m, ghi_wm2 FROM weather_forecast "
        "WHERE source = 'hrrr' AND valid_time >= :a AND valid_time < :b "
        "ORDER BY point, valid_time, run_time DESC",
        a=start,
        b=end,
    )
