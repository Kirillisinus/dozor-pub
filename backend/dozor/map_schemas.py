"""Схемы вывода карты: уровни, узлы, линии (specs/003-electronic-map/contracts/http.md)."""

import re
from datetime import datetime
from ipaddress import IPv4Address
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from dozor.codes import State
from dozor.models import Level, Link, Node, Room
from dozor.rooms import MIN_ROOM_SIDE, ROOM_NAME_MAX, normalize_rect

NODE_TYPES = ("switch", "server", "pc", "printer", "ap")
NO_DATA = 3
STATE_TO_API = {0: "ok", 1: "warning", 2: "alarm", 3: "no_data"}


class LevelOut(BaseModel):
    id: int
    name: str
    sort_order: int
    plan_url: str | None
    plan_width: int | None
    plan_height: int | None


class MapLevelOut(LevelOut):
    state: str


class NodeOut(BaseModel):
    id: int
    name: str
    type: str
    ip_address: str
    location: str | None
    responsible: str | None
    stand_name: str | None
    level_id: int | None
    x: float | None
    y: float | None
    room_id: int | None
    state: str
    utilization_stale: bool = False


class LinkOut(BaseModel):
    id: int
    node_a_id: int
    node_b_id: int
    iface_a: str | None
    iface_b: str | None
    state: str
    physical_state: Literal["up", "down"] | None = None


class LinkTrafficOut(BaseModel):
    link_id: int
    node_a_id: int
    node_b_id: int
    iface_a: str | None
    iface_b: str | None
    at: datetime | None
    a_to_b_mbps: float | None
    b_to_a_mbps: float | None
    speed_mbps: float | None
    direction: Literal["a_to_b", "b_to_a"] | None


class SnmpInterfaceOut(BaseModel):
    if_index: int
    name: str | None
    oper_status: int | None = None
    speed_bps: int | None = None
    in_mbps: float | None = None
    out_mbps: float | None = None
    in_utilization_pct: float | None = None
    out_utilization_pct: float | None = None
    utilization_pct: float | None = None
    in_errors: int | None = None
    out_errors: int | None = None


class NodeSnmpOut(BaseModel):
    attempted_at: datetime | None
    measured_at: datetime | None
    uptime_s: float | None
    utilization_pct: float | None
    interfaces: list[SnmpInterfaceOut]


class RoomOut(BaseModel):
    id: int
    level_id: int
    name: str
    x1: float
    y1: float
    x2: float
    y2: float
    source: str


class EditOut(BaseModel):
    """Идущий сеанс редактирования карты."""

    user_id: int | None
    user_name: str | None
    started_at: datetime


class MapOut(BaseModel):
    epoch: str
    map_revision: int
    edit: EditOut | None
    levels: list[MapLevelOut]
    rooms: list[RoomOut]
    nodes: list[NodeOut]
    links: list[LinkOut]


MSG_LEVEL_NAME = "Название уровня: от 1 до 100 символов"
LEVEL_NAME_MAX = 100


class LevelNameIn(BaseModel):
    name: str

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = value.strip()
        if not 1 <= len(value) <= LEVEL_NAME_MAX:
            raise ValueError(MSG_LEVEL_NAME)
        return value


class LevelMoveIn(BaseModel):
    direction: Literal["up", "down"]


class PlanUploadOut(BaseModel):
    level: LevelOut
    warning: str | None
    rooms: int


MSG_NODE_NAME = "Наименование: от 1 до 100 символов"
MSG_NODE_TYPE = "Тип: коммутатор, сервер, ПК, принтер или точка доступа"
MSG_NODE_IP = "IP-адрес: четыре числа от 0 до 255 через точку"
MSG_NODE_LOCATION = "Место установки: до 200 символов"
MSG_NODE_RESPONSIBLE = "Ответственный: до 150 символов"
MSG_NODE_STAND_NAME = "Имя узла стенда: строчные латинские буквы, цифры, дефис, до 50 символов"
STAND_NAME_RE = re.compile(r"^[a-z0-9-]{1,50}$")


def _optional_text(value: object, max_len: int, message: str) -> str | None:
    """Обрезка пробелов; пустая строка или null → None."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(message)
    value = value.strip()
    if not value:
        return None
    if len(value) > max_len:
        raise ValueError(message)
    return value


class NodeIn(BaseModel):
    name: str
    type: str
    ip_address: str
    location: str | None = None
    responsible: str | None = None
    stand_name: str | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = value.strip()
        if not 1 <= len(value) <= 100:
            raise ValueError(MSG_NODE_NAME)
        return value

    @field_validator("type")
    @classmethod
    def _type(cls, value: str) -> str:
        if value not in NODE_TYPES:
            raise ValueError(MSG_NODE_TYPE)
        return value

    @field_validator("ip_address")
    @classmethod
    def _ip(cls, value: str) -> str:
        try:
            return str(IPv4Address(value.strip()))
        except ValueError:
            raise ValueError(MSG_NODE_IP) from None

    @field_validator("location", mode="before")
    @classmethod
    def _location(cls, value: object) -> str | None:
        return _optional_text(value, 200, MSG_NODE_LOCATION)

    @field_validator("responsible", mode="before")
    @classmethod
    def _responsible(cls, value: object) -> str | None:
        return _optional_text(value, 150, MSG_NODE_RESPONSIBLE)

    @field_validator("stand_name", mode="before")
    @classmethod
    def _stand_name(cls, value: object) -> str | None:
        text = _optional_text(value, 50, MSG_NODE_STAND_NAME)
        if text is not None and not STAND_NAME_RE.match(text):
            raise ValueError(MSG_NODE_STAND_NAME)
        return text


class PositionIn(BaseModel):
    level_id: int
    x: float = Field(allow_inf_nan=False)
    y: float = Field(allow_inf_nan=False)

    @field_validator("x", "y")
    @classmethod
    def _clamp(cls, value: float) -> float:
        return min(1.0, max(0.0, value))


MSG_IFACE = "Интерфейс: до 64 символов"
MSG_LINK_SELF = "Нельзя соединить узел с самим собой"


class LinkIn(BaseModel):
    node_a_id: int
    node_b_id: int
    iface_a: str | None = None
    iface_b: str | None = None

    @field_validator("iface_a", "iface_b", mode="before")
    @classmethod
    def _iface(cls, value: object) -> str | None:
        return _optional_text(value, 64, MSG_IFACE)

    @model_validator(mode="after")
    def _distinct(self) -> "LinkIn":
        if self.node_a_id == self.node_b_id:
            raise ValueError(MSG_LINK_SELF)
        return self


class LinkUpdateIn(BaseModel):
    """Изменение интерфейсов концов существующей линии (концы A и B как в `LinkOut`)."""

    iface_a: str | None = None
    iface_b: str | None = None

    @field_validator("iface_a", "iface_b", mode="before")
    @classmethod
    def _iface(cls, value: object) -> str | None:
        return _optional_text(value, 64, MSG_IFACE)


MSG_ROOM_NAME = "Название помещения: от 1 до 100 символов"
MSG_ROOM_SMALL = "Помещение слишком маленькое: обведите его на плане мышью"


def _room_name(value: str) -> str:
    value = " ".join(value.split())
    if not 1 <= len(value) <= ROOM_NAME_MAX:
        raise ValueError(MSG_ROOM_NAME)
    return value


class RoomNameIn(BaseModel):
    name: str

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return _room_name(value)


class RoomIn(RoomNameIn):
    """Новое помещение: название и два противоположных угла в долях плана (любой порядок)."""

    x1: float = Field(allow_inf_nan=False)
    y1: float = Field(allow_inf_nan=False)
    x2: float = Field(allow_inf_nan=False)
    y2: float = Field(allow_inf_nan=False)

    @model_validator(mode="after")
    def _rect(self) -> "RoomIn":
        self.x1, self.y1, self.x2, self.y2 = normalize_rect(self.x1, self.y1, self.x2, self.y2)
        if self.x2 - self.x1 < MIN_ROOM_SIDE or self.y2 - self.y1 < MIN_ROOM_SIDE:
            raise ValueError(MSG_ROOM_SMALL)
        return self


def room_out(room: Room) -> RoomOut:
    return RoomOut(
        id=room.id,
        level_id=room.level_id,
        name=room.name,
        x1=room.x1,
        y1=room.y1,
        x2=room.x2,
        y2=room.y2,
        source=room.source,
    )


def level_out(level: Level) -> LevelOut:
    return LevelOut(
        id=level.id,
        name=level.name,
        sort_order=level.sort_order,
        plan_url="/plans/" + level.plan_path if level.plan_path else None,
        plan_width=level.plan_width,
        plan_height=level.plan_height,
    )


def map_level_out(level: Level, state: State) -> MapLevelOut:
    return MapLevelOut(**level_out(level).model_dump(), state=STATE_TO_API[state])


def node_out(node: Node, state_code: int | None, utilization_stale: bool = False) -> NodeOut:
    return NodeOut(
        id=node.id,
        name=node.name,
        type=node.type,
        ip_address=str(node.ip_address),
        location=node.location,
        responsible=node.responsible,
        stand_name=node.stand_name,
        level_id=node.level_id,
        x=node.pos_x,
        y=node.pos_y,
        room_id=node.room_id,
        state=STATE_TO_API[NO_DATA if state_code is None else state_code],
        utilization_stale=utilization_stale,
    )


def link_state(first: State | None, second: State | None) -> State:
    """Состояние линии по видимым состояниям её концов."""
    ends = (first, second)
    if State.ALARM in ends:
        return State.ALARM
    if None in ends or State.NO_DATA in ends:
        return State.NO_DATA
    return State.OK


def link_out(
    link: Link, state_code: int | None, physical_state: Literal["up", "down"] | None = None
) -> LinkOut:
    return LinkOut(
        id=link.id,
        node_a_id=link.node_a_id,
        node_b_id=link.node_b_id,
        iface_a=link.iface_a_name,
        iface_b=link.iface_b_name,
        state=STATE_TO_API[
            State.ALARM
            if physical_state == "down"
            else (NO_DATA if state_code is None else state_code)
        ],
        physical_state=physical_state,
    )
