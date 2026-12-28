from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from dozor.codes import State
from dozor.routers import map as map_router
from dozor.snmp_state import LinkEnd, PortObservation


def snapshot(second_ip="10.10.0.2"):
    return {
        "levels": [],
        "rooms": [],
        "nodes": [
            {"id": 1, "name": "Узел 1", "type": "switch", "ip_address": "10.10.0.1"},
            {"id": 2, "name": "Узел 2", "type": "pc", "ip_address": second_ip},
        ],
        "links": [{"id": 1, "node_a_id": 1, "node_b_id": 2}],
    }


@pytest.mark.parametrize(
    ("first", "second", "expected"),
    [
        (State.ALARM, State.NO_DATA, "alarm"),
        (State.NO_DATA, State.ALARM, "alarm"),
        (State.NO_DATA, State.OK, "no_data"),
        (State.OK, State.NO_DATA, "no_data"),
        (State.NO_DATA, State.NO_DATA, "no_data"),
        (State.WARNING, State.OK, "ok"),
    ],
)
def test_link_status_priority_and_recovery(map_client, first, second, expected):
    client, monitor, _ = map_client
    map_router.take_snapshot.return_value = snapshot()
    monitor.map_states.return_value = {
        1: ("10.10.0.1", first, first, False),
        2: ("10.10.0.2", second, second, False),
    }
    response = client.get("/api/map")
    assert response.status_code == 200
    assert response.json()["links"][0]["state"] == expected

    monitor.map_states.return_value = {
        1: ("10.10.0.1", State.ALARM, State.OK, True),
        2: ("10.10.0.2", State.OK, State.OK, False),
    }
    monitor.map_revision += 1
    response = client.get("/api/map")
    assert response.status_code == 200
    assert response.json()["map_revision"] == 2
    assert response.json()["links"][0]["state"] == "ok"


def test_link_uses_endpoint_state_from_visible_map(map_client):
    client, monitor, user = map_client
    map_router.edit_session.return_value = SimpleNamespace(
        user_id=user.id, data=snapshot(), created_at=datetime.now(UTC)
    )
    map_router.take_snapshot.return_value = snapshot(second_ip="10.10.0.22")
    monitor.map_states.return_value = {
        1: ("10.10.0.1", State.OK, State.OK, False),
        2: ("10.10.0.2", State.ALARM, State.ALARM, False),
    }

    draft = client.get("/api/map").json()
    assert draft["nodes"][1]["state"] == draft["links"][0]["state"] == "no_data"

    user.id = 2
    saved = client.get("/api/map").json()
    assert saved["nodes"][1]["state"] == saved["links"][0]["state"] == "alarm"


def test_physical_fault_applies_only_to_the_matching_map_binding(map_client):
    client, monitor, editor = map_client
    published = snapshot()
    published["links"][0].update(iface_a_name="eth1", iface_b_name="eth2")
    draft = snapshot()
    draft["links"][0].update(iface_a_name="eth3", iface_b_name="eth2")
    now = datetime.now(UTC)
    map_router.edit_session.return_value = SimpleNamespace(
        user_id=editor.id, data=published, created_at=now
    )
    map_router.take_snapshot.return_value = draft
    monitor.map_states.return_value = {
        i: (f"10.10.0.{i}", State.OK, State.OK, False) for i in (1, 2)
    }
    monitor.snmp.ports[LinkEnd(1, "eth1", "10.10.0.1")] = PortObservation(2, now, now)
    assert client.get("/api/map").json()["links"][0]["physical_state"] is None
    editor.id = 2
    link = client.get("/api/map").json()["links"][0]
    assert (link["physical_state"], link["state"]) == ("down", "alarm")
