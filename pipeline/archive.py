"""Cold storage: monthly Parquet files in the Lightsail (S3) bucket.

Bulk history (prices, fuel mix, HRRR weather) is moved out of Postgres once a whole
month is older than ``KEEP_DAYS``. Postgres keeps the recent, hot data the dashboard
and live jobs use; training and backtests read both through :func:`read`.

Locked forecasts, ERCOT snapshots and grades are never archived.

Moving a month is safe to re-run:
1. read the month's rows from Postgres (and merge any file already archived),
2. upload the Parquet file, download it again and check the row count and keys,
3. only then delete those rows from Postgres (rows pulled before step 1 only).

Run: ``uv run python -m pipeline.archive [--keep-days 90] [--vacuum]``
"""

from __future__ import annotations

import argparse
import io
import logging
import os
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pandas as pd
from sqlalchemy import Engine, text

log = logging.getLogger("gridcast")

KEEP_DAYS = 90
CACHE = Path("data/cache/archive")


@dataclass(frozen=True)
class Table:
    name: str
    time_col: str  # month partitions follow this column (UTC)
    key: tuple[str, ...]


TABLES: dict[str, Table] = {
    t.name: t
    for t in (
        Table("ercot_spp", "interval_start", ("market", "location", "interval_start")),
        Table("ercot_fuel_mix", "interval_start", ("interval_start", "fuel")),
        Table("weather_forecast", "valid_time", ("source", "run_time", "point", "valid_time")),
        Table("weather_wind10", "valid_time", ("run_time", "point", "valid_time")),
        # airport observations (NWS hourly job, pipeline.asos): labels and bias only
        Table("weather_obs", "obs_time", ("station", "obs_time")),
        # ERCOT's zone temperature postings: ~2,300 rows a day, read by nothing live
        Table(
            "ercot_weather_assumption", "interval_start", ("published_at", "interval_start", "zone")
        ),
    )
}
NEVER_ARCHIVED = frozenset({"forecast", "ercot_forecast_snapshot", "grade"})


# --- months ----------------------------------------------------------------


def month_start(d: date) -> date:
    return d.replace(day=1)


def next_month(m: date) -> date:
    return (m.replace(day=28) + timedelta(days=4)).replace(day=1)


def month_bounds(m: date) -> tuple[datetime, datetime]:
    """UTC bounds of calendar month ``m`` (partitions are UTC months)."""
    a = datetime(m.year, m.month, 1, tzinfo=UTC)
    n = next_month(m)
    return a, datetime(n.year, n.month, 1, tzinfo=UTC)


def months_between(start: date, end: date) -> list[date]:
    """Months overlapping [start, end)."""
    out, m = [], month_start(start)
    while m < end:
        out.append(m)
        m = next_month(m)
    return out


def archivable_months(oldest: date, today: date, keep_days: int = KEEP_DAYS) -> list[date]:
    """Whole months that ended at least ``keep_days`` before ``today``."""
    cutoff = today - timedelta(days=keep_days)
    return [m for m in months_between(oldest, cutoff) if next_month(m) <= cutoff]


def key_for(table: str, m: date) -> str:
    return f"{table}/{m:%Y-%m}.parquet"


# --- bucket ----------------------------------------------------------------


def bucket() -> str:
    return os.environ["ARCHIVE_BUCKET"]


def s3():
    """S3 client: the access key in .env on a PC; on the server, the credentials the
    Lightsail bucket grants the attached instance (boto3's default chain)."""
    import boto3

    kw: dict = {"region_name": os.environ.get("ARCHIVE_REGION", "us-east-1")}
    if os.environ.get("ARCHIVE_ACCESS_KEY_ID"):
        kw["aws_access_key_id"] = os.environ["ARCHIVE_ACCESS_KEY_ID"]
        kw["aws_secret_access_key"] = os.environ["ARCHIVE_SECRET_ACCESS_KEY"]
    return boto3.client("s3", **kw)


def to_parquet(df: pd.DataFrame) -> bytes:
    buf = io.BytesIO()
    df.to_parquet(buf, index=False, compression="zstd")
    return buf.getvalue()


def merge(old: pd.DataFrame | None, new: pd.DataFrame, key: tuple[str, ...]) -> pd.DataFrame:
    """Union of an archived file and new rows; on a key clash the newer pull wins."""
    df = new if old is None or old.empty else pd.concat([old, new], ignore_index=True)
    if "pulled_at" in df:
        df = df.sort_values("pulled_at", kind="stable")
    return df.drop_duplicates(list(key), keep="last").sort_values(list(key)).reset_index(drop=True)


def _get(client, k: str) -> pd.DataFrame | None:
    try:
        body = client.get_object(Bucket=bucket(), Key=k)["Body"].read()
    except client.exceptions.NoSuchKey:
        return None
    return pd.read_parquet(io.BytesIO(body))


# --- moving a month --------------------------------------------------------


def archive_month(engine: Engine, table: str, m: date, client=None) -> int:
    """Move one month of ``table`` from Postgres to the bucket. Returns rows moved."""
    if table in NEVER_ARCHIVED or table not in TABLES:
        raise ValueError(f"{table} is not archivable")
    t = TABLES[table]
    client = client or s3()
    a, b = month_bounds(m)
    where = f"{t.time_col} >= :a AND {t.time_col} < :b"
    with engine.connect() as conn:
        snap = conn.execute(text("SELECT now()")).scalar()
        new = pd.read_sql(
            text(f"SELECT * FROM {table} WHERE {where} AND pulled_at <= :snap"),
            conn,
            params={"a": a, "b": b, "snap": snap},
        )
    if new.empty:
        return 0
    k = key_for(table, m)
    merged = merge(_get(client, k), new, t.key)
    client.put_object(Bucket=bucket(), Key=k, Body=to_parquet(merged))
    back = _get(client, k)
    if back is None or len(back) != len(merged):
        raise RuntimeError(f"{k}: verification failed, nothing deleted")
    keys = back.set_index(list(t.key)).index
    if not new.set_index(list(t.key)).index.isin(keys).all():
        raise RuntimeError(f"{k}: some rows missing from the file, nothing deleted")
    with engine.begin() as conn:
        n = conn.execute(
            text(f"DELETE FROM {table} WHERE {where} AND pulled_at <= :snap"),
            {"a": a, "b": b, "snap": snap},
        ).rowcount
    log.info("archive %s %s: %s rows moved (file has %s)", table, f"{m:%Y-%m}", n, len(back))
    return n


def oldest_month(engine: Engine, table: str) -> date | None:
    t = TABLES[table]
    with engine.connect() as conn:
        v = conn.execute(text(f"SELECT min({t.time_col}) FROM {table}")).scalar()
    return None if v is None else v.astimezone(UTC).date().replace(day=1)


def run(engine: Engine, today: date, keep_days: int = KEEP_DAYS, vacuum: bool = False) -> int:
    client, total = s3(), 0
    for table in TABLES:
        oldest = oldest_month(engine, table)
        if oldest is None:
            continue
        moved = sum(
            archive_month(engine, table, m, client)
            for m in archivable_months(oldest, today, keep_days)
        )
        total += moved
        if moved and vacuum:
            # VACUUM FULL returns the space to the database's size quota; it can't
            # run inside a transaction, so use an autocommit connection.
            with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
                conn.execute(text(f"VACUUM (FULL, ANALYZE) {table}"))
            log.info("archive %s: vacuumed", table)
    return total


# --- reading ---------------------------------------------------------------


def _cached(client, k: str) -> pd.DataFrame | None:
    """Download a month file once; re-download only if the bucket copy changed."""
    try:
        etag = client.head_object(Bucket=bucket(), Key=k)["ETag"].strip('"')
    except client.exceptions.ClientError:
        return None
    path = CACHE / f"{k.removesuffix('.parquet')}.{etag}.parquet"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        for old in path.parent.glob(f"{Path(k).stem}.*.parquet"):
            old.unlink()
        client.download_file(bucket(), k, str(path))
    return pd.read_parquet(path)


def read_archive(table: str, start: datetime, end: datetime, client=None) -> pd.DataFrame:
    """Archived rows of ``table`` with time in [start, end)."""
    t = TABLES[table]
    client = client or s3()
    parts = []
    for m in months_between(
        start.astimezone(UTC).date(),
        (end - timedelta(microseconds=1)).astimezone(UTC).date() + timedelta(days=1),
    ):
        df = _cached(client, key_for(table, m))
        if df is not None and len(df):
            df[t.time_col] = pd.to_datetime(df[t.time_col], utc=True)
            parts.append(df[(df[t.time_col] >= start) & (df[t.time_col] < end)])
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()


def read(
    engine: Engine, table: str, start: datetime, end: datetime, where: str = "", **params
) -> pd.DataFrame:
    """Rows from the archive and Postgres combined, for time in [start, end).

    ``where`` is extra SQL for Postgres and is also applied to the archived rows
    via simple ``col = 'value'`` equality filters passed as ``params``."""
    t = TABLES[table]
    sql = f"SELECT * FROM {table} WHERE {t.time_col} >= :a AND {t.time_col} < :b"
    if where:
        sql += f" AND {where}"
    with engine.connect() as conn:
        hot = pd.read_sql(text(sql), conn, params={"a": start, "b": end, **params})
    cold = pd.DataFrame()
    if os.environ.get("ARCHIVE_BUCKET"):
        cold = read_archive(table, start, end)
        for col, val in params.items():
            if col in cold:
                cold = cold[cold[col] == val]
    if cold.empty:
        df = hot
    elif hot.empty:
        df = cold
    else:
        df = merge(cold, hot, t.key)
    return df.reset_index(drop=True)


def main() -> None:
    from dotenv import load_dotenv

    from db.session import get_engine
    from pipeline.jobs import setup_logging

    load_dotenv()
    setup_logging()
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--keep-days", type=int, default=KEEP_DAYS)
    p.add_argument("--vacuum", action="store_true", help="give freed space back to the DB")
    args = p.parse_args()
    n = run(get_engine(), datetime.now(UTC).date(), args.keep_days, args.vacuum)
    log.info("archive: %s rows moved", n)


if __name__ == "__main__":
    main()
