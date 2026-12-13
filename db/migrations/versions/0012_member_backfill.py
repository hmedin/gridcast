"""member_backfill: walk-forward backtest forecasts of each load-blend member, used
only to warm up the v8 per-hour weights (never scored, never shown as a forecast)

Revision ID: 0012
Revises: 0011
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | Sequence[str] | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "member_backfill",
        sa.Column("operating_day", sa.Date(), nullable=False),
        sa.Column("target", sa.String(length=8), nullable=False),
        sa.Column("member", sa.String(length=16), nullable=False),
        sa.Column("interval_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("forecast_mw", sa.Float(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column(
            "pulled_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("operating_day", "target", "member", "interval_start"),
    )
    op.execute("ALTER TABLE member_backfill ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_table("member_backfill")
