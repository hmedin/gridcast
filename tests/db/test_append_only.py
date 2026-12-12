"""Database rules for locked records.

Runs against TEST_DATABASE_URL, or DATABASE_URL if that's unset. Every test runs
inside a transaction that is rolled back, so nothing is ever saved.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import date

import pytest
from dotenv import load_dotenv
from sqlalchemy import Connection, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from db.models import APPEND_ONLY_TABLES
from db.session import get_engine

load_dotenv()
DB_VAR = "TEST_DATABASE_URL" if os.environ.get("TEST_DATABASE_URL") else "DATABASE_URL"
pytestmark = pytest.mark.skipif(not os.environ.get(DB_VAR), reason="no database configured")

DAY = date(1999, 1, 2)  # far outside any real data
FORECAST_ROW = text(
    "INSERT INTO forecast (operating_day, target, model, interval_start, forecast_mw, "
    "model_version) VALUES (:d, 'load', 'test', '1999-01-02 06:00+00', 50000, 'test')"
)


@pytest.fixture
def conn() -> Iterator[Connection]:
    with get_engine(DB_VAR).connect() as c:
        tx = c.begin()
        try:
            yield c
        finally:
            tx.rollback()


def test_forecast_rows_can_be_inserted(conn: Connection) -> None:
    conn.execute(FORECAST_ROW, {"d": DAY})
    n = conn.execute(text("SELECT count(*) FROM forecast WHERE model = 'test'")).scalar()
    assert n == 1


@pytest.mark.parametrize(
    "stmt",
    [
        "UPDATE forecast SET forecast_mw = 1 WHERE model = 'test'",
        "DELETE FROM forecast WHERE model = 'test'",
    ],
)
def test_locked_forecast_cannot_be_changed(conn: Connection, stmt: str) -> None:
    conn.execute(FORECAST_ROW, {"d": DAY})
    with pytest.raises(DBAPIError, match="append-only"):
        with conn.begin_nested():
            conn.execute(text(stmt))


def test_second_issue_for_same_hour_is_refused(conn: Connection) -> None:
    conn.execute(FORECAST_ROW, {"d": DAY})
    with pytest.raises(IntegrityError):
        with conn.begin_nested():
            conn.execute(FORECAST_ROW, {"d": DAY})


@pytest.mark.parametrize("table", APPEND_ONLY_TABLES)
def test_append_only_tables_cannot_be_truncated(conn: Connection, table: str) -> None:
    with pytest.raises(DBAPIError, match="append-only"):
        with conn.begin_nested():
            conn.execute(text(f"TRUNCATE {table}"))


def test_snapshot_rows_cannot_be_changed(conn: Connection) -> None:
    conn.execute(
        text(
            "INSERT INTO ercot_forecast_snapshot (operating_day, target, interval_start, "
            "forecast_mw, published_at, source) VALUES "
            "(:d, 'load', '1999-01-02 06:00+00', 50000, '1999-01-01 14:00+00', 'live')"
        ),
        {"d": DAY},
    )
    with pytest.raises(DBAPIError, match="append-only"):
        with conn.begin_nested():
            conn.execute(text("UPDATE ercot_forecast_snapshot SET forecast_mw = 1"))


def test_every_table_has_row_level_security(conn: Connection) -> None:
    rows = (
        conn.execute(
            text(
                "SELECT relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'public' AND c.relkind = 'r' AND NOT c.relrowsecurity "
                "AND relname <> 'alembic_version'"
            )
        )
        .scalars()
        .all()
    )
    assert rows == []
