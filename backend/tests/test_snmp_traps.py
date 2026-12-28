import asyncio
from datetime import UTC, datetime
from ipaddress import IPv4Address
from unittest.mock import AsyncMock, Mock

from pyasn1.codec.ber.encoder import encode
from pysnmp.proto.api import v2c

from dozor import snmp_traps, tasks
from dozor.bus import EventBus
from dozor.icmp_monitor import IcmpMonitor, Target
from dozor.snmp_community import SnmpCommunities
from dozor.snmp_traps import TrapAdmission

FIRST = "10.10.0.21"
SECOND = "10.10.0.22"
TRAP_OID = "1.3.6.1.6.3.1.1.4.1.0"
LINK_DOWN = "1.3.6.1.6.3.1.1.5.3"
IF_INDEX = "1.3.6.1.2.1.2.2.1.1.6"
RECEIVED_AT = datetime(2026, 12, 19, tzinfo=UTC)


def packet(community=b"public", *, oid=LINK_DOWN, index=6, pdu_type=v2c.SNMPv2TrapPDU, version=1):
    pdu = pdu_type()
    v2c.apiPDU.set_defaults(pdu)
    bindings = [("1.3.6.1.2.1.1.3.0", v2c.TimeTicks(10))]
    if oid is not None:
        value = v2c.ObjectIdentifier(oid) if isinstance(oid, str) else oid
        bindings.append((TRAP_OID, value))
    if index is not None:
        bindings.append((IF_INDEX, v2c.Integer(index)))
    v2c.apiPDU.set_varbinds(pdu, bindings)
    msg = v2c.Message()
    v2c.apiMessage.set_defaults(msg)
    v2c.apiMessage.set_version(msg, version)
    v2c.apiMessage.set_community(msg, community)
    v2c.apiMessage.set_pdu(msg, pdu)
    return encode(msg)


class Stand:
    def __init__(self):
        self.nodes = {IPv4Address(FIRST): 1, IPv4Address(SECOND): 2}
        self.snapshot = SnmpCommunities("public", {}, {})
        self.admission = TrapAdmission(self.nodes.get, self)

    def send(self, at, source=FIRST, data=None):
        return self.admission.accept(
            packet() if data is None else data, source, received_at=RECEIVED_AT, observed_at=at
        )


def test_sliding_window_is_per_node_and_reopens_at_the_boundary():
    stand = Stand()
    first = stand.send(0.75)
    assert first is not None
    assert first.trap_oid == LINK_DOWN
    assert first.if_index == 6
    assert first.received_at == RECEIVED_AT
    for _ in range(9):
        assert stand.send(1.0) is not None
    assert stand.send(1.01) is None
    second = stand.send(1.1, SECOND)
    assert second is not None and second.node_id == 2
    assert stand.send(1.749) is None
    next_trap = stand.send(1.75)
    assert next_trap is not None and next_trap.order > second.order > first.order
    assert stand.send(1.75) is None
    assert stand.send(2.0) is not None


def test_current_published_address_and_community_are_used_for_each_packet():
    stand = Stand()
    assert stand.send(0) is not None
    stand.snapshot = SnmpCommunities("new-default", {1: "individual"}, {})
    assert stand.send(0.1) is None
    assert stand.send(0.2, data=packet(b"new-default")) is None
    assert stand.send(0.3, data=packet(b"individual")) is not None
    assert stand.send(0.4, SECOND, packet(b"new-default")) is not None

    new_address = "10.10.0.23"
    stand.nodes.pop(IPv4Address(FIRST))
    stand.nodes[IPv4Address(new_address)] = 1
    assert stand.send(0.5, data=packet(b"individual")) is None
    trap = stand.send(0.6, new_address, packet(b"individual"))
    assert trap is not None and trap.node_id == 1 and str(trap.source_ip) == new_address

    stand.snapshot = SnmpCommunities(None, {}, {})
    assert stand.send(0.7, new_address, packet(b"individual")) is None


def test_discarded_packets_do_not_consume_capacity():
    stand = Stand()
    stand.nodes[IPv4Address("172.20.20.2")] = 1
    rejected = (
        (FIRST, b"bad BER"),
        (FIRST, packet() + packet()),
        (FIRST, packet(b"wrong")),
        (FIRST, packet(oid=None)),
        (FIRST, packet(oid=v2c.OctetString(LINK_DOWN))),
        (FIRST, packet(oid="1.3.6.1.4294967296")),
        (FIRST, packet(pdu_type=v2c.InformRequestPDU)),
        (FIRST, packet(pdu_type=v2c.GetRequestPDU)),
        (FIRST, packet(version=0)),
        ("10.10.0.99", packet()),
        ("172.20.20.2", packet()),
    )
    for _ in range(2):
        for source, data in rejected:
            assert stand.send(0, source, data) is None
    for _ in range(10):
        assert stand.send(0.5) is not None
    assert stand.send(0.5) is None


def test_missing_or_unusable_if_index_keeps_the_trap():
    stand = Stand()
    for index in (None, 0, -6, 7):
        trap = stand.send(0, data=packet(index=index))
        assert trap is not None and trap.if_index is None


def test_link_trap_only_calls_the_transition_handler(monkeypatch):
    monitor = IcmpMonitor(Mock(), EventBus())
    handler = AsyncMock()
    monkeypatch.setattr(snmp_traps, "handle_link_trap", handler)
    trap = Stand().send(0)

    asyncio.run(snmp_traps.handle_trap(monitor, trap))

    handler.assert_awaited_once_with(monitor, trap)
    assert monitor.sessions.mock_calls == []


def test_lldp_trap_does_not_access_the_journal():
    monitor = IcmpMonitor(Mock(), EventBus())
    trap = Stand().send(0, data=packet(oid="1.0.8802.1.1.2.0.0.1"))

    asyncio.run(snmp_traps.handle_trap(monitor, trap))

    assert monitor.sessions.mock_calls == []


def test_published_lookup_uses_the_saved_map_during_editing():
    monitor = IcmpMonitor(None, EventBus())
    monitor.available = True
    draft_address = IPv4Address(SECOND)
    monitor.targets[1] = Target(1, draft_address)
    monitor.public_nodes = {(1, FIRST)}

    assert monitor.published_node_at(draft_address) is None
    assert monitor.published_node_at(IPv4Address(FIRST)) == 1
    monitor.public_nodes = None
    assert monitor.published_node_at(draft_address) == 1
    assert monitor.published_node_at(IPv4Address(FIRST)) is None


def test_udp_listener_retries_binding_and_closes_on_shutdown(monkeypatch, caplog):
    async def scenario():
        stand = Stand()
        received = []
        started = asyncio.Event()
        transport = Mock()
        attempts = 0

        async def open_endpoint(factory, *, local_addr):
            nonlocal attempts
            assert local_addr == ("10.10.0.254", 162)
            attempts += 1
            if attempts == 1:
                raise OSError("Не удалось привязать сокет")
            protocol = factory()
            protocol.datagram_received(packet(b"wrong"), (FIRST, 8000))
            protocol.datagram_received(packet(), (FIRST, 8000))
            started.set()
            return transport, protocol

        monkeypatch.setattr(asyncio.get_running_loop(), "create_datagram_endpoint", open_endpoint)
        monkeypatch.setattr(tasks, "RESTART_DELAY_S", 0)
        background = tasks.start_background_tasks(
            ("SNMP-трапы", lambda: tasks.listen_snmp_traps(stand.admission, received.append))
        )
        try:
            await asyncio.wait_for(started.wait(), timeout=1)
        finally:
            await tasks.stop_background_tasks(background)
        assert attempts == 2
        assert [trap.node_id for trap in received] == [1]
        transport.close.assert_called_once()

    asyncio.run(scenario())
    assert "Не удалось привязать сокет" in caplog.text
