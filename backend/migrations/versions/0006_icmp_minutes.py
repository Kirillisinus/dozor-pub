"""Рабочие минуты ICMP и уникальность узловых показателей.

Revision ID: 0006
Revises: 0005
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

NODE_ICMP_METRIC = "interface_id IS NULL AND kind IN ('rtt', 'loss')"


def upgrade() -> None:
    # Запись в metric ждёт окончания проверки и построения индекса.
    op.execute("LOCK TABLE metric IN SHARE MODE")
    op.execute(
        f"""
        DO $$
        DECLARE
            duplicates text;
        BEGIN
            SELECT string_agg(
                format('(node_id=%s, kind=%s, ts=%s, строк=%s)', node_id, kind, ts, total),
                ', ' ORDER BY node_id, kind, ts
            ) INTO duplicates
            FROM (
                SELECT node_id, kind, ts, count(*) AS total
                FROM metric
                WHERE {NODE_ICMP_METRIC}
                GROUP BY node_id, kind, ts
                HAVING count(*) > 1
            ) AS conflicting_keys;

            IF duplicates IS NOT NULL THEN
                RAISE EXCEPTION 'Дубли узловых показателей ICMP: %', duplicates;
            END IF;
        END
        $$
        """
    )

    op.create_table(
        "icmp_minute",
        sa.Column("node_id", sa.Integer(), sa.ForeignKey("node.id", ondelete="CASCADE")),
        sa.Column("ts", sa.DateTime(timezone=True)),
        sa.Column("probe_count", sa.Integer(), nullable=False),
        sa.Column("reply_count", sa.Integer(), nullable=False),
        sa.Column("rtt_sum_ms", sa.Float(), nullable=False),
        sa.PrimaryKeyConstraint("node_id", "ts"),
        sa.CheckConstraint("ts = date_trunc('minute', ts, 'UTC')", name="ck_icmp_minute_ts"),
        sa.CheckConstraint("probe_count > 0", name="ck_icmp_minute_probe_count"),
        sa.CheckConstraint(
            "reply_count BETWEEN 0 AND probe_count", name="ck_icmp_minute_reply_count"
        ),
        sa.CheckConstraint(
            "rtt_sum_ms >= 0 AND rtt_sum_ms < 'Infinity'::double precision",
            name="ck_icmp_minute_rtt_sum_ms",
        ),
    )
    op.create_index(
        "uq_metric_node_icmp_minute",
        "metric",
        ["node_id", "kind", "ts"],
        unique=True,
        postgresql_where=sa.text(NODE_ICMP_METRIC),
    )


def downgrade() -> None:
    op.drop_index("uq_metric_node_icmp_minute", table_name="metric")
    op.drop_table("icmp_minute")
