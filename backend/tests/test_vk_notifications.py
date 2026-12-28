import asyncio
from datetime import UTC, datetime
from ipaddress import IPv4Address
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from dozor.bus import EventBus
from dozor.icmp_monitor import IcmpMonitor, Target
from dozor.vk_notifications import VkNetworkEvent, VkNode, VkNotifications, format_network_event

PUBLISHED = {
    "nodes": [
        {
            "id": 1,
            "name": "dist1",
            "type": "switch",
            "ip_address": "10.10.0.1",
            "level_id": 1,
            "location": "Серверная",
        },
        {"id": 2, "name": "pc-d1-1", "type": "host", "ip_address": "10.10.0.2"},
    ],
    "links": [{"id": 9, "node_a_id": 1, "node_b_id": 2, "iface_a_name": "eth1"}],
    "levels": [{"id": 1, "name": "Этаж 1"}],
    "rooms": [],
}


@pytest.mark.parametrize(
    "event_type", ["NODE_UNREACHABLE", "NODE_UP", "LINK_UP", "PARAM_NORMAL", "NODE_DISCOVERED"]
)
def test_vk_ignores_events_without_an_alarm(event_type):
    vk = VkNotifications(None, None, None, EventBus())
    vk.enqueue_events([{"id": 1, "type": event_type, "node_id": 1}], PUBLISHED)
    assert vk.events.empty()


def test_icmp_reports_unreachable_only_to_web_journal():
    async def scenario():
        bus = EventBus()
        monitor = IcmpMonitor(None, bus)
        vk = VkNotifications(None, None, None, bus)
        monitor.vk_event_sink = vk.enqueue_events
        monitor.targets = {node: Target(node, IPv4Address(f"10.10.0.{node}")) for node in (1, 2)}
        failure = {"id": 1, "type": "NODE_DOWN", "node_id": 1}
        unreachable = {"id": 2, "type": "NODE_UNREACHABLE", "node_id": 2}

        async with bus.subscribe() as frames:
            monitor._publish_journal(False, [failure, unreachable], PUBLISHED)
            assert [frames.get_nowait()["data"] for _ in range(2)] == [failure, unreachable]

        assert vk.events.get_nowait().event_type == "NODE_DOWN"
        assert vk.events.empty()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("alarm", "description"),
    [
        ({"type": "NODE_DOWN"}, "Отказ узла: dist1"),
        ({"type": "LINK_DOWN", "link_id": 9}, "Обрыв линии: dist1 (eth1) — pc-d1-1"),
    ],
)
def test_vk_sends_only_node_and_link_failures_to_active_recipients(alarm, description):
    async def scenario():
        recipients = AsyncMock(return_value=[(1, 11), (2, 22)])
        vk = VkNotifications(None, SimpleNamespace(active_recipients=recipients), None, EventBus())
        vk.enqueue_events(
            [
                {"id": 1, "type": "NODE_UNREACHABLE", "node_id": 2},
                {"id": 2, "type": "PARAM_ALARM", "node_id": 1, "parameter": "loss", "value": 80},
                {"id": 3, "node_id": 1, **alarm},
            ],
            PUBLISHED,
        )
        worker = asyncio.create_task(vk.run_events())
        try:
            await asyncio.wait_for(vk.events.join(), timeout=1)
            for binding_id, peer_id in [(1, 11), (2, 22)]:
                message = vk._outbox.get_nowait()
                assert (message.binding_id, message.peer_id) == (binding_id, peer_id)
                assert description in message.text
                assert "Этаж 1" in message.text
                assert "Серверная" in message.text
                assert "Точное время события неизвестно" in message.text
                assert "МСК (UTC+3)" in message.text
                assert "/map?node_id=1" in message.text
                assert "Недостижимые узлы" not in message.text
            assert vk._outbox.empty()
        finally:
            worker.cancel()
            with pytest.raises(asyncio.CancelledError):
                await worker

    asyncio.run(scenario())


def test_vk_formats_both_timestamps_in_moscow_time():
    alarm = VkNetworkEvent(
        event_id=1,
        event_type="NODE_DOWN",
        node=VkNode(1, "dist1"),
        occurred_at=datetime(2026, 12, 21, 21, 37, 5, tzinfo=UTC),
        detected_at=datetime(2026, 12, 21, 21, 40, 6, tzinfo=UTC),
    )
    message = format_network_event(alarm)
    assert "Время события: 22.12.2026 00:37:05 МСК (UTC+3)" in message
    assert "Время обнаружения: 22.12.2026 00:40:06 МСК (UTC+3)" in message


def test_worker_keeps_alarm_after_recipient_lookup_fails():
    async def scenario():
        recipients = AsyncMock(side_effect=[RuntimeError("Сбой БД"), [(1, 11)]])
        vk = VkNotifications(None, SimpleNamespace(active_recipients=recipients), None, EventBus())
        vk.enqueue_events([{"id": 1, "type": "NODE_DOWN", "node_id": 1}], PUBLISHED)
        with pytest.raises(RuntimeError, match="Сбой БД"):
            await asyncio.wait_for(vk.run_events(), timeout=1)
        worker = asyncio.create_task(vk.run_events())
        try:
            await asyncio.wait_for(vk.events.join(), timeout=1)
            assert "Отказ узла: dist1" in vk._outbox.get_nowait().text
            assert vk._outbox.empty()
        finally:
            worker.cancel()
            with pytest.raises(asyncio.CancelledError):
                await worker

    asyncio.run(scenario())
