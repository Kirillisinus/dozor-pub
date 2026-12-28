"""Вход, выход, текущий пользователь. Контракт — specs/002-users-roles-auth/contracts/http.md."""

import asyncio
import time
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import func, select, update

from dozor.auth import (
    clear_session_cookie,
    create_session,
    delete_session,
    delete_user_sessions,
    set_session_cookie,
)
from dozor.deps import Auth, DbDep, current_auth, current_user
from dozor.models import AppUser
from dozor.schemas import PASSWORD_MAX, LoginIn, MeOut, PasswordChangeIn, me_out
from dozor.security import hash_password, verify_password

router = APIRouter(prefix="/api/auth")

MSG_BAD_CREDENTIALS = "Неверный логин или пароль"
MSG_BAD_CURRENT = "Текущий пароль неверен"


@router.post("/login")
async def login(body: LoginIn, request: Request, response: Response, db: DbDep) -> MeOut:
    throttle = request.app.state.throttle
    n = throttle.remaining(body.login, time.monotonic())
    if n > 0:
        raise HTTPException(
            429,
            f"Слишком много неудачных попыток. Повторите через {n} с",
            headers={"Retry-After": str(n)},
        )
    user = (
        await db.execute(select(AppUser).where(func.lower(AppUser.login) == body.login))
    ).scalar_one_or_none()
    ok = False
    if user is not None and user.is_active and len(body.password) <= PASSWORD_MAX:
        ok = await asyncio.to_thread(verify_password, user.password_hash, body.password)
    if not ok or user is None:
        throttle.failure(body.login, time.monotonic())
        raise HTTPException(401, MSG_BAD_CREDENTIALS)
    throttle.reset(body.login)
    secret = await create_session(db, user.id, datetime.now(UTC))
    set_session_cookie(response, secret)
    return me_out(user)


@router.post("/logout", status_code=204)
async def logout(response: Response, db: DbDep, auth: Annotated[Auth, Depends(current_auth)]):
    await delete_session(db, auth.token_hash)
    await db.commit()
    clear_session_cookie(response)


@router.get("/me")
async def me(user: Annotated[AppUser, Depends(current_user)]) -> MeOut:
    return me_out(user)


@router.post("/password", status_code=204)
async def change_password(
    body: PasswordChangeIn, db: DbDep, auth: Annotated[Auth, Depends(current_auth)]
):
    user = auth.user
    if not await asyncio.to_thread(verify_password, user.password_hash, body.current_password):
        raise HTTPException(400, MSG_BAD_CURRENT)
    new_hash = await asyncio.to_thread(hash_password, body.new_password)
    await db.execute(update(AppUser).where(AppUser.id == user.id).values(password_hash=new_hash))
    await delete_user_sessions(db, user.id, keep_token_hash=auth.token_hash)
    await db.commit()
