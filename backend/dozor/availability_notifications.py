"""Очередь тостов о первичных авариях и восстановлении."""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from dozor.models import AvailabilityNotification, Event, availability_publication_id_seq


def count_message(name: str, count: int) -> str:
    message = f"{name} недоступен"
    if not count:
        return message
    last = count % 10
    if 11 <= count % 100 <= 14:
        return f"{message}, недостижимы {count} узлов"
    if last == 1:
        return f"{message}, недостижим {count} узел"
    return f"{message}, недостижимы {count} {'узла' if 2 <= last <= 4 else 'узлов'}"


def update_dependents(
    row: AvailabilityNotification,
    required: set[int],
    suppressed: set[int],
    completed: dict[int, datetime],
    since: datetime,
) -> bool:
    checked = {node for node in required if node in completed and completed[node] >= since}
    row.confirmed_dependent_ids = sorted(set(row.confirmed_dependent_ids) | (checked & suppressed))
    return checked == required


def notification_payload(row: AvailabilityNotification, event: Event) -> dict:
    return {
        "id": str(row.publication_id),
        "event_id": str(event.id),
        "node_id": event.node_id,
        "type": event.type,
        "occurred_at": event.occurred_at.isoformat().replace("+00:00", "Z"),
        "message": row.message,
        "unreachable_count": row.unreachable_count,
    }


async def pending_notifications(db: AsyncSession) -> list[tuple[AvailabilityNotification, Event]]:
    rows = await db.execute(
        select(AvailabilityNotification, Event)
        .join(Event)
        .where(AvailabilityNotification.publication_id.is_(None))
        .order_by(Event.id)
    )
    return [(notice, event) for notice, event in rows]


async def publish_notification(
    db: AsyncSession, row: AvailabilityNotification, event: Event, switch_name: str | None
) -> dict:
    row.publication_id = await db.scalar(select(availability_publication_id_seq.next_value()))
    if switch_name is None:
        row.message = event.message
    else:
        row.unreachable_count = len(row.confirmed_dependent_ids)
        row.message = count_message(switch_name, row.unreachable_count)
    return notification_payload(row, event)
