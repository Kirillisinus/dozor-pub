"""Права на API (FR-025, SC-002): перебор маршрутов без БД и сети."""

import asyncio
import json
import re
from contextlib import aclosing, asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from asgi_client import AsgiClient
from fastapi.routing import APIRoute
from sqlalchemy import create_engine, insert, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from starlette.responses import Response

from dozor.bus import EventBus
from dozor.codes import Role
from dozor.deps import Auth, current_auth, get_db, require_admin, require_edit
from dozor.icmp_monitor import IcmpMonitor
from dozor.main import create_app
from dozor.models import AppUser, Event, Setting, StandAction
from dozor.routers import nodes as nodes_router
from dozor.routers import stream as stream_router
from dozor.stand_control import StandControl, publish_stand_action, stand_action_out
from dozor.stream import sse_events, visible_to
from dozor.vk_bindings import AlreadyBound

PUBLIC = {("POST", "/api/auth/login"), ("GET", "/api/health")}

app = create_app()
app.dependency_overrides[get_db] = lambda: None
client = AsgiClient(app, raise_app_exceptions=False)


def _uses(dependant, func) -> bool:
    if dependant.call is func:
        return True
    return any(_uses(d, func) for d in dependant.dependencies)


def _flat_routes(routes):
    """Плоский список маршрутов; include_router в новых FastAPI даёт обёртки _IncludedRouter."""
    for route in routes:
        if hasattr(route, "effective_route_contexts"):
            yield from route.effective_route_contexts()
        elif isinstance(route, APIRoute):
            yield route


def _routes():
    for route in _flat_routes(app.routes):
        if route.path.startswith("/api"):
            for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
                path = re.sub(r"\{[^}]+\}", "1", route.path)
                yield method, path, _uses(route.dependant, require_admin)


MAP_ADMIN_ROUTES = {
    ("POST", "/api/levels"),
    ("PATCH", "/api/levels/{id}"),
    ("POST", "/api/levels/{id}/move"),
    ("DELETE", "/api/levels/{id}"),
    ("PUT", "/api/levels/{id}/plan"),
    ("POST", "/api/nodes"),
    ("PATCH", "/api/nodes/{id}"),
    ("DELETE", "/api/nodes/{id}"),
    ("PATCH", "/api/nodes/{id}/position"),
    ("DELETE", "/api/nodes/{id}/position"),
    ("POST", "/api/links"),
    ("PATCH", "/api/links/{id}"),
    ("DELETE", "/api/links/{id}"),
    ("POST", "/api/levels/{id}/rooms"),
    ("PATCH", "/api/rooms/{id}"),
    ("DELETE", "/api/rooms/{id}"),
    ("POST", "/api/map/edit"),
    ("POST", "/api/map/edit/save"),
    ("POST", "/api/map/edit/cancel"),
    ("GET", "/api/map/export"),
    ("PUT", "/api/map/import"),
    ("GET", "/api/maps"),
    ("POST", "/api/maps"),
    ("DELETE", "/api/maps/{id}"),
    ("POST", "/api/maps/{id}/load"),
    ("GET", "/api/maps/{id}/export"),
}

# Изменение карты — только в сеансе редактирования (FR-034)
MAP_EDIT_ROUTES = {
    r
    for r in MAP_ADMIN_ROUTES
    if r[1].startswith(("/api/levels", "/api/nodes", "/api/links", "/api/rooms"))
    or r
    in {
        ("POST", "/api/map/edit/save"),
        ("POST", "/api/map/edit/cancel"),
        ("PUT", "/api/map/import"),
        ("POST", "/api/maps/{id}/load"),
    }
}


def _route_templates(admin: bool | None = None):
    """Пары (метод, шаблон пути) до подстановки; admin фильтрует по require_admin."""
    for route in _flat_routes(app.routes):
        if not route.path.startswith("/api"):
            continue
        if admin is not None and _uses(route.dependant, require_admin) != admin:
            continue
        for method in route.methods - {"HEAD", "OPTIONS"}:
            yield method, re.sub(r"\{[^}]+\}", "{id}", route.path)


def _auth(role: Role, user_id: int) -> Auth:
    user = AppUser(
        id=user_id, login="u", full_name="У", role=role, is_active=True, password_hash="x"
    )
    return Auth(user, "0" * 64)


def _call(method: str, path: str):
    return client.request(method, path, json={})


VK_PROFILE = "/api/profile/vk"


@pytest.mark.parametrize(
    ("method", "suffix"), [("GET", ""), ("POST", "/code"), ("POST", "/test"), ("DELETE", "")]
)
def test_vk_profile_requires_session(method, suffix):
    response = _call(method, VK_PROFILE + suffix)
    assert response.status_code == 401
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize(
    ("role", "other_role"), [(Role.ADMIN, Role.OPERATOR), (Role.OPERATOR, Role.ADMIN)]
)
def test_vk_profile_uses_session_owner(role, other_role):
    class Bindings:
        def __init__(self):
            self.rows = {
                2: SimpleNamespace(
                    id=20, peer_id=200, code_expires_at=None, delivery_error_reason=None
                )
            }

        async def get(self, user_id):
            return self.rows.get(user_id)

        async def issue(self, user_id):
            row = self.rows.get(user_id)
            if row is not None and row.peer_id is not None:
                raise AlreadyBound
            expires_at = datetime.now(UTC) + timedelta(minutes=10)
            self.rows[user_id] = SimpleNamespace(peer_id=None, code_expires_at=expires_at)
            return "Код", expires_at

        async def delete(self, user_id):
            self.rows.pop(user_id, None)

    test_app = create_app()
    bindings = Bindings()
    queued = []
    test_app.state.vk = SimpleNamespace(
        bindings=bindings,
        client=SimpleNamespace(dialog_url="https://vk.me/club42"),
        config_error=None,
        receive_error=None,
        channel_error=None,
        enqueue=lambda *args, **kwargs: queued.append((args, kwargs)),
    )
    test_client = AsgiClient(test_app)
    test_app.dependency_overrides[current_auth] = lambda: _auth(role, 1)

    assert test_client.get(VK_PROFILE, params={"user_id": 2}).json()["binding_status"] == "unbound"
    response = test_client.post(VK_PROFILE + "/code", json={"user_id": 2})
    assert response.status_code == 201
    assert response.headers["Cache-Control"] == "no-store"
    assert test_client.get(VK_PROFILE).json()["binding_status"] == "pending"
    assert test_client.post(VK_PROFILE + "/test", json={"user_id": 2}).status_code == 409
    assert queued == []
    assert test_client.request("DELETE", VK_PROFILE, json={"user_id": 2}).status_code == 204
    assert test_client.get(VK_PROFILE).json()["binding_status"] == "unbound"
    assert set(bindings.rows) == {2}

    test_app.dependency_overrides[current_auth] = lambda: _auth(other_role, 2)
    assert test_client.get(VK_PROFILE).json()["binding_status"] == "bound"
    assert test_client.post(VK_PROFILE + "/code").status_code == 409
    response = test_client.post(VK_PROFILE + "/test", json={"user_id": 1})
    assert response.status_code == 202
    assert response.json() == {"status": "queued"}
    assert len(queued) == 1
    assert queued[0][0][1] == 200
    assert queued[0][1]["binding_id"] == 20
    assert test_client.delete(VK_PROFILE).status_code == 204
    assert test_client.delete(VK_PROFILE).status_code == 204


def test_admin_routes_exist():
    assert any(admin for _, _, admin in _routes())


@pytest.mark.parametrize(
    ("method", "suffix", "body"),
    [
        ("GET", "", None),
        (
            "PUT",
            "",
            {
                "icmp": {
                    "poll_interval_s": 3,
                    "icmp_timeout_s": 1,
                    "retry_count": 1,
                    "recovery_count": 2,
                    "loss_window": 20,
                },
                "snmp": {"poll_interval_s": 30, "timeout_s": 1, "retry_count": 0},
                "thresholds": {
                    "utilization": {"warning": 70, "alarm": 90, "hysteresis": 5},
                    "rtt": {"warning": 50, "alarm": 200, "hysteresis": 5},
                    "loss": {"warning": 10, "alarm": 50, "hysteresis": 5},
                },
            },
        ),
        ("PUT", "/community", {"community": "test"}),
        ("DELETE", "/community", None),
    ],
)
def test_monitoring_settings_roles(method, suffix, body, monkeypatch):
    class SettingsAccessed(Exception):
        pass

    def reached_storage(*args, **kwargs):
        raise SettingsAccessed

    class CommunityStorage:
        snapshot = property(reached_storage)
        store_default = reached_storage

    test_app = create_app()
    test_app.dependency_overrides[get_db] = lambda: None
    test_app.state.snmp_communities = CommunityStorage()
    monkeypatch.setattr("dozor.routers.settings.read_monitoring_settings", reached_storage)
    monkeypatch.setattr("dozor.routers.settings.store_monitoring_settings", reached_storage)

    @test_app.exception_handler(SettingsAccessed)
    async def storage_accessed(request, exc):
        return Response(status_code=204)

    path = "/api/settings/monitoring" + suffix
    test_client = AsgiClient(test_app)
    assert test_client.request(method, path, json=body).status_code == 401
    test_app.dependency_overrides[current_auth] = lambda: _auth(Role.OPERATOR, 1)
    assert test_client.request(method, path, json=body).status_code == 403
    test_app.dependency_overrides[current_auth] = lambda: _auth(Role.ADMIN, 2)
    assert test_client.request(method, path, json=body).status_code == 204


@pytest.mark.parametrize(("method", "path"), [(m, p) for m, p, _ in _routes()])
def test_no_cookie_is_401(method, path):
    if (method, path) in PUBLIC:
        pytest.skip("публичный маршрут")
    assert _call(method, path).status_code == 401


@pytest.mark.parametrize(("method", "path"), [(m, p) for m, p, a in _routes() if a])
def test_operator_gets_403(method, path):
    app.dependency_overrides[current_auth] = lambda: _auth(Role.OPERATOR, 1)
    try:
        assert _call(method, path).status_code == 403
    finally:
        app.dependency_overrides.pop(current_auth, None)


@pytest.mark.parametrize(("method", "path"), [(m, p) for m, p, a in _routes() if a])
def test_admin_not_denied(method, path):
    app.dependency_overrides[current_auth] = lambda: _auth(Role.ADMIN, 2)
    try:
        assert _call(method, path).status_code not in (401, 403)
    finally:
        app.dependency_overrides.pop(current_auth, None)


def test_map_admin_routes_require_admin():
    assert len(MAP_ADMIN_ROUTES) == 26
    assert MAP_ADMIN_ROUTES <= set(_route_templates(admin=True))


STAND_ADMIN_ROUTES = {
    ("GET", "/api/stand"),
    ("GET", "/api/stand/measurements.csv"),
    ("GET", "/api/stand/controls"),
    ("POST", "/api/stand/actions"),
}


def test_stand_measurements_csv(monkeypatch):
    path = "/api/stand/measurements.csv"
    app.dependency_overrides[current_auth] = lambda: _auth(Role.ADMIN, 2)

    class EmptyDb:
        async def scalars(self, statement):
            return []

    app.dependency_overrides[get_db] = EmptyDb
    try:
        monkeypatch.setattr(app.state, "stand_control", None)
        assert client.get(path).status_code == 409
        app.state.stand_control = object()
        response = client.get(path)
        assert response.status_code == 200
        assert response.headers["content-type"] == "text/csv; charset=utf-8"
        assert response.headers["content-disposition"] == 'attachment; filename="measurements.csv"'
        assert response.content.startswith(b"\xef\xbb\xbf")
        assert response.content.decode("utf-8-sig").splitlines() == [
            "Объект;Действие;Время действия;Время обнаружения;Длительность, с"
        ]
    finally:
        app.dependency_overrides.pop(current_auth, None)
        app.dependency_overrides[get_db] = lambda: None


def test_stand_routes_require_admin():
    assert STAND_ADMIN_ROUTES <= set(_route_templates(admin=True))


def test_stand_link_measurements_roles(monkeypatch):
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    for model in (AppUser, StandAction):
        model.__table__.create(engine)
    at = datetime(2026, 12, 4, tzinfo=UTC)
    with Session(engine) as db:
        for id_, action, seconds in [
            (1, "link_down", 0.0),
            (2, "link_up", 1.46),
            (3, "link_down", None),
        ]:
            db.add(
                StandAction(
                    id=id_,
                    action=action,
                    link_id=5,
                    ok=True,
                    object_name="Линия",
                    at=at,
                    detected_at=at + timedelta(seconds=seconds) if seconds is not None else None,
                )
            )
        db.commit()

    class Db:
        def __init__(self, db):
            self.db = db

        async def execute(self, statement):
            return self.db.execute(statement)

        async def scalar(self, statement):
            return self.db.scalar(statement)

        async def scalars(self, statement):
            return self.db.scalars(statement)

    def database():
        with Session(engine) as db:
            yield Db(db)

    bus = EventBus()
    control = StandControl(None, bus, None)
    panel, csv = "/api/stand", "/api/stand/measurements.csv"
    monkeypatch.setitem(app.dependency_overrides, get_db, database)
    monkeypatch.setattr(app.state, "stand_control", control, raising=False)
    monkeypatch.setitem(app.dependency_overrides, current_auth, lambda: _auth(Role.OPERATOR, 1))
    assert client.get(panel).status_code == client.get(csv).status_code == 403
    monkeypatch.setitem(app.dependency_overrides, current_auth, lambda: _auth(Role.ADMIN, 2))
    response = client.get(panel)
    assert response.status_code == 200 and response.json()["enabled"]
    rows = response.json()["actions"]
    assert [(row["id"], row["link_id"], row["duration_s"]) for row in rows] == [
        (3, 5, None),
        (2, 5, 1.5),
        (1, 5, 0.0),
    ]
    response = client.get(csv)
    assert response.status_code == 200
    assert [line.split(";") for line in response.text.splitlines()[1:]] == [
        ["Линия", "Отключить линию", "2026-12-04T00:00:00.000Z", "2026-12-04T00:00:00.000Z", "0,0"],
        ["Линия", "Включить линию", "2026-12-04T00:00:00.000Z", "2026-12-04T00:00:01.460Z", "1,5"],
    ]
    app.state.stand_control = None
    assert client.get(panel).json() == {"enabled": False, "background": False, "actions": []}
    assert client.get(csv).status_code == 409


@pytest.mark.parametrize("stand_enabled", [False, True])
def test_icmp_settings_roles_and_save(stand_enabled, monkeypatch):
    path = "/api/settings/icmp"
    root_path = "/api/settings/monitoring-root"
    defaults = {
        "poll_interval_s": 3,
        "icmp_timeout_s": 1,
        "retry_count": 4,
        "recovery_count": 2,
        "loss_window": 20,
    }
    saved = defaults | {"poll_interval_s": 4, "retry_count": 3}
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    Setting.__table__.create(engine)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE node (id INTEGER PRIMARY KEY, stand_name TEXT)"))
        connection.execute(text("INSERT INTO node VALUES (7, 'core1'), (8, NULL)"))
        connection.execute(
            insert(Setting),
            [
                {"key": key, "value": str(value), "description": key}
                for key, value in defaults.items()
            ],
        )

    def database():
        with engine.connect() as connection:

            class Db:
                async def execute(self, statement):
                    return connection.execute(statement)

                async def commit(self):
                    connection.commit()

            yield Db()

    monkeypatch.setattr(
        app.state, "stand_control", object() if stand_enabled else None, raising=False
    )
    monkeypatch.setitem(app.dependency_overrides, get_db, database)
    refreshes = []

    class Monitor:
        async def targets_for_tick(self):
            with engine.connect() as connection:
                value = connection.execute(
                    text("SELECT value FROM setting WHERE key = 'monitoring_root_node_id'")
                ).scalar_one_or_none()
                refreshes.append(value)

    monkeypatch.setattr(app.state, "icmp", Monitor(), raising=False)
    try:
        assert client.get(path).status_code == 401
        assert client.put(path, json=saved).status_code == 401
        assert client.get(root_path).status_code == 401
        assert client.put(root_path, json={"root_node_id": 8}).status_code == 401

        monkeypatch.setitem(app.dependency_overrides, current_auth, lambda: _auth(Role.OPERATOR, 1))
        assert client.get(path).status_code == 403
        assert client.put(path, json=saved).status_code == 403
        assert client.get(root_path).status_code == 403
        assert client.put(root_path, json={"root_node_id": 8}).status_code == 403

        monkeypatch.setitem(app.dependency_overrides, current_auth, lambda: _auth(Role.ADMIN, 2))
        assert client.get(path).json() == defaults
        default_root = {"root_node_id": None, "resolved_root_node_id": 7}
        assert client.get(root_path).json() == default_root
        chosen_root = {"root_node_id": 8, "resolved_root_node_id": 8}
        response = client.put(root_path, json={"root_node_id": 8})
        assert response.status_code == 200
        assert response.json() == chosen_root
        assert client.get(root_path).json() == chosen_root
        for invalid in (
            {},
            [],
            {"root_node_id": True},
            {"root_node_id": "8"},
            {"root_node_id": 8.0},
            {"root_node_id": 999},
            {"root_node_id": 10**30},
        ):
            assert client.put(root_path, json=invalid).status_code == 422
            assert client.get(root_path).json() == chosen_root
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM node WHERE id = 8"))
        assert client.get(root_path).json() == {"root_node_id": 8, "resolved_root_node_id": None}
        response = client.put(root_path, json={"root_node_id": None})
        assert response.status_code == 200
        assert response.json() == default_root
        assert refreshes == ["8", None]
        response = client.put(path, json=saved)
        assert response.status_code == 200
        assert response.json() == saved
        for invalid in (
            saved | {"retry_count": 4, "loss_window": 21},
            saved | {"poll_interval_s": 12},
            saved | {"icmp_timeout_s": 0.25},
            saved | {"poll_interval_s": 1, "icmp_timeout_s": 0.5, "retry_count": 5},
            saved | {"retry_count": "3"},
            saved | {"retry_count": 3.0},
            saved | {"loss_window": True},
            {key: value for key, value in saved.items() if key != "loss_window"},
        ):
            response = client.put(path, json=invalid)
            assert response.status_code == 422
            assert response.json()["detail"] != "Неверные данные запроса"
            assert client.get(path).json() == saved
    finally:
        engine.dispose()


def test_stream_is_not_admin_only():
    assert ("GET", "/api/stream") in set(_route_templates(admin=False))


def test_admin_only_event_hidden_from_operator():
    event = {"type": "stand_action", "admin_only": True, "data": {}}
    assert not visible_to(event, Role.OPERATOR)
    assert visible_to(event, Role.ADMIN)
    assert visible_to({"type": "x", "data": {}}, Role.OPERATOR)


def test_get_map_is_not_admin_only():
    assert ("GET", "/api/map") in set(_route_templates(admin=False))
    app.dependency_overrides[current_auth] = lambda: _auth(Role.OPERATOR, 1)
    try:
        assert client.get("/api/map").status_code not in (401, 403)
    finally:
        app.dependency_overrides.pop(current_auth, None)


@pytest.mark.parametrize("role", [Role.OPERATOR, Role.ADMIN])
def test_monitoring_history_access(role, monkeypatch):
    monitor = IcmpMonitor(None, EventBus())
    monkeypatch.setattr(app.state, "icmp", monitor, raising=False)
    at = datetime.now(UTC)
    monitor.history.append((1, "10.10.0.1"), "utilization", at, 0)
    monitor.history.append((1, "10.10.0.1"), "rtt", at, None)
    monitor.history.append((1, "10.10.0.2"), "utilization", at, 50)

    async def visible_map(_db, user_id):
        assert user_id == int(role)
        return {"nodes": [{"id": 1, "ip_address": "10.10.0.1"}]}

    monkeypatch.setattr(nodes_router, "visible_map", visible_map, raising=False)
    path = "/api/nodes/1/monitoring/history"
    assert client.get(path).status_code == 401
    app.dependency_overrides[current_auth] = lambda: _auth(role, int(role))
    try:
        response = client.get(path)
        assert response.status_code == 200
        snapshot = response.json()
        assert snapshot["node_id"] == 1
        assert snapshot["ip_address"] == "10.10.0.1"
        assert (snapshot["epoch"], snapshot["revision"]) == (monitor.epoch, monitor.revision)
        timestamp = at.isoformat(timespec="microseconds")
        assert snapshot["utilization"] == [{"at": timestamp, "value": 0}]
        assert snapshot["rtt"] == [{"at": timestamp, "value": None}]
        assert client.get("/api/nodes/2/monitoring/history").status_code == 404
        monitor.available = False
        assert client.get(path).status_code == 503
    finally:
        app.dependency_overrides.pop(current_auth, None)


@pytest.mark.parametrize("role", [Role.OPERATOR, Role.ADMIN])
def test_monitoring_roles(role, monkeypatch):
    async def frames():
        bus = EventBus()
        ready = {"epoch": "e", "event_cursor": "0"}
        async with aclosing(sse_events(bus, role, lambda: ready)) as stream:
            assert "event: ready" in await anext(stream)
            at = datetime(2026, 12, 4, tzinfo=UTC)
            row = StandAction(
                id=1,
                at=at,
                action="link_down",
                link_id=5,
                ok=True,
                detected_at=at + timedelta(seconds=7.46),
            )
            publish_stand_action(bus, stand_action_out(row, None))
            bus.publish({"type": "node_state", "data": {}})
            bus.publish({"type": "availability_event", "data": {"id": "9007199254740993"}})
            bus.publish(
                {"type": "monitoring_event", "data": {"id": "9007199254740994", "link_id": 5}}
            )
            if role == Role.ADMIN:
                frame = await anext(stream)
                assert "event: stand_action" in frame
                data = next(
                    line.removeprefix("data: ")
                    for line in frame.splitlines()
                    if line.startswith("data: ")
                )
                assert {k: json.loads(data)[k] for k in ("id", "link_id", "duration_s")} == {
                    "id": 1,
                    "link_id": 5,
                    "duration_s": 7.5,
                }
            assert "event: node_state" in await anext(stream)
            assert "id: 9007199254740993" in await anext(stream)
            frame = await anext(stream)
            assert "event: monitoring_event" in frame and '"link_id": 5' in frame

    monitor = IcmpMonitor(None, EventBus())
    monitor.event_cursor = 1
    monkeypatch.setattr(app.state, "icmp", monitor, raising=False)
    app.dependency_overrides[current_auth] = lambda: _auth(role, int(role))

    @asynccontextmanager
    async def session():
        yield None

    async def authenticate(*_):
        return _auth(role, int(role))

    async def first_frame(bus, stream_role, ready, user_id):
        assert stream_role == role
        async with aclosing(sse_events(bus, stream_role, ready, user_id)) as stream:
            yield await anext(stream)

    monkeypatch.setattr(app.state, "session_factory", session, raising=False)
    monkeypatch.setattr(stream_router, "current_auth", authenticate)
    monkeypatch.setattr(stream_router, "sse_events", first_frame)
    event = Event(
        id=1,
        type="LINK_DOWN",
        severity=3,
        link_id=5,
        occurred_at=datetime.now(UTC),
        message="Линия",
    )

    async def events(_):
        return [event]

    app.dependency_overrides[get_db] = lambda: SimpleNamespace(scalars=events)
    try:
        assert client.get("/api/state").status_code == 200
        assert client.get("/api/events").json()["events"][0]["link_id"] == 5
        assert client.get("/api/state?after_event_id=0").json()["events"][0]["type"] == "LINK_DOWN"
        assert client.get("/api/state?after_event_id=-1").status_code == 422
        response = client.get(
            "/api/stream", headers={"Cookie": f"{stream_router.COOKIE_NAME}=test"}
        )
        assert response.status_code == 200
        assert "event: ready" in response.text
    finally:
        app.dependency_overrides.pop(current_auth, None)
        app.dependency_overrides[get_db] = lambda: None
    asyncio.run(asyncio.wait_for(frames(), timeout=1))


def test_map_changes_require_edit_session():
    assert len(MAP_EDIT_ROUTES) == 20
    edit_routes = set()
    for route in _flat_routes(app.routes):
        if route.path.startswith("/api") and _uses(route.dependant, require_edit):
            for method in route.methods - {"HEAD", "OPTIONS"}:
                edit_routes.add((method, re.sub(r"\{[^}]+\}", "{id}", route.path)))
    assert edit_routes == MAP_EDIT_ROUTES
