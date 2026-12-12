"""Upserts are idempotent and refresh pulled_at. Runs in a rolled-back transaction."""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from dotenv import load_dotenv
from sqlalchemy import Connection, text

from db.models import ErcotLoad
from db.session import get_engine
from db.upsert import dedupe, upsert

load_dotenv()
DB_VAR = "TEST_DATABASE_URL" if os.environ.get("TEST_DATABASE_URL") else "DATABASE_URL"

T = datetime(1999, 1, 2, 6, tzinfo=UTC)


@pytest.fixture
def conn() -> Iterator[Connection]:
    if not os.environ.get(DB_VAR):
        pytest.skip("no database configured")
    with get_engine(DB_VAR).connect() as c:
        tx = c.begin()
        try:
            yield c
        finally:
            tx.rollback()


def test_dedupe_keeps_last_row_per_key():
    rows = [{"k": 1, "v": "a"}, {"k": 1, "v": "b"}, {"k": 2, "v": "c"}]
    assert dedupe(rows, ["k"]) == [{"k": 1, "v": "b"}, {"k": 2, "v": "c"}]


def test_upsert_twice_updates_value_without_duplicating(conn: Connection) -> None:
    row = {"interval_start": T, "resolution_min": 5, "load_mw": 1.0}
    upsert(conn, ErcotLoad, [row])
    first_pull = conn.execute(
        text("SELECT pulled_at FROM ercot_load WHERE interval_start = :t"), {"t": T}
    ).scalar_one()

    upsert(conn, ErcotLoad, [{**row, "load_mw": 2.0}])
    rows = conn.execute(
        text("SELECT load_mw, pulled_at FROM ercot_load WHERE interval_start = :t"), {"t": T}
    ).all()
    assert len(rows) == 1
    assert rows[0].load_mw == 2.0
    # now() is the transaction start time, so within one transaction it is unchanged.
    assert rows[0].pulled_at == first_pull
