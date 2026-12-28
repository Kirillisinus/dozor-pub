"""Сохранение идентификатора линии в журнале после правок карты."""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("event_link_id_fkey", "event", type_="foreignkey")


def downgrade() -> None:
    op.execute(
        sa.text("UPDATE event SET link_id = NULL WHERE link_id NOT IN (SELECT id FROM link)")
    )
    op.create_foreign_key(
        "event_link_id_fkey", "event", "link", ["link_id"], ["id"], ondelete="SET NULL"
    )
