"""Журнал панели управления стендом: объект действия, наименование, признак ошибки.

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("stand_action", "stand_node", existing_type=sa.String(50), nullable=True)
    op.add_column(
        "stand_action",
        sa.Column("node_id", sa.Integer, sa.ForeignKey("node.id", ondelete="SET NULL")),
    )
    op.add_column(
        "stand_action",
        sa.Column("link_id", sa.Integer, sa.ForeignKey("link.id", ondelete="SET NULL")),
    )
    op.add_column("stand_action", sa.Column("object_name", sa.String(250), nullable=True))
    op.add_column(
        "stand_action",
        sa.Column("ok", sa.Boolean, nullable=False, server_default=sa.text("true")),
    )
    op.create_index("ix_stand_action_at", "stand_action", ["at"])


def downgrade() -> None:
    op.drop_index("ix_stand_action_at", table_name="stand_action")
    op.drop_column("stand_action", "ok")
    op.drop_column("stand_action", "object_name")
    op.drop_column("stand_action", "link_id")
    op.drop_column("stand_action", "node_id")
    # Общие действия пишутся с пустым узлом — иначе NOT NULL не вернуть
    op.execute("UPDATE stand_action SET stand_node = '' WHERE stand_node IS NULL")
    op.alter_column("stand_action", "stand_node", existing_type=sa.String(50), nullable=False)
