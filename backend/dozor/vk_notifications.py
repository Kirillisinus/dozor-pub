"""Очереди и отправитель уведомлений ВКонтакте."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from secrets import randbelow

from dozor.bus import EventBus
from dozor.vk_bindings import ActivationFailure, VkBindings
from dozor.vk_client import VkClient, VkError

SEND_INTERVAL_S = 1.0
RECEIVE_RETRY_S = 3.0
CHAT_PEER_ID_START = 2_000_000_000
MAX_RANDOM_ID = 2**31 - 1
MOSCOW_TZ = timezone(timedelta(hours=3), "МСК")
logger = logging.getLogger(__name__)

NETWORK_ALARM_TITLES = {
    "NODE_DOWN": "Отказ узла",
    "LINK_DOWN": "Обрыв линии",
}
PARAMETERS = {
    "utilization": ("загрузка", "%"),
    "rtt": ("время ответа", " мс"),
    "loss": ("потери", "%"),
}


@dataclass(frozen=True)
class VkNode:
    id: int
    name: str
    floor: str | None = None
    location: str | None = None


@dataclass(frozen=True)
class VkLinkEnd:
    node: VkNode
    port: str | None = None

    def label(self) -> str:
        return f"{self.node.name} ({self.port})" if self.port else self.node.name


@dataclass(frozen=True)
class VkNetworkEvent:
    event_id: int
    event_type: str
    node: VkNode
    detected_at: datetime
    occurred_at: datetime | None = None
    link_ends: tuple[VkLinkEnd, VkLinkEnd] | None = None
    parameter: str | None = None
    value: float | None = None


def format_network_event(event: VkNetworkEvent) -> str:
    node = event.node
    subject = node.name
    if event.link_ends:
        first, second = event.link_ends
        subject = f"{first.label()} — {second.label()}"
        node = second.node if not first.node.floor and second.node.floor else first.node
    lines = [f"{NETWORK_ALARM_TITLES[event.event_type]}: {subject}"]
    if event.parameter:
        label, unit = PARAMETERS.get(event.parameter, (event.parameter, ""))
        value = f" — {event.value:g}{unit}" if event.value is not None else ""
        lines.append(f"Параметр: {label}{value}")
    occurred_at = event.occurred_at
    detected_at = event.detected_at.astimezone(MOSCOW_TZ)
    lines.extend(
        (
            f"Этаж: {node.floor}" if node.floor else "Этаж не задан",
            f"Место установки: {node.location}" if node.location else "Место установки не задано",
            f"Время события: {occurred_at.astimezone(MOSCOW_TZ):%d.%m.%Y %H:%M:%S} МСК (UTC+3)"
            if occurred_at
            else "Точное время события неизвестно",
            f"Время обнаружения: {detected_at:%d.%m.%Y %H:%M:%S} МСК (UTC+3)",
            f"http://vkr-dozor.ru/map?node_id={node.id}",
        )
    )
    return "\n".join(lines)


def _link_ends(link: dict, nodes: dict[int, VkNode]) -> tuple[VkLinkEnd, VkLinkEnd]:
    return (
        VkLinkEnd(nodes[link["node_a_id"]], link.get("iface_a_name")),
        VkLinkEnd(nodes[link["node_b_id"]], link.get("iface_b_name")),
    )


def _incoming_code(update: object, group_id: int) -> tuple[int, str] | None:
    if not isinstance(update, dict) or update.get("type") != "message_new":
        return None
    sender_group = update.get("group_id")
    if type(sender_group) is not int or sender_group != group_id:
        return None
    event = update.get("object")
    message = event.get("message") if isinstance(event, dict) else None
    if not isinstance(message, dict):
        return None
    peer_id, from_id = message.get("peer_id"), message.get("from_id")
    if type(peer_id) is not int or not 0 < peer_id < CHAT_PEER_ID_START:
        return None
    if type(from_id) is not int or from_id != peer_id:
        return None
    out = message.get("out", 0)
    if type(out) is not int or out != 0:
        return None
    text = message.get("text")
    return (peer_id, text.strip()) if isinstance(text, str) else None


@dataclass
class VkMessage:
    kind: str
    peer_id: int = field(repr=False)
    text: str = field(repr=False)
    binding_id: int | None = field(repr=False)
    random_id: int
    attempts: int = 0


class VkNotifications:
    def __init__(
        self, client: VkClient | None, bindings: VkBindings, config_error: str | None, bus: EventBus
    ):
        self.client = client
        self.bindings = bindings
        self.config_error = config_error
        self.receive_error: str | None = None
        self.send_error: str | None = None
        self._bus = bus
        self.events: asyncio.Queue[VkNetworkEvent] = asyncio.Queue()
        self._pending_event: VkNetworkEvent | None = None
        self._outbox: asyncio.Queue[VkMessage] = asyncio.Queue()
        self._random_id = randbelow(MAX_RANDOM_ID)
        self._next_send_at = float("-inf")

    @property
    def channel_error(self) -> str | None:
        return self.config_error or self.receive_error or self.send_error

    def _set_receive_error(self, reason: str | None) -> None:
        previous = self.channel_error
        self.receive_error = reason
        if self.channel_error != previous:
            self._bus.publish({"type": "vk_channel_changed", "data": {}})

    async def run_receiver(self) -> None:
        client = self.client
        if client is None:
            return
        server = None
        cursor = None
        while True:
            try:
                if server is None:
                    server = await client.get_long_poll_server()
                    if cursor is None:
                        cursor = server.ts
                batch = await client.poll(server, cursor)
            except VkError as error:
                self._set_receive_error(error.reason)
                server = None
                await asyncio.sleep(RECEIVE_RETRY_S)
                continue
            if batch.ts is None:
                server = None
                if batch.failed == 3:
                    cursor = None
                continue
            cursor = batch.ts
            if batch.failed == 1:
                continue
            self._set_receive_error(None)
            for update in batch.updates:
                incoming = _incoming_code(update, client.group_id)
                if incoming is not None:
                    await self._process_code(*incoming)

    async def _process_code(self, peer_id: int, code: str) -> None:
        result = await self.bindings.activate(code, peer_id)
        if result is ActivationFailure.INVALID:
            self.enqueue(
                "code_reply", peer_id, "Код недействителен. Запросите новый в профиле «Дозора»."
            )
        elif result is ActivationFailure.OCCUPIED:
            self.enqueue(
                "code_reply", peer_id, "Этот диалог уже подключён к другому профилю «Дозора»."
            )
        else:
            self.enqueue(
                "bound", peer_id, "Диалог подключён к профилю «Дозора».", binding_id=result
            )

    def enqueue(self, kind: str, peer_id: int, text: str, *, binding_id: int | None = None) -> None:
        self._random_id = self._random_id % MAX_RANDOM_ID + 1
        self._outbox.put_nowait(VkMessage(kind, peer_id, text, binding_id, self._random_id))

    def enqueue_events(self, events: list[dict], published: dict) -> None:
        floors = {row["id"]: row["name"] for row in published["levels"]}
        rooms = {row["id"]: row["name"] for row in published["rooms"]}
        nodes = {
            row["id"]: VkNode(
                row["id"],
                row["name"],
                floors.get(row.get("level_id")),
                row.get("location") or rooms.get(row.get("room_id")),
            )
            for row in published["nodes"]
        }
        links = {row["id"]: row for row in published["links"]}
        for event in events:
            kind = event["type"]
            if kind not in NETWORK_ALARM_TITLES:
                continue
            link = links.get(event.get("link_id"))
            ends = _link_ends(link, nodes) if link is not None else None
            node = ends[0].node if ends else nodes.get(event.get("node_id"))
            if node is None:
                continue
            self.events.put_nowait(
                VkNetworkEvent(
                    int(event["id"]),
                    kind,
                    node,
                    datetime.now(UTC),
                    occurred_at=event.get("vk_occurred_at"),
                    link_ends=ends,
                    parameter=event.get("parameter"),
                    value=event.get("value"),
                )
            )

    async def run_events(self) -> None:
        while True:
            if self._pending_event is None:
                self._pending_event = await self.events.get()
            message = format_network_event(self._pending_event)
            for binding_id, peer_id in await self.bindings.active_recipients():
                self.enqueue("network_event", peer_id, message, binding_id=binding_id)
            self._pending_event = None
            self.events.task_done()

    async def run_sender(self) -> None:
        if self.client is None:
            return
        while True:
            message = await self._outbox.get()
            try:
                await self._deliver(self.client, message)
            finally:
                self._outbox.task_done()

    async def _deliver(self, client: VkClient, message: VkMessage) -> None:
        loop = asyncio.get_running_loop()
        while (delay := self._next_send_at - loop.time()) > 0:
            await asyncio.sleep(delay)

        if message.binding_id is None:
            await self._send_attempt(client, message)
            return

        async with self.bindings.delivery_lock:
            if not await self.bindings.is_current(message.binding_id, message.peer_id):
                return
            started = asyncio.Event()
            attempt = asyncio.create_task(self._send_attempt(client, message, started))
            try:
                # Отвязка может завершиться сразу после начала запроса.
                await started.wait()
            except asyncio.CancelledError:
                attempt.cancel()
                await asyncio.gather(attempt, return_exceptions=True)
                raise
        await attempt

    async def _send_attempt(
        self, client: VkClient, message: VkMessage, started: asyncio.Event | None = None
    ) -> None:
        message.attempts += 1
        started_at = datetime.now(UTC)
        self._next_send_at = asyncio.get_running_loop().time() + SEND_INTERVAL_S
        if started is not None:
            started.set()

        result, code, reason = "доставлено", None, None
        try:
            await client.send_message(message.peer_id, message.text, message.random_id)
        except VkError as error:
            result, code, reason = "ошибка", error.log_code, error.reason
        except asyncio.CancelledError:
            result, reason = "отменено", "Служба остановила отправку."
            raise
        except Exception:
            result, reason = "ошибка", "Не удалось выполнить отправку ВКонтакте."
            raise
        finally:
            logger.log(
                logging.INFO if result == "доставлено" else logging.WARNING,
                "ВКонтакте: время=%s операция=messages.send попытка=%s random_id=%s "
                "результат=%s код=%s причина=%s",
                started_at.isoformat(),
                message.attempts,
                message.random_id,
                result,
                code,
                reason,
            )


async def run_vk_task(worker: Callable[[], Awaitable[None]]) -> None:
    try:
        await worker()
    except Exception:
        pass
    else:
        return
    raise RuntimeError("Аварийное завершение фоновой задачи ВКонтакте.")
