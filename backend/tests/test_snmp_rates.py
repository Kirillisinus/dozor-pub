from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from dozor.monitoring_history import MonitoringHistory
from dozor.snmp_poll import SnmpPort, SnmpResult, SnmpTarget
from dozor.snmp_rates import (
    InterfaceSample,
    calculate_interface_rates,
    calculate_link_traffic,
    node_utilization,
    nominal_speed_bps,
)
from dozor.snmp_state import SnmpState, apply_result

FIRST = InterfaceSample("agent", 1, "eth1", 10_000, 10.0, 100, 200)
SECOND = replace(FIRST, uptime_ticks=11_000, monotonic_s=20, in_octets=12_500_100)


def test_cold_start_resets_only_sender_and_keeps_history():
    state = SnmpState()
    history = MonitoringHistory()
    started = datetime.now(UTC)
    sender = SnmpTarget(1, "10.10.0.1", "public")
    other = SnmpTarget(2, "10.10.0.2", "public")

    def result(sample, offset):
        return SnmpResult(
            at=started + timedelta(seconds=offset),
            started_monotonic=100 + offset,
            uptime=sample.uptime_ticks,
            ports=tuple(
                SnmpPort(replace(sample, if_index=index, name=f"eth{index}"), 100_000_000, 1, 0, 0)
                for index in (1, 2)
            ),
        )

    for target in (sender, other):
        base = apply_result(target, result(FIRST, 0), None)
        state.nodes[target.node_id] = apply_result(target, result(SECOND, 10), base)
    other_reading = state.nodes[other.node_id]
    key = (sender.node_id, sender.address)
    history.append(key, "utilization", started + timedelta(seconds=10), 10)

    reset_at = started + timedelta(seconds=15)
    state.reset_counters(sender.node_id, sender.address, reset_at, 115, 2)
    late = result(SECOND, 14)
    assert state.before_cold_start(sender, late.at, late.started_monotonic)
    assert not state.before_cold_start(other, late.at, late.started_monotonic)
    assert not state.before_cold_start(
        replace(sender, address="10.10.0.3"), late.at, late.started_monotonic
    )
    reset = state.nodes[sender.node_id]
    assert reset.samples == reset.rates == {}
    assert reset.utilization_pct is None
    assert [(port.if_index, port.in_mbps, port.out_mbps) for port in reset.interfaces] == [
        (1, None, None),
        (2, None, None),
    ]

    first = result(FIRST, 20)
    assert not state.before_cold_start(sender, first.at, first.started_monotonic)
    new_base = apply_result(sender, first, reset)
    assert new_base.samples.keys() == {1, 2}
    assert all(port.in_mbps is None for port in new_base.interfaces)
    state.nodes[sender.node_id] = apply_result(sender, result(SECOND, 30), new_base)
    state.reset_counters(sender.node_id, sender.address, reset_at, 115, 1)
    assert [port.in_mbps for port in state.nodes[sender.node_id].interfaces] == [10, 10]
    assert state.nodes[other.node_id] is other_reading
    assert [point["value"] for point in history.snapshot(key, reset_at)["utilization"]] == [10]


def test_rates_and_maximum_utilization():
    rates = calculate_interface_rates(FIRST, SECOND, 100_000_000)
    assert rates.in_mbps == 10
    assert rates.out_mbps == 0
    assert rates.in_utilization_pct == 10
    assert rates.out_utilization_pct == 0
    assert rates.utilization_pct == 10
    assert node_utilization([rates, calculate_interface_rates(None, SECOND, None)]) == 10


def test_counter_wrap_and_missing_direction():
    first = replace(FIRST, in_octets=2**64 - 125, out_octets=None)
    second = replace(SECOND, in_octets=0)
    rates = calculate_interface_rates(first, second, None)
    assert rates.in_mbps == 0.0001
    assert rates.out_mbps is None
    assert rates.utilization_pct is None
    assert node_utilization([rates]) is None


@pytest.mark.parametrize(
    "changes",
    [
        {"uptime_ticks": 99},
        {"source": "other"},
        {"if_index": 2},
        {"name": "eth2"},
        {"monotonic_s": 10},
        {"monotonic_s": 9},
    ],
)
def test_incompatible_samples(changes):
    rates = calculate_interface_rates(FIRST, replace(SECOND, **changes), 100_000_000)
    assert rates.in_mbps is None
    assert rates.out_mbps is None


@pytest.mark.parametrize(
    ("high", "legacy", "expected"),
    [(100, 10, 100_000_000), (0, 1_000_000, 1_000_000), (None, 2**32 - 1, None), (None, 0, None)],
)
def test_nominal_speed(high, legacy, expected):
    assert nominal_speed_bps(high, legacy) == expected


@pytest.mark.parametrize(
    ("a_in", "a_out", "b_in", "b_out", "expected"),
    [
        (12, 63, 54, 7, (63, 12, 63, "a_to_b")),
        (15, 2, 1, 150, (2, 150, 150, "b_to_a")),
        (None, None, 63, None, (63, None, 63, "a_to_b")),
        (12, 12, None, None, (12, 12, 12, None)),
        (None, 0, None, None, (0, None, 0, None)),
        (None, None, None, None, (None, None, None, None)),
    ],
)
def test_link_traffic(a_in, a_out, b_in, b_out, expected):
    traffic = calculate_link_traffic(a_in, a_out, b_in, b_out)
    assert (traffic.a_to_b_mbps, traffic.b_to_a_mbps, traffic.speed_mbps, traffic.direction) == (
        expected
    )
