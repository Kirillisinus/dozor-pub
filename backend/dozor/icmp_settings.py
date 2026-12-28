"""Настройки ICMP и точки входа мониторинга."""

from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from dozor.icmp_types import IcmpConfig
from dozor.models import Node, Setting

MONITORING_ROOT_KEY = "monitoring_root_node_id"


class MonitoringRoot(BaseModel):
    root_node_id: int | None
    resolved_root_node_id: int | None


async def read_icmp_settings(db: AsyncSession) -> IcmpConfig:
    rows = await db.execute(
        select(Setting.key, Setting.value).where(Setting.key.in_(IcmpConfig.model_fields))
    )
    return IcmpConfig.model_validate({key: value for key, value in rows})


async def resolve_monitoring_root(db: AsyncSession, node_id: int | None) -> int | None:
    match = Node.stand_name == "core1" if node_id is None else Node.id == node_id
    return (await db.execute(select(Node.id).where(match))).scalar_one_or_none()


async def read_monitoring_root(db: AsyncSession) -> MonitoringRoot:
    value = (
        await db.execute(select(Setting.value).where(Setting.key == MONITORING_ROOT_KEY))
    ).scalar_one_or_none()
    node_id = int(value) if value is not None else None
    return MonitoringRoot(
        root_node_id=node_id, resolved_root_node_id=await resolve_monitoring_root(db, node_id)
    )


async def store_monitoring_root(db: AsyncSession, node_id: int | None) -> None:
    if node_id is None:
        await db.execute(delete(Setting).where(Setting.key == MONITORING_ROOT_KEY))
    else:
        statement = insert(Setting).values(
            key=MONITORING_ROOT_KEY, value=str(node_id), description="Точка входа мониторинга"
        )
        await db.execute(
            statement.on_conflict_do_update(
                index_elements=[Setting.key], set_={"value": statement.excluded.value}
            )
        )
