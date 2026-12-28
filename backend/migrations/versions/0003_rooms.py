"""Помещения уровней и помещение узла.

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "room",
        sa.Column("id", sa.Integer, sa.Identity(), primary_key=True),
        sa.Column(
            "level_id",
            sa.Integer,
            sa.ForeignKey("level.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("x1", sa.REAL, nullable=False),
        sa.Column("y1", sa.REAL, nullable=False),
        sa.Column("x2", sa.REAL, nullable=False),
        sa.Column("y2", sa.REAL, nullable=False),
        sa.Column("source", sa.String(10), nullable=False, server_default=sa.text("'manual'")),
        sa.CheckConstraint("x1 >= 0 AND x1 < x2 AND x2 <= 1", name="ck_room_x"),
        sa.CheckConstraint("y1 >= 0 AND y1 < y2 AND y2 <= 1", name="ck_room_y"),
        sa.CheckConstraint("source IN ('plan', 'manual')", name="ck_room_source"),
    )
    op.create_index("ix_room_level_id", "room", ["level_id"])
    op.create_index(
        "uq_room_level_name_lower", "room", ["level_id", sa.text("lower(name)")], unique=True
    )
    op.add_column(
        "node",
        sa.Column("room_id", sa.Integer, sa.ForeignKey("room.id", ondelete="SET NULL")),
    )


def downgrade() -> None:
    op.drop_column("node", "room_id")
    op.drop_index("uq_room_level_name_lower", table_name="room")
    op.drop_index("ix_room_level_id", table_name="room")
    op.drop_table("room")
