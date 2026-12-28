"""Чтение карты: уровни, помещения, узлы, линии с состоянием (contracts/http.md «GET /api/map»).

Пока идёт сеанс редактирования, все, кроме редактирующего, видят карту до начала правки (снимок).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from dozor.codes import State
from dozor.deps import DbDep, current_user
from dozor.map_schemas import (
    EditOut,
    MapOut,
    link_out,
    link_state,
    map_level_out,
    node_out,
    room_out,
)
from dozor.mapdata import edit_session, take_snapshot
from dozor.models import AppUser, Level, Link, MapSnapshot, Node, Room

router = APIRouter(prefix="/api", dependencies=[Depends(current_user)])


async def edit_out(db: AsyncSession, edit: MapSnapshot | None) -> EditOut | None:
    if edit is None:
        return None
    name = None
    if edit.user_id is not None:
        name = await db.scalar(select(AppUser.full_name).where(AppUser.id == edit.user_id))
    return EditOut(user_id=edit.user_id, user_name=name, started_at=edit.created_at)


async def visible_map(db: AsyncSession, user_id: int | None) -> dict:
    """Версия карты с учётом владельца незавершённой правки."""
    edit = await edit_session(db)
    if edit is not None and (user_id is None or edit.user_id != user_id):
        return edit.data
    return await take_snapshot(db)


@router.get("/map")
async def get_map(
    db: DbDep, user: Annotated[AppUser, Depends(current_user)], request: Request
) -> MapOut:
    monitor = request.app.state.icmp
    async with monitor.writer:
        if not monitor.available:
            raise HTTPException(503, "Состояние мониторинга обновляется")
        data = await visible_map(db, user.id)
        edit = await edit_out(db, await edit_session(db))
        live_states = monitor.map_states()
        epoch, map_revision = monitor.epoch, monitor.map_revision
        physical = monitor.snmp.physical_states(data)
    node_states = {}
    availability_states = {}
    stale = {}
    level_states: dict[int, State] = {}
    for node in data["nodes"]:
        live = live_states.get(node["id"])
        if not live or live[0] != node["ip_address"]:
            continue
        state = live[1]
        node_states[node["id"]] = state
        availability_states[node["id"]] = live[2]
        stale[node["id"]] = live[3]
        level_id = node.get("level_id")
        if level_id is not None and state != State.NO_DATA:
            level_states[level_id] = max(level_states.get(level_id, State.OK), state)
    return MapOut(
        epoch=epoch,
        map_revision=map_revision,
        edit=edit,
        levels=[
            map_level_out(Level(**x), level_states.get(x["id"], State.NO_DATA))
            for x in data["levels"]
        ],
        rooms=[
            room_out(Room(**x))
            for x in sorted(data["rooms"], key=lambda r: (r["level_id"], r["name"]))
        ],
        nodes=[
            node_out(Node(**x), node_states.get(x["id"]), stale.get(x["id"], False))
            for x in data["nodes"]
        ],
        links=[
            link_out(
                Link(**x),
                link_state(
                    availability_states.get(x["node_a_id"]), availability_states.get(x["node_b_id"])
                ),
                physical.get(x["id"]),
            )
            for x in data["links"]
        ],
    )
