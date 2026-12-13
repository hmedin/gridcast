"""NOAA National Blend of Models (NBM) station forecasts for Texas, from the public
AWS archive (noaa-nbm-grib2-pds): one small text bulletin per run (NBS: 3-hourly
temperature, dewpoint and sky cover per station, out to 72 hours).

Used as a second weather source for load (docs/BACKTEST.md suggestion 3). No leakage:
for operating day D we take the 12Z run on D-1 only if S3 shows it was posted before
issue time (else the 06Z run), and the stored run_time lets features re-check it.

    uv run python -m pipeline.nbm --start 2024-11-01 --end 2026-12-13 --parallel 4
"""

from __future__ import annotations

import argparse
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta

import pandas as pd

from db.models import WeatherForecast
from db.session import get_engine
from db.upsert import dedupe, upsert
from pipeline.config import issue_time, operating_day_hours
from pipeline.jobs import setup_logging, with_retries

log = logging.getLogger("gridcast")
BUCKET = "noaa-nbm-grib2-pds"
SOURCE = "nbm"
# Airport stations per ERCOT weather zone (NBS station ids).
STATIONS: dict[str, str] = {
    **dict.fromkeys(("KIAH", "KHOU", "KSGR", "KCXO", "KGLS"), "COAST"),
    **dict.fromkeys(("KTYR", "KGGG", "KLFK"), "EAST"),
    **dict.fromkeys(("KMAF", "KINK", "KFST"), "FAR_WEST"),
    **dict.fromkeys(("KSPS", "KPRX"), "NORTH"),
    **dict.fromkeys(("KDFW", "KDAL", "KAFW", "KACT", "KGKY"), "NORTH_C"),
    **dict.fromkeys(("KCRP", "KBRO", "KHRL", "KMFE", "KLRD"), "SOUTHERN"),
    **dict.fromkeys(("KAUS", "KSAT", "KSSF", "KCLL"), "SOUTH_C"),
    **dict.fromkeys(("KABI", "KSJT"), "WEST"),
}
HEADER = re.compile(r"^ (K[A-Z0-9]{3})\s+NBM\s+(?:V[\d.]+\s+)?NBS GUIDANCE", re.M)


def _f_to_c(f: float) -> float:
    return (f - 32.0) * 5.0 / 9.0


def _num(cells: list[str], i: int) -> float | None:
    v = cells[i] if i < len(cells) else ""
    return float(v) if re.fullmatch(r"-?\d+", v) else None


def _cells(line: str) -> list[str]:
    body = line[5:]
    return [body[i : i + 3].strip() for i in range(0, len(body), 3)]


def parse_bulletin(text: str, run: datetime, stations=STATIONS) -> list[dict]:
    """Rows (point, valid_time, temp_c, dewpoint_c, cloud_pct) for the wanted stations."""
    rows: list[dict] = []
    for m in HEADER.finditer(text):
        sid = m.group(1)
        if sid not in stations:
            continue
        block = []
        for ln in text[m.end() : m.end() + 4000].split("\n")[1:]:
            if "NBS GUIDANCE" in ln:  # the next station's block starts here
                break
            block.append(ln)
        lines = {ln[1:4].strip(): ln for ln in block if len(ln) > 5}
        if "FHR" not in lines or "TMP" not in lines:
            continue
        fhr = _cells(lines["FHR"])
        get = {k: _cells(lines[k]) if k in lines else [] for k in ("TMP", "DPT", "SKY")}
        for i, h in enumerate(fhr):
            if not h.isdigit():
                continue
            t, td, sky = (_num(get[k], i) for k in ("TMP", "DPT", "SKY"))
            rows.append(
                {
                    "source": SOURCE,
                    "run_time": run,
                    "point": sid,
                    "valid_time": run + timedelta(hours=int(h)),
                    "temp_c": None if t is None else _f_to_c(t),
                    "dewpoint_c": None if td is None else _f_to_c(td),
                    "cloud_pct": sky,
                }
            )
    return rows


def _s3():
    import boto3
    from botocore import UNSIGNED
    from botocore.config import Config

    return boto3.client("s3", config=Config(signature_version=UNSIGNED), region_name="us-east-1")


def candidate_runs(day: date) -> list[datetime]:
    """Runs that can serve ``day``, newest first: D-1's 12Z, 06Z and 00Z, then D-2's
    18Z. NOAA sometimes posts a bulletin hours late; an older run that was already
    posted still covers all of D (the bulletins run about three days ahead)."""
    prev = datetime(day.year, day.month, day.day, tzinfo=UTC) - timedelta(days=1)
    return [prev + timedelta(hours=h) for h in (12, 6, 0, -6)]


def run_for_day(client, day: date) -> tuple[datetime, str] | None:
    """(run time, key) of the newest candidate bulletin posted before issue time."""
    cutoff = issue_time(day)
    for run in candidate_runs(day):
        key = f"blend.{run:%Y%m%d}/{run:%H}/text/blend_nbstx.t{run:%H}z"
        objs = client.list_objects_v2(Bucket=BUCKET, Prefix=key).get("Contents", [])
        if objs and objs[0]["LastModified"] < cutoff:
            return run, key
    return None


def fetch_day(client, day: date) -> list[dict]:
    picked = run_for_day(client, day)
    if picked is None:
        return []
    run, key = picked
    text = client.get_object(Bucket=BUCKET, Key=key)["Body"].read().decode("ascii", "replace")
    hours = operating_day_hours(day)
    lo, hi = hours[0] - pd.Timedelta(hours=3), hours[-1] + pd.Timedelta(hours=3)
    return [r for r in parse_bulletin(text, run) if lo <= pd.Timestamp(r["valid_time"]) <= hi]


def backfill(engine, start: date, end: date, parallel: int = 4) -> None:
    from sqlalchemy import text

    with engine.connect() as conn:
        have = {
            r[0]
            for r in conn.execute(
                text(
                    "SELECT DISTINCT (run_time AT TIME ZONE 'UTC')::date FROM weather_forecast "
                    "WHERE source = 'nbm'"
                )
            )
        }
    days = [start + timedelta(days=k) for k in range((end - start).days)]
    todo = [d for d in days if (d - timedelta(days=1)) not in have]
    log.info("nbm: %d days to fetch (%d already stored)", len(todo), len(days) - len(todo))
    client = _s3()

    def one(d: date) -> tuple[date, int]:
        rows = dedupe(
            with_retries(fetch_day, client, d), ["source", "run_time", "point", "valid_time"]
        )
        if rows:
            with engine.begin() as conn:
                upsert(conn, WeatherForecast, rows)
        return d, len(rows)

    with ThreadPoolExecutor(parallel) as ex:
        for i, (d, n) in enumerate(ex.map(one, todo), 1):
            if i % 25 == 0 or n == 0:
                log.info("nbm %s: %d rows (%d/%d)", d, n, i, len(todo))


def run_live(engine) -> None:
    """Store tomorrow's NBM run (the 12Z bulletin on D-1, posted ~7:15 AM CT) for the
    issue job. Idempotent; scheduled twice before the 9:40 issue."""
    from datetime import datetime as dt

    from pipeline.config import CT
    from pipeline.jobs import job_run, run_step

    day = dt.now(UTC).astimezone(CT).date() + timedelta(days=1)
    client = _s3()

    def step() -> int:
        rows = dedupe(fetch_day(client, day), ["source", "run_time", "point", "valid_time"])
        if not rows:
            raise RuntimeError(f"no NBM bulletin for {day} posted yet")
        with engine.begin() as conn:
            return upsert(conn, WeatherForecast, rows)

    with job_run(engine, "nbm") as problems:
        run_step(engine, "nbm", f"nbm {day}", problems, step)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--start", type=date.fromisoformat, required=True)
    p.add_argument("--end", type=date.fromisoformat, required=True)
    p.add_argument("--parallel", type=int, default=4)
    a = p.parse_args()
    setup_logging()
    backfill(get_engine(), a.start, a.end, a.parallel)


if __name__ == "__main__":
    main()
