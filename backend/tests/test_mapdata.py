"""Снимок и файл карты: проверка содержимого, упаковка и разбор .zip (без БД)."""

import io
import json
import zipfile

import pytest

from dozor.mapdata import MapFileError, counts, pack_map, unpack_map, validate_map

PLAN = "a" * 64 + ".png"


def _data() -> dict:
    return {
        "version": 1,
        "levels": [
            {
                "id": 3,
                "name": "Этаж 1",
                "sort_order": 0,
                "plan_path": PLAN,
                "plan_width": 1600,
                "plan_height": 1000,
            },
            {
                "id": 4,
                "name": "Этаж 2",
                "sort_order": 1,
                "plan_path": None,
                "plan_width": None,
                "plan_height": None,
            },
        ],
        "rooms": [
            {
                "id": 1,
                "level_id": 3,
                "name": "каб. 101",
                "x1": 0.1,
                "y1": 0.1,
                "x2": 0.3,
                "y2": 0.4,
                "source": "plan",
            },
        ],
        "nodes": [
            {
                "id": 10,
                "name": "Коммутатор",
                "type": "switch",
                "ip_address": "10.10.0.1",
                "location": None,
                "responsible": None,
                "stand_name": "core1",
                "level_id": 3,
                "pos_x": 0.2,
                "pos_y": 0.2,
                "room_id": 1,
                "is_monitored": True,
                "source": "manual",
            },
            {
                "id": 11,
                "name": "ПК",
                "type": "pc",
                "ip_address": "10.10.0.2",
                "location": "склад",
                "responsible": None,
                "stand_name": None,
                "level_id": None,
                "pos_x": None,
                "pos_y": None,
                "room_id": None,
                "is_monitored": True,
                "source": "manual",
            },
        ],
        "links": [
            {
                "id": 5,
                "node_a_id": 11,
                "node_b_id": 10,
                "iface_a_name": "eth1",
                "iface_b_name": "eth2",
                "source": "manual",
            },
        ],
    }


def test_valid_map_and_link_order():
    data = validate_map(_data())
    assert counts(data) == {"levels": 2, "rooms": 1, "nodes": 2, "links": 1}
    link = data["links"][0]
    assert (link["node_a_id"], link["iface_a_name"]) == (10, "eth2")


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (lambda d: d["levels"].append({**d["levels"][1], "id": 9, "name": "этаж 1"}), "повтор"),
        (lambda d: d["nodes"][1].update(ip_address="10.10.0.1"), "IP-адрес"),
        (lambda d: d["nodes"][1].update(level_id=4, pos_x=0.5, pos_y=0.5), "без плана"),
        (lambda d: d["links"][0].update(node_b_id=99), "без узла"),
        (lambda d: d["rooms"][0].update(level_id=99), "без уровня"),
        (lambda d: d["levels"][0].update(plan_path="../etc/passwd"), "план уровня"),
        (lambda d: d["nodes"][0].update(type="router"), "Тип"),
    ],
)
def test_invalid_map(change, reason):
    data = _data()
    change(data)
    with pytest.raises(MapFileError, match=reason):
        validate_map(data)


def test_foreign_room_is_dropped():
    data = _data()
    data["nodes"][0]["room_id"] = 77
    assert validate_map(data)["nodes"][0]["room_id"] is None


def test_pack_unpack_roundtrip():
    data = validate_map(_data())
    raw = pack_map(data, {PLAN: b"png-bytes"})
    back, plans = unpack_map(raw)
    assert back == data
    assert plans == {PLAN: b"png-bytes"}


def _zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        (b"not a zip", "не архив"),
        (_zip({"other.txt": b"x"}), "нет map.json"),
        (_zip({"map.json": b"{"}), "не читается"),
        (_zip({"map.json": json.dumps({"format": "other"}).encode()}), "не файл карты"),
        (
            _zip({"map.json": json.dumps({"format": "dozor-map", **_data()}).encode()}),
            "нет файла плана",
        ),
    ],
)
def test_bad_files(raw, reason):
    with pytest.raises(MapFileError, match=reason):
        unpack_map(raw)


def test_too_many_entries():
    raw = _zip({f"f{i}": b"" for i in range(101)})
    with pytest.raises(MapFileError, match="слишком много"):
        unpack_map(raw)
