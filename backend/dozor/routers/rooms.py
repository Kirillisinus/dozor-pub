"""Помещения уровней (только администратор). Контракт — contracts/http.md «Помещения»."""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from dozor.deps import DbDep, require_admin, require_edit
from dozor.errors import FieldError
from dozor.map_schemas import RoomIn, RoomNameIn, RoomOut, room_out
from dozor.models import Level, Room
from dozor.rooms import SOURCE_MANUAL, assign_level_rooms

# Изменять карту можно только в своём сеансе редактирования (FR-034)
EDIT_DEPS = [Depends(require_admin), Depends(require_edit)]
router = APIRouter(prefix="/api", dependencies=EDIT_DEPS)

MSG_LEVEL_NOT_FOUND = "Уровень не найден"
MSG_ROOM_NOT_FOUND = "Помещение не найдено"
MSG_ROOM_TAKEN = "Помещение с таким названием на уровне уже есть"
MSG_NO_PLAN = "У уровня нет плана: сначала загрузите план"


def _name_taken() -> FieldError:
    return FieldError(409, "name", MSG_ROOM_TAKEN)


async def _check_name_free(
    db: AsyncSession, level_id: int, name: str, own_id: int | None = None
) -> None:
    query = select(Room.id).where(
        Room.level_id == level_id, func.lower(Room.name) == func.lower(name)
    )
    if own_id is not None:
        query = query.where(Room.id != own_id)
    if (await db.execute(query.limit(1))).first() is not None:
        raise _name_taken()


async def _get_room(db: AsyncSession, room_id: int) -> Room:
    room = await db.get(Room, room_id)
    if room is None:
        raise HTTPException(404, MSG_ROOM_NOT_FOUND)
    return room


@router.post("/levels/{level_id}/rooms", status_code=201)
async def create_room(level_id: int, body: RoomIn, db: DbDep, request: Request) -> RoomOut:
    try:
        async with request.app.state.icmp.edit_nodes(db):
            level = await db.get(Level, level_id)
            if level is None:
                raise HTTPException(404, MSG_LEVEL_NOT_FOUND)
            if level.plan_path is None:
                raise HTTPException(409, MSG_NO_PLAN)
            await _check_name_free(db, level_id, body.name)
            room = Room(
                level_id=level_id,
                name=body.name,
                x1=body.x1,
                y1=body.y1,
                x2=body.x2,
                y2=body.y2,
                source=SOURCE_MANUAL,
            )
            db.add(room)
            await assign_level_rooms(db, level_id)
    except IntegrityError:
        raise _name_taken() from None
    return room_out(room)


@router.patch("/rooms/{room_id}")
async def rename_room(room_id: int, body: RoomNameIn, db: DbDep, request: Request) -> RoomOut:
    try:
        async with request.app.state.icmp.edit_nodes(db):
            room = await _get_room(db, room_id)
            await _check_name_free(db, room.level_id, body.name, own_id=room.id)
            room.name = body.name
    except IntegrityError:
        raise _name_taken() from None
    return room_out(room)


@router.delete("/rooms/{room_id}", status_code=204)
async def delete_room(room_id: int, db: DbDep, request: Request) -> None:
    async with request.app.state.icmp.edit_nodes(db):
        room = await _get_room(db, room_id)
        level_id = room.level_id
        await db.delete(room)
        await assign_level_rooms(db, level_id)
