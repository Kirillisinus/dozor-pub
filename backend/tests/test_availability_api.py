import asyncio
import json
from contextlib import aclosing, asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from asgi_client import AsgiClient
from fastapi import HTTPException

from dozor.bus import EventBus
from dozor.codes import Role
from dozor.deps import Auth, current_auth, get_db
from dozor.icmp_monitor import IcmpMonitor, event_payload
from dozor.main import create_app
from dozor.models import AppUser, Event
from dozor.routers import stream as stream_router
from dozor.routers.events import list_events
from dozor.routers.state import read_state
from dozor.stream import sse_events


def monitoring_request():
    monitor = IcmpMonitor(None, EventBus())
    monitor.available = True
    monitor.event_cursor = 70
    monitor.notification_cursor = 12
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(icmp=monitor)))


def test_replay_uses_independent_cursors():
    request = monitoring_request()
    event = SimpleNamespace(
        id=65,
        node_id=4,
        type="NODE_DOWN",
        occurred_at=datetime.now(UTC),
        message="Авария",
        parameter=None,
        value=None,
        old_state=None,
        new_state=None,
    )
    old_event = SimpleNamespace(**{**vars(event), "id": 4})
    notice = SimpleNamespace(publication_id=11, message="Авария", unreachable_count=4)
    db = SimpleNamespace(
        scalars=AsyncMock(return_value=[event]),
        execute=AsyncMock(return_value=[(notice, old_event)]),
    )
    result = asyncio.run(read_state(request, db, SimpleNamespace(id=1), "60", "10"))
    assert result["event_cursor"] == "70"
    assert result["notification_cursor"] == "12"
    assert [row["id"] for row in result["events"]] == ["65"]
    assert result["notifications"][0]["event_id"] == "4"
    assert result["notifications"][0]["id"] == "11"


def test_journal_paginates_published_events():
    request = monitoring_request()
    rows = [
        SimpleNamespace(
            id=i,
            node_id=None,
            type="NODE_UNREACHABLE",
            occurred_at=datetime.now(UTC),
            message="Историческое имя",
            parameter=None,
            value=None,
            old_state=None,
            new_state=None,
        )
        for i in range(70, 19, -1)
    ]
    db = SimpleNamespace(scalars=AsyncMock(return_value=rows))
    user = SimpleNamespace(id=1)
    result = asyncio.run(list_events(request, db, user))
    assert len(result["events"]) == 50
    assert result["next_before_event_id"] == "21"
    assert result["events"][0]["node_id"] is None
    with pytest.raises(HTTPException) as exc:
        asyncio.run(list_events(request, db, user, str(2**63)))
    assert exc.value.status_code == 422


def test_published_snmp_events_share_the_rest_and_sse_cursor():
    async def scenario():
        request = monitoring_request()
        monitor = request.app.state.icmp
        monitor.public_nodes = {(4, "10.10.0.4")}
        monitor.edit_user_id = 2
        rows = [
            Event(
                id=71 + offset,
                node_id=node_id,
                link_id=link_id,
                type=kind,
                occurred_at=datetime.now(UTC),
                message=kind,
            )
            for offset, (kind, node_id, link_id) in enumerate(
                [("LINK_DOWN", None, 5), ("LINK_UP", None, 5)]
            )
        ]
        events = [event_payload(row) for row in rows]
        user = SimpleNamespace(id=1)
        db = SimpleNamespace(scalars=AsyncMock(side_effect=[rows, rows[::-1]]))

        stream = sse_events(monitor.bus, Role.OPERATOR, monitor.ready, user.id)
        async with aclosing(stream) as frames:
            assert '"event_cursor": "70"' in await anext(frames)
            async with monitor.bus.lock:
                monitor._publish_journal(False, events)
            for event in events:
                event_id, name, data, *_ = (await anext(frames)).splitlines()
                assert event_id == f"id: {event['id']}"
                assert name == "event: monitoring_event"
                assert json.loads(data.removeprefix("data: ")) == event
        snapshot = await read_state(request, db, user, "70")
        page = await list_events(request, db, user)
        assert snapshot["events"] == events
        assert page["events"] == events[::-1]
        for call in db.scalars.await_args_list:
            filters = [
                value for value in call.args[0].compile().params.values() if isinstance(value, list)
            ]
            assert any({"LINK_DOWN", "LINK_UP"} <= set(value) for value in filters)
            assert all("TRAP_RECEIVED" not in value for value in filters)
        assert [(event["node_id"], event["link_id"]) for event in events] == [
            (None, 5),
            (None, 5),
        ]
        assert snapshot["event_cursor"] == "72"
        assert snapshot["notification_cursor"] == "12"

    asyncio.run(asyncio.wait_for(scenario(), timeout=1))


def test_subscription_captures_both_boundaries_under_bus_lock():
    async def scenario():
        monitor = monitoring_request().app.state.icmp
        async with aclosing(sse_events(monitor.bus, Role.OPERATOR, monitor.ready)) as frames:
            async with monitor.bus.lock:
                subscription = asyncio.create_task(anext(frames))
                await asyncio.sleep(0)
                assert not subscription.done()
                monitor.event_cursor = 71
                monitor.notification_cursor = 13
            assert '"event_cursor": "71"' in (initial := await subscription)
            assert '"notification_cursor": "13"' in initial
            monitor.bus.publish({"type": "availability_notification", "data": {"id": "14"}})
            assert '"id": "14"' in await anext(frames)

    asyncio.run(scenario())


@pytest.mark.parametrize("role", [Role.ADMIN, Role.OPERATOR])
@pytest.mark.parametrize("stand_enabled", [False, True])
def test_http_roles_and_bigint(monkeypatch, role, stand_enabled):
    app = create_app()
    app.state.icmp = monitoring_request().app.state.icmp
    app.state.stand_control = object() if stand_enabled else None
    app.dependency_overrides[get_db] = lambda: SimpleNamespace(scalars=AsyncMock(return_value=[]))
    client = AsgiClient(app)
    paths = ["/api/state", "/api/events", "/api/stream"]
    for path in paths:
        assert client.get(path).status_code == 401

    user = AppUser(id=1, role=role, login="test", password_hash="", full_name="Оператор")
    app.dependency_overrides[current_auth] = lambda: Auth(user, "x")

    @asynccontextmanager
    async def session():
        yield None

    app.state.session_factory = session
    monkeypatch.setattr(stream_router, "current_auth", AsyncMock(return_value=Auth(user, "x")))

    async def first_frame(bus, role, ready, user_id):
        async with aclosing(sse_events(bus, role, ready, user_id)) as frames:
            yield await anext(frames)

    monkeypatch.setattr(stream_router, "sse_events", first_frame)
    for path in paths:
        assert client.get(path, headers={"Cookie": "dozor_session=x"}).status_code == 200
    for path, key in [
        ("/api/state", "after_event_id"),
        ("/api/state", "after_notification_id"),
        ("/api/events", "before_event_id"),
    ]:
        for invalid in ("-1", "abc", str(2**63)):
            assert client.get(path, params={key: invalid}).status_code == 422
