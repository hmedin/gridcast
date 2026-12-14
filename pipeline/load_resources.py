"""ERCOT Load Resources (large flexible loads: crypto miners, industrial sites) from the
60-day SCED disclosure, as hourly totals.

Posted about 60 days after the operating day, so diagnostics and training only, never
a live input for day D. Kept as monthly Parquet in the archive bucket (never Postgres):
one row per UTC hour with the mean over that hour's SCED runs of the summed telemetered
consumption, maximum consumption, consumption of resources online, and their count.

    uv run python -m pipeline.load_resources --start 2025-10-01 --end 2026-10-14
"""

from __future__ import annotations

import argparse
import logging
from datetime import date, timedelta

import pandas as pd

from pipeline import archive
from pipeline.jobs import setup_logging, with_retries

log = logging.getLogger("gridcast")

TABLE = "ercot_load_resource_hourly"
KEY = ("interval_start",)


def hourly(lr: pd.DataFrame) -> pd.DataFrame:
    """sced_load_resource rows -> hourly totals (UTC hour start)."""
    d = lr.copy()
    d["run"] = pd.to_datetime(d["SCED Timestamp"], utc=True)
    on = d["Telemetered Resource Status"].astype(str).str.startswith("ON")
    d["online_mw"] = d["Real Power Consumption"].where(on, 0.0)
    d["online"] = on.astype(int)
    runs = d.groupby("run").agg(
        cons_mw=("Real Power Consumption", "sum"),
        max_mw=("Max Power Consumption", "sum"),
        online_mw=("online_mw", "sum"),
        n_online=("online", "sum"),
    )
    runs["interval_start"] = runs.index.floor("h")
    out = runs.groupby("interval_start").mean()
    out["runs"] = runs.groupby("interval_start").size()
    return out.reset_index()


def fetch_day(day: date) -> pd.DataFrame:
    from pipeline.ercot import _client

    api = _client()
    data = with_retries(lambda: api.get_60_day_sced_disclosure(day.isoformat(), verbose=False))
    return hourly(data["sced_load_resource"])


def read(start: date, end: date) -> pd.DataFrame:
    """Hourly totals for UTC days [start, end) from the bucket."""
    client, parts = archive.s3(), []
    for m in archive.months_between(start, end):
        df = archive._cached(client, archive.key_for(TABLE, m))
        if df is not None and len(df):
            parts.append(df)
    if not parts:
        return pd.DataFrame()
    df = pd.concat(parts, ignore_index=True)
    df["interval_start"] = pd.to_datetime(df["interval_start"], utc=True)
    a = pd.Timestamp(start, tz="UTC")
    b = pd.Timestamp(end, tz="UTC")
    return df[(df["interval_start"] >= a) & (df["interval_start"] < b)].sort_values(
        "interval_start"
    )


def backfill(start: date, end: date) -> int:
    """Fetch [start, end] day by day, one bucket file per month. Resumable: a day whose
    24+ hours are already in its month's file is skipped."""
    client, n = archive.s3(), 0
    for m in archive.months_between(start, end + timedelta(days=1)):
        k = archive.key_for(TABLE, m)
        old = archive._get(client, k)
        have = set()
        if old is not None and len(old):
            ct = pd.to_datetime(old["interval_start"], utc=True).dt.tz_convert("America/Chicago")
            counts = ct.dt.date.value_counts()
            have = set(counts[counts >= 23].index)
        nxt = archive.next_month(m)
        days = [
            d
            for d in (m + timedelta(days=i) for i in range((nxt - m).days))
            if start <= d <= end and d not in have
        ]
        new = []
        for d in days:
            try:
                new.append(fetch_day(d))
                log.info("load resources %s: done", d)
            except Exception as e:  # log the gap and go on (re-run fills it)
                log.warning("load resources %s failed: %s", d, e)
        if new:
            merged = archive.merge(old, pd.concat(new, ignore_index=True), KEY)
            client.put_object(Bucket=archive.bucket(), Key=k, Body=archive.to_parquet(merged))
            n += sum(len(x) for x in new)
            log.info("load resources %s: %d hours stored", f"{m:%Y-%m}", len(merged))
    return n


def main() -> None:
    from dotenv import load_dotenv

    load_dotenv()  # bucket and ERCOT credentials (no database connection here)
    setup_logging()
    p = argparse.ArgumentParser()
    p.add_argument("--start", type=date.fromisoformat, required=True)
    p.add_argument("--end", type=date.fromisoformat, required=True)
    a = p.parse_args()
    log.info("load resources: %d hours stored", backfill(a.start, a.end))


if __name__ == "__main__":
    main()
