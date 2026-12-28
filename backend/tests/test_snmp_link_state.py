from datetime import UTC, datetime, timedelta

from dozor.snmp_state import (
    LinkEnd,
    LinkKey,
    PortObservation,
    apply_port,
    calculate_physical,
)

NOW = datetime(2026, 12, 19, tzinfo=UTC)
A = LinkEnd(1, "eth1", "10.10.0.1")
B = LinkEnd(2, "eth2", "10.10.0.2")
KEY = LinkKey(1, A, B)


def observation(status, seconds, *, started=None):
    at = NOW + timedelta(seconds=seconds)
    return PortObservation(status, at, at if started is None else NOW + timedelta(seconds=started))


def test_first_confirmation_conflict_and_repeated_confirmations():
    up, changed = calculate_physical(KEY, {A: observation(1, 0)})
    assert up.state == "up"
    assert not changed
    down, changed = calculate_physical(KEY, {A: observation(1, 1), B: observation(7, 2)}, up)
    assert down.state == "down"
    assert changed
    again, changed = calculate_physical(KEY, {B: observation(2, 3)}, down)
    assert again.state == "down"
    assert not changed
    first, changed = calculate_physical(KEY, {A: observation(2, 1)})
    assert first.state == "down"
    assert changed


def test_failed_poll_retains_down_until_new_up_and_requests_one_confirmation():
    down, _ = calculate_physical(KEY, {A: observation(1, 1), B: observation(2, 2)})
    stale = {A: observation(1, 1), B: observation(None, 3)}
    held, changed = calculate_physical(KEY, stale, down)
    assert held.state == "down"
    assert held.awaiting_confirmation
    assert not changed
    assert calculate_physical(KEY, stale, held) == (held, False)
    recovered, changed = calculate_physical(KEY, {**stale, A: observation(1, 4)}, held)
    assert recovered.state == "up"
    assert changed
    assert not calculate_physical(KEY, {A: observation(1, 5)}, recovered)[1]


def test_late_poll_does_not_replace_trap_and_cycle_is_calculated_together():
    ports = {A: observation(2, 2)}
    apply_port(ports, A, observation(1, 3, started=1))
    down, _ = calculate_physical(KEY, ports)
    assert down.state == "down"
    apply_port(ports, A, observation(1, 4))
    apply_port(ports, B, observation(2, 5))
    assert not calculate_physical(KEY, ports, down)[1]


def test_rebinding_uses_only_applicable_observations():
    ports = {A: observation(2, 1), B: observation(1, 0)}
    key = LinkKey(1, LinkEnd(1, "eth3", "10.10.0.1"), B)
    result, changed = calculate_physical(key, ports)
    assert result.state == "up"
    assert not changed
