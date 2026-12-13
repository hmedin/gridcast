"""Weekly backup of the records that can't be recreated, to the bucket.

    uv run python -m pipeline.backup

Locked forecasts, ERCOT's snapshots at issue time, and grades are the scorecard's
evidence: ERCOT data and weather can be pulled again, these cannot. Each run writes
``backups/<YYYY-MM-DD>/<table>.parquet`` plus a manifest (row counts, SHA-256), reads
each file back to check it, and keeps the newest ``KEEP`` backups.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
from datetime import UTC, date, datetime

import pandas as pd
from sqlalchemy import Engine, text

from pipeline import archive

log = logging.getLogger("gridcast")

TABLES = ("forecast", "ercot_forecast_snapshot", "grade")
PREFIX = "backups/"
KEEP = 8  # weekly copies, about two months


def backup_key(day: date, table: str) -> str:
    return f"{PREFIX}{day.isoformat()}/{table}.parquet"


def stale_backups(days: list[str], keep: int = KEEP) -> list[str]:
    """The backup dates to delete: all but the newest ``keep`` (ISO dates sort in order)."""
    return sorted(set(days))[:-keep] if keep > 0 else sorted(set(days))


def run(engine: Engine, today: date | None = None, client=None) -> dict[str, int]:
    day = today or datetime.now(UTC).date()
    client = client or archive.s3()
    bucket = archive.bucket()
    manifest: dict = {"created_at": datetime.now(UTC).isoformat(), "tables": {}}
    counts: dict[str, int] = {}
    for table in TABLES:
        with engine.connect() as c:
            df = pd.read_sql(text(f"SELECT * FROM {table}"), c)  # noqa: S608 - fixed names
        body = archive.to_parquet(df)
        key = backup_key(day, table)
        client.put_object(Bucket=bucket, Key=key, Body=body)
        back = pd.read_parquet(io.BytesIO(client.get_object(Bucket=bucket, Key=key)["Body"].read()))
        if len(back) != len(df):
            raise RuntimeError(f"backup check failed for {table}: {len(back)} != {len(df)} rows")
        manifest["tables"][table] = {"rows": len(df), "sha256": hashlib.sha256(body).hexdigest()}
        counts[table] = len(df)
    client.put_object(
        Bucket=bucket,
        Key=f"{PREFIX}{day.isoformat()}/manifest.json",
        Body=json.dumps(manifest, indent=2).encode(),
    )
    # Retention: drop backups beyond the newest KEEP.
    listed = client.list_objects_v2(Bucket=bucket, Prefix=PREFIX).get("Contents", [])
    days = [o["Key"][len(PREFIX) :].split("/")[0] for o in listed]
    for old in stale_backups(days):
        for o in listed:
            if o["Key"].startswith(f"{PREFIX}{old}/"):
                client.delete_object(Bucket=bucket, Key=o["Key"])
        log.info("backup: removed old backup %s", old)
    log.info("backup %s: %s", day, counts)
    return counts


def main() -> None:
    from db.session import get_engine
    from pipeline.jobs import setup_logging

    setup_logging()
    run(get_engine())


if __name__ == "__main__":
    main()
