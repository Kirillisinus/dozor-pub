"""Снимок карты: уровни, помещения, узлы, линии одним словарём.

Снимок используется для отмены редактирования, сохранённых карт и файла карты (.zip).
Применение снимка сохраняет идентификаторы: строки, которых нет в снимке, удаляются, остальные
обновляются или вставляются с прежним id — поэтому состояние и история узлов не теряются.
Ядро (проверка, упаковка, разбор .zip) — без ввода-вывода; работа с БД и файлами — в конце модуля.
"""

import io
import json
import os
import re
import zipfile
from datetime import UTC, datetime
from ipaddress import IPv4Address
from typing import Literal

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator
from sqlalchemy import delete, literal_column, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from dozor.map_schemas import MSG_IFACE, LevelNameIn, NodeIn, RoomIn, _optional_text
from dozor.models import Level, Link, MapSnapshot, Node, NodeState, Room
from dozor.plans import PlanError, convert_plan, save_plan

VERSION = 1
FORMAT = "dozor-map"
MAP_JSON = "map.json"
PLANS_PREFIX = "plans/"
PLAN_NAME_RE = re.compile(r"^[0-9a-f]{64}\.png$")

MAX_IMPORT_BYTES = 52_428_800  # 50 МиБ — сжатый файл
MAX_ENTRIES = 100
MAX_ENTRY_BYTES = 67_108_864  # 64 МиБ — один файл после распаковки
MAX_TOTAL_BYTES = 268_435_456  # 256 МиБ — все файлы после распаковки
MAX_JSON_BYTES = 10_485_760

MSG_IMPORT_TOO_BIG = "Файл больше 50 МиБ"
MSG_BAD_FILE = "Файл карты не подходит: {}"

KIND_EDIT = "edit"
KIND_SAVE = "save"


class MapFileError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(MSG_BAD_FILE.format(reason))
        self.message = MSG_BAD_FILE.format(reason)


# --- проверка снимка ---


class SnapLevel(LevelNameIn):
    id: int = Field(gt=0)
    sort_order: int = Field(ge=0, le=32767)
    plan_path: str | None = None
    plan_width: int | None = Field(default=None, gt=0)
    plan_height: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _plan(self) -> "SnapLevel":
        if self.plan_path is None:
            self.plan_width = self.plan_height = None
        elif not PLAN_NAME_RE.match(self.plan_path) or not self.plan_width or not self.plan_height:
            raise ValueError(f"план уровня «{self.name}»")
        return self


class SnapRoom(RoomIn):
    id: int = Field(gt=0)
    level_id: int
    source: Literal["plan", "manual"] = "manual"


class SnapNode(NodeIn):
    id: int = Field(gt=0)
    level_id: int | None = None
    pos_x: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    pos_y: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    room_id: int | None = None
    is_monitored: bool = True
    source: Literal["manual", "lldp"] = "manual"

    @model_validator(mode="after")
    def _place(self) -> "SnapNode":
        if self.level_id is None or self.pos_x is None or self.pos_y is None:
            self.level_id = self.pos_x = self.pos_y = self.room_id = None
        return self


class SnapLink(BaseModel):
    id: int = Field(gt=0)
    node_a_id: int
    node_b_id: int
    iface_a_name: str | None = None
    iface_b_name: str | None = None
    source: Literal["manual", "lldp"] = "manual"

    @field_validator("iface_a_name", "iface_b_name", mode="before")
    @classmethod
    def _iface(cls, value: object) -> str | None:
        return _optional_text(value, 64, MSG_IFACE)

    @model_validator(mode="after")
    def _order(self) -> "SnapLink":
        if self.node_a_id == self.node_b_id:
            raise ValueError("линия узла с самим собой")
        if self.node_a_id > self.node_b_id:
            self.node_a_id, self.node_b_id = self.node_b_id, self.node_a_id
            self.iface_a_name, self.iface_b_name = self.iface_b_name, self.iface_a_name
        return self


def _unique(values: list, what: str) -> None:
    seen = set()
    for v in values:
        if v in seen:
            raise ValueError(f"повтор: {what} {v}")
        seen.add(v)


class MapData(BaseModel):
    version: Literal[1] = VERSION
    levels: list[SnapLevel] = []
    rooms: list[SnapRoom] = []
    nodes: list[SnapNode] = []
    links: list[SnapLink] = []

    @model_validator(mode="after")
    def _consistent(self) -> "MapData":
        for items, what in (
            (self.levels, "уровень"),
            (self.rooms, "помещение"),
            (self.nodes, "узел"),
            (self.links, "линия"),
        ):
            _unique([x.id for x in items], f"{what} id")
        _unique([x.name.lower() for x in self.levels], "уровень")
        _unique([(x.level_id, x.name.lower()) for x in self.rooms], "помещение")
        _unique([x.ip_address for x in self.nodes], "IP-адрес")
        _unique([x.stand_name for x in self.nodes if x.stand_name], "имя узла стенда")
        _unique([(x.node_a_id, x.node_b_id) for x in self.links], "линия")
        levels = {x.id: x for x in self.levels}
        rooms = {x.id: x for x in self.rooms}
        for r in self.rooms:
            if r.level_id not in levels:
                raise ValueError(f"помещение «{r.name}» без уровня")
        for n in self.nodes:
            if n.level_id is None:
                continue
            level = levels.get(n.level_id)
            if level is None or level.plan_path is None:
                raise ValueError(f"узел «{n.name}» на уровне без плана")
            room = rooms.get(n.room_id) if n.room_id is not None else None
            if room is None or room.level_id != n.level_id:
                n.room_id = None
        nodes = {x.id for x in self.nodes}
        for k in self.links:
            if k.node_a_id not in nodes or k.node_b_id not in nodes:
                raise ValueError(f"линия {k.id} без узла")
        return self


def link_label(data: dict, link_id: int) -> str:
    names = {node["id"]: node["name"] for node in data["nodes"]}
    link = next(row for row in data["links"] if row["id"] == link_id)
    ends = []
    for side in ("a", "b"):
        name = names[link[f"node_{side}_id"]]
        iface = link[f"iface_{side}_name"]
        ends.append(f"{name} ({iface})" if iface else name)
    return " — ".join(ends)


def validate_map(data: object) -> dict:
    """Проверенный снимок как словарь; ошибка → MapFileError с причиной."""
    try:
        return MapData.model_validate(data).model_dump()
    except ValidationError as exc:
        first = exc.errors()[0]
        reason = str(first.get("msg", "")).removeprefix("Value error, ")
        where = ".".join(str(p) for p in first.get("loc", ()))
        raise MapFileError(f"{where}: {reason}" if where else reason) from None


def counts(data: dict) -> dict[str, int]:
    return {k: len(data.get(k, [])) for k in ("levels", "rooms", "nodes", "links")}


def plan_names(data: dict) -> set[str]:
    return {lv["plan_path"] for lv in data.get("levels", []) if lv.get("plan_path")}


# --- файл карты (.zip) ---


def pack_map(data: dict, plans: dict[str, bytes]) -> bytes:
    """Архив: map.json и plans/<sha256>.png для каждого плана снимка."""
    doc = {"format": FORMAT, "exported_at": datetime.now(UTC).isoformat(timespec="seconds")}
    doc.update(data)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(MAP_JSON, json.dumps(doc, ensure_ascii=False, indent=1))
        for name in sorted(plan_names(data)):
            zf.writestr(PLANS_PREFIX + name, plans[name], compress_type=zipfile.ZIP_STORED)
    return buf.getvalue()


def unpack_map(raw: bytes) -> tuple[dict, dict[str, bytes]]:
    """Разбор архива: проверенный снимок и исходные файлы планов (ещё не преобразованные)."""
    if len(raw) > MAX_IMPORT_BYTES:
        raise MapFileError("файл больше 50 МиБ")
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile:
        raise MapFileError("это не архив .zip, сохранённый dozor") from None
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ENTRIES:
            raise MapFileError("слишком много файлов в архиве")
        if sum(i.file_size for i in infos) > MAX_TOTAL_BYTES:
            raise MapFileError("архив слишком большой после распаковки")
        names = {i.filename: i for i in infos}
        info = names.get(MAP_JSON)
        if info is None or info.file_size > MAX_JSON_BYTES:
            raise MapFileError("нет map.json")
        try:
            doc = json.loads(zf.read(info).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, zipfile.BadZipFile):
            raise MapFileError("map.json не читается") from None
        if not isinstance(doc, dict) or doc.get("format") != FORMAT:
            raise MapFileError("это не файл карты dozor")
        data = validate_map(
            {k: doc.get(k) for k in ("version", "levels", "rooms", "nodes", "links") if k in doc}
        )
        plans: dict[str, bytes] = {}
        for name in plan_names(data):
            entry = names.get(PLANS_PREFIX + name)
            if entry is None:
                raise MapFileError(f"нет файла плана {name}")
            if entry.file_size > MAX_ENTRY_BYTES:
                raise MapFileError(f"файл плана {name} слишком большой")
            try:
                plans[name] = zf.read(entry)
            except (zipfile.BadZipFile, OSError):
                raise MapFileError(f"файл плана {name} повреждён") from None
    return data, plans


# --- БД ---


def _row(obj, fields: tuple[str, ...]) -> dict:
    return {f: getattr(obj, f) for f in fields}


LEVEL_FIELDS = ("id", "name", "sort_order", "plan_path", "plan_width", "plan_height")
ROOM_FIELDS = ("id", "level_id", "name", "x1", "y1", "x2", "y2", "source")
NODE_FIELDS = (
    "id",
    "name",
    "type",
    "ip_address",
    "location",
    "responsible",
    "stand_name",
    "level_id",
    "pos_x",
    "pos_y",
    "room_id",
    "is_monitored",
    "source",
)
LINK_FIELDS = ("id", "node_a_id", "node_b_id", "iface_a_name", "iface_b_name", "source")


async def take_snapshot(db: AsyncSession) -> dict:
    """Текущая карта из БД."""
    levels = await db.scalars(select(Level).order_by(Level.sort_order, Level.id))
    rooms = await db.scalars(select(Room).order_by(Room.id))
    nodes = await db.scalars(select(Node).order_by(Node.id))
    links = await db.scalars(select(Link).order_by(Link.id))
    node_rows = []
    for n in nodes:
        row = _row(n, NODE_FIELDS)
        row["ip_address"] = str(n.ip_address)
        node_rows.append(row)
    return {
        "version": VERSION,
        "levels": [_row(x, LEVEL_FIELDS) for x in levels],
        "rooms": [_row(x, ROOM_FIELDS) for x in rooms],
        "nodes": node_rows,
        "links": [_row(x, LINK_FIELDS) for x in links],
    }


async def _upsert(db: AsyncSession, model, rows: list[dict], fields: tuple[str, ...]) -> None:
    if not rows:
        return
    stmt = insert(model).values([{f: r[f] for f in fields} for r in rows])
    stmt = stmt.on_conflict_do_update(
        index_elements=["id"], set_={f: stmt.excluded[f] for f in fields if f != "id"}
    )
    await db.execute(stmt)


async def apply_snapshot(db: AsyncSession, data: dict) -> None:
    """Карта в БД становится равной снимку (без фиксации). Идентификаторы сохраняются."""
    existing = dict((await db.execute(select(Node.id, Node.ip_address))).all())
    changed = [
        row["id"]
        for row in data["nodes"]
        if row["id"] in existing
        and IPv4Address(existing[row["id"]]) != IPv4Address(row["ip_address"])
    ]
    if changed:
        await db.execute(delete(NodeState).where(NodeState.node_id.in_(changed)))
    ids = {k: [r["id"] for r in data[k]] for k in ("levels", "rooms", "nodes", "links")}
    wanted_links = {r["id"]: (r["node_a_id"], r["node_b_id"]) for r in data["links"]}
    current = (await db.execute(select(Link.id, Link.node_a_id, Link.node_b_id))).all()
    stale = [i for i, a, b in current if wanted_links.get(i) != (a, b)]
    if stale:
        await db.execute(delete(Link).where(Link.id.in_(stale)))
    await db.execute(delete(Node).where(Node.id.not_in(ids["nodes"])))
    await db.execute(delete(Room).where(Room.id.not_in(ids["rooms"])))
    await db.execute(delete(Level).where(Level.id.not_in(ids["levels"])))
    # Временные значения уникальных полей: иначе обмен названиями или адресами между
    # строками нарушит уникальность посреди обновления
    temp_name = literal_column("chr(1) || id::text")
    await db.execute(update(Level).values(name=temp_name))
    await db.execute(update(Room).values(name=temp_name))
    await db.execute(
        update(Node).values(ip_address=literal_column("'240.0.0.0'::inet + id"), stand_name=None)
    )
    await _upsert(db, Level, data["levels"], LEVEL_FIELDS)
    await _upsert(db, Room, data["rooms"], ROOM_FIELDS)
    await _upsert(db, Node, data["nodes"], NODE_FIELDS)
    await _upsert(db, Link, data["links"], LINK_FIELDS)
    for table in ("level", "room", "node", "link"):
        await db.execute(
            text(
                f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
                f"COALESCE((SELECT max(id) FROM {table}), 0) + 1, false)"
            )
        )


async def edit_session(db: AsyncSession) -> MapSnapshot | None:
    return await db.scalar(select(MapSnapshot).where(MapSnapshot.kind == KIND_EDIT))


async def used_plans(db: AsyncSession) -> set[str]:
    """Файлы планов, на которые ссылаются уровни или снимки (сеанс правки, сохранённые карты)."""
    used = {p for p in (await db.scalars(select(Level.plan_path))).all() if p}
    for data in (await db.scalars(select(MapSnapshot.data))).all():
        used |= plan_names(data)
    return used


async def sweep_plans(db: AsyncSession, plans_dir: str) -> None:
    """Удаляет файлы планов, не нужные ни уровням, ни снимкам."""
    if not os.path.isdir(plans_dir):
        return
    used = await used_plans(db)
    for entry in os.listdir(plans_dir):
        if PLAN_NAME_RE.match(entry) and entry not in used:
            try:
                os.remove(os.path.join(plans_dir, entry))
            except FileNotFoundError:
                pass


def read_plans(plans_dir: str, data: dict) -> dict[str, bytes]:
    result = {}
    for name in plan_names(data):
        with open(os.path.join(plans_dir, name), "rb") as f:
            result[name] = f.read()
    return result


def prepare_import(raw: bytes, plans_dir: str) -> dict:
    """Разбор файла и запись планов (заново через преобразование плана) — в отдельном потоке."""
    data, plans = unpack_map(raw)
    renamed = {}
    for name, content in plans.items():
        try:
            image = convert_plan(content)
        except PlanError:
            raise MapFileError(f"план {name} не читается") from None
        renamed[name] = (save_plan(plans_dir, image), image.width, image.height)
    for level in data["levels"]:
        if level["plan_path"]:
            level["plan_path"], level["plan_width"], level["plan_height"] = renamed[
                level["plan_path"]
            ]
    return data
