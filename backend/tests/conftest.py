import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from asgi_client import AsgiClient

from dozor.deps import current_user, get_db
from dozor.main import create_app
from dozor.routers import map as map_router
from dozor.snmp_state import SnmpState


@pytest.fixture
def map_client(monkeypatch):
    app = create_app()
    monitor = SimpleNamespace(
        writer=asyncio.Lock(),
        available=True,
        map_states=Mock(),
        epoch="test",
        map_revision=1,
        snmp=SnmpState(),
    )
    app.state.icmp = monitor
    db = SimpleNamespace(scalar=AsyncMock(return_value="Администратор"))
    app.dependency_overrides[get_db] = lambda: db
    user = SimpleNamespace(id=1)
    app.dependency_overrides[current_user] = lambda: user
    monkeypatch.setattr(map_router, "take_snapshot", AsyncMock())
    monkeypatch.setattr(map_router, "edit_session", AsyncMock(return_value=None))
    return AsgiClient(app), monitor, user
