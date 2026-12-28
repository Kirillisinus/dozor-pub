"""Хранение и публикация результатов ICMP в порядке завершения проб."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from ipaddress import IPv4Address, IPv4Network
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from dozor.availability_notifications import (
    pending_notifications,
    publish_notification,
    update_dependents,
)
from dozor.bus import EventBus
from dozor.codes import Severity, State
from dozor.icmp_minutes import accumulate_minute, finalize_minutes
from dozor.icmp_settings import read_monitoring_root
from dozor.icmp_state import (
    Decision,
    Effective,
    EventType,
    advance,
    classify_transition,
)
from dozor.icmp_topology import MonitoringTopology
from dozor.icmp_types import IcmpConfig, IcmpProbe
from dozor.icmp_window import IcmpWindow, LossAction, LossWindow
from dozor.map_schemas import STATE_TO_API
from dozor.mapdata import edit_session, take_snapshot
from dozor.models import AvailabilityNotification, Event, Link, Node, NodeState
from dozor.monitoring_history import MonitoringHistory
from dozor.monitoring_params import (
    JOURNAL_EVENTS,
    PARAMETER_EVENTS,
    SNMP_JOURNAL_EVENTS,
    combined_state,
    evaluate,
    transition_type,
)
from dozor.monitoring_settings import MonitoringThresholds, read_thresholds
from dozor.snmp_state import NodeSnmp, SnmpState
from dozor.stand_control import publish_stand_action, stand_action_out
from dozor.stand_measurements import StandMeasurements
from dozor.stream import node_state_frame
from dozor.vk_notifications import NETWORK_ALARM_TITLES

MONITORING_NETWORK = IPv4Network("10.10.0.0/24")


def utc_text(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z") if value else None


def event_payload(event: Event) -> dict:
    payload = {
        "id": str(event.id),
        "node_id": event.node_id,
        "type": event.type,
        "occurred_at": utc_text(event.occurred_at),
        "message": event.message,
        "parameter": event.parameter,
        "value": event.value,
        "old_state": STATE_TO_API[State(event.old_state)] if event.old_state is not None else None,
        "new_state": STATE_TO_API[State(event.new_state)] if event.new_state is not None else None,
    }
    if event.type in SNMP_JOURNAL_EVENTS:
        payload["link_id"] = event.link_id
        payload["severity"] = event.severity
    return payload


@dataclass(frozen=True)
class Reading:
    progress: Decision = Decision(State.NO_DATA)
    changed_at: datetime | None = None
    last_seen: datetime | None = None
    window: IcmpWindow = IcmpWindow()

    effective: Effective = Effective()
    causes: tuple[int, ...] = ()
    uncertain: bool = False
    recheck_after: datetime | None = None
    rechecked: bool = False
    loss: LossWindow = LossWindow()
    loss_size: int = 20
    utilization_state: State | None = None
    rtt_state: State | None = None
    loss_state: State | None = None

    @property
    def state(self) -> State:
        return combined_state(
            self.effective.state, (self.utilization_state, self.rtt_state, self.loss_state)
        )

    @property
    def current_rtt_ms(self) -> float | None:
        if self.window.samples and self.window.samples[-1] is not None:
            return self.window.mean_rtt_ms
        return None

    def payload(self, node_id: int, causes: tuple[str, ...] = ()) -> dict:
        return {
            "node_id": node_id,
            "state": STATE_TO_API[self.state],
            "availability_state": STATE_TO_API[self.effective.state],
            "blocked_by": causes,
            "changed_at": utc_text(self.changed_at),
            "last_seen": utc_text(self.last_seen),
            "mean_rtt_ms": self.current_rtt_ms,
            "loss_ratio": self.loss.ratio,
        }


@dataclass(eq=False, frozen=True)
class Target:
    node_id: int
    ip_address: IPv4Address


class IcmpMonitor:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], bus: EventBus) -> None:
        self.snmp = SnmpState()
        self.probe_order: dict[int, asyncio.Future[None]] = {}
        self.icmp_config: IcmpConfig | None = None
        self.thresholds = MonitoringThresholds()
        self.history = MonitoringHistory()
        self.public_nodes: set[tuple[int, str]] | None = None
        self.edit_user_id: int | None = None
        self.sessions = sessions
        self.bus = bus
        self.vk_event_sink: Callable[[list[dict], dict], None] | None = None
        self.measurements = StandMeasurements()
        self.writer = self.measurements.writer
        self.pending_probes: set[asyncio.Task[bool]] = set()
        self.epoch = str(uuid4())
        self.revision = 0
        self.event_cursor = 0
        self.notification_cursor = 0
        self.map_revision = 0
        self.available = True
        self.targets: dict[int, Target] = {}
        self.active_series: dict[int, Target] = {}
        self.readings: dict[int, Reading] = {}
        self.topology = MonitoringTopology.build(None, (), ())
        self.names: dict[int, str] = {}
        self.switches: set[int] = set()
        self.series_started: dict[int, datetime] = {}
        self.completed: dict[int, datetime] = {}
        self.failed_checks: set[int] = set()
        self.notification_since: dict[int, datetime] = {}

    def ready(self) -> dict:
        return {
            "epoch": self.epoch,
            "event_cursor": str(self.event_cursor),
            "notification_cursor": str(self.notification_cursor),
        }

    def snapshot(self) -> dict:
        now = datetime.now(UTC)
        return {
            **self.ready(),
            "as_of": utc_text(now),
            "revision": self.revision,
            "map_revision": self.map_revision,
            "nodes": [
                self._node_payload(node_id, reading) for node_id, reading in self.readings.items()
            ],
            "events": [],
            "notifications": [],
        }

    def publish_link_traffic(self, views: dict[int | None, list[dict]]) -> None:
        """Одна ревизия цикла для всех версий карты, под блокировкой шины."""
        if not any(views.values()):
            return
        self.revision += 1
        editor = next((user_id for user_id in views if user_id is not None), None)
        for owner, links in views.items():
            if links:
                self.bus.publish(
                    {
                        "type": "link_traffic",
                        "only_user_id": owner,
                        "exclude_user_id": editor if owner is None else None,
                        "data": {"epoch": self.epoch, "revision": self.revision, "links": links},
                    }
                )

    async def initialize(self) -> None:
        async with self.writer:
            async with self.sessions() as db:
                await finalize_minutes(db, datetime.now(UTC))
                await self.measurements.reconcile(db)
                await db.commit()
            await self._reload(reset=True)

    def published_node_at(self, address: IPv4Address) -> int | None:
        if not self.available:
            return None
        if self.public_nodes is not None:
            ip = str(address)
            return next(
                (node_id for node_id, public_ip in self.public_nodes if public_ip == ip), None
            )
        return next(
            (target.node_id for target in self.targets.values() if target.ip_address == address),
            None,
        )

    def submit_probe(
        self,
        target: Target,
        probe: IcmpProbe,
        config: IcmpConfig,
        *,
        started_at: datetime | None = None,
        urgent: bool = False,
        before: asyncio.Future[None] | None = None,
    ) -> asyncio.Task[bool]:
        async def apply() -> bool:
            if before is not None:
                await asyncio.shield(before)
            if urgent:
                return await self.accept(target, probe, config, started_at=started_at, urgent=True)
            return await self.accept(target, probe, config)

        write = asyncio.create_task(apply())
        self.pending_probes.add(write)
        write.add_done_callback(self.pending_probes.discard)
        return write

    async def close_minutes(self, now: datetime) -> None:
        # Учесть пробы, завершённые до сигнала, даже если их задачи ещё не получили блокировку.
        if self.pending_probes:
            await asyncio.wait(tuple(self.pending_probes))
        async with self.writer, self.sessions.begin() as db:
            await finalize_minutes(db, now)

    async def targets_for_tick(self) -> list[Target]:
        async with self.writer:
            try:
                await self._reload(reset=not self.available)
            except BaseException:
                await self._invalidate()
                raise
            return list(self.targets.values())

    def start_series(self, target: Target, started_at: datetime) -> None:
        self.active_series[target.node_id] = target
        self.series_started[target.node_id] = started_at

    async def finish_series(self, target: Target) -> None:
        async with self.writer:
            node_id = target.node_id
            if self.active_series.get(node_id) is not target:
                return
            self.active_series.pop(node_id)
            self.series_started.pop(node_id, None)
            if self.available and self.targets.get(node_id) is target:
                now = datetime.now(UTC)
                self.completed[node_id] = now
                self.failed_checks.add(node_id)
                previous = self.readings[node_id]
                readings = dict(self.readings)
                readings[node_id] = replace(
                    previous,
                    progress=replace(previous.progress, misses=0, retry=False, event=None),
                    rechecked=False,
                )
                try:
                    await self._refresh(now, readings=readings)
                except BaseException:
                    await self._invalidate()
                    raise

    def _node_payload(self, node_id: int, reading: Reading) -> dict:
        address = str(self.targets[node_id].ip_address)
        snmp = self.snmp.nodes.get(node_id)
        if snmp is not None and snmp.target.address != address:
            snmp = None
        return {
            **reading.payload(node_id, tuple(self.names[cause] for cause in reading.causes)),
            "ip_address": address,
            "snmp": self.snmp.node_payload(node_id, address),
            "utilization_stale": self._utilization_stale(reading, snmp),
        }

    async def stage_snmp_parameters(self, db, nodes, now, thresholds):
        readings = dict(self.readings)
        events = []
        for node_id, result in nodes.items():
            target = self.targets.get(node_id)
            if target is None or str(target.ip_address) != result.target.address:
                continue
            readings[node_id] = self._evaluate_parameters(
                node_id,
                self.names[node_id],
                readings[node_id],
                thresholds,
                now,
                events,
                utilization=result.utilization_pct,
            )
        db.add_all(events)
        await db.flush()
        return readings, [event_payload(event) for event in events]

    def publish_snmp(
        self,
        nodes: dict[int, NodeSnmp],
        now: datetime,
        readings,
        events,
        *,
        physical_changed: bool = False,
        published: dict | None = None,
    ) -> None:
        self.history.prune(now)
        previous = self.snmp.nodes
        self.snmp.nodes = nodes
        changed = any(
            row.state != self.readings[node].state
            or self._utilization_stale(self.readings[node], previous.get(node))
            != self._utilization_stale(row, nodes.get(node))
            for node, row in readings.items()
        )
        self.readings = readings
        for node_id, result in nodes.items():
            target = self.targets.get(node_id)
            if target is None or str(target.ip_address) != result.target.address:
                continue
            old = previous.get(node_id)
            if result is old:
                continue
            if result.polling or (old and old.polling):
                at = result.attempted_at if result.polling else now
                point = self.history.append(
                    (node_id, result.target.address), "utilization", at, result.utilization_pct
                )
                self._publish(node_id, self.readings[node_id], {"utilization": [point]})

        self._publish_journal(changed or physical_changed, events, published)

    def publish_port_status(
        self,
        node_ids: set[int],
        map_changed: bool,
        events: list[dict],
        published: dict | None = None,
    ) -> None:
        for node_id in node_ids:
            if node_id in self.readings:
                self._publish(node_id, self.readings[node_id])
        self._publish_journal(map_changed, events, published)

    @staticmethod
    def _utilization_stale(reading: Reading, snmp: NodeSnmp | None) -> bool:
        return (
            snmp.utilization_pct is None
            if snmp is not None
            else reading.utilization_state is not None
        )

    def map_states(self) -> dict[int, tuple[str, State, State, bool]]:
        return {
            node_id: (
                str(self.targets[node_id].ip_address),
                reading.state,
                reading.effective.state,
                self._utilization_stale(reading, self.snmp.nodes.get(node_id)),
            )
            for node_id, reading in self.readings.items()
        }

    def classify_readings(
        self,
        readings: dict[int, Reading],
        targets: dict[int, Target],
        topology: MonitoringTopology,
        now: datetime,
        *,
        done: int | None = None,
        probe: IcmpProbe | None = None,
    ) -> tuple[dict[int, Reading], dict[int, EventType]]:
        failed = {node for node, row in readings.items() if row.progress.state == State.ALARM}
        unknown = {
            node
            for node, row in readings.items()
            if row.progress.state == State.NO_DATA
            or (node != done and self.active_series.get(node) is targets[node])
        }
        result = topology.classify(failed, unknown)
        blocked = topology.blocked_paths(failed)
        possibly_blocked = topology.blocked_paths(failed | unknown)
        updated, events = {}, {}
        for node, row in readings.items():
            recheck_after = row.recheck_after
            if node in result.primary and row.effective.suppressed and recheck_after is None:
                # После восстановления пути подтвердить, что узел всё ещё не отвечает.
                if not row.causes or any(
                    cause in readings and readings[cause].progress.state == State.OK
                    for cause in row.causes
                ):
                    recheck_after = now
            uncertain = node in result.uncertain or (
                node in result.primary
                and row.effective.suppressed
                and (row.progress.replies > 0 or (recheck_after is not None and not row.rechecked))
            )
            effective, event = classify_transition(
                row.effective,
                row.progress.state,
                secondary=None if uncertain else node in result.secondary,
            )
            causes = row.causes if uncertain else result.secondary.get(node, ())
            fresh = (probe.rtt_ms,) if probe is not None and probe.node_id == node else ()
            action: LossAction = "admit"
            if event == "NODE_UP":
                action = "up"
            elif effective.primary_alarm_open:
                action = "down"
            elif effective.suppressed and not uncertain:
                action = "discard"
            elif fresh and fresh[0] is not None:
                action = "admit"
            elif uncertain or (node in possibly_blocked and node not in blocked):
                action = "hold"
            elif node in blocked:
                action = "discard"
            elif row.progress.retry:
                action = "hold"
            elif effective.state != State.OK:
                action = "discard"
            updated[node] = replace(
                row,
                loss=row.loss.advance(action, fresh, row.loss_size),
                effective=effective,
                causes=tuple(cause for cause in causes if cause in targets),
                uncertain=uncertain,
                recheck_after=recheck_after if uncertain and effective.suppressed else None,
                rechecked=row.rechecked and uncertain,
                changed_at=now if effective != row.effective else row.changed_at,
            )
            if event:
                events[node] = event
        return updated, events

    async def _reload(
        self,
        *,
        reset: bool = False,
        map_changed: bool = False,
    ) -> None:
        now = datetime.now(UTC)
        async with self.sessions() as db:
            rows = (
                await db.execute(select(Node, NodeState).outerjoin(NodeState).order_by(Node.id))
            ).all()
            links = (await db.execute(select(Link.node_a_id, Link.node_b_id))).all()
            root = await read_monitoring_root(db)
            topology = MonitoringTopology.build(
                root.resolved_root_node_id,
                (node.id for node, _ in rows if node.type in {"switch", "ap"}),
                links,
            )
            names = {node.id: node.name for node, _ in rows}
            switches = {node.id for node, _ in rows if node.type == "switch"}
            edit = await edit_session(db)
            targets, readings = self._load_readings(rows, reset)
            cursor, notice_cursor = self.event_cursor, self.notification_cursor
            if reset:
                await self._restore_parameter_states(db, readings)
                cursor = (
                    await db.scalar(
                        select(func.max(Event.id)).where(Event.type.in_(JOURNAL_EVENTS))
                    )
                    or 0
                )
                notice_cursor = (
                    await db.scalar(select(func.max(AvailabilityNotification.publication_id))) or 0
                )
            updated, transitions = self.classify_readings(readings, targets, topology, now)
            thresholds = await read_thresholds(db)
            events, notices, measurements = await self._save_classification(
                db,
                readings,
                updated,
                transitions,
                now,
                topology,
                targets,
                names,
                switches,
                thresholds,
            )
            published = await self._vk_map(db, events) if not reset else None
            await self._commit(db)
        async with self.bus.lock:
            self.event_cursor, self.notification_cursor = cursor, notice_cursor
            self.thresholds = thresholds
            if reset:
                self.epoch, self.revision, self.map_revision = str(uuid4()), 0, 0
                previous = self.snmp.nodes
                self.snmp = SnmpState()
                self.snmp.nodes = {
                    node_id: replace(row.stop(), polling=row.polling)
                    for node_id, row in previous.items()
                    if node_id in targets and row.target.address == str(targets[node_id].ip_address)
                }
                self.bus.disconnect()
            changed = (
                map_changed
                or targets != self.targets
                or names != self.names
                or topology.neighbors != self.topology.neighbors
            )
            renamed = {node for node in names if names[node] != self.names.get(node)}
            self.targets, self.topology = targets, topology
            self.edit_user_id = edit.user_id if edit else None
            self.public_nodes = (
                {(node["id"], node["ip_address"]) for node in edit.data["nodes"]} if edit else None
            )
            self.history.prune(now)
            self.names, self.switches = names, switches
            self._publish_changes(
                updated, events, notices, measurements, changed, renamed, published=published
            )
            self.available = True

    async def publish_discovered_nodes(self) -> None:
        await self._reload(map_changed=True)

    @staticmethod
    async def _restore_parameter_states(db: AsyncSession, readings: dict[int, Reading]) -> None:
        rows = await db.execute(
            select(Event.node_id, Event.parameter, Event.new_state)
            .where(
                Event.node_id.in_(readings),
                Event.parameter.in_(MonitoringThresholds.model_fields),
                Event.type.in_(PARAMETER_EVENTS.values()),
            )
            .distinct(Event.node_id, Event.parameter)
            .order_by(Event.node_id, Event.parameter, Event.id.desc())
        )
        for node_id, parameter, state in rows:
            readings[node_id] = replace(readings[node_id], **{f"{parameter}_state": State(state)})

    def _load_readings(self, rows, reset: bool) -> tuple[dict[int, Target], dict[int, Reading]]:
        targets, readings = {}, {}
        for node, state in rows:
            node_id, ip = node.id, IPv4Address(node.ip_address)
            old = self.targets.get(node_id)
            if old and old.ip_address == ip:
                targets[node_id] = old
                if not reset:
                    readings[node_id] = self.readings[node_id]
                    continue
            else:
                targets[node_id] = Target(node_id, ip)
            self.completed.pop(node_id, None)
            self.failed_checks.discard(node_id)
            readings[node_id] = (
                Reading(
                    Decision(State(state.probe_state)),
                    state.changed_at,
                    state.last_seen,
                    effective=Effective(
                        State(state.state), state.suppressed, state.primary_alarm_open
                    ),
                )
                if state is not None
                else Reading()
            )
        for removed in self.targets.keys() - targets.keys():
            self.completed.pop(removed, None)
            self.failed_checks.discard(removed)
        return targets, readings

    async def _invalidate(self) -> None:
        async with self.bus.lock:
            self.available = False
            self.bus.disconnect()

    async def _commit(self, db: AsyncSession) -> None:
        # Ошибка flush гарантирует, что транзакция ещё не зафиксирована.
        await db.flush()
        try:
            await db.commit()
        except BaseException:
            await self._invalidate()
            raise

    @asynccontextmanager
    async def edit_nodes(
        self,
        db: AsyncSession,
        *,
        map_changed: bool = True,
    ) -> AsyncIterator[None]:
        async with self.writer:
            try:
                yield
                await self._commit(db)
            except BaseException:
                await db.rollback()
                raise
            try:
                await self._reload(reset=not self.available, map_changed=map_changed)
            except BaseException:
                await self._invalidate()
                raise

    def _publish(self, node_id: int, reading: Reading, history_points: dict | None = None) -> None:
        self.revision += 1
        now = datetime.now(UTC)
        node = self._node_payload(node_id, reading)
        frame = node_state_frame(self.epoch, self.revision, node, history_points, utc_text(now))
        if self.public_nodes is not None and (node_id, node["ip_address"]) not in self.public_nodes:
            frame["monitoring_user_id"] = self.edit_user_id
        self.bus.publish(frame)

    def _publish_changes(
        self,
        readings,
        events,
        notices,
        measurements,
        map_changed=False,
        renamed=(),
        probe: IcmpProbe | None = None,
        published: dict | None = None,
    ) -> None:
        previous, self.readings = self.readings, readings
        for node_id, reading in readings.items():
            old = previous.get(node_id)
            if probe is not None and probe.node_id == node_id:
                point = self.history.append(
                    (node_id, str(probe.ip_address)),
                    "rtt",
                    probe.finished_at,
                    reading.current_rtt_ms,
                )
                self._publish(node_id, reading, {"rtt": [point]})
            elif reading != old or set(reading.causes).intersection(renamed):
                self._publish(node_id, reading)
            if old is None or (old.state, old.effective.state) != (
                reading.state,
                reading.effective.state,
            ):
                map_changed = True
        self._publish_journal(map_changed, events, published)
        for notice in notices:
            self.notification_cursor = int(notice["id"])
            self.bus.publish({"type": "availability_notification", "data": notice})
        for row, name in measurements:
            publish_stand_action(self.bus, stand_action_out(row, name))

    async def _vk_map(self, db: AsyncSession, events: list[dict]) -> dict | None:
        if self.vk_event_sink is None or not any(e["type"] in NETWORK_ALARM_TITLES for e in events):
            return None
        edit = await edit_session(db)
        return edit.data if edit else await take_snapshot(db)

    def _publish_journal(
        self, map_changed: bool, events: list[dict], published: dict | None = None
    ) -> None:
        if self.vk_event_sink is not None and published is not None and events:
            addresses = {row["id"]: row["ip_address"] for row in published["nodes"]}
            self.vk_event_sink(
                [
                    event
                    for event in events
                    if event["type"] in NETWORK_ALARM_TITLES
                    and (
                        event.get("link_id") is not None
                        or (
                            (target := self.targets.get(event["node_id"])) is not None
                            and addresses.get(target.node_id) == str(target.ip_address)
                        )
                    )
                ],
                published,
            )
        if map_changed:
            self.map_revision += 1
            self.bus.publish(
                {
                    "type": "map_changed",
                    "data": {"epoch": self.epoch, "map_revision": self.map_revision},
                }
            )
        for event in events:
            self.event_cursor = int(event["id"])
            if event["type"] in SNMP_JOURNAL_EVENTS:
                # События SNMP создаются по опубликованной карте.
                self.bus.publish({"type": "monitoring_event", "data": event})
                continue
            kind = "parameter_event" if event["type"].startswith("PARAM_") else "availability_event"
            frame = {"type": kind, "data": event}
            target = self.targets.get(event["node_id"])
            if (
                kind == "parameter_event"
                and target is not None
                and self.public_nodes is not None
                and (target.node_id, str(target.ip_address)) not in self.public_nodes
            ):
                frame["only_user_id"] = self.edit_user_id
            self.bus.publish(frame)

    async def accept(
        self,
        target: Target,
        probe: IcmpProbe,
        config: IcmpConfig,
        *,
        started_at: datetime | None = None,
        urgent: bool = False,
    ) -> bool:
        async with self.writer:
            node_id = probe.node_id
            if not self.available or self.targets.get(node_id) is not target:
                return False
            previous = self.readings[node_id]
            reply = probe.rtt_ms is not None
            decision = advance(previous.progress, reply, config.retry_count, config.recovery_count)
            now = max(
                probe.finished_at,
                self.completed.get(node_id, probe.finished_at),
                previous.last_seen or probe.finished_at,
            )
            fresh_miss = (
                not reply
                and previous.recheck_after is not None
                and ((started_at or now) if urgent else self.series_started.get(node_id, now))
                >= previous.recheck_after
            )
            if fresh_miss:
                misses = previous.progress.misses + 1
                if misses <= config.retry_count:
                    decision = replace(decision, misses=misses, retry=True)
            readings = dict(self.readings)
            readings[node_id] = replace(
                previous,
                progress=decision,
                last_seen=now if reply else previous.last_seen,
                window=previous.window.append(probe.rtt_ms, config.loss_window),
                loss_size=config.loss_window,
                rechecked=fresh_miss and not decision.retry,
            )
            done = None
            if not decision.retry:
                done = node_id
            try:
                accepted = await self._refresh(now, readings=readings, probe=probe, done=done)
            except BaseException:
                await self._invalidate()
                raise
            if not urgent and (done is not None or not accepted):
                self.active_series.pop(node_id, None)
                self.series_started.pop(node_id, None)
            return accepted and decision.retry

    async def _refresh(
        self,
        now: datetime,
        *,
        readings: dict[int, Reading],
        probe: IcmpProbe | None = None,
        done: int | None = None,
    ) -> bool:
        updated, events = self.classify_readings(
            readings,
            self.targets,
            self.topology,
            now,
            done=done,
            probe=probe,
        )
        async with self.sessions() as db:
            if probe is not None:
                node = await db.get(Node, probe.node_id, with_for_update=True)
                if node is None or IPv4Address(node.ip_address) != probe.ip_address:
                    return False
                if done is not None:
                    self.completed[done] = now
                    self.failed_checks.discard(done)
                await accumulate_minute(db, probe)
            events, notices, measurements = await self._save_classification(
                db,
                self.readings,
                updated,
                events,
                now,
                self.topology,
                self.targets,
                self.names,
                self.switches,
                self.thresholds,
                probe,
            )
            published = await self._vk_map(db, events)
            await self._commit(db)
        async with self.bus.lock:
            self._publish_changes(
                updated, events, notices, measurements, probe=probe, published=published
            )
        return True

    async def _save_classification(
        self,
        db,
        previous,
        readings,
        transitions,
        now,
        topology,
        targets,
        names,
        switches,
        thresholds,
        probe=None,
    ) -> tuple[list[dict], list[dict], list]:
        events = []
        parameter_events = []
        for node_id, current in readings.items():
            old = previous.get(node_id, Reading())
            loss = current.loss
            loss_value = None
            if loss is not old.loss and loss.samples and not loss.pending:
                loss_value = 100 * loss.ratio
            readings[node_id] = self._evaluate_parameters(
                node_id,
                names[node_id],
                current,
                thresholds,
                now,
                parameter_events,
                rtt=current.current_rtt_ms
                if probe is not None and probe.node_id == node_id
                else None,
                loss=loss_value,
            )
            if old != current:
                await self._store_reading(db, node_id, current, now)
            if event_type := transitions.get(node_id):
                event = self._new_event(node_id, names[node_id], old, current, event_type, now)
                db.add(event)
                events.append(event)
        await db.flush()
        for event in events:
            if event.type != "NODE_UNREACHABLE":
                db.add(AvailabilityNotification(event_id=event.id, confirmed_dependent_ids=[]))
                self.notification_since[event.id] = self.series_started.get(event.node_id, now)
        await db.flush()
        notices = await self._ready_notifications(db, readings, topology, targets, names, switches)
        measurements = []
        for event in events:
            if event.type != "NODE_UNREACHABLE" and event.node_id not in self.measurements.pending:
                measurements.extend(await self.measurements.reconcile(db, event.node_id))
        db.add_all(parameter_events)
        await db.flush()
        return (
            [event_payload(event) for event in (*events, *parameter_events)],
            notices,
            measurements,
        )

    @staticmethod
    def _evaluate_parameters(
        node_id: int,
        name: str,
        reading: Reading,
        thresholds: MonitoringThresholds,
        now: datetime,
        events: list[Event],
        *,
        utilization: float | None = None,
        rtt: float | None = None,
        loss: float | None = None,
    ) -> Reading:
        fields = {}
        for parameter, label, value in (
            ("utilization", "Загрузка", utilization),
            ("rtt", "Время ответа", rtt),
            ("loss", "Потери", loss),
        ):
            field = f"{parameter}_state"
            old = getattr(reading, field)
            current = evaluate(
                old, value, getattr(thresholds, parameter), relative=parameter == "rtt"
            )
            fields[field] = current
            if event_type := transition_type(old, current):
                events.append(
                    Event(
                        node_id=node_id,
                        occurred_at=now,
                        type=event_type,
                        severity={
                            State.OK: Severity.INFO,
                            State.WARNING: Severity.WARNING,
                            State.ALARM: Severity.ALARM,
                        }[current],
                        old_state=State.NO_DATA if old is None else old,
                        new_state=current,
                        message=f"{name}: {label.lower()}",
                        parameter=parameter,
                        value=value,
                    )
                )
        return replace(reading, **fields)

    @staticmethod
    async def _store_reading(db, node_id: int, reading: Reading, now: datetime) -> None:
        row = await db.get(NodeState, node_id)
        if row is None:
            row = NodeState(node_id=node_id)
            db.add(row)
        row.state = reading.effective.state
        row.probe_state = reading.progress.state
        row.suppressed = reading.effective.suppressed
        row.primary_alarm_open = reading.effective.primary_alarm_open
        row.changed_at = reading.changed_at or now
        row.last_seen = reading.last_seen

    @staticmethod
    def _new_event(node_id, name, old, current, event_type, now) -> Event:
        messages = {
            "NODE_DOWN": "обнаружен отказ",
            "NODE_UP": "связь восстановлена",
            "NODE_UNREACHABLE": "узел недостижим",
        }
        return Event(
            node_id=node_id,
            type=event_type,
            occurred_at=now,
            severity=Severity.ALARM if event_type == "NODE_DOWN" else Severity.INFO,
            old_state=old.effective.state,
            new_state=current.effective.state,
            message=f"{name}: {messages[event_type]}",
        )

    async def _ready_notifications(
        self,
        db,
        readings,
        topology,
        targets,
        names,
        switches,
    ) -> list[dict]:
        blocked = set()
        payloads = []
        pending = await pending_notifications(db)
        latest = {event.node_id: event.id for _, event in pending if event.type == "NODE_DOWN"}
        for row, event in pending:
            node_id = event.node_id
            if node_id in blocked:
                continue
            switch_name = None
            if event.type == "NODE_DOWN" and node_id in switches:
                switch_name = names[node_id]
                dependents = topology.dependents(node_id)
                required = {
                    node for node in dependents if targets[node].ip_address in MONITORING_NETWORK
                }
                suppressed = {
                    node
                    for node in required - self.failed_checks
                    if not readings[node].uncertain
                    and node_id in readings[node].causes
                    and latest[node_id] == event.id
                }
                since = self.notification_since.get(event.id, event.occurred_at)
                if not update_dependents(row, required, suppressed, self.completed, since):
                    blocked.add(node_id)
                    continue
            payloads.append(await publish_notification(db, row, event, switch_name))
            self.notification_since.pop(event.id, None)
        return payloads
