"""Начальная структура БД: 13 таблиц.

Revision ID: 0001
Revises:
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def _now() -> sa.TextClause:
    return sa.text("now()")


def upgrade() -> None:
    op.create_table(
        "app_user",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column("login", sa.String(50), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("full_name", sa.String(150), nullable=False),
        sa.Column("role", sa.SmallInteger(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.UniqueConstraint("login"),
        sa.CheckConstraint("role IN (1, 2)", name="ck_app_user_role"),
    )

    op.create_table(
        "session",
        sa.Column("token_hash", sa.CHAR(64), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_session_user_id", "session", ["user_id"])

    op.create_table(
        "level",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("sort_order", sa.SmallInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("plan_path", sa.String(255)),
        sa.Column("plan_width", sa.Integer()),
        sa.Column("plan_height", sa.Integer()),
        sa.UniqueConstraint("name"),
        sa.CheckConstraint("plan_width > 0", name="ck_level_plan_width"),
        sa.CheckConstraint("plan_height > 0", name="ck_level_plan_height"),
    )

    op.create_table(
        "node",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("ip_address", postgresql.INET(), nullable=False),
        sa.Column("type", sa.String(20), nullable=False),
        sa.Column("level_id", sa.Integer(), sa.ForeignKey("level.id", ondelete="SET NULL")),
        sa.Column("pos_x", sa.REAL()),
        sa.Column("pos_y", sa.REAL()),
        sa.Column("is_monitored", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("source", sa.String(10), nullable=False, server_default=sa.text("'manual'")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.UniqueConstraint("ip_address"),
        sa.CheckConstraint("pos_x BETWEEN 0 AND 1", name="ck_node_pos_x"),
        sa.CheckConstraint("pos_y BETWEEN 0 AND 1", name="ck_node_pos_y"),
        sa.CheckConstraint("source IN ('manual', 'lldp')", name="ck_node_source"),
    )
    op.create_index("ix_node_level_id", "node", ["level_id"])

    op.create_table(
        "interface",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column(
            "node_id", sa.Integer(), sa.ForeignKey("node.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("if_index", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(64)),
        sa.Column("speed_bps", sa.BigInteger()),
        sa.Column("oper_status", sa.SmallInteger()),
        sa.UniqueConstraint("node_id", "if_index"),
    )

    op.create_table(
        "link",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column(
            "node_a_id", sa.Integer(), sa.ForeignKey("node.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "node_b_id", sa.Integer(), sa.ForeignKey("node.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("iface_a_id", sa.Integer(), sa.ForeignKey("interface.id", ondelete="SET NULL")),
        sa.Column("iface_b_id", sa.Integer(), sa.ForeignKey("interface.id", ondelete="SET NULL")),
        sa.Column("source", sa.String(10), nullable=False, server_default=sa.text("'manual'")),
        sa.UniqueConstraint("node_a_id", "node_b_id"),
        sa.CheckConstraint("node_a_id < node_b_id", name="ck_link_node_order"),
        sa.CheckConstraint("source IN ('manual', 'lldp')", name="ck_link_source"),
    )

    op.create_table(
        "node_state",
        sa.Column(
            "node_id",
            sa.Integer(),
            sa.ForeignKey("node.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("state", sa.SmallInteger(), nullable=False, server_default=sa.text("3")),
        sa.Column("last_seen", sa.DateTime(timezone=True)),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.CheckConstraint("state BETWEEN 0 AND 3", name="ck_node_state_state"),
    )

    op.create_table(
        "link_state",
        sa.Column(
            "link_id",
            sa.Integer(),
            sa.ForeignKey("link.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("state", sa.SmallInteger(), nullable=False, server_default=sa.text("3")),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.CheckConstraint("state BETWEEN 0 AND 3", name="ck_link_state_state"),
    )

    op.create_table(
        "event",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.Column("type", sa.String(30), nullable=False),
        sa.Column("severity", sa.SmallInteger(), nullable=False),
        sa.Column("node_id", sa.Integer(), sa.ForeignKey("node.id", ondelete="SET NULL")),
        sa.Column("link_id", sa.Integer(), sa.ForeignKey("link.id", ondelete="SET NULL")),
        sa.Column("interface_id", sa.Integer(), sa.ForeignKey("interface.id", ondelete="SET NULL")),
        sa.Column("old_state", sa.SmallInteger()),
        sa.Column("new_state", sa.SmallInteger()),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("ack_user_id", sa.Integer(), sa.ForeignKey("app_user.id", ondelete="SET NULL")),
        sa.Column("ack_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("severity BETWEEN 1 AND 3", name="ck_event_severity"),
        sa.CheckConstraint("old_state BETWEEN 0 AND 3", name="ck_event_old_state"),
        sa.CheckConstraint("new_state BETWEEN 0 AND 3", name="ck_event_new_state"),
    )
    op.create_index("ix_event_occurred_at", "event", ["occurred_at"])
    op.create_index(
        "ix_event_unacked_alarm",
        "event",
        ["occurred_at"],
        postgresql_where=sa.text("ack_at IS NULL AND severity = 3"),
    )

    op.create_table(
        "event_comment",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "event_id",
            sa.BigInteger(),
            sa.ForeignKey("event.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("app_user.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.Column("text", sa.Text(), nullable=False),
    )
    op.create_index("ix_event_comment_event_id", "event_comment", ["event_id"])

    op.create_table(
        "metric",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "node_id", sa.Integer(), sa.ForeignKey("node.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("interface_id", sa.Integer(), sa.ForeignKey("interface.id", ondelete="CASCADE")),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
    )
    op.create_index("ix_metric_node_kind_ts", "metric", ["node_id", "kind", "ts"])

    op.create_table(
        "setting",
        sa.Column("key", sa.String(50), primary_key=True),
        sa.Column("value", sa.String(255), nullable=False),
        sa.Column("description", sa.String(255), nullable=False),
    )

    op.create_table(
        "stand_action",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False, server_default=_now()),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("app_user.id", ondelete="SET NULL")),
        sa.Column("action", sa.String(30), nullable=False),
        sa.Column("stand_node", sa.String(50), nullable=False),
        sa.Column("stand_iface", sa.String(20)),
        sa.Column("result", sa.Text()),
        sa.Column("detected_at", sa.DateTime(timezone=True)),
    )


def downgrade() -> None:
    for table in (
        "stand_action",
        "setting",
        "metric",
        "event_comment",
        "event",
        "link_state",
        "node_state",
        "link",
        "interface",
        "node",
        "level",
        "session",
        "app_user",
    ):
        op.drop_table(table)
