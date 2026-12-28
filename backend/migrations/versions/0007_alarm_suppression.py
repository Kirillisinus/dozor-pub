"""Подтверждённое состояние ICMP и очередь уведомлений о доступности.

Revision ID: 0007
Revises: 0006
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "node_state",
        sa.Column("probe_state", sa.SmallInteger(), nullable=False, server_default="3"),
    )
    op.add_column(
        "node_state",
        sa.Column("suppressed", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "node_state",
        sa.Column("primary_alarm_open", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_check_constraint(
        "ck_node_state_probe_state", "node_state", "probe_state BETWEEN 0 AND 3"
    )
    op.execute("""
        UPDATE node_state AS current
        SET probe_state = current.state,
            primary_alarm_open = current.state = 2 AND COALESCE((
                SELECT event.type = 'NODE_DOWN'
                FROM event
                WHERE event.node_id = current.node_id AND event.type IN ('NODE_DOWN', 'NODE_UP')
                ORDER BY event.id DESC
                LIMIT 1
            ), false)
    """)

    op.execute(
        sa.schema.CreateSequence(
            sa.Sequence("availability_publication_id_seq", data_type=sa.BigInteger)
        )
    )
    op.create_table(
        "availability_notification",
        sa.Column(
            "event_id",
            sa.BigInteger(),
            sa.ForeignKey("event.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("publication_id", sa.BigInteger(), unique=True),
        sa.Column(
            "confirmed_dependent_ids",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("unreachable_count", sa.Integer()),
        sa.Column("message", sa.Text()),
        sa.CheckConstraint(
            "jsonb_typeof(confirmed_dependent_ids) = 'array'",
            name="ck_availability_notification_dependent_ids",
        ),
        sa.CheckConstraint("unreachable_count >= 0", name="ck_availability_notification_count"),
        sa.CheckConstraint(
            "(publication_id IS NULL AND message IS NULL AND unreachable_count IS NULL) "
            "OR (publication_id IS NOT NULL AND message IS NOT NULL)",
            name="ck_availability_notification_publication",
        ),
    )


def downgrade() -> None:
    op.drop_table("availability_notification")
    op.execute(sa.schema.DropSequence(sa.Sequence("availability_publication_id_seq")))
    op.drop_constraint("ck_node_state_probe_state", "node_state", type_="check")
    op.drop_column("node_state", "primary_alarm_open")
    op.drop_column("node_state", "suppressed")
    op.drop_column("node_state", "probe_state")
