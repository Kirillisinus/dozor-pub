"""Снимки карты: сеанс редактирования и сохранённые карты.

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "map_snapshot",
        sa.Column("id", sa.Integer, sa.Identity(), primary_key=True),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("name", sa.String(100), nullable=True),
        sa.Column(
            "user_id", sa.Integer, sa.ForeignKey("app_user.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("data", JSONB, nullable=False),
        sa.CheckConstraint("kind IN ('edit', 'save')", name="ck_map_snapshot_kind"),
    )
    op.create_index(
        "uq_map_snapshot_edit",
        "map_snapshot",
        ["kind"],
        unique=True,
        postgresql_where=sa.text("kind = 'edit'"),
    )
    op.create_index(
        "uq_map_snapshot_save_name",
        "map_snapshot",
        [sa.text("lower(name)")],
        unique=True,
        postgresql_where=sa.text("kind = 'save'"),
    )


def downgrade() -> None:
    op.drop_index("uq_map_snapshot_save_name", table_name="map_snapshot")
    op.drop_index("uq_map_snapshot_edit", table_name="map_snapshot")
    op.drop_table("map_snapshot")
