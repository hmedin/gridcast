"""NWS GFS MOS station temperature forecasts for the load points (source 'gfsmos').

MOS is GFS output statistically corrected for each airport. We use the 06Z run of
D-1 (posted about 4-5 AM CT, well before the 10:00 issue), from the Iowa
Environmental Mesonet archive (mesonet.agron.iastate.edu), which also holds the
history. Values are 3-hourly; only the valid times that cover operating day D are kept.

    uv run python -m pipeline.mos --load-cache   # history from data/cache/mos (CSV)
    uv run python -m pipeline.mos --day 2026-12-15
"""

from __future__ import annotations

import argparse
import glob
import logging
import os
from datetime import UTC, date, datetime, timedelta

import pandas as pd
import requests

from db.models import WeatherForecast
from db.upsert import dedupe, upsert
from pipeline.jobs import setup_logging, with_retries

log = logging.getLogger("gridcast")

SOURCE = "gfsmos"
RUN_HOUR = 6  # UTC run of D-1
API = "https://mesonet.agron.iastate.edu/api/1/mos.json"
CACHE_DIR = "data/cache/mos"
# airport behind each load point
STATION = {
    "houston": "KHOU", "galveston": "KGLS", "bay_city": "KBYY", "tyler": "KTYR",
    "lufkin": "KLFK", "midland": "KMAF", "odessa": "KODO", "pecos": "KPEQ",
    "wichita_falls": "KSPS", "paris": "KPRX", "dallas": "KDAL", "fort_worth": "KFTW",
    "waco": "KACT", "austin": "KAUS", "san_antonio": "KSAT", "corpus_christi": "KCRP",
    "brownsville": "KBRO", "laredo": "KLRD", "mcallen": "KMFE", "abilene": "KABI",
    "san_angelo": "KSJT",
}  # fmt: skip
POINT_OF = {v: k for k, v in STATION.items()}


def run_for(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, RUN_HOUR, tzinfo=UTC) - timedelta(days=1)


def f_to_c(x: pd.Series) -> pd.Series:
    return (pd.to_numeric(x, errors="coerce") - 32.0) * 5.0 / 9.0


def to_rows(df: pd.DataFrame) -> list[dict]:
    """MOS table (station, runtime, ftime in UTC, tmp, dpt in F) -> weather rows for
    06Z runs only, valid times within 3 h of the next day's operating hours."""
    d = df[df["station"].isin(POINT_OF)].copy()
    d["run_time"] = pd.to_datetime(d["runtime"], utc=True)
    d["valid_time"] = pd.to_datetime(d["ftime"], utc=True)
    d = d[d["run_time"].dt.hour == RUN_HOUR]
    lead = (d["valid_time"] - d["run_time"]) / pd.Timedelta(hours=1)
    d = d[(lead >= 18) & (lead <= 54)]  # D runs ~05Z..04Z next day after a 06Z run of D-1
    out = pd.DataFrame(
        {
            "source": SOURCE,
            "run_time": d["run_time"],
            "point": d["station"].map(POINT_OF),
            "valid_time": d["valid_time"],
            "temp_c": f_to_c(d["tmp"]),
            "dewpoint_c": f_to_c(d["dpt"]),
        }
    ).dropna(subset=["temp_c"])
    out = out.astype(object).where(out.notna(), None)
    return out.to_dict("records")


def fetch_day(day: date) -> list[dict]:
    run = run_for(day).strftime("%Y-%m-%dT%H:%MZ")
    frames = []
    for st in STATION.values():

        def get(st=st):
            r = requests.get(
                API, params={"station": st, "model": "GFS", "runtime": run}, timeout=60
            )
            r.raise_for_status()
            return r.json().get("data", [])

        data = with_retries(get)
        if data:
            d = pd.DataFrame(data)
            frames.append(
                d.assign(runtime=d["runtime_utc"] + "Z", ftime=d["ftime_utc"] + "Z", station=st)
            )
    return to_rows(pd.concat(frames)) if frames else []


def run_live(engine) -> None:
    """Store tomorrow's MOS (06Z run of D-1). Idempotent; scheduled before the issue."""
    from pipeline.config import CT
    from pipeline.jobs import job_run, run_step

    day = datetime.now(UTC).astimezone(CT).date() + timedelta(days=1)

    def step() -> int:
        rows = dedupe(fetch_day(day), ["source", "run_time", "point", "valid_time"])
        if len({r["point"] for r in rows}) < len(STATION) // 2:
            raise RuntimeError(f"MOS 06Z run for {day}: only {len(rows)} rows so far")
        with engine.begin() as conn:
            return upsert(conn, WeatherForecast, rows)

    with job_run(engine, "gfsmos") as problems:
        run_step(engine, "gfsmos", f"gfsmos {day}", problems, step)


def load_cache(engine) -> int:
    n = 0
    for f in sorted(glob.glob(os.path.join(CACHE_DIR, "*.csv"))):
        rows = dedupe(to_rows(pd.read_csv(f)), ["source", "run_time", "point", "valid_time"])
        for i in range(0, len(rows), 5000):
            with engine.begin() as conn:
                n += upsert(conn, WeatherForecast, rows[i : i + 5000])
        log.info("gfsmos cache %s: %d rows", os.path.basename(f), len(rows))
    return n


def main() -> None:
    from db.session import get_engine

    setup_logging()
    p = argparse.ArgumentParser()
    p.add_argument("--load-cache", action="store_true")
    p.add_argument("--day", type=date.fromisoformat)
    a = p.parse_args()
    eng = get_engine()
    if a.load_cache:
        log.info("gfsmos: %d rows stored", load_cache(eng))
    if a.day:
        rows = dedupe(fetch_day(a.day), ["source", "run_time", "point", "valid_time"])
        with eng.begin() as conn:
            log.info("gfsmos %s: %d rows", a.day, upsert(conn, WeatherForecast, rows))


if __name__ == "__main__":
    main()
