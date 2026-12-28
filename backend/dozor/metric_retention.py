"""Очистка минутных и других показателей по общему сроку хранения."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from dozor.models import Metric


async def purge_metrics(db: AsyncSession, now: datetime) -> None:
    cutoff = now.astimezone(UTC) - timedelta(days=7)
    await db.execute(delete(Metric).where(Metric.ts < cutoff))
