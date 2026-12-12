"""Database connection helpers."""

from __future__ import annotations

import os

from dotenv import load_dotenv
from sqlalchemy import Engine, create_engine
from sqlalchemy.pool import NullPool


def normalize_url(url: str) -> str:
    """Make a plain ``postgresql://`` URL use the psycopg 3 driver."""
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url


def database_url(var: str = "DATABASE_URL") -> str:
    load_dotenv()
    url = os.environ.get(var)
    if not url:
        raise RuntimeError(f"{var} is not set (see .env.example)")
    return normalize_url(url)


def get_engine(var: str = "DATABASE_URL") -> Engine:
    # Supabase's transaction pooler doesn't support prepared statements, and it
    # pools connections itself, so we don't keep a client-side pool.
    return create_engine(
        database_url(var),
        poolclass=NullPool,
        connect_args={"prepare_threshold": None},
    )
