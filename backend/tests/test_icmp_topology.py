import re
from pathlib import Path

import pytest

from dozor.icmp_topology import MonitoringTopology


def test_blocked_paths_keep_redundant_route_and_ignore_disconnected_nodes():
    links = [(1, 2), (1, 3), (2, 4), (3, 4), (4, 5), (2, 6), (7, 8)]
    topology = MonitoringTopology.build(1, {1, 2, 3, 4}, links)

    assert topology.blocked_paths({2}) == {6: (2,)}
    assert topology.blocked_paths({2, 3}) == {4: (2, 3), 5: (2, 3), 6: (2,)}
    assert topology.blocked_paths({4, 5}) == {5: (4,)}
    assert topology.blocked_paths({1, 2}) == {n: (1,) for n in range(2, 7)}
    assert MonitoringTopology.build(None, {1, 2}, links).blocked_paths({2}) == {}


def test_endpoint_is_not_a_forwarding_path():
    topology = MonitoringTopology.build(1, {1, 2}, [(1, 2), (1, 3), (2, 4), (3, 4)])

    assert topology.blocked_paths({2}) == {4: (2,)}


@pytest.mark.parametrize(
    ("primary", "secondary"),
    [
        ({"acc2"}, {"pc-d2-1", "pc-d2-2", "pc-d2-3", "ap-d2-1"}),
        ({"dist1"}, {"acc1", "pc-d1-1", "pc-d1-2", "pc-d1-3", "prn-d1-1"}),
        ({"core1"}, None),
        (
            {"acc1", "acc3"},
            {
                "pc-d1-1",
                "pc-d1-2",
                "pc-d1-3",
                "prn-d1-1",
                "pc-d3-1",
                "pc-d3-2",
                "prn-d3-1",
                "ap-d3-1",
            },
        ),
    ],
)
def test_classification_on_stand(primary, secondary):
    source = Path(__file__).resolve().parents[2] / "scripts/seed_demo.sql"
    seed = source.read_text(encoding="utf-8")
    rows = re.findall(r"\('[^']+', '(\w+)', '([\d.]+)', '[^']*',\s*'[^']*', '([\w-]+)',", seed)
    names = {node: index for index, (_, _, node) in enumerate(rows, 1)}
    by_ip = {ip: names[node] for _, ip, node in rows}
    transit = {names[node] for kind, _, node in rows if kind in {"switch", "ap"}}
    links = re.findall(r"\('([\d.]+)', 'eth\d+', '([\d.]+)', 'eth\d+'\)", seed)
    topology = MonitoringTopology.build(
        names["core1"], transit, [(by_ip[a], by_ip[b]) for a, b in links]
    )
    secondary = set(names) - primary if secondary is None else secondary
    failing = {names[node] for node in primary | secondary} | {100}
    result = topology.classify(failing)
    assert result.primary == {names[node] for node in primary} | {100}
    assert result.secondary.keys() == {names[node] for node in secondary}
    assert not result.uncertain


def test_classification_with_unknown_and_joint_blockers():
    links = [(1, 2), (1, 3), (2, 4), (3, 4), (4, 5)]
    topology = MonitoringTopology.build(1, {1, 2, 3, 4}, links)
    assert topology.classify({3, 5}, {2}).uncertain == {5}
    assert topology.classify({2, 3, 5}).secondary == {5: (2, 3)}
    assert not topology.dependents(2)
    assert MonitoringTopology.build(None, {1, 2}, links).classify({5}).primary == {5}
