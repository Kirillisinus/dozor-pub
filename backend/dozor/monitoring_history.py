"""Час текущих измерений по идентификатору и адресу узла."""

from collections import deque
from datetime import UTC, datetime, timedelta
from typing import Literal

Series = Literal["utilization", "rtt"]
NodeKey = tuple[int, str]
Point = tuple[datetime, float | None]
HOUR = timedelta(hours=1)


class MonitoringHistory:
    def __init__(self) -> None:
        self.started_at = datetime.now(UTC)
        self.rows: dict[Series, dict[NodeKey, deque[Point]]] = {"utilization": {}, "rtt": {}}

    def _trim(self, points: deque[Point], now: datetime) -> None:
        cutoff = max(self.started_at, now - HOUR)
        while points and points[0][0] < cutoff:
            points.popleft()

    @staticmethod
    def _point(at: datetime, value: float | None) -> dict:
        return {"at": at.astimezone(UTC).isoformat(timespec="microseconds"), "value": value}

    def append(self, key: NodeKey, series: Series, at: datetime, value: float | None) -> dict:
        points = self.rows[series].setdefault(key, deque())
        now = datetime.now(UTC)
        self._trim(points, now)
        if at >= max(self.started_at, now - HOUR):
            point = (at, value)
            if not points or at > points[-1][0]:
                points.append(point)
            else:
                # Системное время может сдвинуться между двумя опросами.
                for index, (previous_at, _) in enumerate(points):
                    if previous_at == at:
                        points[index] = point
                        break
                    if previous_at > at:
                        points.insert(index, point)
                        break
        return self._point(at, value)

    def prune(self, now: datetime) -> None:
        for rows in self.rows.values():
            for key in list(rows):
                self._trim(rows[key], now)
                if not rows[key]:
                    del rows[key]

    def snapshot(self, key: NodeKey, now: datetime) -> dict:
        result = {}
        for series, rows in self.rows.items():
            points = rows.get(key, deque())
            self._trim(points, now)
            result[series] = [self._point(at, value) for at, value in points]
        return result
