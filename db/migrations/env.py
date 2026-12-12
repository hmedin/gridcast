"""Alembic environment. The database URL comes from DATABASE_URL in .env.

Migrate the test database instead with: ``uv run alembic -x db=TEST_DATABASE_URL upgrade head``
"""

from logging.config import fileConfig

from alembic import context

from db.models import Base
from db.session import database_url, get_engine

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata
url_var = context.get_x_argument(as_dictionary=True).get("db", "DATABASE_URL")


def run_migrations_offline() -> None:
    context.configure(
        url=database_url(url_var),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    with get_engine(url_var).connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
