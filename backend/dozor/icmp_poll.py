"""Независимые серии ICMP по монотонному расписанию."""

import asyncio
import logging
import math
from datetime import UTC, datetime

from icmplib import AsyncSocket, ICMPError, ICMPRequest, ICMPv4Socket, TimeoutExceeded
from icmplib.utils import unique_identifier
from pydantic import ValidationError

from dozor.icmp_monitor import MONITORING_NETWORK, IcmpMonitor, Target
from dozor.icmp_settings import read_icmp_settings
from dozor.icmp_types import IcmpConfig, IcmpProbe

logger = logging.getLogger(__name__)
MONITORING_SOURCE = "10.10.0.254"


async def probe_rtt(ip: str, timeout: float) -> float | None:
    # async_ping скрывает ошибки отправки и приёма вместе с тайм-аутами.
    request = ICMPRequest(destination=ip, id=unique_identifier(), sequence=0)
    with AsyncSocket(ICMPv4Socket(MONITORING_SOURCE)) as socket:
        socket.send(request)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while (remaining := deadline - loop.time()) > 0:
            try:
                reply = await socket.receive(request, remaining)
                reply.raise_for_status()
            except TimeoutExceeded:
                break
            except ICMPError:
                # Служебный пакет ICMP не завершает ожидание Echo Reply.
                continue
            return max(0, (reply.time - request.time) * 1000)
    return None


async def load_config(monitor: IcmpMonitor, previous: IcmpConfig | None) -> IcmpConfig:
    try:
        async with monitor.sessions() as db:
            return await read_icmp_settings(db)
    except ValidationError as exc:
        for error in exc.errors():
            field = ".".join(map(str, error["loc"])) or "poll_interval_s/retry_count/icmp_timeout_s"
            logger.warning("Недопустимая настройка ICMP %s: %s", field, error["msg"])
        if previous is None:
            raise
        return previous


async def _ordered_probe(
    monitor: IcmpMonitor, target: Target, config: IcmpConfig, *, urgent: bool = False
) -> bool:
    node_id = target.node_id
    before = monitor.probe_order.get(node_id)
    slot = asyncio.get_running_loop().create_future()
    monitor.probe_order[node_id] = slot

    def release(_=None):
        slot.set_result(None)
        if monitor.probe_order.get(node_id) is slot:
            del monitor.probe_order[node_id]

    try:
        started_at = datetime.now(UTC)
        rtt = await probe_rtt(str(target.ip_address), config.icmp_timeout_s)
        probe = IcmpProbe(
            node_id=node_id,
            ip_address=target.ip_address,
            finished_at=datetime.now(UTC),
            rtt_ms=rtt,
        )
        write = monitor.submit_probe(
            target, probe, config, started_at=started_at, urgent=urgent, before=before
        )
        try:
            return await asyncio.shield(write)
        except asyncio.CancelledError:
            await asyncio.gather(write, return_exceptions=True)
            raise
    finally:
        if before is not None and not before.done():
            before.add_done_callback(release)
        else:
            release()


async def probe_neighbor(monitor: IcmpMonitor, node_id: int) -> None:
    try:
        target = monitor.targets.get(node_id)
        if target is not None and target.ip_address in MONITORING_NETWORK:
            config = monitor.icmp_config or await load_config(monitor, None)
            if monitor.targets.get(node_id) is target:
                await _ordered_probe(monitor, target, config, urgent=True)
    except Exception:
        logger.exception("Ошибка внеочередной пробы ICMP узла %s", node_id)


async def poll_series(monitor: IcmpMonitor, target: Target, config: IcmpConfig) -> None:
    try:
        while monitor.targets.get(target.node_id) is target:
            if not await _ordered_probe(monitor, target, config):
                return
    except Exception:
        logger.exception("Ошибка опроса ICMP узла %s (%s)", target.node_id, target.ip_address)
    finally:
        await monitor.finish_series(target)


async def poll_nodes(monitor: IcmpMonitor) -> None:
    loop = asyncio.get_running_loop()
    tick = loop.time()
    config = None
    active: dict[int, asyncio.Task] = {}
    async with asyncio.TaskGroup() as group:
        while True:
            await asyncio.sleep(max(0, tick - loop.time()))
            config = await load_config(monitor, config)
            monitor.icmp_config = config
            targets = await monitor.targets_for_tick()
            active = {node_id: job for node_id, job in active.items() if not job.done()}
            started_at = datetime.now(UTC)
            for target in targets:
                # Маршрут стенда к этой подсети проходит через mon0.
                if target.ip_address in MONITORING_NETWORK and target.node_id not in active:
                    monitor.start_series(target, started_at)
                    active[target.node_id] = group.create_task(poll_series(monitor, target, config))
            period = config.poll_interval_s
            skipped = math.floor(max(0, loop.time() - tick) / period)
            tick += (skipped + 1) * period
