import pytest

from dozor.codes import State
from dozor.monitoring_params import combined_state, evaluate, transition_type
from dozor.monitoring_settings import Threshold


def test_utilization_sequence():
    thresholds = Threshold(warning=70, alarm=90, hysteresis=5)
    state = None
    transitions = []
    for value in (69, 70, 69, 90, 89, 85, 84, 65, 64):
        current = evaluate(state, value, thresholds)
        if event := transition_type(state, current):
            transitions.append(event)
        state = current
    assert transitions == ["PARAM_WARNING", "PARAM_ALARM", "PARAM_WARNING", "PARAM_NORMAL"]
    assert evaluate(State.ALARM, 0, thresholds) == State.OK
    assert evaluate(State.ALARM, None, thresholds) == State.ALARM


@pytest.mark.parametrize(("warning", "expected"), [(2, State.OK), (0, State.WARNING)])
def test_zero_recovery(warning, expected):
    thresholds = Threshold(warning=warning, alarm=4, hysteresis=5)
    assert evaluate(State.ALARM, 0, thresholds) == expected


def test_rtt_hysteresis_is_relative_to_each_threshold():
    thresholds = Threshold(warning=100, alarm=200, hysteresis=5)
    assert evaluate(State.ALARM, 190, thresholds, relative=True) == State.ALARM
    assert evaluate(State.ALARM, 189, thresholds, relative=True) == State.WARNING
    assert evaluate(State.WARNING, 95, thresholds, relative=True) == State.WARNING
    assert evaluate(State.WARNING, 94, thresholds, relative=True) == State.OK


def test_state_projection_and_first_reading():
    assert transition_type(None, State.OK) is None
    assert transition_type(State.WARNING, State.WARNING) is None
    assert transition_type(None, State.WARNING) == "PARAM_WARNING"
    assert combined_state(State.NO_DATA, [State.ALARM]) == State.NO_DATA
    assert combined_state(State.OK, [None, State.WARNING, State.ALARM]) == State.ALARM
