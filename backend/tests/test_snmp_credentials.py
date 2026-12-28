import asyncio
from ipaddress import IPv4Address
from unittest.mock import AsyncMock

import pytest

from dozor.snmp_community import SnmpCommunityStore, SnmpV3Profile, load_snmp_communities
from dozor.snmp_monitor import _targets


def test_v3_profile_takes_precedence_and_survives_default_community_change(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        'DOZOR_SNMP_V3_PROFILES=\'{"10.10.0.1":'
        '{"user":"monitor","auth_key":"test-auth-key","priv_key":"test-priv-key"}}\'\n'
        'DOZOR_SNMP_NODE_COMMUNITIES=\'{"2":"node-community"}\'\n',
        encoding="utf-8",
    )
    store = SnmpCommunityStore(env_file)
    store.store_default("test-default")
    db = AsyncMock()
    db.execute.return_value = [
        (1, IPv4Address("10.10.0.1")),
        (2, IPv4Address("10.10.0.2")),
        (3, IPv4Address("10.10.0.3")),
        (4, None),
        (5, IPv4Address("172.20.20.1")),
    ]

    targets = asyncio.run(_targets(db, True, store.snapshot))

    assert set(targets) == {1, 2, 3}
    assert targets[1].v3 == SnmpV3Profile("monitor", "test-auth-key", "test-priv-key")
    assert targets[1].community is None
    assert targets[2].community == "node-community"
    assert targets[3].community == "test-default"
    store.store_default(None)
    assert store.snapshot.v3_by_address == {"10.10.0.1": targets[1].v3}


def test_invalid_v3_profile_error_hides_values(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        'DOZOR_SNMP_V3_PROFILES=\'{"10.10.0.1":'
        '{"user":"monitor","auth_key":"test-auth-key","priv_key":"short"}}\'\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="DOZOR_SNMP_V3_PROFILES") as error:
        load_snmp_communities(env_file)

    assert "test-auth-key" not in str(error.value)
    assert "short" not in str(error.value)
