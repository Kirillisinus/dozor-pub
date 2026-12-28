"""Ограниченный по OID и параллелизму опрос IF-MIB по SNMP."""

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime
from ipaddress import IPv4Address, IPv4Network
from typing import Literal

from pysnmp.error import PySnmpError
from pysnmp.hlapi.v3arch.asyncio import (
    USM_AUTH_HMAC192_SHA256,
    USM_PRIV_CFB128_AES,
    CommunityData,
    ContextData,
    ObjectIdentity,
    ObjectType,
    SnmpEngine,
    UdpTransportTarget,
    UsmUserData,
    bulk_cmd,
    get_cmd,
)
from pysnmp.proto import errind
from pysnmp.proto.rfc1905 import EndOfMibView, NoSuchInstance, NoSuchObject

from dozor.monitoring_settings import SnmpConfig
from dozor.snmp_community import SnmpV3Profile
from dozor.snmp_rates import InterfaceSample, nominal_speed_bps

UPTIME = (1, 3, 6, 1, 2, 1, 1, 3, 0)
IF_ENTRY = (1, 3, 6, 1, 2, 1, 2, 2, 1)
IF_X_ENTRY = (1, 3, 6, 1, 2, 1, 31, 1, 1, 1)
COLUMNS = {
    "index": (*IF_ENTRY, 1),
    "description": (*IF_ENTRY, 2),
    "speed": (*IF_ENTRY, 5),
    "status": (*IF_ENTRY, 8),
    "in_errors": (*IF_ENTRY, 14),
    "out_errors": (*IF_ENTRY, 20),
    "name": (*IF_X_ENTRY, 1),
    "in_octets": (*IF_X_ENTRY, 6),
    "out_octets": (*IF_X_ENTRY, 10),
    "high_speed": (*IF_X_ENTRY, 15),
}
BULK_SIZE = 25
MAX_PAGES = 400
LLDP_MAX_PAGES = 8
LLDP_SYS_NAME = (1, 0, 8802, 1, 1, 2, 1, 4, 1, 1, 9)
LLDP_MAN_ADDR_IF_SUBTYPE = (1, 0, 8802, 1, 1, 2, 1, 4, 2, 1, 3)
LLDP_NETWORK = IPv4Network("10.10.0.0/24")
MAX_CONCURRENT = 8
MISSING = (EndOfMibView, NoSuchInstance, NoSuchObject)
Failure = Literal["timeout", "incomplete", "restart"]


@dataclass(frozen=True)
class SnmpTarget:
    node_id: int
    address: str
    community: str | None = field(repr=False)
    previous_uptime: int | None = None
    v3: SnmpV3Profile | None = field(default=None, repr=False)


@dataclass(frozen=True)
class SnmpPort:
    sample: InterfaceSample
    speed_bps: int | None
    oper_status: int | None
    in_errors: int | None
    out_errors: int | None


@dataclass(frozen=True)
class LldpNeighbor:
    address: IPv4Address
    name: str


@dataclass(frozen=True)
class SnmpResult:
    at: datetime
    uptime: int | None = None
    ports: tuple[SnmpPort, ...] = ()
    failure: Failure | None = None
    reset: bool = False
    finished_at: datetime | None = None
    started_monotonic: float | None = None
    neighbors: tuple[LldpNeighbor, ...] = ()


@dataclass(frozen=True)
class PortStatusResult:
    started_at: datetime
    finished_at: datetime
    statuses: dict[int, int | None]
    started_monotonic: float | None = None


class PollError(Exception):
    def __init__(self, reason: Failure = "incomplete") -> None:
        self.reason = reason


def _varbinds(response: tuple) -> list:
    indication, status, _, values = response
    if indication == errind.requestTimedOut:
        raise PollError("timeout")
    if indication or status or not values:
        raise PollError()
    return values


def _number(value: object) -> int | None:
    return int(value) if value is not None else None


def _port(target: SnmpTarget, index: int, columns: dict, uptime: int, now: float) -> SnmpPort:
    fields = {name: values.get(index) for name, values in columns.items()}
    name = fields["name"] or fields["description"]
    port_name = bytes(name).decode(errors="replace").strip() if name else None
    sample = InterfaceSample(
        target.address,
        index,
        port_name[:64] if port_name else None,
        uptime,
        now,
        _number(fields["in_octets"]),
        _number(fields["out_octets"]),
    )
    return SnmpPort(
        sample,
        nominal_speed_bps(_number(fields["high_speed"]), _number(fields["speed"])),
        _number(fields["status"]),
        _number(fields["in_errors"]),
        _number(fields["out_errors"]),
    )


class SnmpPoller:
    def __init__(self) -> None:
        self.engine = SnmpEngine()
        # PySNMP хранит ключи USM по имени пользователя и идентификатору агента.
        self._v3_engines: dict[SnmpV3Profile, SnmpEngine] = {}

    def close(self) -> None:
        self.engine.close_dispatcher()
        for engine in self._v3_engines.values():
            engine.close_dispatcher()

    async def poll(
        self, targets: list[SnmpTarget], config: SnmpConfig, *, lldp_nodes: set[int] | None = None
    ) -> list[SnmpResult]:
        active_profiles = {target.v3 for target in targets}
        for profile in self._v3_engines.keys() - active_profiles:
            self._v3_engines.pop(profile).close_dispatcher()
        limit = asyncio.Semaphore(MAX_CONCURRENT)

        async def limited(target: SnmpTarget) -> SnmpResult:
            async with limit:
                discover_lldp = lldp_nodes is not None and target.node_id in lldp_nodes
                return await self._poll_target(target, config, discover_lldp)

        return await asyncio.gather(*(limited(target) for target in targets))

    async def _uptime(self, args: tuple) -> int:
        values = _varbinds(
            await get_cmd(*args, ObjectType(ObjectIdentity(UPTIME)), lookupMib=False)
        )
        oid, value = values[0]
        if tuple(oid) != UPTIME or isinstance(value, MISSING):
            raise PollError()
        return int(value)

    async def _column(self, args: tuple, root: tuple[int, ...]) -> dict[int, object]:
        rows = await self._walk(args, root, MAX_PAGES, index_size=1)
        return {key[0]: value for key, value in rows.items()}

    async def _walk(
        self, args: tuple, root: tuple[int, ...], pages: int, *, index_size: int | None = None
    ) -> dict[tuple[int, ...], object]:
        values = {}
        cursor = root
        for _ in range(pages):
            entries = _varbinds(
                await bulk_cmd(
                    *args, 0, BULK_SIZE, ObjectType(ObjectIdentity(cursor)), lookupMib=False
                )
            )
            for oid, value in entries:
                key = tuple(oid)
                if isinstance(value, EndOfMibView) or key[: len(root)] != root:
                    return values
                index = key[len(root) :]
                if key <= cursor or (index_size is not None and len(index) != index_size):
                    raise PollError()
                cursor = key
                if not isinstance(value, MISSING):
                    values[index] = value
        raise PollError()

    async def _lldp_neighbors(self, args: tuple) -> tuple[LldpNeighbor, ...]:
        try:
            names = await self._walk(args, LLDP_SYS_NAME, LLDP_MAX_PAGES, index_size=3)
            if not names:
                return ()
            addresses = await self._walk(args, LLDP_MAN_ADDR_IF_SUBTYPE, LLDP_MAX_PAGES)
            neighbors = {}
            for index in addresses:
                if len(index) != 9 or index[3:5] != (1, 4) or any(x > 255 for x in index[5:]):
                    continue
                address = IPv4Address(bytes(index[5:]))
                if address not in LLDP_NETWORK or address in (
                    LLDP_NETWORK.network_address,
                    LLDP_NETWORK.broadcast_address,
                ):
                    continue
                value = names.get(index[:3])
                if value is None:
                    continue
                name = bytes(value).decode(errors="replace").replace("\0", "").strip()
                if name:
                    neighbors.setdefault(address, LldpNeighbor(address, name[:100]))
            return tuple(neighbors.values())
        except (PollError, OSError, PySnmpError, TypeError, ValueError):
            return ()

    async def _connection(self, target: SnmpTarget, config: SnmpConfig) -> tuple:
        transport = await UdpTransportTarget.create(
            (target.address, 161), timeout=config.timeout_s, retries=config.retry_count
        )
        profile = target.v3
        if profile is None:
            return self.engine, CommunityData(target.community, mpModel=1), transport, ContextData()
        engine = self._v3_engines.get(profile)
        if engine is None:
            engine = self._v3_engines[profile] = SnmpEngine()
        auth = UsmUserData(
            profile.user,
            profile.auth_key,
            profile.priv_key,
            authProtocol=USM_AUTH_HMAC192_SHA256,
            privProtocol=USM_PRIV_CFB128_AES,
        )
        return engine, auth, transport, ContextData()

    async def poll_status(
        self, target: SnmpTarget, config: SnmpConfig, indexes: list[int]
    ) -> PortStatusResult:
        started_monotonic = asyncio.get_running_loop().time()
        started = datetime.now(UTC)
        statuses: dict[int, int | None] = dict.fromkeys(indexes)
        try:
            args = await self._connection(target, config)
            objects = [ObjectType(ObjectIdentity((*COLUMNS["status"], index))) for index in indexes]
            for oid, value in _varbinds(await get_cmd(*args, *objects, lookupMib=False)):
                key = tuple(oid)
                if key[:-1] == COLUMNS["status"] and key[-1] in statuses:
                    statuses[key[-1]] = None if isinstance(value, MISSING) else int(value)
        except (PollError, OSError, PySnmpError, TypeError, ValueError):
            statuses = dict.fromkeys(indexes)
        return PortStatusResult(started, datetime.now(UTC), statuses, started_monotonic)

    async def _poll_target(
        self, target: SnmpTarget, config: SnmpConfig, discover_lldp: bool = False
    ) -> SnmpResult:
        reset = False
        loop = asyncio.get_running_loop()
        started_monotonic = loop.time()
        attempted_at = datetime.now(UTC)
        try:
            args = await self._connection(target, config)
            start = await self._uptime(args)
            reset = target.previous_uptime is not None and start < target.previous_uptime
            columns = {name: await self._column(args, root) for name, root in COLUMNS.items()}
            end = await self._uptime(args)
            if end < start:
                return SnmpResult(
                    attempted_at,
                    failure="restart",
                    reset=True,
                    finished_at=datetime.now(UTC),
                    started_monotonic=started_monotonic,
                )
            indexes = columns["index"]
            if any(index != int(value) or index < 1 for index, value in indexes.items()):
                raise PollError()
            if any(values.keys() - indexes.keys() for values in columns.values()):
                raise PollError()
            now = loop.time()
            ports = tuple(_port(target, index, columns, end, now) for index in indexes)
            finished_at = datetime.now(UTC)
            neighbors = await self._lldp_neighbors(args) if discover_lldp else ()
            return SnmpResult(
                attempted_at,
                end,
                ports,
                reset=reset,
                finished_at=finished_at,
                started_monotonic=started_monotonic,
                neighbors=neighbors,
            )
        except PollError as error:
            return SnmpResult(
                attempted_at,
                failure=error.reason,
                reset=reset,
                finished_at=datetime.now(UTC),
                started_monotonic=started_monotonic,
            )
        except (OSError, PySnmpError, TypeError, ValueError):
            return SnmpResult(
                attempted_at,
                failure="incomplete",
                reset=reset,
                finished_at=datetime.now(UTC),
                started_monotonic=started_monotonic,
            )
