"""Страницы опубликованного журнала мониторинга."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select

from dozor.deps import DbDep, current_user
from dozor.icmp_monitor import event_payload
from dozor.models import AppUser, Event
from dozor.routers.state import Cursor, journal_filter, parse_cursor

router = APIRouter(prefix="/api", dependencies=[Depends(current_user)])
PAGE_SIZE = 50


@router.get("/events")
async def list_events(
    request: Request,
    db: DbDep,
    user: Annotated[AppUser, Depends(current_user)],
    before_event_id: Cursor = None,
) -> dict:
    before = parse_cursor(before_event_id)
    monitor = request.app.state.icmp
    async with monitor.bus.lock:
        through = monitor.event_cursor
        visible = journal_filter(monitor, user.id)
    query = select(Event).where(visible, Event.id <= through)
    if before is not None:
        query = query.where(Event.id < before)
    rows = list(await db.scalars(query.order_by(Event.id.desc()).limit(PAGE_SIZE + 1)))
    page = rows[:PAGE_SIZE]
    return {
        "events": [event_payload(row) for row in page],
        "next_before_event_id": str(page[-1].id) if len(rows) > PAGE_SIZE else None,
    }
