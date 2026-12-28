from dozor.codes import State
from dozor.icmp_state import Decision, Effective, advance, classify_transition


def step(progress, reply):
    return advance(progress, reply, retry_count=4, recovery_count=2)


def test_first_reply():
    assert step(Decision(State.NO_DATA), True) == Decision(State.OK)


def test_reply_on_last_retry():
    progress = Decision(State.NO_DATA)
    for misses in range(1, 5):
        progress = step(progress, False)
        assert progress == Decision(State.NO_DATA, misses=misses, retry=True)
    assert step(progress, True) == Decision(State.OK)


def test_alarm_only_on_fifth_timeout():
    alarm = Decision(State.ALARM, event="NODE_DOWN")
    for state in (State.OK, State.NO_DATA):
        progress = Decision(state)
        for misses in range(1, 5):
            progress = step(progress, False)
            assert progress == Decision(state, misses=misses, retry=True)
        assert step(progress, False) == alarm
    assert step(alarm, False) == Decision(State.ALARM)
    assert advance(Decision(State.NO_DATA), False, 0, 2) == alarm


def test_recovery_after_restart():
    starting = Decision(State.ALARM)
    first = step(starting, True)
    assert first == Decision(State.ALARM, replies=1)
    assert step(first, False) == starting
    assert step(step(starting, True), True) == Decision(State.OK, event="NODE_UP")


def test_primary_survives_suppression_until_confirmed_recovery():
    current, event = classify_transition(Effective(), State.ALARM, secondary=False)
    assert event == "NODE_DOWN"
    current, event = classify_transition(current, State.ALARM, secondary=True)
    assert current.suppressed and current.primary_alarm_open
    assert event == "NODE_UNREACHABLE"
    assert classify_transition(current, State.ALARM, secondary=None) == (current, None)
    assert classify_transition(current, State.ALARM, secondary=True) == (current, None)
    assert classify_transition(current, State.OK, secondary=False)[1] == "NODE_UP"
    current, event = classify_transition(current, State.ALARM, secondary=False)
    assert event == "NODE_DOWN"
    assert classify_transition(current, State.ALARM, secondary=False) == (current, None)
