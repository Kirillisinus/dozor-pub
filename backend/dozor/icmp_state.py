"""Автомат доступности одного узла."""

from dataclasses import dataclass
from typing import Literal

from dozor.codes import State

EventType = Literal["NODE_DOWN", "NODE_UP", "NODE_UNREACHABLE"]
EVENT_TYPES = ("NODE_DOWN", "NODE_UP", "NODE_UNREACHABLE")


@dataclass(frozen=True)
class Effective:
    state: State = State.NO_DATA
    suppressed: bool = False
    primary_alarm_open: bool = False


def classify_transition(
    current: Effective, probe_state: State, *, secondary: bool | None
) -> tuple[Effective, EventType | None]:
    if probe_state == State.ALARM:
        if secondary is None:
            return current, None
        if secondary:
            return (
                Effective(State.NO_DATA, True, current.primary_alarm_open),
                None if current.suppressed else "NODE_UNREACHABLE",
            )
        return Effective(State.ALARM, False, True), (
            None if current.state == State.ALARM else "NODE_DOWN"
        )
    if probe_state == State.OK:
        return Effective(State.OK), "NODE_UP" if current.primary_alarm_open else None
    return Effective(probe_state, primary_alarm_open=current.primary_alarm_open), None


@dataclass(frozen=True)
class Decision:
    state: State
    misses: int = 0
    replies: int = 0
    retry: bool = False
    event: EventType | None = None


def advance(current: Decision, reply: bool, retry_count: int, recovery_count: int) -> Decision:
    if current.state == State.ALARM:
        replies = current.replies + 1 if reply else 0
        if replies >= recovery_count:
            return Decision(State.OK, event="NODE_UP")
        return Decision(State.ALARM, replies=replies)
    if reply:
        return Decision(State.OK)
    misses = current.misses + 1
    if misses > retry_count:
        return Decision(State.ALARM, event="NODE_DOWN")
    return Decision(current.state, misses=misses, retry=True)
