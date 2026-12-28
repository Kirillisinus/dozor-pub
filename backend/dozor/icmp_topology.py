"""Пути от точки подключения мониторинга к узлам карты."""

from collections import defaultdict, deque
from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class Classification:
    primary: set[int]
    secondary: dict[int, tuple[int, ...]]
    uncertain: set[int]


@dataclass(frozen=True)
class MonitoringTopology:
    root: int | None
    transit: frozenset[int]
    neighbors: dict[int, set[int]]

    @classmethod
    def build(
        cls, root: int | None, transit: Iterable[int], links: Iterable[tuple[int, int]]
    ) -> "MonitoringTopology":
        neighbors = defaultdict(set)
        for a, b in links:
            neighbors[a].add(b)
            neighbors[b].add(a)
        return cls(root, frozenset(transit), dict(neighbors))

    def _walk(self, start: int, stops: set[int]) -> set[int]:
        seen = {start}
        pending = deque([start])
        while pending:
            node = pending.popleft()
            next_nodes = self.neighbors.get(node, set()) - seen
            seen.update(next_nodes)
            pending.extend(next_nodes & self.transit - stops)
        return seen

    def blocked_paths(self, unavailable: set[int]) -> dict[int, tuple[int, ...]]:
        """Для каждого отрезанного узла вернуть границу отказа со стороны мониторинга."""
        blockers = unavailable & (self.transit | {self.root})
        if self.root is None or not blockers:
            return {}
        if self.root in blockers:
            return {node: (self.root,) for node in self._walk(self.root, set()) - {self.root}}

        reachable = self._walk(self.root, blockers)
        affected = defaultdict(list)
        for blocker in sorted(reachable & blockers):
            for node in self._walk(blocker, reachable) - reachable:
                affected[node].append(blocker)
        return {node: tuple(causes) for node, causes in affected.items()}

    def classify(self, failed: set[int], unknown: Iterable[int] = ()) -> Classification:
        open_paths = self.blocked_paths(failed)
        closed_paths = self.blocked_paths(failed.union(unknown))
        uncertain = failed & (open_paths.keys() ^ closed_paths.keys())
        secondary = {node: open_paths[node] for node in failed & open_paths.keys() - uncertain}
        return Classification(failed - secondary.keys() - uncertain, secondary, uncertain)

    def dependents(self, node: int) -> set[int]:
        if self.root is None:
            return set()
        full = self._walk(self.root, set())
        without = set() if node == self.root else self._walk(self.root, {node})
        return full - without - {node}
