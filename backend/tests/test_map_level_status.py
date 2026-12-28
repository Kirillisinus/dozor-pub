from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from dozor.codes import State
from dozor.routers import map as map_router

LEVELS = [
    {"id": 1, "name": "Этаж 1", "sort_order": 0},
    {"id": 2, "name": "Этаж 2", "sort_order": 1},
    {"id": 3, "name": "Этаж 3", "sort_order": 2},
]


def snapshot(level_ids):
    return {
        "levels": LEVELS,
        "rooms": [],
        "links": [],
        "nodes": [
            {
                "id": node_id,
                "name": f"Узел {node_id}",
                "type": "pc",
                "ip_address": f"10.10.0.{node_id}",
                "level_id": level_id,
                "pos_x": 0.5 if level_id is not None else None,
                "pos_y": 0.5 if level_id is not None else None,
            }
            for node_id, level_id in enumerate(level_ids, start=1)
        ],
    }


def levels_by_id(client):
    response = client.get("/api/map")
    assert response.status_code == 200
    return {level["id"]: level["state"] for level in response.json()["levels"]}


@pytest.mark.parametrize(
    ("states", "expected"),
    [
        ((State.OK, State.NO_DATA), "ok"),
        ((State.OK, State.WARNING, State.NO_DATA), "warning"),
        ((State.WARNING, State.NO_DATA, State.ALARM), "alarm"),
        ((State.NO_DATA,), "no_data"),
    ],
)
def test_floor_state_uses_highest_known_placed_node_state(map_client, states, expected):
    client, monitor, _ = map_client
    levels = [1] * len(states) + [2, None]
    map_router.take_snapshot.return_value = snapshot(levels)
    monitor.map_states.return_value = {
        node_id: (f"10.10.0.{node_id}", state, state, False)
        for node_id, state in enumerate((*states, State.NO_DATA, State.ALARM), start=1)
    }
    assert levels_by_id(client) == {1: expected, 2: "no_data", 3: "no_data"}


def test_move_changes_floor_state_when_map_version_is_visible(map_client):
    client, monitor, user = map_client
    saved = snapshot([1, 1, 2])
    map_router.take_snapshot.return_value = snapshot([2, 1, 2])
    map_router.edit_session.return_value = SimpleNamespace(
        user_id=user.id, data=saved, created_at=datetime.now(UTC)
    )
    monitor.map_states.return_value = {
        1: ("10.10.0.1", State.ALARM, State.OK, True),
        2: ("10.10.0.2", State.OK, State.OK, False),
        3: ("10.10.0.3", State.WARNING, State.OK, False),
    }

    assert levels_by_id(client) == {1: "ok", 2: "alarm", 3: "no_data"}
    user.id = 2
    assert levels_by_id(client) == {1: "alarm", 2: "warning", 3: "no_data"}

    map_router.edit_session.return_value = None
    monitor.map_revision += 1
    assert levels_by_id(client) == {1: "ok", 2: "alarm", 3: "no_data"}
