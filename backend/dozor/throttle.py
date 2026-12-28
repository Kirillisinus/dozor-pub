"""Пауза входа после серии неудач (R-05). Без ввода-вывода: время передаётся параметром."""

import math

MAX_FAILURES = 5
LOCK_SECONDS = 60


class LoginThrottle:
    def __init__(self) -> None:
        # логин -> [неудач подряд, момент окончания паузы | None]
        self._state: dict[str, list] = {}

    def remaining(self, login: str, now: float) -> int:
        """Оставшиеся секунды паузы (округление вверх) или 0."""
        entry = self._state.get(login)
        if entry is None or entry[1] is None:
            return 0
        left = entry[1] - now
        if left <= 0:
            del self._state[login]
            return 0
        return max(1, math.ceil(left))

    def failure(self, login: str, now: float) -> None:
        entry = self._state.setdefault(login, [0, None])
        if entry[1] is not None and entry[1] <= now:
            entry[0], entry[1] = 0, None
        entry[0] += 1
        if entry[0] >= MAX_FAILURES:
            entry[0], entry[1] = 0, now + LOCK_SECONDS

    def reset(self, login: str) -> None:
        self._state.pop(login, None)
