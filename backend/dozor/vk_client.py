"""HTTPS-клиент API ВКонтакте и Bots Long Poll."""

import logging
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx

from dozor.config import VkConfig

API_URL = "https://api.vk.com/method/"
API_VERSION = "5.199"
API_TIMEOUT_S = 10.0
LONG_POLL_WAIT_S = 25
LONG_POLL_TIMEOUT = httpx.Timeout(API_TIMEOUT_S, read=35.0)
logger = logging.getLogger(__name__)

_vk_request = ContextVar("vk_request", default=False)


def _show_transport_log(record: logging.LogRecord) -> bool:
    return not _vk_request.get()


# Фильтр нужен на каждом логере, который создаёт записи HTTPX и HTTPCore.
for _name in (
    "httpx",
    "httpcore",
    "httpcore.connection",
    "httpcore.http11",
    "httpcore.http2",
    "httpcore.proxy",
    "httpcore.socks",
):
    logging.getLogger(_name).addFilter(_show_transport_log)


class VkError(Exception):
    def __init__(self, reason: str, *, code: int | None = None, http_status: int | None = None):
        super().__init__(reason)
        self.reason = reason
        self.code = code
        self.http_status = http_status

    @property
    def log_code(self) -> int | None:
        return self.code if self.code is not None else self.http_status


@dataclass(frozen=True)
class LongPollServer:
    server: httpx.URL = field(repr=False)
    key: str = field(repr=False)
    ts: str


@dataclass(frozen=True)
class LongPollBatch:
    ts: str | None = None
    failed: int | None = None
    updates: tuple[object, ...] = field(default=(), repr=False)


def _cursor(value: object) -> str | None:
    if (isinstance(value, str) and value) or type(value) is int:
        return str(value)
    return None


def _https_url(value: object) -> httpx.URL | None:
    if not isinstance(value, str):
        return None
    try:
        url = httpx.URL(value)
    except httpx.InvalidURL:
        return None
    if url.scheme == "https" and url.host and not url.userinfo:
        return url
    return None


class VkClient:
    def __init__(self, config: VkConfig, transport: httpx.AsyncBaseTransport | None = None):
        self._config = config
        self._http = httpx.AsyncClient(transport=transport, timeout=API_TIMEOUT_S)

    @property
    def group_id(self) -> int:
        return self._config.group_id

    @property
    def dialog_url(self) -> str:
        return f"https://vk.me/club{self.group_id}"

    async def aclose(self) -> None:
        await self._http.aclose()

    async def get_long_poll_server(self) -> LongPollServer:
        operation = "groups.getLongPollServer"
        started_at = datetime.now(UTC)
        try:
            data = await self._call_api(operation, {"group_id": self._config.group_id})
            if isinstance(data, dict):
                server = _https_url(data.get("server"))
                key, ts = data.get("key"), _cursor(data.get("ts"))
                if server is not None and isinstance(key, str) and key and ts is not None:
                    return LongPollServer(server, key, ts)
            raise VkError("ВКонтакте вернул некорректные параметры Long Poll.")
        except VkError as error:
            self._log_receive_error(operation, started_at, error)
            raise

    async def poll(self, server: LongPollServer, ts: str) -> LongPollBatch:
        operation = "Long Poll"
        started_at = datetime.now(UTC)
        try:
            data = await self._request_json(
                "GET",
                server.server,
                params={"act": "a_check", "key": server.key, "ts": ts, "wait": LONG_POLL_WAIT_S},
                timeout=LONG_POLL_TIMEOUT,
            )
            failed = data.get("failed")
            cursor = _cursor(data.get("ts"))
            updates = data.get("updates")
            if "failed" not in data and cursor is not None and isinstance(updates, list):
                return LongPollBatch(ts=cursor, updates=tuple(updates))
            if type(failed) is int:
                if failed == 1 and cursor is not None:
                    return LongPollBatch(ts=cursor, failed=failed)
                if failed in (2, 3):
                    return LongPollBatch(failed=failed)
            raise VkError("ВКонтакте вернул некорректный ответ Long Poll.")
        except VkError as error:
            self._log_receive_error(operation, started_at, error)
            raise

    async def send_message(self, peer_id: int, text: str, random_id: int) -> None:
        result = await self._call_api(
            "messages.send", {"peer_id": peer_id, "message": text, "random_id": random_id}
        )
        if type(result) is not int:
            raise VkError("ВКонтакте вернул некорректный результат отправки.")

    @staticmethod
    def _log_receive_error(operation: str, started_at: datetime, error: VkError) -> None:
        logger.warning(
            "ВКонтакте: время=%s операция=%s результат=ошибка код=%s причина=%s",
            started_at.isoformat(),
            operation,
            error.log_code,
            error.reason,
        )

    async def _call_api(self, method: str, data: dict[str, int | str]) -> Any:
        result = await self._request_json(
            "POST",
            f"{API_URL}{method}",
            data={**data, "access_token": self._config.token, "v": API_VERSION},
        )
        if "error" in result:
            payload = result["error"]
            code = payload.get("error_code") if isinstance(payload, dict) else None
            raise VkError("API ВКонтакте вернул ошибку.", code=code if type(code) is int else None)
        if "response" not in result:
            raise VkError("ВКонтакте вернул некорректный ответ API.")
        return result["response"]

    async def _request_json(self, method: str, url: str | httpx.URL, **kwargs) -> dict[str, Any]:
        context = _vk_request.set(True)
        try:
            response = await self._http.request(method, url, **kwargs)
        except httpx.TimeoutException:
            error = VkError("ВКонтакте не ответил вовремя.")
        except httpx.RequestError:
            error = VkError("Не удалось связаться с ВКонтакте.")
        else:
            if not response.is_success:
                raise VkError(
                    "Сервер ВКонтакте вернул ошибку HTTP.", http_status=response.status_code
                )
            try:
                payload = response.json()
            except ValueError:
                payload = None
            if not isinstance(payload, dict):
                raise VkError("ВКонтакте вернул некорректный ответ.")
            return payload
        finally:
            _vk_request.reset(context)
        raise error
