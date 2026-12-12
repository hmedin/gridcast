"""Idempotent bulk upsert for ingested data."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from sqlalchemy import Connection, func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import DeclarativeBase

CHUNK = 2000


def upsert(conn: Connection, model: type[DeclarativeBase], rows: Iterable[dict[str, Any]]) -> int:
    """Insert rows, updating existing ones on primary-key conflict. Returns rows written.

    ``pulled_at`` is refreshed on every write, so it always records the latest pull
    (ERCOT revises data).
    """
    table = model.__table__
    keys = [c.name for c in table.primary_key.columns]
    rows = list(rows)
    written = 0
    for i in range(0, len(rows), CHUNK):
        chunk = rows[i : i + CHUNK]
        stmt = insert(table).values(chunk)
        update_cols = {
            c.name: stmt.excluded[c.name]
            for c in table.columns
            if c.name not in keys and c.name in chunk[0]
        }
        if "pulled_at" in table.columns:
            update_cols["pulled_at"] = func.now()
        stmt = stmt.on_conflict_do_update(index_elements=keys, set_=update_cols)
        conn.execute(stmt)
        written += len(chunk)
    return written


def dedupe(rows: Sequence[dict[str, Any]], keys: Sequence[str]) -> list[dict[str, Any]]:
    """Keep the last row per key; Postgres rejects an upsert that hits one key twice."""
    out: dict[tuple, dict[str, Any]] = {}
    for r in rows:
        out[tuple(r[k] for k in keys)] = r
    return list(out.values())
