"""Согласованный снимок доступности и история опубликованных переходов."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import or_, select

from dozor.availability_notifications import notification_payload
from dozor.deps import DbDep, current_user
from dozor.icmp_monitor import IcmpMonitor, event_payload
from dozor.icmp_state import EVENT_TYPES
from dozor.models import AppUser, AvailabilityNotification, Event
from dozor.monitoring_params import JOURNAL_EVENTS, SNMP_JOURNAL_EVENTS
from dozor.routers.map import visible_map

router = APIRouter(prefix="/api", dependencies=[Depends(current_user)])
MAX_EVENT_ID = 2**63 - 1
Cursor = Annotated[str | None, Query(pattern=r"^[0-9]+$", max_length=19)]


def parse_cursor(value: str | None) -> int | None:
    if value is None:
        return None
    cursor = int(value)
    if cursor > MAX_EVENT_ID:
        raise HTTPException(422, "Курсор вне допустимого диапазона")
    return cursor


def journal_filter(monitor: IcmpMonitor, user_id: int):
    events = Event.type.in_(JOURNAL_EVENTS)
    if monitor.public_nodes is None or user_id == monitor.edit_user_id:
        return events
    private = [
        node_id
        for node_id, target in monitor.targets.items()
        if (node_id, str(target.ip_address)) not in monitor.public_nodes
    ]
    return events & or_(
        Event.type.in_((*EVENT_TYPES, *SNMP_JOURNAL_EVENTS)),
        Event.node_id.is_(None),
        Event.node_id.not_in(private),
    )


@router.get("/state")
async def read_state(
    request: Request,
    db: DbDep,
    user: Annotated[AppUser, Depends(current_user)],
    after_event_id: Cursor = None,
    after_notification_id: Cursor = None,
) -> dict:
    after = parse_cursor(after_event_id)
    after_notice = parse_cursor(after_notification_id)
    monitor = request.app.state.icmp
    async with monitor.writer:
        if not monitor.available:
            raise HTTPException(503, "Состояние мониторинга обновляется")
        data = (
            await visible_map(db, user.id) if monitor.snmp.nodes or monitor.snmp.traffic else None
        )
        async with monitor.bus.lock:
            snapshot = monitor.snapshot()
            snapshot["link_traffic"] = monitor.snmp.snapshot(data) if data else []
            if data:
                visible = {(node["id"], node["ip_address"]) for node in data["nodes"]}
                for node in snapshot["nodes"]:
                    if (node["node_id"], node["ip_address"]) not in visible:
                        node["snmp"] = None
            through = monitor.event_cursor
            through_notice = monitor.notification_cursor
            visible_events = journal_filter(monitor, user.id)
    if after is not None and after < through:
        rows = await db.scalars(
            select(Event)
            .where(visible_events, Event.id > after, Event.id <= through)
            .order_by(Event.id)
        )
        snapshot["events"] = [event_payload(row) for row in rows]
    if after_notice is not None and after_notice < through_notice:
        publication = AvailabilityNotification.publication_id
        rows = await db.execute(
            select(AvailabilityNotification, Event)
            .join(Event)
            .where(publication > after_notice, publication <= through_notice)
            .order_by(publication)
        )
        snapshot["notifications"] = [notification_payload(row, event) for row, event in rows]
    return snapshot
