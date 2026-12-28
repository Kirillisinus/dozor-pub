import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from ipaddress import IPv4Address
from types import SimpleNamespace

import pytest

from dozor import icmp_poll
from dozor.bus import EventBus
from dozor.codes import State
from dozor.icmp_monitor import IcmpMonitor, Reading, Target
from dozor.icmp_state import Decision, Effective
from dozor.icmp_topology import MonitoringTopology
from dozor.icmp_types import IcmpConfig, IcmpProbe


def test_urgent_echoes_start_during_a_series_and_apply_in_start_order(monkeypatch):
    async def scenario():
        monitor = IcmpMonitor(None, EventBus())
        target = Target(1, IPv4Address("10.10.0.1"))
        config = IcmpConfig(
            poll_interval_s=3, icmp_timeout_s=1, retry_count=1, recovery_count=2, loss_window=20
        )
        monitor.available = True
        monitor.targets = {1: target}
        monitor.readings = {1: Reading(Decision(State.OK))}
        monitor.start_series(target, datetime.now(UTC))
        first = asyncio.get_running_loop().create_future()
        sent = []
        applied = []

        async def echo(ip, timeout):
            sent.append((ip, timeout))
            return await first if len(sent) == 1 else float(len(sent))

        async def refresh(now, *, readings, probe, done):
            monitor.readings = readings
            applied.append((probe.rtt_ms, readings[1].progress.state))
            return True

        async def settings(*args):
            return config

        monkeypatch.setattr(icmp_poll, "probe_rtt", echo)
        monkeypatch.setattr(icmp_poll, "load_config", settings)
        monkeypatch.setattr(monitor, "_refresh", refresh)
        planned = asyncio.create_task(icmp_poll._ordered_probe(monitor, target, config))
        await asyncio.sleep(0)
        urgent = [asyncio.create_task(icmp_poll.probe_neighbor(monitor, 1)) for _ in range(2)]
        await asyncio.sleep(0)
        assert sent == [("10.10.0.1", 1)] * 3
        assert applied == []
        first.set_result(None)
        await asyncio.gather(planned, *urgent)
        assert applied == [(None, State.OK), (2.0, State.OK), (3.0, State.OK)]
        assert monitor.active_series[1] is target

    asyncio.run(asyncio.wait_for(scenario(), 2))


@pytest.mark.parametrize("finished", [False, True])
def test_pending_upstream_holds_only_ambiguous_transition(finished):
    monitor = IcmpMonitor(None, EventBus())
    monitor.topology = MonitoringTopology.build(1, {1, 2}, [(1, 2), (2, 3), (1, 4)])
    targets = {node: Target(node, IPv4Address(f"10.10.0.{node}")) for node in range(1, 5)}
    now = datetime.now(UTC)
    if not finished:
        monitor.active_series[2] = targets[2]
    readings = {
        1: Reading(Decision(State.OK)),
        2: Reading(Decision(State.NO_DATA)),
        3: Reading(Decision(State.ALARM)),
        4: Reading(Decision(State.ALARM)),
    }
    result, changes = monitor.classify_readings(readings, targets, monitor.topology, now)
    assert result[3].effective == Effective()
    assert changes == {4: "NODE_DOWN"}
    readings[2] = Reading(Decision(State.ALARM))
    result, changes = monitor.classify_readings(readings, targets, monitor.topology, now, done=2)
    assert result[3].effective.suppressed
    assert changes == {2: "NODE_DOWN", 3: "NODE_UNREACHABLE", 4: "NODE_DOWN"}
    readings[2] = Reading(Decision(State.OK))
    _, changes = monitor.classify_readings(readings, targets, monitor.topology, now, done=2)
    assert changes == {3: "NODE_DOWN", 4: "NODE_DOWN"}


def test_root_and_target_change_reclassify_confirmed_unavailability():
    monitor = IcmpMonitor(None, EventBus())
    monitor.available = True
    topology = MonitoringTopology.build(1, {1, 2}, [(1, 2), (2, 3)])
    now = datetime.now(UTC)
    targets = {node: Target(node, IPv4Address(f"10.10.0.{node}")) for node in range(1, 4)}
    stored_alarm = Effective(State.ALARM, primary_alarm_open=True)
    readings = {
        1: Reading(Decision(State.OK)),
        2: Reading(Decision(State.NO_DATA)),
        3: Reading(Decision(State.ALARM), effective=stored_alarm),
    }
    monitor.targets, monitor.readings = targets, readings
    result, changes = monitor.classify_readings(readings, targets, topology, now)
    assert result[3].effective == stored_alarm and not changes

    changed_root = MonitoringTopology.build(3, {1, 2}, [(1, 2), (2, 3)])
    result, changes = monitor.classify_readings(readings, targets, changed_root, now)
    assert result[3].effective == stored_alarm and not result[3].uncertain and not changes

    changed_ip = SimpleNamespace(id=3, ip_address="10.10.0.7")
    current_targets, current_readings = monitor._load_readings([(changed_ip, None)], False)
    assert current_readings[3] == Reading()
    monitor.targets, monitor.readings = current_targets, current_readings
    probe = IcmpProbe(node_id=3, ip_address=targets[3].ip_address, finished_at=now, rtt_ms=None)
    config = IcmpConfig(
        poll_interval_s=3, icmp_timeout_s=1, retry_count=0, recovery_count=2, loss_window=20
    )
    assert not asyncio.run(monitor.accept(targets[3], probe, config))


@pytest.mark.parametrize("was_primary", [False, True])
def test_stale_timeout_during_recovery_does_not_create_new_primary_alarm(was_primary):
    monitor = IcmpMonitor(None, EventBus())
    now = datetime.now(UTC)
    topology = MonitoringTopology.build(1, {1}, [(1, 2)])
    targets = {node: Target(node, IPv4Address(f"10.10.0.{node}")) for node in range(1, 3)}
    readings = {
        1: Reading(Decision(State.OK)),
        2: Reading(
            Decision(State.ALARM),
            effective=Effective(State.NO_DATA, True, was_primary),
            causes=(1,),
        ),
    }
    result, changes = monitor.classify_readings(readings, targets, topology, now)
    assert result[2].effective.suppressed
    assert result[2].recheck_after == now
    assert not changes
    confirmed = {**result, 2: replace(result[2], rechecked=True)}
    assert monitor.classify_readings(confirmed, targets, topology, now)[1] == {2: "NODE_DOWN"}

    readings[2] = replace(result[2], progress=Decision(State.OK))
    result, changes = monitor.classify_readings(readings, targets, topology, now)
    assert result[2].effective.state == State.OK
    assert changes == ({2: "NODE_UP"} if was_primary else {})
