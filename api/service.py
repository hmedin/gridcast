"""Turns query results into the JSON shapes the React dashboard uses.

Pure functions over DataFrames (no database, no web framework) so they're easy to
test. Times go out as ISO strings; hours are labelled in US Central.
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta

import pandas as pd

from app import locations
from pipeline.config import CT, UTC

TARGETS = ("load", "solar", "wind")
FRESHNESS = {  # job -> (label, late after min, stale after min)
    "ingest_5min": ("ERCOT data", 15, 60),
    "weather_hourly": ("Weather", 90, 180),
}


def clean(v):
    """JSON-safe scalar: NaN/NaT -> None, numpy -> Python, timestamps -> ISO."""
    if v is None:
        return None
    if isinstance(v, float) and math.isnan(v):
        return None
    if v is pd.NaT:
        return None
    if isinstance(v, pd.Timestamp | datetime):
        return v.isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if hasattr(v, "item"):
        return clean(v.item())
    return v


def hour_labels(hours: pd.Series) -> pd.Series:
    """'1 AM', '2 PM'... ; the repeated hour on the fall-back day reads '1 AM (CST)'."""
    t = pd.to_datetime(hours)
    labels = t.dt.strftime("%I %p").str.lstrip("0")
    dup = labels.duplicated(keep="first")
    return labels.where(~dup, labels + " (CST)")


def records(df: pd.DataFrame) -> list[dict]:
    return [{k: clean(v) for k, v in row.items()} for row in df.to_dict("records")]


def status(fresh: pd.DataFrame, gaps: int, now: datetime) -> dict:
    last = fresh.set_index("job")["last_ok"] if len(fresh) else pd.Series(dtype=object)
    jobs = []
    for job, (label, late, stale) in FRESHNESS.items():
        ts = last.get(job)
        if ts is None or pd.isna(ts):
            jobs.append({"job": job, "label": label, "state": "missing", "last_ok": None})
            continue
        minutes = (now - pd.Timestamp(ts).to_pydatetime()).total_seconds() / 60
        state = "stale" if minutes > stale else "late" if minutes > late else "current"
        jobs.append(
            {
                "job": job,
                "label": label,
                "state": state,
                "last_ok": clean(pd.Timestamp(ts)),
                "minutes_ago": round(minutes),
            }
        )
    return {"jobs": jobs, "open_gaps": gaps}


def metric_for(target: str) -> str:
    return "mape" if target == "load" else "mae_mw"


# A verdict needs this many scored days in the 30-day window: the newest day or two
# can still be waiting for ERCOT's settled actuals.
MIN_DAYS = 28


def _window(
    target: str,
    ercot_err: pd.DataFrame,
    graded: pd.DataFrame,
    issued: set | None = None,
    min_days: int = MIN_DAYS,
    first_issued: date | None = None,
    window_start: date | None = None,
) -> dict:
    """Ours vs ERCOT day-ahead, averaged over the SAME days and hours.

    Both sides come from the grade table, which scores every forecaster on the
    hours where all of them and the actual exist. ERCOT's history before we went
    live (``ercot_err``) is only context. Since our first forecast, a day ERCOT
    forecast but we didn't issue is a missed day, and a window with a missed day
    can't be a win. No verdict until ``min_days`` days are scored.
    """
    m = metric_for(target)
    g = graded[graded["target"] == target] if len(graded) else graded
    ours = g[g["forecaster"] == "gridcast"].set_index("operating_day")[m] if len(g) else None
    theirs = g[g["forecaster"] == "ercot_da"].set_index("operating_day")[m] if len(g) else None
    shared = ours.index.intersection(theirs.index) if ours is not None else []
    e_all = float(ercot_err[m].mean()) if len(ercot_err) else None
    out = {
        "ercot": clean(e_all),
        "ercot_days": len(ercot_err),
        "gridcast": None,
        "gridcast_days": 0,
        "missed_days": 0,
        "verdict": None,
    }
    if not len(shared):
        return out
    o, e = float(ours[shared].mean()), float(theirs[shared].mean())
    first = first_issued or (min(issued) if issued else min(shared))
    eligible = {d for d in ercot_err.get("operating_day", []) if d >= first}
    if first_issued is not None:
        # every calendar day from our first-ever forecast (or the window start) through
        # the newest scored day, so a day with no ERCOT snapshot still counts as missed
        last = max([*eligible, *shared])
        d = max(first_issued, window_start or first_issued)
        while d <= last:
            eligible.add(d)
            d += timedelta(days=1)
    missed = len(eligible - (issued if issued is not None else set(ours.index)))
    verdict = "lose" if missed or o > e else "win"
    if not missed and len(shared) < min_days:
        verdict = "incomplete"
    out.update(
        ercot=clean(e),
        ercot_days=len(shared),
        gridcast=clean(o),
        gridcast_days=len(shared),
        missed_days=missed,
        verdict=verdict,
    )
    return out


def combined_verdict(*verdicts: str | None) -> str | None:
    """Solar/wind: a win must hold against delivered output AND against what the
    fleet could have produced, so curtailment ERCOT didn't forecast can't hand us
    a win."""
    vs = [v for v in verdicts if v is not None]
    if not vs:
        return None
    if "lose" in vs:
        return "lose"
    return "incomplete" if "incomplete" in vs or len(vs) < len(verdicts) else "win"


def scorecard_entry(
    target: str,
    ercot_err: pd.DataFrame,
    graded: pd.DataFrame,
    ercot_err_potential: pd.DataFrame | None = None,
    graded_potential: pd.DataFrame | None = None,
    issued: set | None = None,
    first_issued: date | None = None,
    window_start: date | None = None,
) -> dict:
    """Rolling-window averages of daily error: ERCOT day-ahead vs ours.

    Solar/wind also carry ``potential``: the same scores graded against what the
    fleet could have produced (max(actual, HSL)), see model.metrics."""
    out = {
        "target": target,
        "metric": "MAPE" if target == "load" else "MAE",
        "unit": "%" if target == "load" else "MW",
        **_window(
            target, ercot_err, graded, issued, first_issued=first_issued, window_start=window_start
        ),
        "potential": None,
    }
    if target != "load" and ercot_err_potential is not None:
        out["potential"] = _window(
            target,
            ercot_err_potential,
            graded_potential if graded_potential is not None else graded.iloc[0:0],
            issued,
            first_issued=first_issued,
            window_start=window_start,
        )
        out["output_verdict"] = out["verdict"]
        out["verdict"] = combined_verdict(out["verdict"], out["potential"]["verdict"])
    return out


def daily_error(target: str, ercot_err: pd.DataFrame, graded: pd.DataFrame) -> list[dict]:
    m = metric_for(target)
    e = ercot_err[["operating_day", m]].rename(columns={m: "ercot"})
    ours = graded[(graded["target"] == target) & (graded["forecaster"] == "gridcast")]
    o = ours[["operating_day", m]].rename(columns={m: "gridcast"})
    df = e.merge(o, on="operating_day", how="outer") if len(o) else e.assign(gridcast=None)
    df = df.sort_values("operating_day").rename(columns={"operating_day": "day"})
    return records(df)


def live_record(
    target: str, first: date | None, last: date, locked: pd.DataFrame, graded: pd.DataFrame
) -> dict:
    """The live record, one row per operating day from the first locked forecast to
    ``last``: model version, gridcast / ERCOT / baseline error (same hours, from the grade
    table) and a status: graded, pending (locked, not yet graded) or missed (no lock)."""
    m = metric_for(target)
    if first is None:
        return {"metric": m, "first_day": None, "rows": [], "ahead": 0, "graded": 0}
    g = graded[graded["target"] == target]
    err = g.pivot_table(index="operating_day", columns="forecaster", values=m, aggfunc="first")
    ver = locked.set_index("operating_day")["model_version"] if len(locked) else pd.Series()
    ver.index = [pd.Timestamp(d).date() for d in ver.index]
    err.index = [pd.Timestamp(d).date() for d in err.index]
    rows, ahead, n = [], 0, 0
    d = first
    while d <= last:
        e = err.loc[d] if d in err.index else None
        ours = clean(e.get("gridcast")) if e is not None else None
        theirs = clean(e.get("ercot_da")) if e is not None else None
        status = "graded" if ours is not None else "pending" if d in ver.index else "missed"
        if status == "graded" and theirs is not None:
            n += 1
            ahead += int(ours <= theirs)
        rows.append(
            {
                "day": d.isoformat(),
                "version": ver.get(d),
                "status": status,
                "gridcast": ours,
                "ercot": theirs,
                "baseline": clean(e.get("baseline")) if e is not None else None,
                "diff": clean(ours - theirs) if ours is not None and theirs is not None else None,
            }
        )
        d += timedelta(days=1)
    return {"metric": m, "first_day": first.isoformat(), "rows": rows, "ahead": ahead, "graded": n}


def misses_by_hour(fr: pd.DataFrame) -> dict:
    """Error by Central hour of day for gridcast and ERCOT, on hours where both forecasts
    and the official actual exist (``fr``: forecast_range output, UTC index). Mean
    absolute error and bias (forecast minus actual, + = too high) in MW."""
    cols = ["actual", "ercot", "gridcast"]
    d = fr.reindex(columns=cols).astype(float).dropna()
    if d.empty:
        return {"rows": [], "hours": 0, "days": 0, "summary": None}
    ct = d.index.tz_convert(CT)
    eo, ee = d["gridcast"] - d["actual"], d["ercot"] - d["actual"]
    by = (
        pd.DataFrame(
            {
                "gridcast_mae": eo.abs().groupby(ct.hour).mean(),
                "ercot_mae": ee.abs().groupby(ct.hour).mean(),
                "gridcast_bias": eo.groupby(ct.hour).mean(),
                "ercot_bias": ee.groupby(ct.hour).mean(),
            }
        )
        .rename_axis("hour")
        .reset_index()
    )
    summary = {
        "gridcast_mae": clean(eo.abs().mean()),
        "ercot_mae": clean(ee.abs().mean()),
        "gridcast_bias": clean(eo.mean()),
        "ercot_bias": clean(ee.mean()),
    }
    return {"rows": records(by), "hours": len(d), "days": len(set(ct.date)), "summary": summary}


def forecast_day(fv: pd.DataFrame) -> list[dict]:
    df = fv.rename(columns={"ercot_day_ahead": "ercot"}).copy()
    df["label"] = hour_labels(df["hour"])
    return records(df[["hour", "label", "actual", "ercot", "gridcast"]])


def curtailment(cur: pd.DataFrame, today: date) -> dict:
    out = {}
    for tgt in ("solar", "wind"):
        d = cur[cur["target"] == tgt]
        if d.empty:
            out[tgt] = None
            continue
        last30 = d[pd.to_datetime(d["day"]).dt.date >= today - timedelta(days=30)]
        cut, gen = last30["curtailed_mwh"].sum(), last30["generated_mwh"].sum()
        out[tgt] = {
            "last30_gwh": clean(cut / 1000),
            "share": clean(cut / (cut + gen)) if cut + gen else None,
            "days": len(last30),
            "series": records(d[["day", "curtailed_mwh"]]),
        }
    return out


def price_locations(codes: list[str]) -> dict:
    ordered = locations.ordered(codes)
    return {
        "default": locations.DEFAULT if locations.DEFAULT in ordered else (ordered or [None])[0],
        "locations": [
            {"code": c, "name": locations.LABELS.get(c, c), "label": locations.label(c)}
            for c in ordered
        ],
    }


def carbon(ci: pd.DataFrame, n_best: int = 3) -> dict:
    """Hourly intensity for a day, with the cleanest ``n_best``-hour window marked."""
    if ci.empty:
        return {"hours": [], "window": None, "day_avg": None}
    ci = ci.reset_index(drop=True).copy()
    ci["label"] = hour_labels(ci["hour"])
    window = best_window(ci, n_best)
    ci["cleanest"] = ci.index.isin(window["hours"] if window else [])
    return {
        "hours": records(ci[["hour", "label", "kg_per_mwh", "cleanest"]]),
        "window": window,
        "day_avg": clean(ci["kg_per_mwh"].mean()),
    }


CT_TZ = "America/Chicago"
FUEL_ORDER = [  # stacking order bottom -> top; colours validated for this adjacency
    "coal_and_lignite",
    "nuclear",
    "natural_gas",
    "other",  # includes hydro (tiny in ERCOT)
    "wind",
    "solar",
    "power_storage",
]
CHART_FUEL = {"hydro": "other"}
CLEAN = {"nuclear", "hydro", "wind", "solar"}


def forecast_range(df: pd.DataFrame, now: datetime) -> dict:
    """Multi-day hourly series for the forecast chart, hours in US Central."""
    out = df.copy()
    out.index = out.index.tz_convert(CT_TZ)
    out = out.rename_axis("hour").reset_index()
    return {"now": clean(pd.Timestamp(now).tz_convert(CT_TZ)), "rows": records(out)}


def now_panel(load: pd.DataFrame, mix: pd.DataFrame, price: pd.DataFrame) -> dict:
    """Right-now numbers and the last 24 hours of generation by fuel."""
    from model.carbon import intensity

    out: dict = {"demand": None, "mix": [], "fuels": [], "price": None}
    if len(load):
        r = load.iloc[0]
        vs = None
        if pd.notna(r["ercot_latest_mw"]) and r["ercot_latest_mw"]:
            vs = 100 * (r["load_mw"] - r["ercot_latest_mw"]) / r["ercot_latest_mw"]
        out["demand"] = {
            "mw": clean(r["load_mw"]),
            "at": clean(pd.Timestamp(r["interval_start"]).tz_convert(CT_TZ)),
            "vs_ercot_pct": clean(vs),
        }
    if len(price):
        out["price"] = {
            "usd_mwh": clean(price["price"].iloc[0]),
            "at": clean(pd.Timestamp(price["interval_start"].iloc[0]).tz_convert(CT_TZ)),
        }
    if mix.empty:
        return out
    mix = mix.copy()
    mix["t"] = pd.to_datetime(mix["t"], utc=True)
    chart = mix.assign(fuel=mix["fuel"].replace(CHART_FUEL))
    wide = chart.pivot_table(index="t", columns="fuel", values="mw", aggfunc="sum").sort_index()
    fuels = [f for f in FUEL_ORDER if f in wide.columns] + sorted(
        f for f in wide.columns if f not in FUEL_ORDER
    )
    last_t = wide.index.max()
    last = mix[mix["t"] == last_t]
    gen = last[last["mw"] > 0]
    total = gen["mw"].sum()
    renew = gen[gen["fuel"].isin(["wind", "solar"])]["mw"].sum()
    clean_mw = gen[gen["fuel"].isin(CLEAN)]["mw"].sum()
    storage = last[last["fuel"] == "power_storage"]["mw"].sum()
    ci = intensity(last.rename(columns={"t": "interval_start"}))
    out["latest"] = {
        "at": clean(last_t.tz_convert(CT_TZ)),
        "wind_solar_share": clean(renew / total) if total else None,
        "clean_share": clean(clean_mw / total) if total else None,
        "storage_mw": clean(storage),
        "kg_per_mwh": clean(ci.iloc[0]) if len(ci) else None,
    }
    wide.index = wide.index.tz_convert(CT_TZ)
    out["fuels"] = fuels
    out["mix"] = records(wide[fuels].rename_axis("t").reset_index())
    return out


def best_window(ci: pd.DataFrame, hours: int = 3) -> dict | None:
    """The run of ``hours`` consecutive hours with the lowest mean intensity."""
    if len(ci) < hours:
        return None
    roll = ci["kg_per_mwh"].rolling(hours).mean()
    end = int(roll.idxmin())
    start = end - hours + 1
    labels = list(ci["label"])
    last_hour = pd.Timestamp(ci["hour"].iloc[end]) + pd.Timedelta(hours=1)
    return {
        "start": labels[start],
        "end": last_hour.strftime("%I %p").lstrip("0"),
        "kg_per_mwh": clean(roll.iloc[end]),
        "hours": list(range(start, end + 1)),
    }


def price_trace(df: pd.DataFrame) -> list[dict]:
    """One row per 15 minutes: real-time price, and the hour's day-ahead price."""
    if df.empty:
        return []
    rt = df[df["market"] == "RT"].set_index("interval_start")["price"]
    da = df[df["market"] == "DA"].set_index("interval_start")["price"]
    ends = [rt.index.max()] if len(rt) else []
    ends += [da.index.max() + pd.Timedelta(minutes=45)] if len(da) else []
    starts = [s.index.min() for s in (rt, da) if len(s)]
    if not starts:
        return []
    grid = pd.date_range(min(starts), max(ends), freq="15min")
    out = pd.DataFrame(index=grid)
    out["rt"] = rt.reindex(grid)
    out["da"] = da.reindex(grid).ffill(limit=3)  # hourly price holds for the hour
    out.index = out.index.tz_convert(CT_TZ)
    return records(out.rename_axis("t").reset_index())


HUB_ORDER = ["HB_HUBAVG", "HB_HOUSTON", "HB_NORTH", "HB_SOUTH", "HB_WEST", "HB_PAN"]


def hub_prices(df: pd.DataFrame) -> list[dict]:
    """Latest real-time price per hub, the change since the previous interval."""
    out = []
    for code in HUB_ORDER:
        g = df[df["location"] == code].sort_values("interval_start")
        if g.empty:
            continue
        last = g.iloc[-1]
        prev = g.iloc[-2]["price"] if len(g) > 1 else None
        out.append(
            {
                "code": code,
                "name": locations.LABELS.get(code, code)
                .replace(" (hub)", "")
                .replace(" (hubs)", ""),
                "price": clean(last["price"]),
                "change": clean(last["price"] - prev) if prev is not None else None,
                "at": clean(pd.Timestamp(last["interval_start"]).tz_convert(CT_TZ)),
            }
        )
    return out


def net_load(
    load: pd.Series, solar: pd.Series, wind: pd.Series, fc: pd.DataFrame, now: datetime
) -> dict:
    """Hourly net load (load minus solar and wind): actual for past hours,
    ERCOT's latest forecast for hours still ahead."""
    actual = pd.DataFrame({"load": load, "solar": solar, "wind": wind}).dropna()
    actual["net"] = actual["load"] - actual["solar"] - actual["wind"]
    ahead = pd.DataFrame(index=fc.index)
    if {"load", "solar", "wind"} <= set(fc.columns):
        ahead["net_fc"] = fc["load"] - fc["solar"] - fc["wind"]
        ahead["load_fc"] = fc["load"]
    out = pd.DataFrame(index=actual.index.union(ahead.index).sort_values())
    out["load"] = actual["load"]
    out["net"] = actual["net"]
    out["load_fc"] = ahead.get("load_fc")
    out["net_fc"] = ahead.get("net_fc")
    # stitch the two so the lines meet at "now"
    if len(actual) and len(ahead):
        last = actual.index.max()
        out.loc[last, "net_fc"] = actual.loc[last, "net"]
        out.loc[last, "load_fc"] = actual.loc[last, "load"]
    summary = None
    fut = out["net_fc"].dropna()
    fut = fut[fut.index > (actual.index.max() if len(actual) else pd.Timestamp(now))]
    if len(fut):
        lo_t, hi_t = fut.idxmin(), fut.idxmax()
        summary = {
            "min_mw": clean(fut.min()),
            "min_at": clean(lo_t.tz_convert(CT_TZ)),
            "max_mw": clean(fut.max()),
            "max_at": clean(hi_t.tz_convert(CT_TZ)),
            # steepest 3-hour rise ahead: what gas and batteries must ramp up to cover
            "ramp_3h_mw": clean(fut.diff(3).max()) if len(fut) > 3 else None,
        }
    out.index = out.index.tz_convert(CT_TZ)
    return {
        "now": clean(pd.Timestamp(now).tz_convert(CT_TZ)),
        "ahead": summary,
        "rows": records(out.rename_axis("hour").reset_index()),
    }


def ercot_errors(df: pd.DataFrame) -> dict:
    """ERCOT day-ahead error (forecast minus actual, MW) per hour, plus the average
    miss by hour of day. Positive = ERCOT forecast too high."""
    d = df.dropna(subset=["actual", "ercot"]).copy()
    if d.empty:
        return {"rows": [], "by_hour": [], "bias_mw": None, "mae_mw": None}
    d["err"] = d["ercot"] - d["actual"]
    local = d.index.tz_convert(CT_TZ)
    d["hod"] = local.hour
    by = d.groupby("hod")["err"].agg(bias="mean", mae=lambda s: s.abs().mean()).reset_index()
    by["label"] = [pd.Timestamp(2026, 1, 1, h).strftime("%I %p").lstrip("0") for h in by["hod"]]
    rows = d[["err"]].copy()
    rows.index = local
    return {
        "rows": records(rows.rename_axis("hour").reset_index()),
        "by_hour": records(by),
        "bias_mw": clean(d["err"].mean()),
        "mae_mw": clean(d["err"].abs().mean()),
    }


# ERCOT declares an Energy Emergency Alert (level 1) when reserves (PRC) fall below
# 2,500 MW; it starts asking for conservation somewhat above that. We call anything
# under 6,000 MW "tight" as an early-warning band of our own.
PRC_EEA1_MW = 2500.0
PRC_TIGHT_MW = 6000.0


def reserve_state(prc: float | None) -> str | None:
    if prc is None:
        return None
    if prc < PRC_EEA1_MW:
        return "emergency"
    return "tight" if prc < PRC_TIGHT_MW else "normal"


def grid_conditions(df: pd.DataFrame) -> dict:
    if df.empty:
        return {
            "latest": None,
            "rows": [],
            "thresholds": {"eea1": PRC_EEA1_MW, "tight": PRC_TIGHT_MW},
        }
    last = df.iloc[-1]
    prc = clean(last["prc_mw"])
    out = df.set_index("interval_start")[["prc_mw", "frequency_hz"]]
    out.index = out.index.tz_convert(CT_TZ)
    return {
        "latest": {
            "at": clean(last["interval_start"].tz_convert(CT_TZ)),
            "prc_mw": prc,
            "state": reserve_state(prc),
            "frequency_hz": clean(last["frequency_hz"]),
            "spare_mw": clean(last["capacity_mw"] - last["demand_mw"])
            if pd.notna(last["capacity_mw"]) and pd.notna(last["demand_mw"])
            else None,
            "min_48h_mw": clean(df["prc_mw"].min()),
        },
        "rows": records(out.rename_axis("t").reset_index()),
        "thresholds": {"eea1": PRC_EEA1_MW, "tight": PRC_TIGHT_MW},
    }


def price_risk(
    day, hours, fc: pd.DataFrame, supply: pd.DataFrame, da: pd.DataFrame, table, pr
) -> dict:
    """Hourly price-risk rows for one operating day, with the evidence behind each level."""
    idx = pd.DatetimeIndex(hours).tz_convert(UTC)
    fc = fc.reindex(idx)
    sup = supply.reindex(idx) if len(supply) else pd.DataFrame(index=idx)
    hub = da[da["location"] == "HB_HUBAVG"] if len(da) else da
    da_s = (
        hub.set_index(pd.to_datetime(hub["interval_start"], utc=True))["price"].reindex(idx)
        if len(hub)
        else pd.Series(index=idx, dtype=float)
    )
    rows = []
    for t, label in zip(idx, hour_labels(pd.Series(idx.tz_convert(CT))), strict=True):
        load = fc["load"].get(t) if "load" in fc else None
        solar = fc["solar"].get(t) if "solar" in fc else None
        wind = fc["wind"].get(t) if "wind" in fc else None
        net = None if any(pd.isna(v) for v in (load, solar, wind)) else load - solar - wind
        avail = sup["available_capacity_mw"].get(t) if "available_capacity_mw" in sup else None
        sload = sup["load_forecast_mw"].get(t) if "load_forecast_mw" in sup else None
        cushion = (
            None
            if avail is None or sload is None or pd.isna(avail) or pd.isna(sload)
            else avail - sload
        )
        sim = pr.similar_hours(table, net)
        lv, why = pr.level(cushion, sim.share)
        rows.append(
            {
                "t": t.isoformat(),
                "label": label,
                "level": lv,
                "reasons": why,
                "load": clean(load),
                "solar": clean(solar),
                "wind": clean(wind),
                "net": clean(net),
                "available": clean(avail),
                "cushion": clean(cushion),
                "outage": clean(sup["outage_mw"].get(t)) if "outage_mw" in sup else None,
                "da": clean(da_s.get(t)),
                "similar_share": clean(sim.share),
                "similar_median": clean(sim.median),
                "similar_n": sim.n,
                "similar_low": clean(sim.low_mw),
                "similar_high": clean(sim.high_mw),
            }
        )
    counts = {k: sum(r["level"] == k for r in rows) for k in pr.LEVELS}
    worst = next((k for k in reversed(pr.LEVELS) if counts[k]), "normal")
    tight = min(
        (r for r in rows if r["cushion"] is not None), key=lambda r: r["cushion"], default=None
    )
    published = sup["published_at"].dropna().max() if "published_at" in sup else None
    return {
        "day": day.isoformat(),
        "rows": rows,
        "counts": counts,
        "worst": worst,
        "tightest": None
        if tight is None
        else {"label": tight["label"], "cushion": tight["cushion"]},
        "history_hours": int(table["n"].sum()) if len(table) else 0,
        "spike_price": pr.SPIKE_PRICE,
        "thresholds": {
            "elevated_share": pr.ELEVATED_SHARE,
            "high_share": pr.HIGH_SHARE,
            "elevated_cushion": pr.ELEVATED_CUSHION_MW,
            "high_cushion": pr.HIGH_CUSHION_MW,
        },
        "supply_published": clean(published),
        "prices_published": bool(da_s.notna().any()),
    }


# Hubs are averages over many nodes; on the map each sits at a representative city.
HUB_SITES = {
    "HB_HOUSTON": (29.76, -95.37),
    "HB_NORTH": (32.78, -96.80),
    "HB_SOUTH": (29.42, -98.49),
    "HB_WEST": (31.99, -102.08),
    "HB_PAN": (35.22, -101.83),
}


def _rounded(s: pd.Series, digits: int) -> list:
    return [clean(round(float(v), digits)) if pd.notna(v) else None for v in s]


def _labels(hours: list[str]) -> list[str]:
    if not hours:
        return []
    return list(hour_labels(pd.Series(pd.to_datetime(hours, utc=True).tz_convert(CT))))


def texas_map(plants: pd.DataFrame, wx: pd.DataFrame, hubs: list[dict], points, nearest) -> dict:
    """Plants with their nearest weather point, and that point's hourly forecast."""
    farms = []
    if len(plants):
        near = nearest(plants["lat"].to_numpy(float), plants["lon"].to_numpy(float), points)
        for r, pt in zip(plants.itertuples(index=False), near, strict=True):
            farms.append(
                {
                    "id": int(r.plant_id),
                    "name": r.name,
                    "type": r.target,
                    "mw": round(float(r.mw), 1),
                    "lat": round(float(r.lat), 3),
                    "lon": round(float(r.lon), 3),
                    "point": str(pt),
                }
            )
    hours: list[str] = []
    series: dict[str, dict[str, list]] = {}
    run = None
    if len(wx):
        wx = wx.assign(valid_time=pd.to_datetime(wx["valid_time"], utc=True))
        hours_idx = sorted(wx["valid_time"].unique())
        hours = [pd.Timestamp(h).isoformat() for h in hours_idx]
        run = clean(pd.to_datetime(wx["run_time"], utc=True).max())
        for name, g in wx.groupby("point"):
            g = g.set_index("valid_time").reindex(hours_idx)
            series[str(name)] = {
                "temp_f": [
                    clean(round(v * 9 / 5 + 32, 1)) if pd.notna(v) else None for v in g["temp_c"]
                ],
                "wind": [clean(round(v, 1)) if pd.notna(v) else None for v in g["wind_speed_80m"]],
                "ghi": [clean(round(v)) if pd.notna(v) else None for v in g["ghi_wm2"]],
            }
    return {
        "farms": farms,
        "points": [
            {"name": p.name, "lat": p.lat, "lon": p.lon, "zone": p.zone, "role": p.role}
            for p in points
        ],
        "hours": hours,
        "labels": list(hour_labels(pd.Series(pd.to_datetime(hours, utc=True).tz_convert(CT))))
        if hours
        else [],
        "weather": series,
        "weather_run": run,
        "hubs": [
            {**h, "lat": HUB_SITES[h["code"]][0], "lon": HUB_SITES[h["code"]][1]}
            for h in hubs
            if h["code"] in HUB_SITES
        ],
    }
