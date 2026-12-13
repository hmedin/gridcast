"""NOAA National Blend of Models, gridded (2.5 km CONUS "core" GRIB2), at our 40
weather points: temperature, dewpoint, 80 m wind, sunlight and cloud cover.

A second, bias-corrected model next to HRRR (docs/BACKTEST.md). Only the 6 fields are
downloaded (byte ranges via Herbie) and only point values are kept.

No leakage: for operating day D we use D-1's 12Z run (else 06Z) only if S3 shows the
last forecast hour we need was posted before issue time. NBM is hourly to 36 hours,
then 3-hourly; later hours are filled by straight-line interpolation in time (wind
through its u/v components) and marked by nothing else, since all inputs predate issue.

    uv run python -m pipeline.nbm_grid --start 2024-11-01 --end 2026-12-14 --parallel 4
"""

from __future__ import annotations

import argparse
import logging
import shutil
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from db.models import WeatherForecast
from db.upsert import dedupe, upsert
from pipeline.config import POINTS, issue_time, operating_day_hours
from pipeline.jobs import setup_logging, with_retries
from pipeline.weather import _f, _field_by_shortname, nearest_indices

log = logging.getLogger("gridcast")
SOURCE = "nbmgrid"
BUCKET = "noaa-nbm-grib2-pds"
SEARCH = (
    r":(TMP|DPT):2 m above ground:\d+ hour fcst:nan|:DSWRF:surface:\d+ hour fcst:nan"
    r"|:TCDC:surface:\d+ hour fcst:nan|:(WIND|WDIR):80 m above ground:\d+ hour fcst:nan"
)
CACHE = Path("data/cache/nbmgrid")
_IDX: list[tuple] | None = None


def needed_fxx(run: datetime, hours: pd.DatetimeIndex) -> list[int]:
    """Forecast hours to download: every needed hour up to 36, then the 3-hourly
    steps that bracket the rest (for interpolation)."""
    run_ts = pd.Timestamp(run)
    want = sorted({int((h - run_ts) / pd.Timedelta(hours=1)) for h in hours})
    out = set()
    for f in want:
        if f <= 36:
            out.add(f)
        else:
            out.update({f - f % 3, f + (-f) % 3})
    return sorted(out)


def run_for_day(client, day: date) -> datetime | None:
    hours = operating_day_hours(day)
    prev = day - timedelta(days=1)
    for hh in (12, 6):
        run = datetime(prev.year, prev.month, prev.day, hh, tzinfo=UTC)
        last = needed_fxx(run, hours)[-1]
        key = f"blend.{prev:%Y%m%d}/{hh:02d}/core/blend.t{hh:02d}z.core.f{last:03d}.co.grib2"
        objs = client.list_objects_v2(Bucket=BUCKET, Prefix=key).get("Contents", [])
        if objs and objs[0]["LastModified"] < issue_time(day):
            return run
    return None


def rows_for_fxx(run: datetime, fxx: int, save_dir: Path) -> dict:
    """Point values for one forecast hour: {var: array over POINTS}."""
    global _IDX
    from herbie import Herbie

    h = Herbie(
        pd.Timestamp(run).tz_localize(None),
        model="nbm",
        product="co",
        fxx=fxx,
        save_dir=save_dir,
        verbose=False,
    )
    if h.grib is None:
        raise FileNotFoundError(f"NBM {run:%Y-%m-%d %HZ} f{fxx:03d} not available")
    ds = h.xarray(SEARCH, remove_grib=True)
    f = _field_by_shortname(ds if isinstance(ds, list) else [ds])
    if _IDX is None:
        da = next(iter(f.values()))
        _IDX = nearest_indices(da.latitude.values, da.longitude.values, POINTS)

    def at(name: str) -> np.ndarray:
        if name not in f:
            return np.full(len(POINTS), np.nan)
        v = f[name].values
        return np.array([v[i] for i in _IDX], dtype=float)

    return {
        "temp_c": at("2t") - 273.15,
        "dewpoint_c": at("2d") - 273.15,
        "ws": at("ws"),
        "wdir": at("wdir"),
        "ghi_wm2": at("sdswrf"),
        "cloud_pct": at("tcc"),
    }


def to_hourly(run: datetime, by_fxx: dict[int, dict], hours: pd.DatetimeIndex) -> list[dict]:
    """Rows at each hour of ``hours``, interpolating 3-hourly steps in time."""
    names = [p.name for p in POINTS]
    frames = []
    for fxx, vals in by_fxx.items():
        rad = np.radians(vals["wdir"])
        # meteorological direction: wind FROM; components of the vector it blows toward
        u, v = -vals["ws"] * np.sin(rad), -vals["ws"] * np.cos(rad)
        frames.append(
            pd.DataFrame(
                {
                    "valid_time": pd.Timestamp(run) + pd.Timedelta(hours=fxx),
                    "point": names,
                    "temp_c": vals["temp_c"],
                    "dewpoint_c": vals["dewpoint_c"],
                    "u": u,
                    "v": v,
                    "ghi_wm2": vals["ghi_wm2"],
                    "cloud_pct": vals["cloud_pct"],
                }
            )
        )
    df = pd.concat(frames)
    out = []
    for point, g in df.groupby("point"):
        g = g.set_index("valid_time").drop(columns="point").sort_index()
        full = g.reindex(g.index.union(hours)).interpolate(method="time", limit_area="inside")
        full = full.reindex(hours)
        speed = np.hypot(full["u"], full["v"])
        direction = (np.degrees(np.arctan2(-full["u"], -full["v"])) + 360) % 360
        for t, r in full.iterrows():
            out.append(
                {
                    "source": SOURCE,
                    "run_time": run,
                    "point": point,
                    "valid_time": t.to_pydatetime(),
                    "temp_c": _f(r["temp_c"]),
                    "dewpoint_c": _f(r["dewpoint_c"]),
                    "wind_speed_80m": _f(speed[t]),
                    "wind_dir_80m": _f(direction[t]),
                    "ghi_wm2": _f(r["ghi_wm2"]),
                    "cloud_pct": _f(r["cloud_pct"]),
                }
            )
    return out


def fetch_day(client, day: date, workers: int = 4) -> list[dict]:
    run = run_for_day(client, day)
    if run is None:
        return []
    hours = operating_day_hours(day)
    save = CACHE / f"{day}"
    try:
        fx = needed_fxx(run, hours)
        # ecCodes isn't safe to initialise from several threads at once: decode one first.
        vals = [with_retries(rows_for_fxx, run, fx[0], save)]
        with ThreadPoolExecutor(workers) as ex:
            vals += list(ex.map(lambda f: with_retries(rows_for_fxx, run, f, save), fx[1:]))
        return to_hourly(run, dict(zip(fx, vals, strict=True)), hours)
    finally:
        shutil.rmtree(save, ignore_errors=True)


def backfill(engine, start: date, end: date, parallel: int = 4) -> None:
    from sqlalchemy import text

    from pipeline.nbm import _s3

    with engine.connect() as conn:
        have = set(
            conn.execute(
                text(
                    "SELECT DISTINCT (run_time AT TIME ZONE 'UTC')::date + 1 FROM weather_forecast "
                    "WHERE source = 'nbmgrid'"
                )
            ).scalars()
        )
    days = [start + timedelta(days=k) for k in range((end - start).days)]
    todo = [d for d in days if d not in have]
    log.info("nbmgrid: %d days to fetch (%d already stored)", len(todo), len(days) - len(todo))
    client = _s3()
    for i, d in enumerate(todo, 1):
        try:
            rows = dedupe(
                fetch_day(client, d, parallel), ["source", "run_time", "point", "valid_time"]
            )
        except Exception as exc:  # noqa: BLE001 - logged; a rerun picks the day up again
            log.warning("nbmgrid %s failed: %s", d, exc)
            continue
        if rows:
            with engine.begin() as conn:
                upsert(conn, WeatherForecast, rows)
        if i % 10 == 0 or not rows:
            log.info("nbmgrid %s: %d rows (%d/%d)", d, len(rows), i, len(todo))


def run_live(engine, workers: int = 2) -> None:
    """Store tomorrow's NBM grid run (D-1 12Z, posted ~7:10 AM CST / 8:10 CDT; else
    06Z) for the issue job. Idempotent; scheduled twice before the 9:40 issue."""
    from pipeline.config import CT
    from pipeline.jobs import job_run, run_step
    from pipeline.nbm import _s3

    day = datetime.now(UTC).astimezone(CT).date() + timedelta(days=1)

    def step() -> int:
        rows = dedupe(fetch_day(_s3(), day, workers), ["source", "run_time", "point", "valid_time"])
        if not rows:
            raise RuntimeError(f"no NBM grid run for {day} posted yet")
        with engine.begin() as conn:
            return upsert(conn, WeatherForecast, rows)

    with job_run(engine, "nbmgrid") as problems:
        run_step(engine, "nbmgrid", f"nbmgrid {day}", problems, step)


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
