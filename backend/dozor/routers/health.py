"""Проверка работоспособности приложения и БД."""

import asyncio
import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api")

# Внутренний технический предел ответа, не параметр мониторинга (II.8 касается параметров
# опроса в таблице setting). Охватывает и подключение, и запрос.
HEALTH_DB_TIMEOUT_S = 2


async def _ping(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))


@router.get("/health")
async def health(request: Request) -> JSONResponse:
    try:
        await asyncio.wait_for(_ping(request.app.state.engine), timeout=HEALTH_DB_TIMEOUT_S)
    except Exception as exc:
        logger.warning("БД недоступна: %s", exc)
        return JSONResponse(status_code=503, content={"status": "error", "db": "unavailable"})
    return JSONResponse(content={"status": "ok", "db": "ok"})
