"""Декодирование и допуск входящих SNMPv2c-трапов."""

import asyncio
import logging
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from ipaddress import IPv4Address
from itertools import count
from typing import TYPE_CHECKING, Annotated, Protocol

from pyasn1.codec.ber.decoder import decode
from pyasn1.error import PyAsn1Error
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pysnmp.proto.api import v2c

from dozor.snmp_community import SnmpCommunities
from dozor.snmp_monitor import STAND_NETWORK, _map_keys, handle_link_trap, publish_cold_start

if TYPE_CHECKING:
    from dozor.icmp_monitor import IcmpMonitor

TRAP_OID = (1, 3, 6, 1, 6, 3, 1, 1, 4, 1, 0)
COLD_START = "1.3.6.1.6.3.1.1.5.1"
LINK_TRAPS = {"1.3.6.1.6.3.1.1.5.3": 2, "1.3.6.1.6.3.1.1.5.4": 1}
IF_INDEX = (1, 3, 6, 1, 2, 1, 2, 2, 1, 1)
MAX_IF_INDEX = 2**31 - 1
TRAPS_PER_SECOND = 10
OidArc = Annotated[int, Field(ge=0, le=2**32 - 1)]
logger = logging.getLogger(__name__)


class CommunitySource(Protocol):
    @property
    def snapshot(self) -> SnmpCommunities: ...


class TrapFields(BaseModel):
    model_config = ConfigDict(strict=True)

    community: Annotated[bytes, Field(min_length=1, repr=False)]
    trap_oid: Annotated[tuple[OidArc, ...], Field(min_length=2, max_length=128)]
    if_index: Annotated[int, Field(gt=0, le=MAX_IF_INDEX)] | None


def _if_index(bindings: list[tuple]) -> int | None:
    matches = [(oid, value) for oid, value in bindings if oid[: len(IF_INDEX)] == IF_INDEX]
    if len(matches) != 1:
        return None
    oid, value = matches[0]
    if len(oid) != len(IF_INDEX) + 1 or value.tagSet != v2c.Integer.tagSet:
        return None
    index = int(value)
    return index if oid[-1] == index and 0 < index <= MAX_IF_INDEX else None


def decode_trap(data: bytes) -> TrapFields | None:
    try:
        message, remainder = decode(data, asn1Spec=v2c.Message())
        if remainder or int(v2c.apiMessage.get_version(message)) != 1:
            return None
        pdu = v2c.apiMessage.get_pdu(message)
        if not isinstance(pdu, v2c.SNMPv2TrapPDU):
            return None
        bindings = [(tuple(oid), value) for oid, value in v2c.apiPDU.get_varbinds(pdu)]
        trap_oids = [value for oid, value in bindings if oid == TRAP_OID]
        if len(trap_oids) != 1 or not isinstance(trap_oids[0], v2c.ObjectIdentifier):
            return None
        return TrapFields(
            community=v2c.apiMessage.get_community(message).asOctets(),
            trap_oid=tuple(trap_oids[0]),
            if_index=_if_index(bindings),
        )
    except (PyAsn1Error, RecursionError, ValidationError):
        return None


@dataclass(frozen=True)
class AcceptedTrap:
    node_id: int
    source_ip: IPv4Address
    trap_oid: str
    if_index: int | None
    received_at: datetime
    observed_at: float
    order: int

    @property
    def oper_status(self) -> int | None:
        return LINK_TRAPS.get(self.trap_oid)


async def handle_trap(monitor: "IcmpMonitor", trap: AcceptedTrap) -> None:
    if trap.trap_oid != COLD_START:
        await handle_link_trap(monitor, trap)
        return

    try:
        async with monitor.writer:
            if monitor.published_node_at(trap.source_ip) != trap.node_id:
                return
            async with monitor.sessions() as db:
                views = await _map_keys(db)
            async with monitor.bus.lock:
                changed = publish_cold_start(monitor, trap, views)
                monitor.publish_port_status({trap.node_id}, changed, [])
    except Exception:
        logger.exception("Ошибка обработки coldStart узла %s", trap.node_id)


class TrapAdmission:
    def __init__(
        self, published_node_at: Callable[[IPv4Address], int | None], communities: CommunitySource
    ) -> None:
        self._published_node_at = published_node_at
        self._communities = communities
        self._window: deque[tuple[float, int]] = deque()
        self._counts: Counter[int] = Counter()
        self._order = count(1)

    def accept(
        self, data: bytes, source: str, *, received_at: datetime, observed_at: float
    ) -> AcceptedTrap | None:
        try:
            source_ip = IPv4Address(source)
        except ValueError:
            return None
        if source_ip not in STAND_NETWORK:
            return None
        node_id = self._published_node_at(source_ip)
        if node_id is None:
            return None
        community = self._communities.snapshot.for_node(node_id)
        if not community:
            return None
        fields = decode_trap(data)
        if fields is None or fields.community != community.encode("utf-8"):
            return None

        while self._window and observed_at - self._window[0][0] >= 1:
            _, expired_node = self._window.popleft()
            self._counts[expired_node] -= 1
            if self._counts[expired_node] == 0:
                del self._counts[expired_node]
        if self._counts[node_id] >= TRAPS_PER_SECOND:
            return None
        self._window.append((observed_at, node_id))
        self._counts[node_id] += 1
        return AcceptedTrap(
            node_id,
            source_ip,
            ".".join(map(str, fields.trap_oid)),
            fields.if_index,
            received_at,
            observed_at,
            next(self._order),
        )


class SnmpTrapProtocol(asyncio.DatagramProtocol):
    def __init__(self, admission: TrapAdmission, on_trap: Callable[[AcceptedTrap], None]) -> None:
        self._admission = admission
        self._on_trap = on_trap
        self._loop = asyncio.get_running_loop()
        self.closed: asyncio.Future[None] = self._loop.create_future()

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        observed_at = self._loop.time()
        trap = self._admission.accept(
            data, addr[0], received_at=datetime.now(UTC), observed_at=observed_at
        )
        if trap is not None:
            self._on_trap(trap)

    def connection_lost(self, exc: Exception | None) -> None:
        if self.closed.done():
            return
        if exc is None:
            self.closed.set_result(None)
        else:
            self.closed.set_exception(exc)
