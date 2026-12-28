import asyncio
from datetime import UTC, datetime
from ipaddress import IPv4Address
from unittest.mock import AsyncMock

import pytest

from dozor.availability_notifications import count_message, update_dependents
from dozor.bus import EventBus
from dozor.icmp_monitor import IcmpMonitor, Reading, Target
from dozor.icmp_topology import MonitoringTopology
from dozor.models import AvailabilityNotification, Event


@pytest.mark.parametrize(
    ("count", "ending"),
    [
        (0, "Д2 недоступен"),
        (1, "недостижим 1 узел"),
        (2, "недостижимы 2 узла"),
        (4, "недостижимы 4 узла"),
        (5, "недостижимы 5 узлов"),
        (11, "недостижимы 11 узлов"),
        (14, "недостижимы 14 узлов"),
        (21, "недостижим 21 узел"),
    ],
)
def test_notification_word_forms(count, ending):
    assert count_message("Д2", count).endswith(ending)


def test_confirmed_ids_survive_topology_change_and_reload():
    row = AvailabilityNotification(event_id=1, confirmed_dependent_ids=[])
    now = datetime.now(UTC)
    assert not update_dependents(row, {2, 3}, {2}, {2: now}, now)
    assert row.confirmed_dependent_ids == [2]
    restored = AvailabilityNotification(
        event_id=1,
        confirmed_dependent_ids=row.confirmed_dependent_ids,
    )
    assert update_dependents(restored, {3, 4}, {4}, {3: now, 4: now}, now)
    assert restored.confirmed_dependent_ids == [2, 4]


def test_switch_notice_waits_and_preserves_order_after_restart(monkeypatch):
    monitor = IcmpMonitor(None, EventBus())
    now = datetime.now(UTC)
    graph = MonitoringTopology.build(1, {1, 2}, [(1, 2), (2, 3), (2, 4)])
    targets = {node: Target(node, IPv4Address(f"10.10.0.{node}")) for node in range(1, 5)}
    readings = {
        3: Reading(causes=(2,)),
        4: Reading(causes=(2,)),
    }
    down = Event(id=1, node_id=2, type="NODE_DOWN", occurred_at=now)
    up = Event(id=2, node_id=2, type="NODE_UP", occurred_at=now)
    later = Event(id=3, node_id=4, type="NODE_DOWN", occurred_at=now)
    waiting = AvailabilityNotification(event_id=1, confirmed_dependent_ids=[])
    rows = [
        (waiting, down),
        (AvailabilityNotification(event_id=2), up),
        (AvailabilityNotification(event_id=3), later),
    ]
    monkeypatch.setattr("dozor.icmp_monitor.pending_notifications", AsyncMock(return_value=rows))

    async def publish(db, row, event, switch_name):
        return (event.id, switch_name, row.confirmed_dependent_ids)

    monkeypatch.setattr("dozor.icmp_monitor.publish_notification", publish)
    monitor.completed[3] = now
    ready = asyncio.run(
        monitor._ready_notifications(None, readings, graph, targets, {2: "Д2"}, {2})
    )
    assert [row[0] for row in ready] == [3]
    assert waiting.confirmed_dependent_ids == [3]

    monitor = IcmpMonitor(None, EventBus())
    rows.pop()
    graph = MonitoringTopology.build(1, {1, 2}, [(1, 2), (1, 3), (2, 3), (2, 4)])
    monitor.completed[4] = now
    readings[4] = Reading()
    ready = asyncio.run(
        monitor._ready_notifications(None, readings, graph, targets, {2: "Д2"}, {2})
    )
    assert [row[0] for row in ready] == [1, 2]
    assert ready[0] == (1, "Д2", [3])
