"""Опись портов и согласованная проекция измерений на версии карты."""

from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from dozor.map_schemas import LinkTrafficOut, NodeSnmpOut, SnmpInterfaceOut
from dozor.models import Interface
from dozor.snmp_poll import SnmpResult, SnmpTarget
from dozor.snmp_rates import (
    InterfaceRates,
    InterfaceSample,
    calculate_interface_rates,
    calculate_link_traffic,
)


@dataclass(frozen=True)
class NodeSnmp:
    target: SnmpTarget
    attempted_at: datetime
    measured_at: datetime | None = None
    uptime: int | None = None
    samples: dict[int, InterfaceSample] = field(default_factory=dict)
    rates: dict[str, InterfaceRates] = field(default_factory=dict)
    interfaces: tuple[SnmpInterfaceOut, ...] = ()
    fresh: bool = False
    polling: bool = True

    @property
    def utilization_pct(self) -> float | None:
        return max(
            (port.utilization_pct for port in self.interfaces if port.utilization_pct is not None),
            default=None,
        )

    def payload(self) -> dict:
        return NodeSnmpOut(
            attempted_at=self.attempted_at,
            measured_at=self.measured_at,
            uptime_s=self.uptime / 100 if self.fresh and self.uptime is not None else None,
            utilization_pct=self.utilization_pct,
            interfaces=list(self.interfaces),
        ).model_dump(mode="json")

    def stale_interfaces(self) -> tuple[SnmpInterfaceOut, ...]:
        return tuple(
            SnmpInterfaceOut(if_index=port.if_index, name=port.name) for port in self.interfaces
        )

    def stop(self) -> "NodeSnmp":
        return replace(
            self,
            target=SnmpTarget(self.target.node_id, self.target.address, None),
            uptime=None,
            samples={},
            rates={},
            interfaces=self.stale_interfaces(),
            fresh=False,
            polling=False,
        )


def same_source(first: SnmpTarget, second: SnmpTarget) -> bool:
    return (
        first.address == second.address
        and first.community == second.community
        and first.v3 == second.v3
    )


def apply_result(target: SnmpTarget, result: SnmpResult, old: NodeSnmp | None) -> NodeSnmp:
    if old and old.target.address != target.address:
        old = None
    base = old if old and same_source(old.target, target) and not result.reset else None
    if result.failure:
        return NodeSnmp(
            target,
            result.at,
            measured_at=old.measured_at if old else None,
            uptime=base.uptime if base else None,
            samples=base.samples if base else {},
            interfaces=old.stale_interfaces() if old else (),
        )
    samples = {}
    rates = {}
    interfaces = []
    for port in sorted(result.ports, key=lambda port: port.sample.if_index):
        sample = port.sample
        samples[sample.if_index] = sample
        previous = base.samples.get(sample.if_index) if base else None
        measured = calculate_interface_rates(previous, sample, port.speed_bps)
        if sample.name:
            rates[sample.name] = measured
        interfaces.append(
            SnmpInterfaceOut(
                if_index=sample.if_index,
                name=sample.name,
                oper_status=port.oper_status,
                speed_bps=port.speed_bps,
                in_mbps=measured.in_mbps,
                out_mbps=measured.out_mbps,
                in_utilization_pct=measured.in_utilization_pct,
                out_utilization_pct=measured.out_utilization_pct,
                utilization_pct=measured.utilization_pct,
                in_errors=port.in_errors,
                out_errors=port.out_errors,
            )
        )
    return NodeSnmp(
        target, result.at, result.at, result.uptime, samples, rates, tuple(interfaces), fresh=True
    )


async def sync_interfaces(db: AsyncSession, node_id: int, result: SnmpResult) -> None:
    rows = await db.scalars(select(Interface).where(Interface.node_id == node_id))
    existing = {row.if_index: row for row in rows}
    for port in result.ports:
        index = port.sample.if_index
        row = existing.pop(index, None)
        if row is None:
            row = Interface(node_id=node_id, if_index=index)
            db.add(row)
        row.name = port.sample.name
        row.oper_status = port.oper_status
        row.speed_bps = port.speed_bps
    for row in existing.values():
        await db.delete(row)


async def known_interfaces(db: AsyncSession, node_id: int) -> tuple[SnmpInterfaceOut, ...]:
    rows = await db.execute(
        select(Interface.if_index, Interface.name)
        .where(Interface.node_id == node_id)
        .order_by(Interface.if_index)
    )
    return tuple(SnmpInterfaceOut(if_index=index, name=name) for index, name in rows)


@dataclass(frozen=True)
class LinkEnd:
    node_id: int
    iface: str | None
    address: str
    index: int | None = None


@dataclass(frozen=True)
class LinkKey:
    link_id: int
    a: LinkEnd
    b: LinkEnd


PhysicalState = Literal["up", "down"]


@dataclass(frozen=True)
class PortObservation:
    status: int | None
    at: datetime
    started_at: datetime
    order: int = 0
    index: int | None = None

    @property
    def request_order(self) -> tuple[datetime, int]:
        return self.started_at, self.order


@dataclass(frozen=True)
class PhysicalLink:
    state: PhysicalState | None = None
    at: datetime | None = None
    down_at: tuple[datetime, int] | None = None
    awaiting_confirmation: bool = False


def apply_port(
    ports: dict[LinkEnd, PortObservation], end: LinkEnd, observation: PortObservation
) -> None:
    previous = ports.get(end)
    if previous is None or observation.request_order >= previous.request_order:
        ports[end] = observation


def calculate_physical(
    key: LinkKey, ports: dict[LinkEnd, PortObservation], previous: PhysicalLink = PhysicalLink()
) -> tuple[PhysicalLink, bool]:
    observations = [ports[end] for end in (key.a, key.b) if end.iface and end in ports]
    down = max(
        (row for row in observations if row.status in (2, 7)),
        key=lambda row: row.request_order,
        default=None,
    )
    if down is not None:
        return PhysicalLink("down", down.at, down.request_order), previous.state != "down"
    up = max(
        (row for row in observations if row.status == 1),
        key=lambda row: row.request_order,
        default=None,
    )
    if up is None:
        return previous, False
    if previous.down_at is not None and up.request_order <= previous.down_at:
        return replace(previous, awaiting_confirmation=True), False
    return PhysicalLink("up", up.at), previous.state == "down"


def link_keys(data: dict) -> list[LinkKey]:
    addresses = {row["id"]: row["ip_address"] for row in data["nodes"]}
    return [
        LinkKey(
            row["id"],
            LinkEnd(row["node_a_id"], row.get("iface_a_name"), addresses[row["node_a_id"]]),
            LinkEnd(row["node_b_id"], row.get("iface_b_name"), addresses[row["node_b_id"]]),
        )
        for row in data["links"]
    ]


def ports_for_links(
    keys: list[LinkKey], ports: dict[LinkEnd, PortObservation]
) -> dict[LinkEnd, PortObservation]:
    counts = Counter(end for key in keys for end in (key.a, key.b) if end.iface)
    return {end: ports[end] for end, count in counts.items() if count == 1 and end in ports}


def _end_rates(
    end: LinkEnd, readings: dict[int, NodeSnmp]
) -> tuple[InterfaceRates, datetime | None]:
    reading = readings.get(end.node_id)
    if reading and reading.target.address == end.address and end.iface in reading.rates:
        rates = reading.rates[end.iface]
        if rates.in_mbps is not None or rates.out_mbps is not None:
            return rates, reading.measured_at
    return InterfaceRates(), None


def link_traffic(key: LinkKey, readings: dict[int, NodeSnmp]) -> LinkTrafficOut:
    first, first_at = _end_rates(key.a, readings)
    second, second_at = _end_rates(key.b, readings)
    traffic = calculate_link_traffic(first.in_mbps, first.out_mbps, second.in_mbps, second.out_mbps)
    return LinkTrafficOut(
        link_id=key.link_id,
        node_a_id=key.a.node_id,
        node_b_id=key.b.node_id,
        iface_a=key.a.iface,
        iface_b=key.b.iface,
        at=max((at for at in (first_at, second_at) if at is not None), default=None),
        a_to_b_mbps=traffic.a_to_b_mbps,
        b_to_a_mbps=traffic.b_to_a_mbps,
        speed_mbps=traffic.speed_mbps,
        direction=traffic.direction,
    )


class SnmpState:
    def __init__(self) -> None:
        self.nodes: dict[int, NodeSnmp] = {}
        self.cold_starts: dict[tuple[int, str], tuple[datetime, float, int]] = {}
        self.traffic: dict[LinkKey, LinkTrafficOut] = {}
        self.ports: dict[LinkEnd, PortObservation] = {}
        self.physical: dict[LinkKey, PhysicalLink] = {}
        self.published_links: set[LinkKey] = set()

    def reset_counters(
        self, node_id: int, address: str, at: datetime, observed_at: float, order: int
    ) -> bool:
        key = (node_id, address)
        previous = self.cold_starts.get(key)
        if previous is not None and (observed_at, order) <= previous[1:]:
            return False
        self.cold_starts[key] = (at, observed_at, order)
        node = self.nodes.get(node_id)
        if node is None or node.target.address != address:
            return False
        interfaces = tuple(
            SnmpInterfaceOut(
                if_index=port.if_index,
                name=port.name,
                oper_status=port.oper_status,
                speed_bps=port.speed_bps,
            )
            for port in node.interfaces
        )
        self.nodes[node_id] = replace(
            node,
            measured_at=None,
            uptime=None,
            samples={},
            rates={},
            interfaces=interfaces,
            fresh=False,
        )
        return node.utilization_pct is not None

    def before_cold_start(
        self, target: SnmpTarget, started_at: datetime, started_monotonic: float | None
    ) -> bool:
        reset = self.cold_starts.get((target.node_id, target.address))
        if reset is None:
            return False
        if started_monotonic is not None and started_monotonic != reset[1]:
            return started_monotonic < reset[1]
        return started_at < reset[0]

    def physical_states(self, data: dict) -> dict[int, PhysicalState | None]:
        keys = link_keys(data)
        ports = ports_for_links(keys, self.ports)
        return {
            key.link_id: calculate_physical(key, ports, self.physical.get(key, PhysicalLink()))[
                0
            ].state
            for key in keys
        }

    def node_payload(self, node_id: int, address: str) -> dict | None:
        reading = self.nodes.get(node_id)
        if reading is None or reading.target.address != address:
            return None
        observations = {}
        for end, row in self.ports.items():
            if end.node_id != node_id or end.address != address:
                continue
            previous = observations.get(row.index)
            if previous is None or (row.request_order, row.status is not None) > (
                previous.request_order,
                previous.status is not None,
            ):
                observations[row.index] = row
        ports = [
            port.model_copy(update={"oper_status": observations[port.if_index].status})
            if port.if_index in observations
            else port
            for port in reading.interfaces
        ]
        return replace(reading, interfaces=tuple(ports)).payload()

    def snapshot(self, data: dict) -> list[dict]:
        return [
            self.traffic[key].model_dump(mode="json")
            for key in link_keys(data)
            if key in self.traffic
        ]
