"""Паспорт узла, имена интерфейсов линии, уникальность названия уровня.

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("node", sa.Column("location", sa.String(200), nullable=True))
    op.add_column("node", sa.Column("responsible", sa.String(150), nullable=True))
    op.add_column("node", sa.Column("stand_name", sa.String(50), nullable=True))
    op.create_unique_constraint("uq_node_stand_name", "node", ["stand_name"])
    op.create_check_constraint(
        "ck_node_type", "node", "type IN ('switch', 'server', 'pc', 'printer', 'ap')"
    )
    op.add_column("link", sa.Column("iface_a_name", sa.String(64), nullable=True))
    op.add_column("link", sa.Column("iface_b_name", sa.String(64), nullable=True))
    op.create_index("uq_level_name_lower", "level", [sa.text("lower(name)")], unique=True)


def downgrade() -> None:
    op.drop_index("uq_level_name_lower", table_name="level")
    op.drop_column("link", "iface_b_name")
    op.drop_column("link", "iface_a_name")
    op.drop_constraint("ck_node_type", "node", type_="check")
    op.drop_constraint("uq_node_stand_name", "node", type_="unique")
    op.drop_column("node", "stand_name")
    op.drop_column("node", "responsible")
    op.drop_column("node", "location")
