"""Синхронные запросы к ASGI-приложению без сети и запуска фоновых задач."""

import asyncio
from functools import partialmethod

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response


class AsgiClient:
    def __init__(self, app: FastAPI, *, raise_app_exceptions: bool = True):
        self.transport = ASGITransport(app=app, raise_app_exceptions=raise_app_exceptions)

    def request(self, method: str, path: str, **kwargs) -> Response:
        async def send() -> Response:
            async with AsyncClient(
                transport=self.transport, base_url="http://testserver"
            ) as client:
                return await client.request(method, path, **kwargs)

        return asyncio.run(send())

    get = partialmethod(request, "GET")
    post = partialmethod(request, "POST")
    put = partialmethod(request, "PUT")
    delete = partialmethod(request, "DELETE")
