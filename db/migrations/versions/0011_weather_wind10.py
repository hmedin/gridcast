"""weather_wind10: HRRR 10 m wind at the weather points

Revision ID: 0011
Revises: 0010
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | Sequence[str] | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "weather_wind10",
        sa.Column("run_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("point", sa.String(length=32), nullable=False),
        sa.Column("valid_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("wind_speed_10m", sa.Float(), nullable=True),
        sa.Column("wind_dir_10m", sa.Float(), nullable=True),
        sa.Column(
            "pulled_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("run_time", "point", "valid_time"),
    )
    op.execute("ALTER TABLE weather_wind10 ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_table("weather_wind10")
