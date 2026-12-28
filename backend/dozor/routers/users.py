"""Управление учётными записями (только администратор). Контракт — contracts/http.md."""

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from dozor.auth import delete_user_sessions
from dozor.deps import DbDep, current_user, require_admin
from dozor.models import AppUser
from dozor.schemas import (
    ROLE_FROM_API,
    PasswordSetIn,
    UserCreateIn,
    UserOut,
    UserUpdateIn,
    user_out,
)
from dozor.security import hash_password

router = APIRouter(prefix="/api/users", dependencies=[Depends(require_admin)])

MSG_LOGIN_TAKEN = "Логин уже занят"
MSG_NOT_FOUND = "Учётная запись не найдена"
MSG_SELF_LOCK = "Нельзя заблокировать себя или снять с себя роль администратора"
MSG_SELF_PASSWORD = "Свой пароль меняется в профиле"


@router.get("")
async def list_users(db: DbDep) -> list[UserOut]:
    rows = (await db.execute(select(AppUser).order_by(AppUser.login))).scalars().all()
    return [user_out(u) for u in rows]


@router.post("", status_code=201)
async def create_user(body: UserCreateIn, db: DbDep) -> UserOut:
    taken = (
        await db.execute(select(AppUser.id).where(func.lower(AppUser.login) == body.login))
    ).first()
    if taken is not None:
        raise HTTPException(409, MSG_LOGIN_TAKEN)
    password_hash = await asyncio.to_thread(hash_password, body.password)
    user = AppUser(
        login=body.login,
        password_hash=password_hash,
        full_name=body.full_name,
        role=ROLE_FROM_API[body.role],
        is_active=True,
    )
    db.add(user)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, MSG_LOGIN_TAKEN) from None
    return user_out(user)


@router.patch("/{user_id}")
async def update_user(
    user_id: int,
    body: UserUpdateIn,
    db: DbDep,
    admin: Annotated[AppUser, Depends(current_user)],
) -> UserOut:
    user = await db.get(AppUser, user_id)
    if user is None:
        raise HTTPException(404, MSG_NOT_FOUND)
    if user_id == admin.id and (body.is_active is False or body.role == "operator"):
        raise HTTPException(400, MSG_SELF_LOCK)
    if body.full_name is not None:
        user.full_name = body.full_name
    if body.role is not None:
        user.role = ROLE_FROM_API[body.role]
    if body.is_active is not None:
        user.is_active = body.is_active
        if not body.is_active:
            await delete_user_sessions(db, user_id)
    await db.commit()
    return user_out(user)


@router.post("/{user_id}/password", status_code=204)
async def set_password(
    user_id: int,
    body: PasswordSetIn,
    request: Request,
    db: DbDep,
    admin: Annotated[AppUser, Depends(current_user)],
):
    if user_id == admin.id:
        raise HTTPException(400, MSG_SELF_PASSWORD)
    user = await db.get(AppUser, user_id)
    if user is None:
        raise HTTPException(404, MSG_NOT_FOUND)
    user.password_hash = await asyncio.to_thread(hash_password, body.password)
    await delete_user_sessions(db, user_id)
    await db.commit()
    request.app.state.throttle.reset(user.login.lower())
