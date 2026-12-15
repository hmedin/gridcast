"""JSON API for the React dashboard.

    uv run uvicorn api.main:app --port 8000

Every endpoint is read-only and cached for five minutes (the data changes every
five minutes at most). nginx serves it under /api on the dashboard's domain.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import date, datetime, timedelta
from functools import wraps
from typing import Literal

import pandas as pd
from fastapi import FastAPI, HTTPException, Query

from api import service
from app import queries
from db.session import get_engine
from model.emission_factors import KG_CO2_PER_MWH
from pipeline.config import CT, UTC

TTL_SECONDS = 300
Target = Literal["load", "solar", "wind"]

app = FastAPI(title="gridcast API", docs_url="/api/docs", openapi_url="/api/openapi.json")
_engine = None
_cache: dict[tuple, tuple[float, object]] = {}


def engine():
    global _engine
    if _engine is None:
        _engine = get_engine()
    return _engine


def cached(fn: Callable) -> Callable:
    @wraps(fn)
    def wrapper(*args, **kwargs):
        key = (fn.__name__, args, tuple(sorted(kwargs.items())))
        hit = _cache.get(key)
        if hit and time.monotonic() - hit[0] < TTL_SECONDS:
            return hit[1]
        value = fn(*args, **kwargs)
        _cache[key] = (time.monotonic(), value)
        return value

    return wrapper


def today() -> date:
    return datetime.now(CT).date()


@app.get("/api/health")
def health() -> dict:
    return {"ok": True}


@app.get("/api/status")
@cached
def status() -> dict:
    e = engine()
    return service.status(queries.freshness(e), queries.open_gaps(e), datetime.now(UTC))


Basis = Literal["output", "potential"]


@app.get("/api/scorecard")
@cached
def scorecard(days: int = Query(30, ge=7, le=90)) -> dict:
    e, end = engine(), today()
    start = end - timedelta(days=days)
    graded, graded_p = queries.grades(e, start, end), queries.grades(e, start, end, "potential")

    def entry(t: str) -> dict:
        pot = t != "load"
        return service.scorecard_entry(
            t,
            queries.ercot_daily_error(e, t, start, end),
            graded,
            queries.ercot_daily_error(e, t, start, end, "potential") if pot else None,
            graded_p if pot else None,
            queries.issued_days(e, t, start, end),
            first_issued=queries.first_issued_day(e, t),
            window_start=start,
        )

    return {"days": days, "targets": [entry(t) for t in service.TARGETS]}


@app.get("/api/daily-error")
@cached
def daily_error(
    target: Target = "load", days: int = Query(90, ge=7, le=400), basis: Basis = "output"
) -> dict:
    e, end = engine(), today()
    start = end - timedelta(days=days)
    b = "output" if target == "load" else basis
    rows = service.daily_error(
        target,
        queries.ercot_daily_error(e, target, start, end, b),
        queries.grades(e, start, end, b),
    )
    return {"target": target, "basis": b, "unit": "%" if target == "load" else "MW", "rows": rows}


@app.get("/api/live-record")
@cached
def live_record(target: Target = "load", basis: Basis = "output") -> dict:
    e = engine()
    first = queries.first_issued_day(e, target)
    last = today() + timedelta(days=1)
    start = first or last
    b = "output" if target == "load" else basis
    locked = queries.locked_versions(e, target, start, last)
    if last not in {pd.Timestamp(d).date() for d in locked["operating_day"]}:
        last = today()  # tomorrow isn't due until 10:00 today: not a miss yet
    out = service.live_record(
        target,
        first,
        last,
        locked,
        queries.grades(e, start, last, b),
    )
    return {"target": target, "basis": b, "unit": "%" if target == "load" else "MW", **out}


@app.get("/api/misses-by-hour")
@cached
def misses_by_hour(target: Target = "load", days: int = Query(30, ge=7, le=90)) -> dict:
    end = today()
    start = end - timedelta(days=days)
    fr = queries.forecast_range(engine(), target, start, end)
    return {"target": target, "days_requested": days, **service.misses_by_hour(fr)}


@app.get("/api/forecast")
@cached
def forecast(target: Target = "load", day: date | None = None) -> dict:
    d = day or today() - timedelta(days=1)
    if d > today() + timedelta(days=1):
        raise HTTPException(400, "no forecasts beyond tomorrow")
    return {
        "target": target,
        "day": d.isoformat(),
        "rows": service.forecast_day(queries.forecast_vs_actual(engine(), target, d)),
    }


@app.get("/api/forecast-range")
@cached
def forecast_range(target: Target = "load", days: int = Query(7, ge=2, le=38)) -> dict:
    end = today() + timedelta(days=1)
    start = end - timedelta(days=days)
    out = service.forecast_range(
        queries.forecast_range(engine(), target, start, end), datetime.now(UTC)
    )
    return {"target": target, "start": start.isoformat(), "end": end.isoformat(), **out}


@app.get("/api/net-load")
@cached
def net_load(hours_back: int = Query(48, ge=12, le=168)) -> dict:
    from pipeline.config import operating_day_hours

    e = engine()
    now = datetime.now(UTC)
    start = now - timedelta(hours=hours_back)
    end = operating_day_hours(today() + timedelta(days=1))[-1] + timedelta(hours=1)
    return service.net_load(
        queries.load_hourly_live(e, start, end),
        queries.actuals(e, "solar", start, end),
        queries.actuals(e, "wind", start, end),
        queries.ercot_latest_forecasts(e, now, end),
        now,
    )


@app.get("/api/ercot-errors")
@cached
def ercot_errors(
    target: Target = "solar", days: int = Query(30, ge=3, le=60), basis: Basis = "output"
) -> dict:
    end = today()
    start = end - timedelta(days=days)
    df = queries.forecast_range(engine(), target, start, end)
    b = "output" if target == "load" else basis
    if b == "potential":
        df = df.assign(actual=df["potential"])
    return {"target": target, "days": days, "basis": b, **service.ercot_errors(df)}


@app.get("/api/grid-conditions")
@cached
def grid_conditions(hours: int = Query(48, ge=6, le=336)) -> dict:
    return service.grid_conditions(queries.grid_conditions(engine(), hours))


@app.get("/api/explain")
@cached
def explain(target: Target = "load", days: int = Query(7, ge=1, le=31)) -> dict:
    """Why ERCOT's day-ahead forecast missed, one line per recent complete day."""
    from model import explain as ex
    from pipeline.config import operating_day_hours

    e = engine()
    end = today() - timedelta(days=1)
    start = end - timedelta(days=days - 1)
    df = queries.forecast_range(e, target, start, end)
    obs = (
        queries.obs_temps_hourly(
            e, df.index.min() - timedelta(hours=1), df.index.max() + timedelta(hours=2)
        )
        if target == "load"
        else None
    )
    out = []
    for d in sorted({start + timedelta(days=k) for k in range(days)}, reverse=True):
        hours = operating_day_hours(d)
        day_df = df.reindex(hours)
        if day_df["actual"].notna().sum() < len(hours) - 1:
            continue  # actuals not complete yet
        if target == "load":
            res = ex.explain_load(day_df, None)
            if res and obs is not None and not obs.empty:
                t = pd.Timestamp(res["hour"]).tz_convert("UTC")
                window = pd.date_range(t - timedelta(hours=1), t + timedelta(hours=1), freq="h")
                temps = queries.hrrr_temps_for_day(e, d)
                surprise = ex.temperature_surprise(temps, obs, window) if not temps.empty else None
                res = ex.explain_load(day_df, surprise)
        else:
            res = ex.explain_renewable(day_df, target)
        if res:
            out.append({"day": d.isoformat(), **{k: service.clean(v) for k, v in res.items()}})
    return {"target": target, "days": out}


@app.get("/api/outlook")
@cached
def outlook() -> dict:
    """Plain-English outlook for tomorrow from ERCOT's forecasts and day-ahead prices."""
    from model import outlook as ol
    from pipeline.config import operating_day_hours

    e = engine()
    day = today() + timedelta(days=1)
    hours = operating_day_hours(day)
    end = hours[-1] + timedelta(hours=1)
    fc = queries.ercot_latest_forecasts(e, hours[0], end)
    da = queries.da_prices(e, hours[0], end)
    out = ol.build(fc, da)
    out["day"] = day.isoformat()
    out["prices_published"] = bool(len(da))
    return out


_spike_cache: dict[date, pd.DataFrame] = {}


def spike_history() -> pd.DataFrame:
    """Past year's spike table, rebuilt once a day (it reads a year of archived prices)."""
    from model import price_risk as pr

    d = today()
    if d not in _spike_cache:
        end = datetime.now(UTC)
        net, rt = queries.net_load_and_price_history(engine(), end - timedelta(days=365), end)
        _spike_cache.clear()
        _spike_cache[d] = pr.spike_table(net, rt)
    return _spike_cache[d]


@app.get("/api/price-risk")
@cached
def price_risk() -> dict:
    """Tomorrow, hour by hour: how tight supply looks and how prices behaved in similar hours."""
    from model import price_risk as pr
    from pipeline.config import operating_day_hours

    e = engine()
    day = today() + timedelta(days=1)
    hours = operating_day_hours(day)
    end = hours[-1] + timedelta(hours=1)
    return service.price_risk(
        day,
        hours,
        queries.ercot_latest_forecasts(e, hours[0], end),
        queries.supply_outlook(e, hours[0], end),
        queries.da_prices(e, hours[0], end),
        spike_history(),
        pr,
    )


@app.get("/api/map")
@cached
def texas_map() -> dict:
    """Wind and solar plants, tomorrow's HRRR forecast at the weather points, hub prices."""
    from model.features import nearest_point
    from pipeline.config import POINTS, operating_day_hours

    e = engine()
    day = today() + timedelta(days=1)
    hours = operating_day_hours(day)
    return service.texas_map(
        queries.operating_plants(e, day),
        queries.hrrr_for_hours(e, hours[0], hours[-1] + timedelta(hours=1)),
        service.hub_prices(queries.hub_prices(e)),
        POINTS,
        nearest_point,
    )


@app.get("/api/now")
@cached
def now() -> dict:
    e = engine()
    out = service.now_panel(
        queries.latest_load(e), queries.fuel_mix_recent(e, 24), queries.latest_price(e)
    )
    out["hubs"] = service.hub_prices(queries.hub_prices(e))
    return out


@app.get("/api/curtailment")
@cached
def curtailment(days: int = Query(90, ge=7, le=400)) -> dict:
    return service.curtailment(queries.curtailment_daily(engine(), days), today())


@app.get("/api/prices/locations")
@cached
def price_locations() -> dict:
    return service.price_locations(queries.price_locations(engine()))


@app.get("/api/prices/trace")
@cached
def price_trace(location: str = "HB_HUBAVG", hours: int = Query(36, ge=6, le=96)) -> dict:
    from pipeline.config import operating_day_hours

    if location not in queries.price_locations(engine()):
        raise HTTPException(404, "unknown location")
    end = operating_day_hours(today() + timedelta(days=1))[-1] + timedelta(hours=1)
    start = datetime.now(UTC) - timedelta(hours=hours)
    df = queries.price_trace(engine(), location, start, end)
    return {
        "location": location,
        "now": service.clean(pd.Timestamp.now(tz=UTC).tz_convert(service.CT_TZ)),
        "rows": service.price_trace(df),
    }


@app.get("/api/carbon/days")
@cached
def carbon_days() -> list[str]:
    return [d.isoformat() for d in queries.fuel_mix_days(engine())]


@app.get("/api/carbon")
@cached
def carbon(day: date | None = None) -> dict:
    d = day or today()
    out = service.carbon(queries.carbon_by_hour(engine(), d))
    out["day"] = d.isoformat()
    return out


@app.get("/api/emission-factors")
def emission_factors() -> dict:
    return {"kg_co2_per_mwh": KG_CO2_PER_MWH}
