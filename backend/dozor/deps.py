"""Зависимости FastAPI: сеанс БД, проверка входа и роли (R-08)."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from dozor.auth import (
    COOKIE_NAME,
    hash_token,
    load_session,
    renew_if_needed,
    set_session_cookie,
)
from dozor.codes import Role
from dozor.models import AppUser, MapSnapshot

MSG_UNAUTHORIZED = "Требуется вход"
MSG_FORBIDDEN = "Недостаточно прав"


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.session_factory() as session:
        yield session


@dataclass
class Auth:
    user: AppUser
    token_hash: str


DbDep = Annotated[AsyncSession, Depends(get_db)]


async def current_auth(request: Request, response: Response, db: DbDep) -> Auth:
    secret = request.cookies.get(COOKIE_NAME)
    if not secret:
        raise HTTPException(401, MSG_UNAUTHORIZED)
    token_hash = hash_token(secret)
    found = await load_session(db, token_hash)
    now = datetime.now(UTC)
    if found is None:
        raise HTTPException(401, MSG_UNAUTHORIZED)
    sess, user = found
    if sess.expires_at <= now or not user.is_active:
        raise HTTPException(401, MSG_UNAUTHORIZED)
    if await renew_if_needed(db, sess, now):
        set_session_cookie(response, secret)
    return Auth(user=user, token_hash=token_hash)


async def current_user(auth: Annotated[Auth, Depends(current_auth)]) -> AppUser:
    return auth.user


async def require_admin(user: Annotated[AppUser, Depends(current_user)]) -> AppUser:
    if user.role != Role.ADMIN:
        raise HTTPException(403, MSG_FORBIDDEN)
    return user


MSG_EDIT_REQUIRED = "Включите режим редактирования"
MSG_EDIT_BUSY = "Карту сейчас редактирует {}"


async def require_edit(user: Annotated[AppUser, Depends(require_admin)], db: DbDep) -> MapSnapshot:
    """Изменять карту можно только в своём сеансе редактирования (его можно отменить)."""
    edit = await db.scalar(select(MapSnapshot).where(MapSnapshot.kind == "edit"))
    if edit is None:
        raise HTTPException(409, MSG_EDIT_REQUIRED)
    if edit.user_id != user.id:
        name = await db.scalar(select(AppUser.full_name).where(AppUser.id == edit.user_id))
        raise HTTPException(409, MSG_EDIT_BUSY.format(name or "другой администратор"))
    return edit
