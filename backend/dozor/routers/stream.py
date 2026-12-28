"""Маршрут потока событий: GET /api/stream (SSE)."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from dozor.auth import COOKIE_NAME
from dozor.codes import Role
from dozor.deps import MSG_UNAUTHORIZED, current_auth
from dozor.stream import sse_events

router = APIRouter(prefix="/api")


async def stream_user(request: Request, response: Response) -> tuple[Role, int]:
    """Роль и ID вошедшего; сеанс БД закрывается до начала потока."""
    if not request.cookies.get(COOKIE_NAME):
        raise HTTPException(401, MSG_UNAUTHORIZED)  # без обращения к БД
    async with request.app.state.session_factory() as db:
        auth = await current_auth(request, response, db)
        return auth.user.role, auth.user.id


@router.get("/stream")
async def stream(request: Request, user: Annotated[tuple[Role, int], Depends(stream_user)]):
    monitor = request.app.state.icmp
    role, user_id = user
    return StreamingResponse(
        sse_events(
            monitor.bus, role, lambda: monitor.ready() if monitor.available else None, user_id
        ),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
