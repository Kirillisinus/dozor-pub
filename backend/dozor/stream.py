"""Поток событий SSE: рассылка событий шины по ролям (функция 005, research R-10)."""

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack

from dozor.bus import EventBus
from dozor.codes import Role

PING_INTERVAL_S = 15
RETRY_MS = 3000


def node_state_frame(
    epoch: str, revision: int, node: dict, history_points: dict | None, as_of: str | None
) -> dict:
    data = {"epoch": epoch, "revision": revision, "node": node, "as_of": as_of}
    if history_points:
        data["history_points"] = history_points
    return {"type": "node_state", "data": data}


def visible_to(event: dict, role: Role | str, user_id: int | None = None) -> bool:
    """События с admin_only видны только администраторам (FR-017)."""
    only = event.get("only_user_id")
    excluded = event.get("exclude_user_id")
    if (only is not None and only != user_id) or (excluded is not None and excluded == user_id):
        return False
    if event.get("admin_only"):
        return role == Role.ADMIN
    return True


def format_event(event: dict, user_id: int | None = None) -> str:
    payload = event["data"]
    if "monitoring_user_id" in event and (
        user_id is None or user_id != event["monitoring_user_id"]
    ):
        payload = {key: value for key, value in payload.items() if key != "history_points"}
        payload["node"] = {**payload["node"], "snmp": None}
    data = json.dumps(payload, ensure_ascii=False)
    event_id = (
        f"id: {event['data']['id']}\n"
        if event["type"] in {"availability_event", "parameter_event", "monitoring_event"}
        else ""
    )
    return f"{event_id}event: {event['type']}\ndata: {data}\n\n"


async def sse_events(
    bus: EventBus, role: Role | str, ready: Callable[[], dict | None], user_id: int | None = None
) -> AsyncIterator[str]:
    """Регистрация с курсором, живые кадры и heartbeat по расписанию."""
    async with AsyncExitStack() as stack:
        async with bus.lock:
            initial = ready()
            if initial is None:
                return
            queue = await stack.enter_async_context(bus.subscribe())
        yield f"retry: {RETRY_MS}\n" + format_event({"type": "ready", "data": initial})
        loop = asyncio.get_running_loop()
        deadline = loop.time() + PING_INTERVAL_S
        while True:
            if loop.time() >= deadline:
                yield ": ping\nevent: heartbeat\ndata: {}\n\n"
                deadline += PING_INTERVAL_S
                if deadline <= loop.time():
                    deadline = loop.time() + PING_INTERVAL_S
            try:
                async with asyncio.timeout_at(deadline):
                    event = await queue.get()
            except TimeoutError:
                continue
            if event is None:
                return
            if visible_to(event, role, user_id):
                yield format_event(event, user_id)
