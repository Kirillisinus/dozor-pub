"""Серверный снимок учётных данных SNMP из отдельного служебного файла."""

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from ipaddress import IPv4Address
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from types import MappingProxyType

from dotenv import dotenv_values
from dotenv.parser import parse_stream

SNMP_ENV_PATH = Path("/data/snmp/.env")
DEFAULT_COMMUNITY_KEY = "DOZOR_SNMP_DEFAULT_COMMUNITY"
NODE_COMMUNITIES_KEY = "DOZOR_SNMP_NODE_COMMUNITIES"
V3_PROFILES_KEY = "DOZOR_SNMP_V3_PROFILES"


@dataclass(frozen=True)
class SnmpV3Profile:
    user: str
    auth_key: str = field(repr=False)
    priv_key: str = field(repr=False)


@dataclass(frozen=True)
class SnmpCommunities:
    default: str | None = field(repr=False)
    by_node: Mapping[int, str] = field(repr=False)
    v3_by_address: Mapping[str, SnmpV3Profile] = field(repr=False)

    def for_node(self, node_id: int) -> str | None:
        return self.by_node.get(node_id) or self.default


def _read_object(raw: str | None, key: str) -> dict:
    if not raw:
        return {}
    try:
        values = json.loads(raw)
    except ValueError:
        raise ValueError(f"{key}: ожидался JSON-объект") from None
    if not isinstance(values, dict):
        raise ValueError(f"{key}: ожидался JSON-объект")
    return values


def _read_node_communities(raw: str | None) -> dict[int, str]:
    by_node = {}
    for key, community in _read_object(raw, NODE_COMMUNITIES_KEY).items():
        if not (key.isascii() and key.isdecimal() and not key.startswith("0")):
            raise ValueError(f"{NODE_COMMUNITIES_KEY}: ID должен быть положительным целым")
        if not isinstance(community, str):
            raise ValueError(f"{NODE_COMMUNITIES_KEY}: community должна быть строкой")
        if community:
            by_node[int(key)] = community
    return by_node


def _read_v3_profiles(raw: str | None) -> dict[str, SnmpV3Profile]:
    profiles = {}
    for address, profile in _read_object(raw, V3_PROFILES_KEY).items():
        try:
            ip = str(IPv4Address(address))
        except ValueError:
            raise ValueError(f"{V3_PROFILES_KEY}: ожидался адрес IPv4") from None
        if (
            not isinstance(profile, dict)
            or profile.keys() != {"user", "auth_key", "priv_key"}
            or not all(isinstance(value, str) for value in profile.values())
        ):
            raise ValueError(f"{V3_PROFILES_KEY}: нужны строки user, auth_key и priv_key")
        if not (
            1 <= len(profile["user"].encode()) <= 32
            and len(profile["auth_key"].encode()) >= 8
            and len(profile["priv_key"].encode()) >= 8
        ):
            raise ValueError(f"{V3_PROFILES_KEY}: недопустимая длина имени или ключа")
        profiles[ip] = SnmpV3Profile(**profile)
    return profiles


def load_snmp_communities(path: Path = SNMP_ENV_PATH) -> SnmpCommunities:
    try:
        with path.open(encoding="utf-8-sig") as file:
            values = dotenv_values(stream=file, interpolate=False)
    except FileNotFoundError:
        values = {}
    return SnmpCommunities(
        values.get(DEFAULT_COMMUNITY_KEY) or None,
        MappingProxyType(_read_node_communities(values.get(NODE_COMMUNITIES_KEY))),
        MappingProxyType(_read_v3_profiles(values.get(V3_PROFILES_KEY))),
    )


class SnmpCommunityStore:
    def __init__(self, path: Path = SNMP_ENV_PATH) -> None:
        self._path = path
        self._lock = Lock()
        self._snapshot = load_snmp_communities(path)

    @property
    def snapshot(self) -> SnmpCommunities:
        return self._snapshot

    def store_default(self, community: str | None) -> None:
        with self._lock:
            try:
                with self._path.open(encoding="utf-8-sig", newline="") as file:
                    contents = "".join(
                        entry.original.string
                        for entry in parse_stream(file)
                        if entry.key != DEFAULT_COMMUNITY_KEY
                    )
            except FileNotFoundError:
                if community is None:
                    self._snapshot = load_snmp_communities(self._path)
                    return
                contents = ""

            if community is not None:
                escaped = (
                    community.replace("\\", "\\\\")
                    .replace('"', '\\"')
                    .replace("\r", "\\r")
                    .replace("\n", "\\n")
                )
                if contents and not contents.endswith(("\r", "\n")):
                    contents += "\n"
                contents += f'{DEFAULT_COMMUNITY_KEY}="{escaped}"\n'

            self._path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(
                mode="w", encoding="utf-8", newline="", dir=self._path.parent, delete=False
            ) as file:
                temporary = Path(file.name)
                try:
                    file.write(contents)
                    file.flush()
                    os.fsync(file.fileno())
                    file.close()
                    snapshot = load_snmp_communities(temporary)
                    temporary.replace(self._path)
                    self._snapshot = snapshot
                finally:
                    temporary.unlink(missing_ok=True)
