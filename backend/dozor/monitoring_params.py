"""Пороговые ступени измерений узла."""

from collections.abc import Iterable
from math import isfinite

from dozor.codes import State
from dozor.icmp_state import EVENT_TYPES
from dozor.monitoring_settings import Threshold

PARAMETER_EVENTS = {
    State.OK: "PARAM_NORMAL",
    State.WARNING: "PARAM_WARNING",
    State.ALARM: "PARAM_ALARM",
}
SNMP_JOURNAL_EVENTS = ("LINK_DOWN", "LINK_UP")
JOURNAL_EVENTS = (*EVENT_TYPES, *PARAMETER_EVENTS.values(), *SNMP_JOURNAL_EVENTS)


def evaluate(
    previous: State | None,
    value: float | None,
    threshold: Threshold,
    *,
    relative: bool = False,
) -> State | None:
    if value is None or not isfinite(value) or value < 0:
        return previous
    for state, limit in ((State.ALARM, threshold.alarm), (State.WARNING, threshold.warning)):
        if value >= limit:
            return state
        if previous is not None and previous >= state:
            margin = limit * threshold.hysteresis / 100 if relative else threshold.hysteresis
            boundary = limit - margin
            if value >= boundary and (boundary > 0 or value > 0):
                return state
    return State.OK


def transition_type(previous: State | None, current: State | None) -> str | None:
    if current is None or current == previous or (previous is None and current == State.OK):
        return None
    return PARAMETER_EVENTS[current]


def combined_state(availability: State, parameters: Iterable[State | None]) -> State:
    known = (state for state in parameters if state is not None)
    return max(availability, max(known, default=State.OK))
