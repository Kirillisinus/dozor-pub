import asyncio
from datetime import UTC, datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

from sqlalchemy import create_engine, insert, select
from sqlalchemy.orm import Session

from dozor.bus import EventBus
from dozor.icmp_minutes import accumulate_minute, finalize_minutes
from dozor.icmp_monitor import IcmpMonitor, Target
from dozor.icmp_types import IcmpConfig, IcmpProbe
from dozor.models import IcmpMinute, Metric

START = datetime(2026, 12, 4, 23, 58, tzinfo=UTC)
MINUTE = timedelta(minutes=1)


def probe(finished_at, rtt_ms):
    return IcmpProbe(node_id=1, ip_address="10.10.0.1", finished_at=finished_at, rtt_ms=rtt_ms)


def async_session(db):
    session = AsyncMock()
    session.execute.side_effect = db.execute
    return session


def test_finalize_minutes_across_utc_boundary_and_restart():
    with create_engine("sqlite://").connect() as connection:
        # Минимальная схема без ограничений, специфичных для PostgreSQL.
        connection.exec_driver_sql(
            "CREATE TABLE icmp_minute (node_id INTEGER NOT NULL, ts DATETIME NOT NULL, "
            "probe_count INTEGER NOT NULL, reply_count INTEGER NOT NULL, "
            "rtt_sum_ms FLOAT NOT NULL, PRIMARY KEY (node_id, ts))"
        )
        connection.exec_driver_sql(
            "CREATE TABLE metric (id INTEGER PRIMARY KEY, ts DATETIME NOT NULL, "
            "node_id INTEGER NOT NULL, interface_id INTEGER, kind TEXT NOT NULL, value FLOAT)"
        )
        connection.exec_driver_sql(
            "CREATE UNIQUE INDEX uq_metric_node_icmp_minute ON metric (node_id, kind, ts) "
            "WHERE interface_id IS NULL AND kind IN ('rtt', 'loss')"
        )
        connection.commit()

        with Session(connection) as db:
            asyncio.run(accumulate_minute(async_session(db), probe(START, 10)))
            db.commit()

        with Session(connection) as db:
            session = async_session(db)
            # Тайм-аут и повтор завершаются в разных минутах по UTC.
            moscow = timezone(timedelta(hours=3))
            samples = [
                (START + timedelta(seconds=30), 30),
                (START + timedelta(seconds=58), None),
                (START + timedelta(seconds=59), None),
                (START + MINUTE, None),
                (START + 3 * MINUTE, 0),
            ]
            for at, rtt_ms in samples:
                asyncio.run(accumulate_minute(session, probe(at.astimezone(moscow), rtt_ms)))
            db.commit()

            cutoff = START + 3 * MINUTE
            asyncio.run(finalize_minutes(session, cutoff))
            db.rollback()
            assert db.scalars(select(Metric)).all() == []
            assert len(db.scalars(select(IcmpMinute)).all()) == 3

            db.execute(insert(Metric), [{"node_id": 1, "ts": START, "kind": "loss", "value": 0}])
            for _ in range(2):
                asyncio.run(finalize_minutes(session, cutoff))
                db.commit()

            assert [
                (row.ts.replace(tzinfo=UTC), row.kind, row.value)
                for row in db.scalars(select(Metric).order_by(Metric.ts, Metric.kind))
            ] == [(START, "loss", 0.5), (START, "rtt", 20), (START + MINUTE, "loss", 1)]
            current = db.scalars(select(IcmpMinute)).one()
            assert current.ts.replace(tzinfo=UTC) == cutoff
            assert (current.probe_count, current.reply_count, current.rtt_sum_ms) == (1, 1, 0)


def test_minute_timer_waits_for_completed_probe_before_taking_writer_lock():
    async def check():
        monitor = IcmpMonitor(MagicMock(), EventBus())
        sample = probe(START + timedelta(seconds=59), 10)
        target = Target(sample.node_id, sample.ip_address)
        config = IcmpConfig(
            poll_interval_s=3, icmp_timeout_s=1, retry_count=1, recovery_count=2, loss_window=20
        )
        order = []

        async def accept(*_args):
            async with monitor.writer:
                order.append("probe")
            return False

        async def finalize(*_args):
            order.append("close")

        with (
            patch.object(monitor, "accept", side_effect=accept),
            patch("dozor.icmp_monitor.finalize_minutes", side_effect=finalize),
        ):
            write = monitor.submit_probe(target, sample, config)
            await monitor.close_minutes(START + MINUTE)
            assert order == ["probe", "close"]
            assert write.done()

    asyncio.run(check())
