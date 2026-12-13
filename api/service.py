"""Turns query results into the JSON shapes the React dashboard uses.

Pure functions over DataFrames (no database, no web framework) so they're easy to
test. Times go out as ISO strings; hours are labelled in US Central.
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta

import pandas as pd

from app import locations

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


def scorecard_entry(target: str, ercot_err: pd.DataFrame, graded: pd.DataFrame) -> dict:
    """Rolling-window averages of daily error: ERCOT day-ahead vs ours."""
    m = metric_for(target)
    e = float(ercot_err[m].mean()) if len(ercot_err) else None
    ours = graded[(graded["target"] == target) & (graded["forecaster"] == "gridcast")]
    o = float(ours[m].mean()) if len(ours) else None
    verdict = None if o is None or e is None else ("win" if o <= e else "lose")
    return {
        "target": target,
        "metric": "MAPE" if target == "load" else "MAE",
        "unit": "%" if target == "load" else "MW",
        "ercot": clean(e),
        "ercot_days": len(ercot_err),
        "gridcast": clean(o),
        "gridcast_days": len(ours),
        "verdict": verdict,
    }


def daily_error(target: str, ercot_err: pd.DataFrame, graded: pd.DataFrame) -> list[dict]:
    m = metric_for(target)
    e = ercot_err[["operating_day", m]].rename(columns={m: "ercot"})
    ours = graded[(graded["target"] == target) & (graded["forecaster"] == "gridcast")]
    o = ours[["operating_day", m]].rename(columns={m: "gridcast"})
    df = e.merge(o, on="operating_day", how="outer") if len(o) else e.assign(gridcast=None)
    df = df.sort_values("operating_day").rename(columns={"operating_day": "day"})
    return records(df)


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


def negative_prices(neg: pd.DataFrame) -> dict:
    out = {}
    for market in ("RT", "DA"):
        d = neg[neg["market"] == market]
        out[market] = (
            None
            if d.empty
            else {
                "hours": clean(d["negative_hours"].sum()),
                "min_price": clean(d["min_price"].min()),
                "series": records(d[["day", "negative_hours", "min_price"]]),
            }
        )
    return out


def carbon(ci: pd.DataFrame, n_best: int = 3) -> dict:
    if ci.empty:
        return {"hours": [], "cleanest": [], "cleanest_avg": None, "day_avg": None}
    ci = ci.copy()
    ci["label"] = hour_labels(ci["hour"])
    best = ci.nsmallest(min(n_best, len(ci)), "kg_per_mwh")
    ci["cleanest"] = ci["hour"].isin(best["hour"])
    return {
        "hours": records(ci[["hour", "label", "kg_per_mwh", "cleanest"]]),
        "cleanest": best.sort_values("hour")["label"].tolist(),
        "cleanest_avg": clean(best["kg_per_mwh"].mean()),
        "day_avg": clean(ci["kg_per_mwh"].mean()),
    }
