"""Цикл опроса и атомарное применение результатов мониторинга SNMP."""

import asyncio
import logging
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime
from ipaddress import IPv4Network
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from dozor.codes import Severity
from dozor.icmp_poll import probe_neighbor
from dozor.map_schemas import LinkTrafficOut
from dozor.mapdata import edit_session, link_label
from dozor.models import Event, Interface, Node, StandAction
from dozor.monitoring_settings import MonitoringThresholds, SnmpConfig, read_monitoring_settings
from dozor.routers.map import visible_map
from dozor.snmp_community import SnmpCommunities, SnmpCommunityStore
from dozor.snmp_poll import SnmpPoller, SnmpResult, SnmpTarget
from dozor.snmp_state import (
    LinkEnd,
    LinkKey,
    NodeSnmp,
    PhysicalLink,
    PortObservation,
    apply_port,
    apply_result,
    calculate_physical,
    known_interfaces,
    link_keys,
    link_traffic,
    ports_for_links,
    same_source,
    sync_interfaces,
)
from dozor.stand_control import publish_stand_action, stand_action_out

if TYPE_CHECKING:
    from dozor.icmp_monitor import IcmpMonitor
    from dozor.snmp_traps import AcceptedTrap

STAND_NETWORK = IPv4Network("10.10.0.0/24")
logger = logging.getLogger(__name__)


async def _targets(
    db: AsyncSession, stand: bool, communities: SnmpCommunities
) -> dict[int, SnmpTarget]:
    targets = {}
    for node_id, address in await db.execute(select(Node.id, Node.ip_address)):
        if address is None or (stand and address not in STAND_NETWORK):
            continue
        ip = str(address)
        v3 = communities.v3_by_address.get(ip)
        community = communities.for_node(node_id) if v3 is None else None
        if v3 is not None or community:
            targets[node_id] = SnmpTarget(node_id, ip, community, v3=v3)
    return targets


async def _map_keys(
    db: AsyncSession, published: dict | None = None
) -> dict[int | None, list[LinkKey]]:
    edit = await edit_session(db)
    views = {None: link_keys(await visible_map(db, None) if published is None else published)}
    if edit and edit.user_id is not None:
        views[edit.user_id] = link_keys(await visible_map(db, edit.user_id))
    return views


def _poll_observations(
    ports: dict[LinkEnd, PortObservation], target: SnmpTarget, result: SnmpResult
) -> None:
    at = result.finished_at or result.at
    names = Counter(port.sample.name for port in result.ports)
    observed = {}
    for port in result.ports:
        index, name = port.sample.if_index, port.sample.name
        end = LinkEnd(
            target.node_id, name, target.address, index if names[name] > 1 or not name else None
        )
        observed[end] = PortObservation(port.oper_status, at, result.at, index=index)
    for end, row in list(ports.items()):
        if end.node_id == target.node_id and end.address == target.address and end not in observed:
            apply_port(ports, end, PortObservation(None, at, result.at, index=row.index))
    for end, row in observed.items():
        apply_port(ports, end, row)


async def _stage_physical(
    db: AsyncSession,
    monitor: "IcmpMonitor",
    published: dict,
    views: dict[int | None, list[LinkKey]],
    ports: dict[LinkEnd, PortObservation],
) -> tuple[
    dict[LinkKey, PhysicalLink], list[dict], set[LinkKey], list[tuple[StandAction, str | None]]
]:
    from dozor.icmp_monitor import event_payload

    events = []
    physical = {}
    confirm = set()
    public = set(views[None])
    observations = {}
    for keys in reversed(list(views.values())):
        readings = ports_for_links(keys, ports)
        observations.update(dict.fromkeys(keys, readings))
    for key, readings in observations.items():
        previous = monitor.snmp.physical.get(key, PhysicalLink())
        if key in public and key not in monitor.snmp.published_links:
            previous = PhysicalLink()
        row, transitioned = calculate_physical(key, readings, previous)
        physical[key] = row
        if key not in public:
            continue
        if row.awaiting_confirmation and not previous.awaiting_confirmation:
            confirm.add(key)
        if transitioned:
            down = row.state == "down"
            events.append(
                Event(
                    type="LINK_DOWN" if down else "LINK_UP",
                    severity=Severity.ALARM if down else Severity.INFO,
                    occurred_at=row.at,
                    link_id=key.link_id,
                    message=link_label(published, key.link_id),
                )
            )
    measurements = []
    if events:
        db.add_all(events)
        await db.flush()
        for link_id in {event.link_id for event in events if event.link_id is not None}:
            measurements.extend(await monitor.measurements.reconcile(db, link_id=link_id))
    return physical, [event_payload(event) for event in events], confirm, measurements


def _install_physical(
    monitor: "IcmpMonitor",
    ports: dict[LinkEnd, PortObservation],
    physical: dict[LinkKey, PhysicalLink],
    published: list[LinkKey],
) -> bool:
    previous = monitor.snmp.physical
    changed = any(
        previous.get(key, PhysicalLink()).state != physical.get(key, PhysicalLink()).state
        for key in previous.keys() | physical.keys()
    )
    monitor.snmp.ports = ports
    monitor.snmp.physical = physical
    monitor.snmp.published_links = set(published)
    return changed


async def _stage_nodes(
    db: AsyncSession,
    previous: dict[int, NodeSnmp],
    current: dict[int, SnmpTarget],
    completed: dict[SnmpTarget, SnmpResult],
) -> dict[int, NodeSnmp]:
    nodes = {}
    for target, result in completed.items():
        node_id = target.node_id
        fresh = current.get(node_id)
        if fresh is None or not same_source(target, fresh):
            continue
        if result.failure is None:
            await sync_interfaces(db, node_id, result)
        old = previous.get(node_id)
        row = apply_result(target, result, old)
        if result.failure is not None and old is None:
            row = replace(row, interfaces=await known_interfaces(db, node_id))
        nodes[node_id] = row
    return nodes


async def _stage_discovered_nodes(
    db: AsyncSession,
    published: dict,
    nodes: dict[int, NodeSnmp],
    completed: dict[SnmpTarget, SnmpResult],
) -> bool:
    switches = {
        row["id"]: row["ip_address"] for row in published["nodes"] if row["type"] == "switch"
    }
    known = {row["ip_address"] for row in published["nodes"]}
    candidates = {}
    for target, result in completed.items():
        if target.node_id not in nodes or switches.get(target.node_id) != target.address:
            continue
        for neighbor in result.neighbors:
            address = str(neighbor.address)
            if address not in known:
                candidates.setdefault(address, neighbor)
    if not candidates or await edit_session(db) is not None:
        return False

    stmt = (
        insert(Node)
        .values(
            [
                {"ip_address": address, "name": neighbor.name, "type": "switch", "source": "lldp"}
                for address, neighbor in candidates.items()
            ]
        )
        .on_conflict_do_nothing(index_elements=[Node.ip_address])
        .returning(Node.id, Node.name)
    )
    now = datetime.now(UTC)
    events = [
        Event(
            node_id=node_id,
            occurred_at=now,
            type="NODE_DISCOVERED",
            severity=Severity.INFO,
            message=f"Обнаружен новый узел «{name}»",
        )
        for node_id, name in await db.execute(stmt)
    ]
    db.add_all(events)
    return bool(events)


def _link_traffic_views(
    views: dict[int | None, list[LinkKey]],
    nodes: dict[int, NodeSnmp],
    old: dict[LinkKey, LinkTrafficOut],
    original_keys: set[LinkKey],
) -> tuple[dict[LinkKey, LinkTrafficOut], dict[int | None, list[dict]]]:
    traffic = {}
    payloads = {}
    for owner, keys in views.items():
        rows = []
        for key in keys:
            row = link_traffic(key, nodes if key in original_keys else {})
            if row.at is not None:
                traffic[key] = row
            if row.at is not None or key in old:
                rows.append(row.model_dump(mode="json"))
        payloads[owner] = rows
    return traffic, payloads


def publish_cold_start(
    monitor: "IcmpMonitor", trap: "AcceptedTrap", views: dict[int | None, list[LinkKey]]
) -> bool:
    address = str(trap.source_ip)
    map_changed = monitor.snmp.reset_counters(
        trap.node_id, address, trap.received_at, trap.observed_at, trap.order
    )
    affected = {
        owner: [
            key
            for key in keys
            if any(end.node_id == trap.node_id and end.address == address for end in (key.a, key.b))
        ]
        for owner, keys in views.items()
    }
    keys = {key for links in affected.values() for key in links}
    old = monitor.snmp.traffic
    traffic, payloads = _link_traffic_views(affected, monitor.snmp.nodes, old, set(old))
    monitor.snmp.traffic = {key: row for key, row in old.items() if key not in keys} | traffic
    monitor.publish_link_traffic(payloads)
    return map_changed


async def _apply_cycle(
    monitor: "IcmpMonitor",
    stand: bool,
    attempted: dict[int, SnmpTarget],
    results: list[SnmpResult],
    original_keys: set[LinkKey],
    epoch: str,
    thresholds: MonitoringThresholds,
    community_store: SnmpCommunityStore,
) -> set[LinkKey]:
    async with monitor.writer:
        if not monitor.available or monitor.epoch != epoch:
            return set()
        async with monitor.sessions.begin() as db:
            current = await _targets(db, stand, community_store.snapshot)
            completed = {}
            skipped = set()
            for target, result in zip(attempted.values(), results, strict=True):
                if monitor.snmp.before_cold_start(target, result.at, result.started_monotonic):
                    skipped.add(target.node_id)
                else:
                    completed[target] = result
            nodes = await _stage_nodes(db, monitor.snmp.nodes, current, completed)
            published = await visible_map(db, None)
            views = await _map_keys(db, published)
            now = datetime.now(UTC)
            readings, events = await monitor.stage_snmp_parameters(db, nodes, now, thresholds)
            ports = dict(monitor.snmp.ports)
            for end in monitor.snmp.ports:
                target = current.get(end.node_id)
                previous = monitor.snmp.nodes.get(end.node_id)
                if target is None or target.address != end.address:
                    del ports[end]
                elif previous and previous.polling and not same_source(target, previous.target):
                    del ports[end]
            for target, result in completed.items():
                if target.node_id in nodes:
                    _poll_observations(ports, target, result)
            physical, link_events, confirm, measurements = await _stage_physical(
                db, monitor, published, views, ports
            )

        for node_id, previous in monitor.snmp.nodes.items():
            target = monitor.targets.get(node_id)
            if (
                node_id not in nodes
                and target is not None
                and str(target.ip_address) == previous.target.address
            ):
                active = current.get(node_id)
                if (
                    node_id in skipped
                    and active is not None
                    and same_source(active, previous.target)
                ):
                    nodes[node_id] = previous
                else:
                    nodes[node_id] = previous.stop() if previous.polling else previous
            discovered = await _stage_discovered_nodes(db, published, nodes, completed)
        traffic, payloads = _link_traffic_views(views, nodes, monitor.snmp.traffic, original_keys)
        async with monitor.bus.lock:
            changed = _install_physical(monitor, ports, physical, views[None])
            monitor.publish_snmp(
                nodes,
                now,
                readings,
                [*events, *link_events],
                physical_changed=changed,
                published=published,
            )
            monitor.snmp.traffic = traffic
            monitor.publish_link_traffic(payloads)
            for row, name in measurements:
                publish_stand_action(monitor.bus, stand_action_out(row, name))
        if discovered:
            await monitor.publish_discovered_nodes()
        return confirm


async def _interfaces(db: AsyncSession, node_id: int) -> list[Interface]:
    return list(await db.scalars(select(Interface).where(Interface.node_id == node_id)))


def _named_ends(node_id: int, address: str, interfaces: list[Interface]) -> dict[int, LinkEnd]:
    counts = Counter(row.name for row in interfaces)
    return {
        row.if_index: LinkEnd(
            node_id,
            row.name,
            address,
            row.if_index if not row.name or counts[row.name] > 1 else None,
        )
        for row in interfaces
    }


async def _confirm_ports(
    monitor: "IcmpMonitor",
    store: SnmpCommunityStore,
    stand: bool,
    keys: set[LinkKey],
    epoch: str,
    config: SnmpConfig,
) -> None:
    requests = {}
    async with monitor.sessions() as db:
        targets = await _targets(db, stand, store.snapshot)
        for node_id in {end.node_id for key in keys for end in (key.a, key.b)}:
            target = targets.get(node_id)
            if target is None:
                continue
            ends = {end for key in keys for end in (key.a, key.b) if end.iface}
            rows = _named_ends(node_id, target.address, await _interfaces(db, node_id))
            selected = {index: end for index, end in rows.items() if end in ends}
            if selected:
                requests[target] = selected
    if not requests:
        return
    poller = SnmpPoller()
    try:
        results = await asyncio.gather(
            *(poller.poll_status(target, config, list(ends)) for target, ends in requests.items())
        )
    finally:
        poller.close()
    async with monitor.writer:
        if not monitor.available or monitor.epoch != epoch:
            return
        async with monitor.sessions.begin() as db:
            current = await _targets(db, stand, store.snapshot)
            ports = dict(monitor.snmp.ports)
            affected = set()
            for (target, ends), result in zip(requests.items(), results, strict=True):
                actual = current.get(target.node_id)
                if actual is None or not same_source(target, actual):
                    continue
                if monitor.snmp.before_cold_start(
                    target, result.started_at, result.started_monotonic
                ):
                    continue
                rows = _named_ends(
                    target.node_id, target.address, await _interfaces(db, target.node_id)
                )
                for index, status in result.statuses.items():
                    end = ends[index]
                    if rows.get(index) == end:
                        apply_port(
                            ports,
                            end,
                            PortObservation(
                                status,
                                result.finished_at,
                                result.started_at,
                                index=index,
                            ),
                        )
                        affected.add(target.node_id)
            published = await visible_map(db, None)
            views = await _map_keys(db, published)
            physical, events, _, measurements = await _stage_physical(
                db, monitor, published, views, ports
            )
        async with monitor.bus.lock:
            changed = _install_physical(monitor, ports, physical, views[None])
            monitor.publish_port_status(affected, changed, events, published)
            for row, name in measurements:
                publish_stand_action(monitor.bus, stand_action_out(row, name))


async def handle_link_trap(monitor: "IcmpMonitor", trap: "AcceptedTrap") -> None:
    status = trap.oper_status
    if status is None or trap.if_index is None:
        return
    try:
        neighbor = await _apply_link_trap(monitor, trap, status)
        if neighbor is not None:
            await probe_neighbor(monitor, neighbor)
    except Exception:
        logger.exception("Ошибка обработки состояния порта из SNMP-трапа узла %s", trap.node_id)


async def _apply_link_trap(monitor: "IcmpMonitor", trap: "AcceptedTrap", status: int) -> int | None:
    async with monitor.writer:
        if monitor.published_node_at(trap.source_ip) != trap.node_id:
            return None
        async with monitor.sessions.begin() as db:
            address = str(trap.source_ip)
            published = await visible_map(db, None)
            if not any(
                node["id"] == trap.node_id and node["ip_address"] == address
                for node in published["nodes"]
            ):
                return None
            interfaces = await _interfaces(db, trap.node_id)
            end = _named_ends(trap.node_id, address, interfaces).get(trap.if_index)
            if end is None:
                return None
            ports = dict(monitor.snmp.ports)
            observation = PortObservation(
                status,
                trap.received_at,
                trap.received_at,
                trap.order,
                trap.if_index,
            )
            apply_port(ports, end, observation)
            if ports[end] is observation:
                next(
                    row for row in interfaces if row.if_index == trap.if_index
                ).oper_status = status
            views = await _map_keys(db, published)
            matches = [key for key in views[None] if end in (key.a, key.b)]
            physical, events, _, measurements = await _stage_physical(
                db, monitor, published, views, ports
            )
            known = await known_interfaces(db, trap.node_id)
        async with monitor.bus.lock:
            old = monitor.snmp.nodes.get(trap.node_id)
            if old is None or old.target.address != address:
                monitor.snmp.nodes[trap.node_id] = NodeSnmp(
                    SnmpTarget(trap.node_id, address, None),
                    trap.received_at,
                    interfaces=known,
                    polling=False,
                )
            changed = _install_physical(monitor, ports, physical, views[None])
            monitor.publish_port_status({trap.node_id}, changed, events, published)
            for row, name in measurements:
                publish_stand_action(monitor.bus, stand_action_out(row, name))
        if len(matches) == 1:
            key = matches[0]
            return key.b.node_id if key.a == end else key.a.node_id
        return None


async def poll_nodes_snmp(
    monitor: "IcmpMonitor", community_store: SnmpCommunityStore, *, stand: bool
) -> None:
    poller = SnmpPoller()
    confirmations: set[asyncio.Task] = set()
    try:
        while True:
            async with monitor.writer, monitor.sessions() as db:
                settings = await read_monitoring_settings(db)
                config = settings.snmp
                epoch = monitor.epoch
                communities = community_store.snapshot
                targets = await _targets(db, stand, communities)
                published = await visible_map(db, None)
                keys = {key for keys in (await _map_keys(db, published)).values() for key in keys}
                lldp_nodes = {
                    node["id"]
                    for node in published["nodes"]
                    if node["type"] == "switch"
                    and (target := targets.get(node["id"])) is not None
                    and target.address == node["ip_address"]
                }
                for node_id, target in targets.items():
                    old = monitor.snmp.nodes.get(node_id)
                    if old and same_source(old.target, target):
                        targets[node_id] = replace(target, previous_uptime=old.uptime)
            results = await poller.poll(list(targets.values()), config, lldp_nodes=lldp_nodes)
            confirm = await _apply_cycle(
                monitor, stand, targets, results, keys, epoch, settings.thresholds, community_store
            )
            if confirm:
                task = asyncio.create_task(
                    _run_confirmation(monitor, community_store, stand, confirm, epoch, config)
                )
                confirmations.add(task)
                task.add_done_callback(confirmations.discard)
            await asyncio.sleep(config.poll_interval_s)
    finally:
        for task in confirmations:
            task.cancel()
        await asyncio.gather(*confirmations, return_exceptions=True)
        poller.close()


async def _run_confirmation(
    monitor: "IcmpMonitor",
    store: SnmpCommunityStore,
    stand: bool,
    keys: set[LinkKey],
    epoch: str,
    config: SnmpConfig,
) -> None:
    try:
        await _confirm_ports(monitor, store, stand, keys, epoch, config)
    except Exception:
        logger.exception("Ошибка внеочередного опроса портов SNMP")
