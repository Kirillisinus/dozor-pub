"""Сеансы и cookie. Описание — specs/002-users-roles-auth/research.md (R-01, R-02, R-04)."""

import hashlib
import secrets
from datetime import datetime, timedelta

from fastapi import Response
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from dozor.models import AppUser, Session

COOKIE_NAME = "dozor_session"
SESSION_TTL = timedelta(hours=12)
RENEW_AFTER = timedelta(minutes=5)
COOKIE_MAX_AGE = 43200


def hash_token(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def new_token() -> tuple[str, str]:
    """Секрет для cookie и его хэш для БД."""
    secret = secrets.token_urlsafe(32)
    return secret, hash_token(secret)


def set_session_cookie(response: Response, secret: str) -> None:
    response.set_cookie(
        COOKIE_NAME,
        secret,
        max_age=COOKIE_MAX_AGE,
        path="/",
        httponly=True,
        samesite="strict",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE_NAME, path="/", httponly=True, samesite="strict")


async def create_session(db: AsyncSession, user_id: int, now: datetime) -> str:
    """Удаляет истёкшие сеансы, создаёт новый, возвращает секрет для cookie."""
    secret, token_hash = new_token()
    await db.execute(delete(Session).where(Session.expires_at < now))
    db.add(Session(token_hash=token_hash, user_id=user_id, expires_at=now + SESSION_TTL))
    await db.commit()
    return secret


async def load_session(db: AsyncSession, token_hash: str) -> tuple[Session, AppUser] | None:
    row = (
        await db.execute(
            select(Session, AppUser)
            .join(AppUser, AppUser.id == Session.user_id)
            .where(Session.token_hash == token_hash)
        )
    ).first()
    return None if row is None else (row[0], row[1])


async def renew_if_needed(db: AsyncSession, sess: Session, now: datetime) -> bool:
    """Продлевает сеанс, если с прошлой записи прошло не меньше RENEW_AFTER."""
    if now + SESSION_TTL - sess.expires_at < RENEW_AFTER:
        return False
    await db.execute(
        update(Session)
        .where(Session.token_hash == sess.token_hash)
        .values(expires_at=now + SESSION_TTL)
    )
    await db.commit()
    return True


async def delete_session(db: AsyncSession, token_hash: str) -> None:
    await db.execute(delete(Session).where(Session.token_hash == token_hash))


async def delete_user_sessions(
    db: AsyncSession, user_id: int, keep_token_hash: str | None = None
) -> None:
    """Без commit: вызывающий сохраняет вместе со своими изменениями."""
    stmt = delete(Session).where(Session.user_id == user_id)
    if keep_token_hash is not None:
        stmt = stmt.where(Session.token_hash != keep_token_hash)
    await db.execute(stmt)
