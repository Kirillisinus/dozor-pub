"""Схемы панели управления стендом (specs/005-stand-control-panel/contracts/http.md)."""

from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, PlainSerializer, model_validator

NODE_ACTIONS = ("node_down", "node_up", "node_load")
LINK_ACTIONS = ("link_down", "link_up", "link_loss", "link_delay", "link_clear")
GENERAL_ACTIONS = ("bg_on", "bg_off", "connect_new", "restore_all")
ACTION_CODES = NODE_ACTIONS + LINK_ACTIONS + GENERAL_ACTIONS

MSG_NEED_NODE = "Для действия над узлом нужен узел"
MSG_NEED_LINK = "Для действия над линией нужна линия"
MSG_NO_OBJECT = "Общее действие выполняется без объекта"


def format_moment(value: datetime) -> str:
    """RFC 3339 UTC с миллисекундами: 2026-11-27T11:03:27.418Z."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return (
        value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{value.microsecond // 1000:03d}Z"
    )


Moment = Annotated[datetime, PlainSerializer(format_moment, return_type=str)]


class StandActionIn(BaseModel):
    action: Literal[
        "node_down",
        "node_up",
        "node_load",
        "link_down",
        "link_up",
        "link_loss",
        "link_delay",
        "link_clear",
        "bg_on",
        "bg_off",
        "connect_new",
        "restore_all",
    ]
    node_id: int | None = None
    link_id: int | None = None

    @model_validator(mode="after")
    def _check_object(self) -> "StandActionIn":
        if self.action in NODE_ACTIONS:
            if self.node_id is None:
                raise ValueError(MSG_NEED_NODE)
            if self.link_id is not None:
                raise ValueError(MSG_NEED_NODE)
        elif self.action in LINK_ACTIONS:
            if self.link_id is None:
                raise ValueError(MSG_NEED_LINK)
            if self.node_id is not None:
                raise ValueError(MSG_NEED_LINK)
        elif self.node_id is not None or self.link_id is not None:
            raise ValueError(MSG_NO_OBJECT)
        return self


class StandActionOut(BaseModel):
    id: int
    at: Moment
    action: str
    object_name: str | None
    node_id: int | None
    link_id: int | None
    stand_node: str | None
    stand_iface: str | None
    ok: bool
    result: str | None
    user_name: str | None
    detected_at: Moment | None
    duration_s: float | None = None


class StandOut(BaseModel):
    enabled: bool
    background: bool
    actions: list[StandActionOut]


class StandControlsOut(BaseModel):
    general: list[str] | None
    target: list[str] | None
