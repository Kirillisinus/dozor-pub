"""Сеанс редактирования, сохранённые карты, файл карты (только администратор).

Контракт — contracts/http.md «Редактирование и карты».
"""

import asyncio
from datetime import UTC, datetime
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from dozor.deps import MSG_EDIT_BUSY, DbDep, require_admin, require_edit
from dozor.errors import FieldError
from dozor.map_schemas import EditOut
from dozor.mapdata import (
    KIND_EDIT,
    KIND_SAVE,
    MAX_IMPORT_BYTES,
    MSG_IMPORT_TOO_BIG,
    MapFileError,
    apply_snapshot,
    counts,
    edit_session,
    pack_map,
    prepare_import,
    read_plans,
    sweep_plans,
    take_snapshot,
)
from dozor.models import AppUser, MapSnapshot
from dozor.routers.levels import read_body_limited
from dozor.routers.map import edit_out, visible_map

router = APIRouter(prefix="/api", dependencies=[Depends(require_admin)])

AdminDep = Annotated[AppUser, Depends(require_admin)]
EditDep = Annotated[MapSnapshot, Depends(require_edit)]

MSG_MAP_NAME = "Название карты: от 1 до 100 символов"
MSG_MAP_TAKEN = "Карта с таким названием уже сохранена"
MSG_MAP_NOT_FOUND = "Сохранённая карта не найдена"


class MapNameIn(BaseModel):
    name: str

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = " ".join(value.split())
        if not 1 <= len(value) <= 100:
            raise ValueError(MSG_MAP_NAME)
        return value


class CountsOut(BaseModel):
    levels: int
    rooms: int
    nodes: int
    links: int


class SavedMapOut(CountsOut):
    id: int
    name: str
    created_at: datetime
    user_name: str | None


def _plans_dir(request: Request) -> str:
    return request.app.state.settings.plans_dir


def _zip_response(data: bytes, title: str) -> Response:
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M")
    ascii_name = f"dozor-map-{stamp}.zip"
    full_name = f"dozor-{title}-{stamp}.zip"
    disposition = f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(full_name)}"
    return Response(
        data, media_type="application/zip", headers={"Content-Disposition": disposition}
    )


async def _finish(db: AsyncSession, plans_dir: str) -> None:
    await db.commit()
    await sweep_plans(db, plans_dir)


# --- сеанс редактирования ---


@router.post("/map/edit")
async def begin_edit(user: AdminDep, db: DbDep, request: Request) -> EditOut:
    """Начало правки: снимок карты для отмены. Свой сеанс (после перезагрузки) продолжается;
    сеанс удалённого или отключённого администратора переходит к вошедшему."""
    try:
        async with request.app.state.icmp.edit_nodes(db):
            edit = await edit_session(db)
            if edit is not None and edit.user_id not in (None, user.id):
                editor = await db.get(AppUser, edit.user_id)
                if editor is not None and editor.is_active:
                    raise HTTPException(409, MSG_EDIT_BUSY.format(editor.full_name))
            if edit is None:
                edit = MapSnapshot(kind=KIND_EDIT, user_id=user.id, data=await take_snapshot(db))
                db.add(edit)
            else:
                edit.user_id = user.id
    except IntegrityError:
        raise HTTPException(409, MSG_EDIT_BUSY.format("другой администратор")) from None
    await db.refresh(edit)
    return await edit_out(db, edit)


@router.post("/map/edit/save", status_code=204)
async def save_edit(edit: EditDep, db: DbDep, request: Request) -> None:
    async with request.app.state.icmp.edit_nodes(db):
        await db.delete(edit)
    await sweep_plans(db, _plans_dir(request))


@router.post("/map/edit/cancel", status_code=204)
async def cancel_edit(edit: EditDep, db: DbDep, request: Request) -> None:
    async with request.app.state.icmp.edit_nodes(db):
        await apply_snapshot(db, edit.data)
        await db.delete(edit)
    await sweep_plans(db, _plans_dir(request))


# --- файл карты ---


@router.get("/map/export")
async def export_map(user: AdminDep, db: DbDep, request: Request) -> Response:
    data = await visible_map(db, user.id)
    raw = await asyncio.to_thread(lambda: pack_map(data, read_plans(_plans_dir(request), data)))
    return _zip_response(raw, "карта")


@router.put("/map/import")
async def import_map(_: EditDep, db: DbDep, request: Request) -> CountsOut:
    raw = await read_body_limited(request, MAX_IMPORT_BYTES, MSG_IMPORT_TOO_BIG)
    try:
        data = await asyncio.to_thread(prepare_import, raw, _plans_dir(request))
    except MapFileError as exc:
        raise HTTPException(422, exc.message) from None
    async with request.app.state.icmp.edit_nodes(db):
        await apply_snapshot(db, data)
    await sweep_plans(db, _plans_dir(request))
    return CountsOut(**counts(data))


# --- сохранённые карты ---


async def _get_saved(db: AsyncSession, map_id: int) -> MapSnapshot:
    saved = await db.get(MapSnapshot, map_id)
    if saved is None or saved.kind != KIND_SAVE:
        raise HTTPException(404, MSG_MAP_NOT_FOUND)
    return saved


async def _saved_out(db: AsyncSession, saved: MapSnapshot) -> SavedMapOut:
    name = None
    if saved.user_id is not None:
        name = await db.scalar(select(AppUser.full_name).where(AppUser.id == saved.user_id))
    return SavedMapOut(
        id=saved.id,
        name=saved.name,
        created_at=saved.created_at,
        user_name=name,
        **counts(saved.data),
    )


@router.get("/maps")
async def list_maps(db: DbDep) -> list[SavedMapOut]:
    rows = await db.scalars(
        select(MapSnapshot)
        .where(MapSnapshot.kind == KIND_SAVE)
        .order_by(MapSnapshot.created_at.desc())
    )
    return [await _saved_out(db, s) for s in rows]


@router.post("/maps", status_code=201)
async def save_map(body: MapNameIn, user: AdminDep, db: DbDep) -> SavedMapOut:
    taken = await db.scalar(
        select(MapSnapshot.id).where(
            MapSnapshot.kind == KIND_SAVE, func.lower(MapSnapshot.name) == body.name.lower()
        )
    )
    if taken is not None:
        raise FieldError(409, "name", MSG_MAP_TAKEN)
    saved = MapSnapshot(
        kind=KIND_SAVE, name=body.name, user_id=user.id, data=await visible_map(db, user.id)
    )
    db.add(saved)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise FieldError(409, "name", MSG_MAP_TAKEN) from None
    await db.refresh(saved)
    return await _saved_out(db, saved)


@router.delete("/maps/{map_id}", status_code=204)
async def delete_map(map_id: int, db: DbDep, request: Request) -> None:
    saved = await _get_saved(db, map_id)
    await db.execute(delete(MapSnapshot).where(MapSnapshot.id == saved.id))
    await _finish(db, _plans_dir(request))


@router.post("/maps/{map_id}/load")
async def load_map(map_id: int, _: EditDep, db: DbDep, request: Request) -> CountsOut:
    saved = await _get_saved(db, map_id)
    async with request.app.state.icmp.edit_nodes(db):
        await apply_snapshot(db, saved.data)
    return CountsOut(**counts(saved.data))


@router.get("/maps/{map_id}/export")
async def export_saved(map_id: int, db: DbDep, request: Request) -> Response:
    saved = await _get_saved(db, map_id)
    data = saved.data
    raw = await asyncio.to_thread(lambda: pack_map(data, read_plans(_plans_dir(request), data)))
    return _zip_response(raw, saved.name)
