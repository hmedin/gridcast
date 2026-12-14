"""Airport (ASOS) hourly observations at the airport behind each load point.

Labels and analysis only, never model inputs for day D: the load model uses them to
measure how far each city's temperature forecast ran off over the recent past (days
up to D-2) and remove that bias (model.features OBS_CORRECT). Stored in weather_obs,
keyed by the METAR time, which matches the NWS observation rows for the same report.
Source: the Iowa Environmental Mesonet ASOS archive (mesonet.agron.iastate.edu).

    uv run python -m pipeline.asos --load-cache   # history from data/cache/asos (CSV)
    uv run python -m pipeline.asos --days 3       # the last 3 days
"""

from __future__ import annotations

import argparse
import glob
import io
import logging
import os
from datetime import UTC, date, datetime, timedelta

import pandas as pd
import requests

from db.models import WeatherObs
from db.upsert import dedupe, upsert
from pipeline import archive
from pipeline.jobs import setup_logging, with_retries
from pipeline.mos import STATION, f_to_c

log = logging.getLogger("gridcast")

API = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"
CACHE_DIR = "data/cache/asos"
KEY = ["station", "obs_time"]


def to_rows(df: pd.DataFrame) -> list[dict]:
    """IEM CSV (station without the K, valid in UTC, tmpf, dwpf, optional sknt) ->
    weather_obs rows for our airports."""
    d = df.copy()
    d["station"] = "K" + d["station"].astype(str).str.upper()
    d = d[d["station"].isin(set(STATION.values()))]
    d["obs_time"] = pd.to_datetime(d["valid"], utc=True, errors="coerce")
    d["temp_c"] = f_to_c(d["tmpf"])
    d["dewpoint_c"] = f_to_c(d["dwpf"])
    kt = pd.to_numeric(d["sknt"], errors="coerce") if "sknt" in d else float("nan")
    d["wind_speed_ms"] = kt * 0.514444
    d = d.dropna(subset=["obs_time", "temp_c"])
    rows = []
    for r in d[["station", "obs_time", "temp_c", "dewpoint_c", "wind_speed_ms"]].itertuples(
        index=False
    ):
        rows.append(
            {
                "station": r.station,
                "obs_time": r.obs_time.to_pydatetime(),
                "temp_c": float(r.temp_c),
                "dewpoint_c": None if pd.isna(r.dewpoint_c) else float(r.dewpoint_c),
                "wind_speed_ms": None if pd.isna(r.wind_speed_ms) else float(r.wind_speed_ms),
            }
        )
    return dedupe(rows, KEY)


def fetch(start: date, end: date) -> list[dict]:
    """Routine hourly reports for every airport, UTC days [start, end]."""
    params = [("station", s.removeprefix("K")) for s in STATION.values()]
    params += [("data", v) for v in ("tmpf", "dwpf", "sknt")]
    params += [
        ("year1", start.year), ("month1", start.month), ("day1", start.day),
        ("year2", end.year), ("month2", end.month), ("day2", end.day),
        ("tz", "Etc/UTC"), ("format", "onlycomma"), ("latlon", "no"),
        ("missing", "M"), ("trace", "T"), ("direct", "no"), ("report_type", 3),
    ]  # fmt: skip

    def get():
        r = requests.get(API, params=params, timeout=120)
        r.raise_for_status()
        return r.text

    df = pd.read_csv(io.StringIO(with_retries(get)), na_values=["M", "T"])
    return to_rows(df) if len(df) else []


def run_live(engine) -> None:
    """Store the last 3 days. Idempotent; scheduled before the issue."""
    from pipeline.jobs import job_run, run_step

    today = datetime.now(UTC).date()

    def step() -> int:
        rows = fetch(today - timedelta(days=3), today)
        if len({r["station"] for r in rows}) < len(STATION) // 2:
            raise RuntimeError(f"ASOS: only {len(rows)} rows for the last 3 days")
        with engine.begin() as conn:
            return upsert(conn, WeatherObs, rows)

    with job_run(engine, "asos") as problems:
        run_step(engine, "asos", "asos last 3 days", problems, step)


def load_cache(engine, today: date) -> int:
    """Cache CSVs: months past the archive window go straight to the bucket (so the
    history never passes through Postgres), the rest to Postgres."""
    rows = []
    for f in sorted(glob.glob(os.path.join(CACHE_DIR, "*.csv"))):
        rows += to_rows(pd.read_csv(f, na_values=["M", "T"]))
    df = pd.DataFrame(dedupe(rows, KEY))
    if df.empty:
        return 0
    df["obs_time"] = pd.to_datetime(df["obs_time"], utc=True)
    df["pulled_at"] = pd.Timestamp.now(tz="UTC")
    month = df["obs_time"].dt.tz_localize(None).dt.to_period("M").dt.start_time.dt.date
    old = set(archive.archivable_months(min(month), today))
    client, n = archive.s3(), 0
    for m, g in df.groupby(month):
        if m in old:
            k = archive.key_for("weather_obs", m)
            merged = archive.merge(archive._get(client, k), g, tuple(KEY))
            client.put_object(Bucket=archive.bucket(), Key=k, Body=archive.to_parquet(merged))
            log.info("asos %s: %d rows to the archive", f"{m:%Y-%m}", len(g))
        else:
            recs = g.drop(columns="pulled_at").to_dict("records")
            for r in recs:
                r["obs_time"] = r["obs_time"].to_pydatetime()
                for c in ("dewpoint_c", "wind_speed_ms"):
                    r[c] = None if pd.isna(r[c]) else r[c]
            for i in range(0, len(recs), 5000):
                with engine.begin() as conn:
                    upsert(conn, WeatherObs, recs[i : i + 5000])
            log.info("asos %s: %d rows to Postgres", f"{m:%Y-%m}", len(g))
        n += len(g)
    return n


def main() -> None:
    from db.session import get_engine

    setup_logging()
    p = argparse.ArgumentParser()
    p.add_argument("--load-cache", action="store_true")
    p.add_argument("--days", type=int)
    a = p.parse_args()
    eng = get_engine()
    today = datetime.now(UTC).date()
    if a.load_cache:
        log.info("asos: %d rows stored", load_cache(eng, today))
    if a.days:
        rows = fetch(today - timedelta(days=a.days), today)
        with eng.begin() as conn:
            log.info("asos: %d rows", upsert(conn, WeatherObs, rows))


if __name__ == "__main__":
    main()
