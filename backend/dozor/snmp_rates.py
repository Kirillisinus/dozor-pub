"""Расчёт скоростей и загрузки по паре отсчётов SNMP."""

from collections.abc import Iterable
from dataclasses import dataclass
from math import isfinite
from typing import Literal

COUNTER64_MODULUS = 2**64
IF_SPEED_MAX = 2**32 - 1
MEGABIT = 1_000_000


@dataclass(frozen=True)
class InterfaceSample:
    source: str
    if_index: int
    name: str | None
    uptime_ticks: int
    monotonic_s: float
    in_octets: int | None
    out_octets: int | None


@dataclass(frozen=True)
class InterfaceRates:
    in_mbps: float | None = None
    out_mbps: float | None = None
    in_utilization_pct: float | None = None
    out_utilization_pct: float | None = None

    @property
    def utilization_pct(self) -> float | None:
        return _known_max((self.in_utilization_pct, self.out_utilization_pct))


@dataclass(frozen=True)
class LinkTraffic:
    a_to_b_mbps: float | None
    b_to_a_mbps: float | None
    speed_mbps: float | None
    direction: Literal["a_to_b", "b_to_a"] | None


def _known_max(values: Iterable[float | None]) -> float | None:
    return max((value for value in values if value is not None), default=None)


def nominal_speed_bps(if_high_speed_mbps: int | None, if_speed_bps: int | None) -> int | None:
    if if_high_speed_mbps is not None and if_high_speed_mbps > 0:
        return if_high_speed_mbps * MEGABIT
    if if_speed_bps is not None and 0 < if_speed_bps < IF_SPEED_MAX:
        return if_speed_bps
    return None


def _rate_mbps(previous: int | None, current: int | None, elapsed_s: float) -> float | None:
    if previous is None or current is None:
        return None
    delta = (current - previous) % COUNTER64_MODULUS
    rate = (delta * 8 / MEGABIT) / elapsed_s
    return rate if isfinite(rate) else None


def _utilization(mbps: float | None, speed_bps: int | None) -> float | None:
    if mbps is None or speed_bps is None or speed_bps <= 0:
        return None
    utilization = mbps / speed_bps * (100 * MEGABIT)
    return utilization if isfinite(utilization) else None


def calculate_interface_rates(
    previous: InterfaceSample | None, current: InterfaceSample, speed_bps: int | None
) -> InterfaceRates:
    if previous is None:
        return InterfaceRates()
    elapsed_s = current.monotonic_s - previous.monotonic_s
    if (
        not isfinite(elapsed_s)
        or elapsed_s <= 0
        or current.uptime_ticks < previous.uptime_ticks
        or (current.source, current.if_index, current.name)
        != (previous.source, previous.if_index, previous.name)
    ):
        return InterfaceRates()

    in_mbps = _rate_mbps(previous.in_octets, current.in_octets, elapsed_s)
    out_mbps = _rate_mbps(previous.out_octets, current.out_octets, elapsed_s)
    return InterfaceRates(
        in_mbps, out_mbps, _utilization(in_mbps, speed_bps), _utilization(out_mbps, speed_bps)
    )


def node_utilization(ports: Iterable[InterfaceRates]) -> float | None:
    return _known_max(port.utilization_pct for port in ports)


def calculate_link_traffic(
    a_in_mbps: float | None,
    a_out_mbps: float | None,
    b_in_mbps: float | None,
    b_out_mbps: float | None,
) -> LinkTraffic:
    a_to_b = _known_max((a_out_mbps, b_in_mbps))
    b_to_a = _known_max((b_out_mbps, a_in_mbps))
    speed = _known_max((a_to_b, b_to_a))
    direction = None
    if speed is not None and speed > 0 and a_to_b != b_to_a:
        direction = "a_to_b" if speed == a_to_b else "b_to_a"
    return LinkTraffic(a_to_b, b_to_a, speed, direction)
