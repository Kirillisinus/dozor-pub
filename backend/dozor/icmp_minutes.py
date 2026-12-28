"""Накопление и перенос минутных показателей ICMP в историю."""

from datetime import UTC, datetime

from sqlalchemy import delete, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from dozor.icmp_types import IcmpProbe
from dozor.models import IcmpMinute, Metric


def minute_start(at: datetime) -> datetime:
    return at.astimezone(UTC).replace(second=0, microsecond=0)


async def accumulate_minute(db: AsyncSession, probe: IcmpProbe) -> None:
    stmt = insert(IcmpMinute).values(
        node_id=probe.node_id,
        ts=minute_start(probe.finished_at),
        probe_count=1,
        reply_count=int(probe.rtt_ms is not None),
        rtt_sum_ms=probe.rtt_ms or 0,
    )
    await db.execute(
        stmt.on_conflict_do_update(
            index_elements=[IcmpMinute.node_id, IcmpMinute.ts],
            set_={
                "probe_count": IcmpMinute.probe_count + stmt.excluded.probe_count,
                "reply_count": IcmpMinute.reply_count + stmt.excluded.reply_count,
                "rtt_sum_ms": IcmpMinute.rtt_sum_ms + stmt.excluded.rtt_sum_ms,
            },
        )
    )


async def finalize_minutes(db: AsyncSession, now: datetime) -> None:
    """Перенести закрытые минуты в той же транзакции, что удаляет счётчики."""
    working = IcmpMinute.__table__
    closed = await db.execute(
        delete(working)
        .where(working.c.ts < minute_start(now))
        .returning(
            working.c.node_id,
            working.c.ts,
            working.c.probe_count,
            working.c.reply_count,
            working.c.rtt_sum_ms,
        )
    )
    values = []
    for node_id, ts, total, replies, rtt_sum in closed:
        values.append(
            {"node_id": node_id, "ts": ts, "kind": "loss", "value": (total - replies) / total}
        )
        if replies:
            values.append({"node_id": node_id, "ts": ts, "kind": "rtt", "value": rtt_sum / replies})
    if values:
        stmt = insert(Metric.__table__)
        await db.execute(
            stmt.on_conflict_do_update(
                index_elements=[Metric.node_id, Metric.kind, Metric.ts],
                index_where=text("interface_id IS NULL AND kind IN ('rtt', 'loss')"),
                set_={"value": stmt.excluded.value},
            ),
            values,
        )
