"""ECMWF IFS open data (0.25 degree, 00Z run) at our 40 weather points: wind at 100 m.

ECMWF's own free forecast files, from Google's mirror of ECMWF open data. Only the two
100 m wind fields are fetched, by byte range using each file's index (~1.3 MB each).
Wind is the target ECMWF improved in the screen (docs/BACKTEST.md).

No leakage: day D uses the 00Z run on D-1, and only if the mirror shows the last step
we need was created before issue time (it normally lands ~07:30Z). Steps are 3-hourly;
hours between are interpolated in time through the u/v components, from that run only.
Stored as source 'ecmwf' in the 80 m wind columns.

    uv run python -m pipeline.ecmwf --start 2024-11-01 --end 2026-12-14 --parallel 4
"""

from __future__ import annotations

import argparse
import json
import logging
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from db.models import WeatherForecast
from db.upsert import dedupe, upsert
from pipeline.config import POINTS, issue_time, operating_day_hours
from pipeline.jobs import setup_logging, with_retries
from pipeline.weather import _f

log = logging.getLogger("gridcast")
SOURCE = "ecmwf"
BASE = "https://storage.googleapis.com/ecmwf-open-data"
META = "https://storage.googleapis.com/storage/v1/b/ecmwf-open-data/o"
PARAMS = ("100u", "100v")
UA = {"User-Agent": "gridcast"}


def file_url(run: datetime, step: int, ext: str) -> str:
    d = f"{run:%Y%m%d}"
    return f"{BASE}/{d}/{run:%H}z/ifs/0p25/oper/{d}{run:%H}0000-{step}h-oper-fc.{ext}"


def needed_steps(run: datetime, hours: pd.DatetimeIndex) -> list[int]:
    """3-hourly steps covering ``hours`` (bracketing ones for interpolation)."""
    leads = [int((h - pd.Timestamp(run)) / pd.Timedelta(hours=1)) for h in hours]
    return list(range(min(leads) - min(leads) % 3, max(leads) + (-max(leads)) % 3 + 1, 3))


def posted_before(run: datetime, step: int, cutoff: datetime) -> bool:
    name = file_url(run, step, "grib2").removeprefix(BASE + "/")
    r = requests.get(
        META, params={"prefix": name, "fields": "items(name,timeCreated)"}, timeout=30, headers=UA
    )
    r.raise_for_status()
    items = [i for i in r.json().get("items", []) if i["name"] == name]
    return bool(items) and pd.Timestamp(items[0]["timeCreated"]) < pd.Timestamp(cutoff)


def fetch_step(run: datetime, step: int) -> bytes:
    """The GRIB bytes of the 100 m u and v fields for one step."""
    idx = requests.get(file_url(run, step, "index"), timeout=30, headers=UA)
    idx.raise_for_status()
    parts = []
    for line in idx.text.splitlines():
        rec = json.loads(line)
        if rec.get("param") in PARAMS and rec.get("levtype") == "sfc":
            a, n = rec["_offset"], rec["_length"]
            r = requests.get(
                file_url(run, step, "grib2"),
                timeout=60,
                headers={**UA, "Range": f"bytes={a}-{a + n - 1}"},
            )
            r.raise_for_status()
            parts.append(r.content)
    if len(parts) != len(PARAMS):
        raise FileNotFoundError(f"ECMWF {run:%Y-%m-%d %HZ} +{step}h: wind fields missing")
    return b"".join(parts)


def decode(grib: bytes) -> tuple[np.ndarray, np.ndarray]:
    """u and v at each of POINTS (nearest grid cell)."""
    import xarray as xr

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "w.grib2"
        path.write_bytes(grib)
        ds = xr.open_dataset(path, engine="cfgrib", backend_kwargs={"indexpath": ""})
        lat, lon = ds["latitude"].values, ds["longitude"].values
        lon = np.where(lon > 180, lon - 360, lon)
        ii = [int(np.abs(lat - p.lat).argmin()) for p in POINTS]
        jj = [int(np.abs(lon - p.lon).argmin()) for p in POINTS]
        u = np.array([float(ds["u100"].values[i, j]) for i, j in zip(ii, jj, strict=True)])
        v = np.array([float(ds["v100"].values[i, j]) for i, j in zip(ii, jj, strict=True)])
        ds.close()
    return u, v


def to_hourly(run: datetime, by_step: dict[int, tuple], hours: pd.DatetimeIndex) -> list[dict]:
    out = []
    for k, p in enumerate(POINTS):
        g = pd.DataFrame(
            {"u": [by_step[s][0][k] for s in by_step], "v": [by_step[s][1][k] for s in by_step]},
            index=[pd.Timestamp(run) + pd.Timedelta(hours=s) for s in by_step],
        ).sort_index()
        full = g.reindex(g.index.union(hours)).interpolate(method="time", limit_area="inside")
        full = full.reindex(hours)
        speed = np.hypot(full["u"], full["v"])
        direction = (np.degrees(np.arctan2(-full["u"], -full["v"])) + 360) % 360
        out += [
            {
                "source": SOURCE,
                "run_time": run,
                "point": p.name,
                "valid_time": t.to_pydatetime(),
                "wind_speed_80m": _f(speed[t]),
                "wind_dir_80m": _f(direction[t]),
            }
            for t in hours
        ]
    return out


def fetch_day(day: date, workers: int = 4) -> list[dict]:
    prev = day - timedelta(days=1)
    run = datetime(prev.year, prev.month, prev.day, 0, tzinfo=UTC)
    hours = operating_day_hours(day)
    steps = needed_steps(run, hours)
    if not posted_before(run, steps[-1], issue_time(day)):
        return []
    with ThreadPoolExecutor(workers) as ex:  # downloads in parallel, decoding one at a time
        blobs = list(ex.map(lambda s: with_retries(fetch_step, run, s), steps))
    return to_hourly(run, {s: decode(b) for s, b in zip(steps, blobs, strict=True)}, hours)


def backfill(engine, start: date, end: date, parallel: int = 4) -> None:
    from sqlalchemy import text

    with engine.connect() as conn:
        have = set(
            conn.execute(
                text(
                    "SELECT DISTINCT (run_time AT TIME ZONE 'UTC')::date + 1 FROM weather_forecast "
                    "WHERE source = 'ecmwf'"
                )
            ).scalars()
        )
    todo = [start + timedelta(days=k) for k in range((end - start).days)]
    todo = [d for d in todo if d not in have]
    log.info("ecmwf: %d days to fetch", len(todo))
    for i, d in enumerate(todo, 1):
        try:
            rows = dedupe(fetch_day(d, parallel), ["source", "run_time", "point", "valid_time"])
        except Exception as exc:  # noqa: BLE001 - logged; a rerun picks the day up again
            log.warning("ecmwf %s failed: %s", d, exc)
            continue
        if rows:
            with engine.begin() as conn:
                upsert(conn, WeatherForecast, rows)
        if i % 20 == 0 or not rows:
            log.info("ecmwf %s: %d rows (%d/%d)", d, len(rows), i, len(todo))


def run_live(engine) -> None:
    """Store tomorrow's ECMWF run (00Z on D-1, posted ~1:30 AM CT) for the issue job.
    Idempotent; scheduled a few times before the 9:40 issue."""
    from pipeline.config import CT
    from pipeline.jobs import job_run, run_step

    day = datetime.now(UTC).astimezone(CT).date() + timedelta(days=1)

    def step() -> int:
        rows = dedupe(fetch_day(day), ["source", "run_time", "point", "valid_time"])
        if not rows:
            raise RuntimeError(f"no ECMWF run for {day} posted yet")
        with engine.begin() as conn:
            return upsert(conn, WeatherForecast, rows)

    with job_run(engine, "ecmwf") as problems:
        run_step(engine, "ecmwf", f"ecmwf {day}", problems, step)


def main() -> None:
    from db.session import get_engine

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--start", type=date.fromisoformat, required=True)
    p.add_argument("--end", type=date.fromisoformat, required=True)
    p.add_argument("--parallel", type=int, default=4)
    a = p.parse_args()
    setup_logging()
    backfill(get_engine(), a.start, a.end, a.parallel)


if __name__ == "__main__":
    main()
