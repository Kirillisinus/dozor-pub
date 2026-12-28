"""Операции с привязками диалогов ВКонтакте."""

import asyncio
from datetime import UTC, datetime, timedelta
from enum import Enum, auto
from hashlib import sha256
from secrets import token_urlsafe

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from dozor.bus import EventBus
from dozor.models import VkBinding

CODE_LIFETIME = timedelta(minutes=10)


class AlreadyBound(Exception):
    """В профиле уже есть активный диалог."""


class ActivationFailure(Enum):
    INVALID = auto()
    OCCUPIED = auto()


def _digest(code: str) -> str:
    return sha256(code.encode()).hexdigest()


class VkBindings:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], bus: EventBus):
        self._sessions = sessions
        self._bus = bus
        self.delivery_lock = asyncio.Lock()

    async def get(self, user_id: int) -> VkBinding | None:
        async with self._sessions() as session:
            return await session.scalar(select(VkBinding).where(VkBinding.user_id == user_id))

    async def active_recipients(self) -> list[tuple[int, int]]:
        async with self._sessions() as session:
            rows = await session.execute(
                select(VkBinding.id, VkBinding.peer_id)
                .where(VkBinding.peer_id.is_not(None))
                .order_by(VkBinding.id)
            )
            return [(binding_id, peer_id) for binding_id, peer_id in rows if peer_id is not None]

    async def issue(self, user_id: int) -> tuple[str, datetime]:
        async with self.delivery_lock:
            async with self._sessions.begin() as session:
                row = await session.scalar(select(VkBinding).where(VkBinding.user_id == user_id))
                if row is None:
                    row = VkBinding(user_id=user_id)
                    session.add(row)
                elif row.peer_id is not None:
                    raise AlreadyBound
                code = token_urlsafe(16)
                now = datetime.now(UTC)
                expires_at = now + CODE_LIFETIME
                row.code_digest = _digest(code)
                row.code_issued_at = now
                row.code_expires_at = expires_at
            self._publish_change(user_id)
        return code, expires_at

    async def activate(self, code: str, peer_id: int) -> int | ActivationFailure:
        if not code.isascii():
            return ActivationFailure.INVALID
        async with self.delivery_lock:
            async with self._sessions.begin() as session:
                row = await session.scalar(
                    select(VkBinding).where(VkBinding.code_digest == _digest(code))
                )
                now = datetime.now(UTC)
                if row is None or row.code_expires_at is None or row.code_expires_at <= now:
                    return ActivationFailure.INVALID
                occupied = await session.scalar(
                    select(VkBinding.id).where(VkBinding.peer_id == peer_id)
                )
                if occupied is not None:
                    return ActivationFailure.OCCUPIED
                row.peer_id = peer_id
                row.bound_at = now
                row.code_digest = row.code_issued_at = row.code_expires_at = None
                binding_id, user_id = row.id, row.user_id
            self._publish_change(user_id)
        return binding_id

    async def is_current(self, binding_id: int, peer_id: int) -> bool:
        async with self._sessions() as session:
            current_id = await session.scalar(
                select(VkBinding.id).where(VkBinding.id == binding_id, VkBinding.peer_id == peer_id)
            )
        return current_id is not None

    async def delete(self, user_id: int) -> None:
        async with self.delivery_lock:
            async with self._sessions.begin() as session:
                binding_id = await session.scalar(
                    delete(VkBinding).where(VkBinding.user_id == user_id).returning(VkBinding.id)
                )
            if binding_id is not None:
                self._publish_change(user_id)

    def _publish_change(self, user_id: int) -> None:
        self._bus.publish({"type": "vk_profile_changed", "data": {}, "only_user_id": user_id})
