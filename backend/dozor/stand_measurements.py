"""Сопоставление действий стенда с серверными переходами доступности."""

import asyncio
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import case, func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, aliased

from dozor.models import AppUser, Event, StandAction

NODE_DIRECTIONS = {"node_down": "NODE_DOWN", "node_up": "NODE_UP"}
LINK_DIRECTIONS = {"link_down": "LINK_DOWN", "link_up": "LINK_UP"}


def duration_seconds(at: datetime, detected_at: datetime | None) -> float | None:
    if detected_at is None:
        return None
    delta = detected_at - at
    seconds = Decimal(delta.days * 86400 + delta.seconds) + Decimal(delta.microseconds).scaleb(-6)
    return float(seconds.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


class StandMeasurements:
    def __init__(self) -> None:
        self.writer = asyncio.Lock()
        self.pending: set[int] = set()
        self.pending_links: set[int] = set()

    async def reconcile(
        self, db: AsyncSession, node_id: int | None = None, *, link_id: int | None = None
    ) -> list[tuple[StandAction, str | None]]:
        """Заполнить пропуски в транзакции вызывающего кода под блокировкой writer."""
        updated = []
        if link_id is None:
            updated.extend(
                await self._reconcile(
                    db, StandAction.node_id, NODE_DIRECTIONS, self.pending, node_id
                )
            )
        if node_id is None:
            updated.extend(
                await self._reconcile(
                    db, StandAction.link_id, LINK_DIRECTIONS, self.pending_links, link_id
                )
            )
        return updated

    @staticmethod
    async def _reconcile(
        db: AsyncSession,
        target: InstrumentedAttribute[int | None],
        directions: dict[str, str],
        pending: set[int],
        target_id: int | None,
    ) -> list[tuple[StandAction, str | None]]:
        if target_id is not None and target_id in pending:
            return []
        following = aliased(StandAction)
        next_at = (
            select(func.min(following.at))
            .where(
                getattr(following, target.key) == target,
                following.ok.is_(True),
                following.action.in_(directions),
                tuple_(following.at, following.id) > tuple_(StandAction.at, StandAction.id),
            )
            .correlate(StandAction)
            .scalar_subquery()
        )
        detected_at = (
            select(Event.occurred_at)
            .where(
                getattr(Event, target.key) == target,
                Event.type == case(directions, value=StandAction.action),
                Event.occurred_at >= StandAction.at,
                or_(next_at.is_(None), Event.occurred_at < next_at),
            )
            .order_by(Event.occurred_at, Event.id)
            .limit(1)
            .correlate(StandAction)
            .scalar_subquery()
        )
        query = (
            select(StandAction, AppUser.full_name, detected_at)
            .outerjoin(AppUser, AppUser.id == StandAction.user_id)
            .where(
                target.is_not(None),
                StandAction.ok.is_(True),
                StandAction.action.in_(directions),
                StandAction.detected_at.is_(None),
            )
            .order_by(StandAction.at, StandAction.id)
        )
        if target_id is not None:
            query = query.where(target == target_id)
        elif pending:
            query = query.where(target.not_in(pending))
        updated = []
        for row, name, detected in await db.execute(query):
            if detected is not None:
                row.detected_at = detected
                updated.append((row, name))
        return updated
