"""Уровни и планы (только администратор). Контракт — contracts/http.md «Уровни»."""

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from dozor.deps import DbDep, require_admin, require_edit
from dozor.errors import FieldError
from dozor.map_schemas import LevelMoveIn, LevelNameIn, LevelOut, PlanUploadOut, level_out
from dozor.models import Level, Node
from dozor.plans import (
    MAX_UPLOAD_BYTES,
    MSG_BAD_FORMAT,
    MSG_TOO_BIG,
    PlanError,
    aspect_warning,
    convert_plan,
    detect_format,
    remove_plan_if_unused,
    save_plan,
)
from dozor.rooms import parse_svg_rooms, replace_plan_rooms

router = APIRouter(
    prefix="/api/levels", dependencies=[Depends(require_admin), Depends(require_edit)]
)

MSG_LEVEL_NOT_FOUND = "Уровень не найден"
MSG_LEVEL_TAKEN = "Уровень с таким названием уже есть"


def _name_taken() -> FieldError:
    return FieldError(409, "name", MSG_LEVEL_TAKEN)


async def _check_name_free(db: AsyncSession, name: str, own_id: int | None = None) -> None:
    query = select(Level.id).where(func.lower(Level.name) == func.lower(name))
    if own_id is not None:
        query = query.where(Level.id != own_id)
    if (await db.execute(query.limit(1))).first() is not None:
        raise _name_taken()


async def _get_level(db: AsyncSession, level_id: int) -> Level:
    level = await db.get(Level, level_id)
    if level is None:
        raise HTTPException(404, MSG_LEVEL_NOT_FOUND)
    return level


@router.post("", status_code=201)
async def create_level(body: LevelNameIn, db: DbDep, request: Request) -> LevelOut:
    try:
        async with request.app.state.icmp.edit_nodes(db):
            await _check_name_free(db, body.name)
            last = await db.scalar(select(func.coalesce(func.max(Level.sort_order), -1)))
            level = Level(name=body.name, sort_order=last + 1)
            db.add(level)
    except IntegrityError:
        raise _name_taken() from None
    return level_out(level)


@router.patch("/{level_id}")
async def rename_level(level_id: int, body: LevelNameIn, db: DbDep, request: Request) -> LevelOut:
    try:
        async with request.app.state.icmp.edit_nodes(db):
            level = await _get_level(db, level_id)
            await _check_name_free(db, body.name, own_id=level.id)
            level.name = body.name
    except IntegrityError:
        raise _name_taken() from None
    return level_out(level)


@router.post("/{level_id}/move")
async def move_level(
    level_id: int,
    body: LevelMoveIn,
    db: DbDep,
    request: Request,
) -> list[LevelOut]:
    async with request.app.state.icmp.edit_nodes(db):
        await _get_level(db, level_id)
        levels = list(await db.scalars(select(Level).order_by(Level.sort_order, Level.id)))
        for index, item in enumerate(levels):
            item.sort_order = index
        pos = next(i for i, item in enumerate(levels) if item.id == level_id)
        other = pos - 1 if body.direction == "up" else pos + 1
        if 0 <= other < len(levels):
            levels[pos].sort_order, levels[other].sort_order = other, pos
            levels[pos], levels[other] = levels[other], levels[pos]
    return [level_out(item) for item in levels]


@router.delete("/{level_id}", status_code=204)
async def delete_level(level_id: int, db: DbDep, request: Request) -> None:
    async with request.app.state.icmp.edit_nodes(db):
        level = await _get_level(db, level_id)
        old_plan = level.plan_path
        await db.execute(
            update(Node)
            .where(Node.level_id == level_id)
            .values(level_id=None, pos_x=None, pos_y=None, room_id=None)
        )
        await db.delete(level)
    await remove_plan_if_unused(db, request.app.state.settings.plans_dir, old_plan)


async def read_body_limited(
    request: Request, limit: int = MAX_UPLOAD_BYTES, message: str = MSG_TOO_BIG
) -> bytes:
    """Тело запроса с ограничением размера: по Content-Length и при чтении потока."""
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > limit:
        raise HTTPException(413, message)
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            raise HTTPException(413, message)
        chunks.append(chunk)
    return b"".join(chunks)


async def _apply_plan(
    db: AsyncSession,
    plans_dir: str,
    level: Level,
    data: bytes,
) -> tuple[PlanUploadOut, str | None]:
    """Преобразование и запись плана. При ошибке уровень и прежний файл не меняются (R-10).

    Помещения из прежнего плана заменяются помещениями нового (`<rect data-room>` в SVG;
    у PNG/JPEG их нет), размеченные вручную остаются.
    """
    fmt = detect_format(data)
    if fmt is None:
        raise HTTPException(415, MSG_BAD_FORMAT)
    try:
        image = await asyncio.to_thread(convert_plan, data)
    except PlanError as exc:
        raise HTTPException(exc.status, exc.message) from None
    name = await asyncio.to_thread(save_plan, plans_dir, image)
    warning = aspect_warning(level.plan_width, level.plan_height, image.width, image.height)
    old_plan = level.plan_path
    level.plan_path, level.plan_width, level.plan_height = name, image.width, image.height
    plan_rooms = parse_svg_rooms(data) if fmt == "svg" else []
    added = await replace_plan_rooms(db, level.id, plan_rooms)
    return PlanUploadOut(level=level_out(level), warning=warning, rooms=added), old_plan


@router.put("/{level_id}/plan")
async def upload_plan(level_id: int, request: Request, db: DbDep) -> PlanUploadOut:
    data = await read_body_limited(request)
    plans_dir = request.app.state.settings.plans_dir
    async with request.app.state.icmp.edit_nodes(db):
        level = await _get_level(db, level_id)
        result, old_plan = await _apply_plan(db, plans_dir, level, data)
    if old_plan != level.plan_path:
        await remove_plan_if_unused(db, plans_dir, old_plan)
    return result
