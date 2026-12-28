"""Управление привязкой ВКонтакте для текущего пользователя."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.routing import APIRoute
from starlette.exceptions import HTTPException as StarletteHTTPException

from dozor.deps import current_user
from dozor.models import AppUser
from dozor.vk_bindings import AlreadyBound
from dozor.vk_notifications import VkNotifications


class ProfileRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        handler = super().get_route_handler()

        async def no_store(request: Request) -> Response:
            try:
                response = await handler(request)
            except StarletteHTTPException as error:
                error.headers = {**(error.headers or {}), "Cache-Control": "no-store"}
                raise
            response.headers["Cache-Control"] = "no-store"
            return response

        return no_store


router = APIRouter(prefix="/api/profile/vk", route_class=ProfileRoute)
User = Annotated[AppUser, Depends(current_user)]
ALREADY_BOUND = "Диалог уже подключён. Чтобы подключить другой, отвяжите текущий."


def get_vk(request: Request) -> VkNotifications:
    return request.app.state.vk


Vk = Annotated[VkNotifications, Depends(get_vk)]


@router.get("")
async def vk_profile(user: User, vk: Vk) -> dict:
    row = await vk.bindings.get(user.id)
    binding_status = "unbound"
    expires_at = None
    delivery_error = None
    if row is not None:
        if row.peer_id is not None:
            binding_status = "bound"
            if row.delivery_error_reason is not None and row.delivery_error_at is not None:
                delivery_error = {
                    "code": row.delivery_error_code,
                    "reason": row.delivery_error_reason,
                    "at": row.delivery_error_at.astimezone(UTC),
                }
        elif row.code_expires_at is not None and row.code_expires_at > datetime.now(UTC):
            binding_status = "pending"
            expires_at = row.code_expires_at.astimezone(UTC)
    channel_error = vk.channel_error
    return {
        "binding_status": binding_status,
        "code_expires_at": expires_at,
        "channel_available": channel_error is None,
        "channel_error": channel_error,
        "delivery_error": delivery_error,
    }


@router.post("/code", status_code=201)
async def issue_vk_code(user: User, vk: Vk) -> dict:
    if vk.client is None or vk.receive_error is not None:
        row = await vk.bindings.get(user.id)
        if row is not None and row.peer_id is not None:
            raise HTTPException(409, ALREADY_BOUND)
        raise HTTPException(503, vk.config_error or vk.receive_error or "Приём кодов недоступен.")
    try:
        code, expires_at = await vk.bindings.issue(user.id)
    except AlreadyBound:
        raise HTTPException(409, ALREADY_BOUND) from None
    return {"code": code, "expires_at": expires_at, "dialog_url": vk.client.dialog_url}


@router.post("/test", status_code=202)
async def test_vk_delivery(user: User, vk: Vk) -> dict:
    row = await vk.bindings.get(user.id)
    if row is None or row.peer_id is None:
        raise HTTPException(409, "Сначала подключите диалог ВКонтакте.")
    if vk.client is None:
        raise HTTPException(503, vk.config_error or "ВКонтакте недоступен.")
    vk.enqueue("test", row.peer_id, "Тестовое сообщение от «Дозора».", binding_id=row.id)
    return {"status": "queued"}


@router.delete("", status_code=204)
async def delete_vk_binding(user: User, vk: Vk) -> None:
    await vk.bindings.delete(user.id)
