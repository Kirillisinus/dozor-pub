"""Приложение FastAPI: создание, запуск и остановка."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from httpx import AsyncBaseTransport
from sqlalchemy.exc import InterfaceError, OperationalError, ProgrammingError

from dozor.bus import EventBus
from dozor.config import Settings
from dozor.db import create_engine, create_session_factory
from dozor.errors import FieldError
from dozor.icmp_monitor import IcmpMonitor
from dozor.icmp_poll import poll_nodes
from dozor.routers import (
    auth,
    events,
    health,
    levels,
    links,
    map,
    maps,
    nodes,
    profile,
    rooms,
    settings,
    stand,
    state,
    stream,
    users,
)
from dozor.seed import SeedError, seed
from dozor.snmp_community import SnmpCommunityStore
from dozor.snmp_monitor import poll_nodes_snmp
from dozor.snmp_traps import TrapAdmission, handle_trap
from dozor.stand_control import StandControl
from dozor.tasks import (
    clean_metric_history,
    close_icmp_minutes,
    listen_snmp_traps,
    start_background_tasks,
    stop_background_tasks,
)
from dozor.throttle import LoginThrottle
from dozor.vk_bindings import VkBindings
from dozor.vk_client import VkClient
from dozor.vk_notifications import VkNotifications, run_vk_task

logger = logging.getLogger(__name__)

# Внутренний технический интервал, не параметр мониторинга (II.8 касается параметров опроса
# в таблице setting).
DB_RETRY_DELAY_S = 3


async def _seed_with_retry(app: FastAPI) -> None:
    """Начальные данные; повтор только пока БД недоступна."""
    while True:
        try:
            await seed(app.state.session_factory, app.state.settings)
            return
        except (OSError, OperationalError, InterfaceError):
            logger.warning("БД недоступна, повтор через %s с", DB_RETRY_DELAY_S)
            await asyncio.sleep(DB_RETRY_DELAY_S)
        except ProgrammingError:
            logger.error("Структура БД не создана: миграции не применены (bash scripts/app-up.sh)")
            raise
        except SeedError as exc:
            logger.error("%s", exc)
            raise


MSG_BAD_REQUEST = "Неверные данные запроса"
VALUE_ERROR_PREFIX = "Value error, "


async def _validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """422 с русским текстом первой ошибки; без собственного текста — общее сообщение (R-10)."""
    errors = exc.errors()
    msg = MSG_BAD_REQUEST
    content: dict[str, str] = {}
    if errors and errors[0].get("type") == "value_error":
        text = str(errors[0].get("msg", ""))
        msg = text.removeprefix(VALUE_ERROR_PREFIX) or MSG_BAD_REQUEST
    if errors:
        loc = errors[0].get("loc", ())
        if len(loc) > 1 and loc[0] == "body" and isinstance(loc[-1], str):
            content["field"] = loc[-1]
    content["detail"] = msg
    return JSONResponse(status_code=422, content=content)


async def _field_error_handler(request: Request, exc: FieldError) -> JSONResponse:
    """Ошибка поля формы: detail + field (R-15)."""
    return JSONResponse(status_code=exc.status, content={"detail": exc.message, "field": exc.field})


def configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = Settings.from_env()
    async with AsyncExitStack() as stack:
        app.state.snmp_communities = SnmpCommunityStore()
        engine = create_engine(settings)
        stack.push_async_callback(engine.dispose)
        app.state.settings = settings
        app.state.engine = engine
        app.state.session_factory = create_session_factory(engine)
        app.state.bus = EventBus()
        app.state.icmp = IcmpMonitor(app.state.session_factory, app.state.bus)
        app.state.throttle = LoginThrottle()
        if settings.stand_control:
            app.state.stand_control = StandControl(
                app.state.session_factory, app.state.bus, app.state.icmp.measurements
            )
            await app.state.stand_control.check_startup()
        await _seed_with_retry(app)
        await app.state.icmp.initialize()

        vk_config, config_error = settings.vk_configuration()
        vk_client = VkClient(vk_config, app.state.vk_transport) if vk_config is not None else None
        if vk_client is not None:
            stack.push_async_callback(vk_client.aclose)
        bindings = VkBindings(app.state.session_factory, app.state.bus)
        vk = VkNotifications(vk_client, bindings, config_error, app.state.bus)
        app.state.vk = vk
        vk_tasks = []
        if vk_client is not None:
            app.state.icmp.vk_event_sink = vk.enqueue_events
            vk_tasks.append(
                ("Подготовка уведомлений ВКонтакте", lambda: run_vk_task(vk.run_events))
            )
            vk_tasks.append(("Отправка ВКонтакте", lambda: run_vk_task(vk.run_sender)))
            vk_tasks.append(("Приём кодов ВКонтакте", lambda: run_vk_task(vk.run_receiver)))

        trap_admission = TrapAdmission(app.state.icmp.published_node_at, app.state.snmp_communities)
        tasks = start_background_tasks(
            ("Закрытие минут ICMP", lambda: close_icmp_minutes(app.state.icmp)),
            ("Очистка истории метрик", lambda: clean_metric_history(app.state.session_factory)),
            ("ICMP", lambda: poll_nodes(app.state.icmp)),
            (
                "SNMP",
                lambda: poll_nodes_snmp(
                    app.state.icmp, app.state.snmp_communities, stand=settings.stand_control
                ),
            ),
            (
                "SNMP-трапы UDP 10.10.0.254:162",
                lambda: listen_snmp_traps(
                    trap_admission,
                    lambda trap: handle_trap(app.state.icmp, trap),
                ),
            ),
            *vk_tasks,
        )
        stack.push_async_callback(stop_background_tasks, tasks)
        yield


def create_app(*, vk_transport: AsyncBaseTransport | None = None) -> FastAPI:
    app = FastAPI(title="dozor", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.add_exception_handler(RequestValidationError, _validation_error_handler)
    app.add_exception_handler(FieldError, _field_error_handler)
    app.state.stand_control = None  # создаётся в lifespan при DOZOR_STAND_CONTROL=1
    app.state.vk_transport = vk_transport
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(profile.router)
    app.include_router(users.router)
    app.include_router(map.router)
    app.include_router(levels.router)
    app.include_router(nodes.router)
    app.include_router(nodes.monitoring_router)
    app.include_router(links.router)
    app.include_router(rooms.router)
    app.include_router(maps.router)
    app.include_router(stand.router)
    app.include_router(stream.router)
    app.include_router(state.router)
    app.include_router(events.router)
    app.include_router(settings.router)
    return app
