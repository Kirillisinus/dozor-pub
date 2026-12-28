import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from dozor.models import AppUser, Event, StandAction
from dozor.stand_measurements import StandMeasurements, duration_seconds

START = datetime(2026, 12, 4, tzinfo=UTC)


def action(id_, offset, code="node_down", *, node=None, link=None, ok=True):
    return StandAction(
        id=id_, at=START + timedelta(seconds=offset), action=code, node_id=node, link_id=link, ok=ok
    )


def transition(id_, offset, code="NODE_DOWN", *, node=None, link=None):
    return Event(
        id=id_,
        occurred_at=START + timedelta(seconds=offset),
        type=code,
        node_id=node,
        link_id=link,
        severity=1,
        message="Переход",
    )


@pytest.mark.parametrize("event_first", [False, True])
def test_reconcile_measurements(event_first):
    engine = create_engine("sqlite://")
    for model in (AppUser, Event, StandAction):
        model.__table__.create(engine)
    with Session(engine, expire_on_commit=False) as db:
        actions = [
            action(1, 0, node=1),
            action(2, 1, "node_up", node=1),
            action(3, 1, node=1),
            action(4, 2, "node_up", node=1, ok=False),
            action(5, 2, "node_load", node=1),
            action(6, 1, "node_up", node=2),
            action(7, 8, "node_up", node=1),
        ]
        events = [
            transition(1, -1, node=1),
            transition(2, 1, "NODE_UP", node=1),
            transition(3, 4, node=1),
            transition(4, 4, node=1),
            transition(5, 6, node=1),
            transition(6, 1, "NODE_UP", node=2),
            transition(7, 9, "NODE_UP", node=1),
        ]
        measurements = StandMeasurements()
        async_db = AsyncMock()
        async_db.execute.side_effect = db.execute
        first, second = (events, actions) if event_first else (actions, events)
        db.add_all(first)
        assert asyncio.run(measurements.reconcile(async_db)) == []
        db.add_all(second)
        measurements.pending.add(1)
        updates = asyncio.run(measurements.reconcile(async_db))
        assert [row.id for row, _ in updates] == [6]
        measurements.pending.clear()
        updates = asyncio.run(measurements.reconcile(async_db, 1))
        assert [row.id for row, _ in updates] == [3, 7]
        assert [row.detected_at for row in actions] == [
            None,
            None,
            (START + timedelta(seconds=4)).replace(tzinfo=None),
            None,
            None,
            (START + timedelta(seconds=1)).replace(tzinfo=None),
            (START + timedelta(seconds=9)).replace(tzinfo=None),
        ]
        db.add(transition(8, 3, node=1))
        assert asyncio.run(measurements.reconcile(async_db)) == []


@pytest.mark.parametrize("event_first", [False, True])
@pytest.mark.parametrize(("direction", "opposite"), [("down", "up"), ("up", "down")])
def test_link_measurement(event_first, direction, opposite):
    engine = create_engine("sqlite://")
    for model in (AppUser, Event, StandAction):
        model.__table__.create(engine)
    code = f"LINK_{direction.upper()}"
    reverse = f"LINK_{opposite.upper()}"
    with Session(engine) as db:
        row = action(1, 1, f"link_{direction}", link=1)
        failed = action(2, 2, f"link_{opposite}", link=1, ok=False)
        events = [
            transition(1, 0, code, link=1),
            transition(2, 1, code, link=2),
            transition(3, 1, reverse, link=1),
            transition(4, 6, code, link=1),
            transition(5, 4, code, link=1),
        ]
        measurements = StandMeasurements()
        async_db = AsyncMock()
        async_db.execute.side_effect = db.execute
        actions = [row, failed, action(3, 3, f"link_{opposite}", link=2)]
        first, second = (events, actions) if event_first else (actions, events)
        db.add_all(first)
        assert asyncio.run(measurements.reconcile(async_db, link_id=1)) == []
        db.add_all(second)
        updates = asyncio.run(measurements.reconcile(async_db, link_id=1))
        assert [changed.id for changed, _ in updates] == [row.id]
        assert row.detected_at == (START + timedelta(seconds=4)).replace(tzinfo=None)
        assert failed.detected_at is None


def test_link_measurement_waits_for_next_command_and_checks_interval_limits():
    engine = create_engine("sqlite://")
    for model in (AppUser, Event, StandAction):
        model.__table__.create(engine)
    with Session(engine) as db:
        previous = action(1, 0, "link_down", link=1)
        other = action(2, 0, "link_down", link=2)
        db.add_all(
            [
                previous,
                other,
                transition(1, 2, "LINK_DOWN", link=1),
                transition(2, 2, "LINK_UP", link=1),
                transition(3, 0, "LINK_DOWN", link=2),
            ]
        )
        measurements = StandMeasurements()
        measurements.pending_links.add(1)
        async_db = AsyncMock()
        async_db.execute.side_effect = db.execute
        updates = asyncio.run(measurements.reconcile(async_db))
        assert [changed.id for changed, _ in updates] == [other.id]
        assert previous.detected_at is None

        current = action(3, 2, "link_up", link=1)
        db.add(current)
        measurements.pending_links.clear()
        updates = asyncio.run(measurements.reconcile(async_db, link_id=1))
        assert [changed.id for changed, _ in updates] == [current.id]
        assert previous.detected_at is None
        assert current.detected_at == (START + timedelta(seconds=2)).replace(tzinfo=None)


@pytest.mark.parametrize(
    ("milliseconds", "expected"), [(0, 0.0), (7449, 7.4), (7450, 7.5), (7460, 7.5)]
)
def test_duration_seconds(milliseconds, expected):
    assert duration_seconds(START, START + timedelta(milliseconds=milliseconds)) == expected
    assert duration_seconds(START, None) is None
