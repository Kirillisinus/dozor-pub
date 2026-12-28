"""Помещения: чтение из SVG-плана, поиск по точке, проверка ввода (без БД)."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from dozor.map_schemas import MSG_ROOM_NAME, MSG_ROOM_SMALL, RoomIn
from dozor.rooms import RoomRect, find_room, parse_svg_rooms

DEMO = Path(__file__).resolve().parents[2] / "demo" / "plans"


def _svg(body: str, root: str = 'viewBox="0 0 1000 500"') -> bytes:
    return f'<svg xmlns="http://www.w3.org/2000/svg" {root}>{body}</svg>'.encode()


def test_rect_to_fractions():
    rooms = parse_svg_rooms(
        _svg('<rect data-room="каб. 1" x="100" y="50" width="200" height="100"/>')
    )
    assert rooms == [RoomRect("каб. 1", 0.1, 0.1, 0.3, 0.3)]


def test_viewbox_origin_is_subtracted():
    data = _svg(
        '<rect data-room="А" x="-50" y="0" width="50" height="50"/>',
        root='viewBox="-100 0 200 100"',
    )
    assert parse_svg_rooms(data) == [RoomRect("А", 0.25, 0.0, 0.5, 0.5)]


def test_width_height_without_viewbox():
    data = _svg(
        '<rect data-room="А" x="0" y="0" width="40" height="20"/>',
        root='width="400px" height="200"',
    )
    assert parse_svg_rooms(data) == [RoomRect("А", 0.0, 0.0, 0.1, 0.1)]


def test_skips_bad_and_duplicate_rooms():
    data = _svg(
        '<rect data-room="" x="0" y="0" width="10" height="10"/>'
        '<rect data-room="Б" x="0" y="0" width="0" height="10"/>'
        '<rect data-room="В" transform="rotate(10)" x="0" y="0" width="100" height="100"/>'
        '<rect data-room="Г" x="0" y="0" width="100" height="100"/>'
        '<rect data-room="г" x="200" y="0" width="100" height="100"/>'
        '<rect x="0" y="0" width="100" height="100"/>'
    )
    assert [r.name for r in parse_svg_rooms(data)] == ["Г"]


def test_entities_and_spaces_in_name():
    data = _svg(
        '<rect data-room="  каб.&#160;&quot;1&quot;  " x="0" y="0" width="100" height="100"/>'
    )
    assert parse_svg_rooms(data)[0].name == 'каб. "1"'


def test_no_svg_root():
    assert parse_svg_rooms(b"not svg") == []


def test_find_room_prefers_smallest():
    big = RoomRect("этаж", 0, 0, 1, 1)
    small = RoomRect("каб.", 0.2, 0.2, 0.4, 0.4)
    assert find_room([big, small], 0.3, 0.3) is small
    assert find_room([big, small], 0.8, 0.8) is big
    assert find_room([small], 0.8, 0.8) is None


@pytest.mark.parametrize(("file", "count"), [("floor1.svg", 14), ("floor2.svg", 16)])
def test_demo_plans_have_rooms(file, count):
    rooms = parse_svg_rooms((DEMO / file).read_bytes())
    assert len(rooms) == count
    assert all(0 <= r.x1 < r.x2 <= 1 and 0 <= r.y1 < r.y2 <= 1 for r in rooms)


def test_demo_server_room():
    rooms = parse_svg_rooms((DEMO / "floor1.svg").read_bytes())
    # Коммутатор ядра в демо-данных стоит в точке (0.4448, 0.19)
    assert find_room(rooms, 0.4448, 0.19).name == "серверная 105"


def test_room_in_normalizes_corners():
    room = RoomIn(name=" каб.  5 ", x1=0.5, y1=0.6, x2=-0.2, y2=0.1)
    assert (room.name, room.x1, room.y1, room.x2, room.y2) == ("каб. 5", 0.0, 0.1, 0.5, 0.6)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"name": "", "x1": 0, "y1": 0, "x2": 1, "y2": 1}, MSG_ROOM_NAME),
        ({"name": "я" * 101, "x1": 0, "y1": 0, "x2": 1, "y2": 1}, MSG_ROOM_NAME),
        ({"name": "А", "x1": 0.5, "y1": 0, "x2": 0.501, "y2": 1}, MSG_ROOM_SMALL),
    ],
)
def test_room_in_errors(data, message):
    with pytest.raises(ValidationError, match=message):
        RoomIn(**data)
