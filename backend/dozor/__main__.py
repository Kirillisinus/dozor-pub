"""Точка входа: python -m dozor."""

import logging
import sys

import uvicorn

from dozor.config import Settings
from dozor.main import configure_logging, create_app

logger = logging.getLogger("dozor")


def main() -> None:
    configure_logging()
    try:
        settings = Settings.from_env()
    except RuntimeError as exc:
        logger.error("%s", exc)
        sys.exit(1)
    # timeout_graceful_shutdown: открытые потоки событий не задерживают остановку (005, R-10)
    uvicorn.run(
        create_app(),
        host=settings.host,
        port=settings.port,
        log_config=None,
        timeout_graceful_shutdown=3,
    )


main()
