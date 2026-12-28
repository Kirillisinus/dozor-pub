"""Приёмочная проверка перезапуска отправителя ВКонтакте."""

import argparse
import asyncio

import httpx
import uvicorn

from dozor.config import Settings
from dozor.main import configure_logging, create_app
from dozor.vk_client import LONG_POLL_WAIT_S

CRASH_MARKER = "DOZOR_VK_CHECK_WORKER_CRASH"
POLL_URL = "https://vk-check.invalid/poll"


class WorkerRestartMock:
    def __init__(self) -> None:
        self.fail_next_send = True

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.host == "api.vk.com":
            if request.url.path == "/method/groups.getLongPollServer":
                return httpx.Response(
                    200,
                    json={"response": {"server": POLL_URL, "key": "mock", "ts": "1"}},
                )
            if request.url.path == "/method/messages.send":
                if self.fail_next_send:
                    self.fail_next_send = False
                    raise RuntimeError(CRASH_MARKER)
                return httpx.Response(200, json={"response": 1})
        if request.method == "GET" and request.url.copy_with(query=None) == httpx.URL(POLL_URL):
            await asyncio.sleep(LONG_POLL_WAIT_S)
            return httpx.Response(200, json={"ts": "1", "updates": []})
        return httpx.Response(404)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("worker-restart",))
    parser.parse_args()

    configure_logging()
    settings = Settings.from_env()
    if settings.vk_configuration()[0] is None:
        parser.error("Для запуска проверьте параметры ВКонтакте в окружении приложения.")
    uvicorn.run(
        create_app(vk_transport=httpx.MockTransport(WorkerRestartMock())),
        host=settings.host,
        port=settings.port,
        log_config=None,
        timeout_graceful_shutdown=3,
    )


if __name__ == "__main__":
    main()
