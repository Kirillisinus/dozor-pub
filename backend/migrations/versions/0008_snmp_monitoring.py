"""Параметрические события и настройки SNMP.

Revision ID: 0008
Revises: 0007
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import insert

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

SETTINGS = {
    "snmp_poll_interval_s": ("30", "Период опроса SNMP, с"),
    "snmp_timeout_s": ("1", "Тайм-аут запроса SNMP, с"),
    "snmp_retry_count": ("0", "Число повторов запроса SNMP"),
    "utilization_warning": ("70", "Порог предупреждения по загрузке, %"),
    "utilization_alarm": ("90", "Порог аварии по загрузке, %"),
    "utilization_hysteresis": ("5", "Гистерезис загрузки, п. п."),
    "rtt_warning": ("50", "Порог предупреждения по RTT, мс"),
    "rtt_alarm": ("200", "Порог аварии по RTT, мс"),
    "rtt_hysteresis": ("5", "Гистерезис RTT, % от порога"),
    "loss_warning": ("10", "Порог предупреждения по потерям, %"),
    "loss_alarm": ("50", "Порог аварии по потерям, %"),
    "loss_hysteresis": ("5", "Гистерезис потерь, п. п."),
}
setting = sa.table("setting", sa.column("key"), sa.column("value"), sa.column("description"))
event = sa.table("event", sa.column("type"))


def upgrade() -> None:
    op.add_column("event", sa.Column("parameter", sa.String(16), nullable=True))
    op.add_column("event", sa.Column("value", sa.Float(), nullable=True))
    op.execute(
        insert(setting)
        .values(
            [
                {"key": key, "value": value, "description": description}
                for key, (value, description) in SETTINGS.items()
            ]
        )
        .on_conflict_do_nothing(index_elements=["key"])
    )


def downgrade() -> None:
    op.execute(
        event.delete().where(event.c.type.in_(("PARAM_WARNING", "PARAM_ALARM", "PARAM_NORMAL")))
    )
    op.execute(setting.delete().where(setting.c.key.in_(tuple(SETTINGS))))
    op.drop_column("event", "value")
    op.drop_column("event", "parameter")
