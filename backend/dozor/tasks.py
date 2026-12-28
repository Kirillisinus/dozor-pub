"""Фоновые задачи процесса с перезапуском при ошибке."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from dozor.icmp_minutes import minute_start
from dozor.icmp_monitor import IcmpMonitor
from dozor.metric_retention import purge_metrics
from dozor.snmp_traps import AcceptedTrap, SnmpTrapProtocol, TrapAdmission

logger = logging.getLogger(__name__)

# Внутренний технический интервал, не параметр мониторинга
# (II.8 касается параметров опроса в таблице setting).
RESTART_DELAY_S = 5
SNMP_TRAP_ADDRESS = ("10.10.0.254", 162)

# Пуст в каркасе; следующие функции добавляют сюда опрос и др.
BACKGROUND_TASKS: list[tuple[str, Callable[[], Awaitable[None]]]] = []


async def close_icmp_minutes(monitor: IcmpMonitor) -> None:
    while True:
        now = datetime.now(UTC)
        await monitor.close_minutes(now)
        next_minute = minute_start(now) + timedelta(minutes=1)
        await asyncio.sleep(max(0, (next_minute - datetime.now(UTC)).total_seconds()))


async def clean_metric_history(sessions: async_sessionmaker[AsyncSession]) -> None:
    loop = asyncio.get_running_loop()
    while True:
        next_cleanup = loop.time() + timedelta(days=1).total_seconds()
        async with sessions.begin() as db:
            await purge_metrics(db, datetime.now(UTC))
        await asyncio.sleep(max(0, next_cleanup - loop.time()))


async def listen_snmp_traps(
    admission: TrapAdmission, on_trap: Callable[[AcceptedTrap], Awaitable[None] | None]
) -> None:
    loop = asyncio.get_running_loop()
    handlers: set[asyncio.Future[None]] = set()

    def dispatch(trap: AcceptedTrap) -> None:
        work = on_trap(trap)
        if work is not None:
            task = asyncio.ensure_future(work)
            handlers.add(task)
            task.add_done_callback(handlers.discard)

    transport, protocol = await loop.create_datagram_endpoint(
        lambda: SnmpTrapProtocol(admission, dispatch), local_addr=SNMP_TRAP_ADDRESS
    )
    try:
        await protocol.closed
    finally:
        transport.close()
        for task in handlers:
            task.cancel()
        await asyncio.gather(*handlers, return_exceptions=True)


async def supervise(name: str, factory: Callable[[], Awaitable[None]]) -> None:
    while True:
        try:
            await factory()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception(
                "Ошибка фоновой задачи %s, перезапуск через %s с", name, RESTART_DELAY_S
            )
            await asyncio.sleep(RESTART_DELAY_S)


def start_background_tasks(
    *extra: tuple[str, Callable[[], Awaitable[None]]],
) -> list[asyncio.Task]:
    return [
        asyncio.create_task(supervise(name, factory), name=name)
        for name, factory in [*BACKGROUND_TASKS, *extra]
    ]


async def stop_background_tasks(tasks: list[asyncio.Task]) -> None:
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
