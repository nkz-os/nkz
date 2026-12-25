"""An inbox row's reading is written once when the worker stops, is cancelled or loses its connection.

The write of a row's reading and the removal of the row from the inbox commit together:
a worker stopped after the write and before the round's ack, cancelled with the insert
already run, or cut off from the database mid-transaction leaves either both or neither,
so the next pass never writes the reading again; two writers of one row write it once.
The Redis dedup marks are written after the commit and may be lost; the tests run without
them (no dedup), which is the state a hard stop can leave.

Needs a database with the full schema (init.sql and every migration, TimescaleDB 2.10.2 as
in production): TELEMETRY_TEST_DSN. Skipped without it.
"""

import asyncio
import os
import sys
import uuid
from datetime import datetime, timezone

import pytest

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_SVC_DIR = os.path.normpath(os.path.join(_TEST_DIR, ".."))
_SERVICES_DIR = os.path.normpath(os.path.join(_SVC_DIR, ".."))
for _p in [_TEST_DIR, _SVC_DIR, _SERVICES_DIR, os.path.join(_SERVICES_DIR, "common")]:
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

from telemetry_worker import notification_handler as nh
from telemetry_worker.config import Settings
from telemetry_worker.event_sink import PostgreSQLSink
from telemetry_worker.inbox import NotificationInbox
from telemetry_worker.inbox_consumer import InboxConsumer
from test_device_measurement_notification import FakeProfileService

DSN = os.getenv("TELEMETRY_TEST_DSN")
db = pytest.mark.skipif(not DSN, reason="TELEMETRY_TEST_DSN not set")

TENANT = "acme"
AT = "2026-12-20T11:35:00Z"
NOTIFIED = datetime(2026, 12, 20, 11, 35, 5, tzinfo=timezone.utc)


def _dm(entity_id, value=412.0):
    return {
        "id": entity_id,
        "type": "DeviceMeasurement",
        "refDevice": {"type": "Relationship", "object": "urn:ngsi-ld:Device:acme:pyr-01"},
        "name": {"type": "Property", "value": "irradiance"},
        "controlledProperty": {"type": "Property", "value": "solarRadiation"},
        "measurementType": {"type": "Property", "value": "instant"},
        "numValue": {"type": "Property", "value": value},
        "dateObserved": {"type": "Property", "value": AT},
    }


class Stop(Exception):
    """The worker stopping between two steps (not a connection error: not retried)."""


async def _setup():
    sink = PostgreSQLSink(dsn=DSN, max_pool=4)
    await sink.start()
    nh.init_handler(
        settings=Settings(postgres_url=DSN),
        profile_service=FakeProfileService(),
        event_sink=sink,
        dedup=None,  # the marks a hard stop can lose
    )
    inbox = NotificationInbox(sink._pool, queue=f"q-{uuid.uuid4().hex[:8]}")
    return sink, inbox, InboxConsumer(inbox, lock_pool=None)


async def _rows(sink, entity_id):
    events = await sink._pool.fetchval(
        "SELECT count(*) FROM telemetry_events WHERE tenant_id = $1 AND entity_id = $2", TENANT, entity_id)
    measurements = await sink._pool.fetchval(
        "SELECT count(*) FROM telemetry_measurements WHERE tenant_id = $1 AND entity_id = $2", TENANT, entity_id)
    left = await sink._pool.fetchval(
        "SELECT count(*) FROM notification_inbox WHERE entity_id = $1", entity_id)
    return events, measurements, left


async def _delete_readings(sink, entity_id, at=AT):
    # Only the chunk of the test's instant (a literal, so TimescaleDB leaves the other chunks out of the
    # plan): a DELETE that touches a chunk the compression policy compressed fails on 2.10.
    for table in ("telemetry_measurements", "telemetry_events"):
        await sink._pool.execute(
            f"DELETE FROM {table} WHERE tenant_id = $1 AND entity_id = $2 AND observed_at = '{at}'::timestamptz",
            TENANT, entity_id)


async def _cleanup(sink, entity_id, at=AT):
    await _delete_readings(sink, entity_id, at)
    await sink._pool.execute("DELETE FROM notification_inbox WHERE entity_id = $1", entity_id)
    await asyncio.wait_for(sink.stop(), 10)  # a connection left in use fails the test, never hangs it


def _teardown():
    nh.init_handler(
        settings=Settings(postgres_url="postgresql://test:test@localhost/test"),
        profile_service=FakeProfileService(), event_sink=None,
    )


@db
def test_a_stop_between_the_write_and_the_ack_does_not_write_the_reading_twice():
    entity_id = f"urn:ngsi-ld:DeviceMeasurement:acme:pyr-01:{uuid.uuid4().hex[:8]}"

    async def scenario():
        sink, inbox, consumer = await _setup()
        try:
            await inbox.enqueue(TENANT, [_dm(entity_id)], NOTIFIED)
            ack = inbox.ack

            async def stopped(ids):
                raise Stop("worker stopped before the ack")

            inbox.ack = stopped
            with pytest.raises(Stop):
                await consumer.run_once()
            inbox.ack = ack
            await consumer.run_once()  # the next pass, after the restart
            return await _rows(sink, entity_id)
        finally:
            await _cleanup(sink, entity_id)

    try:
        assert asyncio.run(scenario()) == (1, 1, 0)
    finally:
        _teardown()


@db
def test_a_cancel_while_the_insert_is_in_flight_does_not_write_the_reading_twice(monkeypatch):
    entity_id = f"urn:ngsi-ld:DeviceMeasurement:acme:pyr-01:{uuid.uuid4().hex[:8]}"

    async def scenario():
        sink, inbox, consumer = await _setup()
        try:
            await inbox.enqueue(TENANT, [_dm(entity_id)], NOTIFIED)
            insert = PostgreSQLSink._insert_one
            cancelled = []

            async def cancelled_after_the_server_ran_it(self, conn, record, event, *args):
                await insert(self, conn, record, event, *args)
                if not cancelled:
                    cancelled.append(event.entity_id)
                    raise asyncio.CancelledError()  # the reply never reached the worker

            monkeypatch.setattr(PostgreSQLSink, "_insert_one", cancelled_after_the_server_ran_it)
            with pytest.raises(asyncio.CancelledError):
                await consumer.run_once()
            await consumer.run_once()  # the next pass, after the restart
            return await _rows(sink, entity_id)
        finally:
            await _cleanup(sink, entity_id)

    try:
        assert asyncio.run(scenario()) == (1, 1, 0)
    finally:
        _teardown()


async def _inbox_row(inbox, entity):
    await inbox.enqueue(TENANT, [entity], NOTIFIED)
    return await inbox._pool.fetchval(
        "SELECT id FROM notification_inbox WHERE queue = $1 AND entity_id = $2", inbox.queue, entity["id"])


def _event(entity_id, tenant_id=TENANT, payload=None):
    from telemetry_worker.event_sink import TelemetryEvent

    return TelemetryEvent(
        tenant_id=tenant_id, observed_at=datetime(2026, 12, 20, 11, 35, tzinfo=timezone.utc),
        device_id="pyr-01", entity_id=entity_id, entity_type="DeviceMeasurement",
        payload=payload if payload is not None else {"measurements": {"irradiance": 412.0}},
    )


@db
def test_a_late_reading_in_a_compressed_chunk_is_written_once_with_its_row():
    late = "2026-10-01T12:00:00Z"
    entity_id = f"urn:ngsi-ld:DeviceMeasurement:acme:pyr-01:{uuid.uuid4().hex[:8]}"
    seed = f"{entity_id}-seed"

    async def scenario():
        sink, inbox, consumer = await _setup()
        try:
            # A chunk of each hypertable at that instant, compressed (as the policy leaves it).
            await sink.write(_late_event(seed, late))
            compressed = await sink._pool.fetchval(
                """SELECT count(compress_chunk(format('%I.%I', chunk_schema, chunk_name)::regclass, if_not_compressed => true))
                   FROM timescaledb_information.chunks
                   WHERE hypertable_name IN ('telemetry_events', 'telemetry_measurements')
                     AND range_start <= $1 AND range_end > $1""", datetime.fromisoformat(late.replace("Z", "+00:00")))
            assert compressed == 2
            entity = _dm(entity_id)
            entity["dateObserved"]["value"] = late
            await inbox.enqueue(TENANT, [entity], NOTIFIED)
            await consumer.run_once()
            return await _rows(sink, entity_id)
        finally:
            # Leave no compressed chunk behind (a DELETE touching one fails on 2.10).
            await sink._pool.execute(
                """SELECT decompress_chunk(format('%I.%I', chunk_schema, chunk_name)::regclass, if_compressed => true)
                   FROM timescaledb_information.chunks
                   WHERE hypertable_name IN ('telemetry_events', 'telemetry_measurements') AND is_compressed
                     AND range_start <= $1 AND range_end > $1""", datetime.fromisoformat(late.replace("Z", "+00:00")))
            await _delete_readings(sink, seed, late)
            await _cleanup(sink, entity_id, late)

    try:
        assert asyncio.run(scenario()) == (1, 1, 0)
    finally:
        _teardown()


def _late_event(entity_id, at):
    from telemetry_worker.event_sink import TelemetryEvent

    return TelemetryEvent(
        tenant_id=TENANT, observed_at=datetime.fromisoformat(at.replace("Z", "+00:00")), device_id="pyr-01",
        entity_id=entity_id, entity_type="DeviceMeasurement", payload={"measurements": {"irradiance": 1.0}},
    )


@db
def test_a_poison_record_is_dead_lettered_once_with_its_row():
    from telemetry_worker.event_sink import InboxAck

    entity_id = f"urn:ngsi-ld:DeviceMeasurement:acme:pyr-01:{uuid.uuid4().hex[:8]}"

    async def scenario():
        sink, inbox, _ = await _setup()
        try:
            ack = InboxAck(inbox.queue, await _inbox_row(inbox, _dm(entity_id)))
            poison = _event(entity_id, tenant_id=None)  # telemetry_events refuses it, the dead-letter table not
            first = await sink.write(poison, ack=ack)
            again = await sink.write(poison, ack=ack)  # the row is gone: already applied
            dlq = await sink._pool.fetchval("SELECT count(*) FROM telemetry_events_dlq WHERE entity_id = $1", entity_id)
            await sink._pool.execute("DELETE FROM telemetry_events_dlq WHERE entity_id = $1", entity_id)
            return first, again, dlq, (await _rows(sink, entity_id))[2]
        finally:
            await _cleanup(sink, entity_id)

    try:
        assert asyncio.run(scenario()) == (False, False, 1, 0)
    finally:
        _teardown()


@db
def test_a_record_stored_nowhere_rolls_back_and_keeps_its_row():
    from telemetry_worker.event_sink import InboxAck

    entity_id = f"urn:ngsi-ld:DeviceMeasurement:acme:pyr-01:{uuid.uuid4().hex[:8]}"

    async def scenario():
        sink, inbox, _ = await _setup()
        try:
            ack = InboxAck(inbox.queue, await _inbox_row(inbox, _dm(entity_id)))
            # A NUL character: both jsonb columns refuse it, so the dead-lettering fails too.
            with pytest.raises(Exception) as err:
                await sink.write(_event(entity_id, payload={"measurements": {"irradiance": "\u0000"}}), ack=ack)
            dlq = await sink._pool.fetchval("SELECT count(*) FROM telemetry_events_dlq WHERE entity_id = $1", entity_id)
            return type(err.value).__name__, dlq, await _rows(sink, entity_id)
        finally:
            await _cleanup(sink, entity_id)

    try:
        name, dlq, rows = asyncio.run(scenario())
        assert (dlq, rows) == (0, (0, 0, 1))
        assert name == "UntranslatableCharacterError"
    finally:
        _teardown()


@db
def test_two_writers_of_one_row_write_it_once():
    """A lock handover overlap: both consumers hold the row; the second DELETE finds it gone."""
    from telemetry_worker.event_sink import InboxAck

    entity_id = f"urn:ngsi-ld:DeviceMeasurement:acme:pyr-01:{uuid.uuid4().hex[:8]}"

    async def scenario():
        sink, inbox, _ = await _setup()
        other = PostgreSQLSink(dsn=DSN, max_pool=2)
        await other.start()
        try:
            ack = InboxAck(inbox.queue, await _inbox_row(inbox, _dm(entity_id)))
            results = await asyncio.gather(sink.write(_event(entity_id), ack=ack), other.write(_event(entity_id), ack=ack))
            return sorted(results), await _rows(sink, entity_id)
        finally:
            await other.stop()
            await _cleanup(sink, entity_id)

    try:
        assert asyncio.run(scenario()) == ([False, True], (1, 1, 0))
    finally:
        _teardown()


@db
def test_a_connection_lost_mid_transaction_keeps_the_row_and_writes_once(monkeypatch):
    entity_id = f"urn:ngsi-ld:DeviceMeasurement:acme:pyr-01:{uuid.uuid4().hex[:8]}"

    async def scenario():
        sink, inbox, consumer = await _setup()
        admin = await __import__("asyncpg").connect(DSN)
        try:
            await inbox.enqueue(TENANT, [_dm(entity_id)], NOTIFIED)
            insert = PostgreSQLSink._insert_one
            cut = []

            async def connection_lost_after_the_insert(self, conn, record, event, *args):
                await insert(self, conn, record, event, *args)
                if not cut:
                    cut.append(event.entity_id)
                    await admin.execute("SELECT pg_terminate_backend($1)", conn.get_server_pid())

            monkeypatch.setattr(PostgreSQLSink, "_insert_one", connection_lost_after_the_insert)
            await consumer.run_once()  # transient: the row is retried with a backoff
            after_cut = await _rows(sink, entity_id)
            await sink._pool.execute("UPDATE notification_inbox SET available_at = now() WHERE entity_id = $1", entity_id)
            await consumer.run_once()
            return after_cut, await _rows(sink, entity_id)
        finally:
            await admin.close()
            await _cleanup(sink, entity_id)

    try:
        assert asyncio.run(scenario()) == ((0, 0, 1), (1, 1, 0))
    finally:
        _teardown()


@db
@pytest.mark.parametrize("delay_ms", [0, 1, 2, 3, 5, 8, 13, 21, 34])
def test_a_pass_cancelled_at_any_point_writes_each_reading_once(delay_ms):
    """A pass of several rows cancelled wherever it is (the worker stopping); the next pass drains the rest."""
    entity_ids = [f"urn:ngsi-ld:DeviceMeasurement:acme:pyr-01:{uuid.uuid4().hex[:8]}" for _ in range(12)]

    async def scenario():
        sink, inbox, consumer = await _setup()
        stopped = False
        try:
            await inbox.enqueue(TENANT, [_dm(e) for e in entity_ids], NOTIFIED)
            task = asyncio.create_task(consumer.run_once())
            await asyncio.sleep(delay_ms / 1000)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            while await consumer.run_once():  # the next passes, after the restart
                pass
            rows = [await _rows(sink, e) for e in entity_ids]
            for e in entity_ids:
                await _delete_readings(sink, e)
            await asyncio.wait_for(sink.stop(), 10)  # no connection left in use
            stopped = True
            return rows
        finally:
            if not stopped:
                sink._pool.terminate()

    try:
        assert asyncio.run(scenario()) == [(1, 1, 0)] * 12
    finally:
        _teardown()


@db
def test_a_cancel_that_meets_a_lost_connection_mid_write_still_ends_the_pass(monkeypatch):
    """The worker stops just as the database ends the write's connection: the pass ends as
    cancelled (the failed rollback does not take the cancel's place), and the reading is
    written once by the next pass."""
    entity_id = f"urn:ngsi-ld:DeviceMeasurement:acme:pyr-01:{uuid.uuid4().hex[:8]}"

    async def scenario():
        sink, inbox, consumer = await _setup()
        admin = await __import__("asyncpg").connect(DSN)
        try:
            await inbox.enqueue(TENANT, [_dm(entity_id)], NOTIFIED)
            insert = PostgreSQLSink._insert_one
            inside = asyncio.Event()
            pids = []

            async def held_after_the_insert(self, conn, record, event, *args):
                await insert(self, conn, record, event, *args)
                if not pids:
                    pids.append(conn.get_server_pid())
                    inside.set()
                    await asyncio.sleep(3600)  # the transaction stays open here

            monkeypatch.setattr(PostgreSQLSink, "_insert_one", held_after_the_insert)
            task = asyncio.create_task(consumer.run_once())
            await asyncio.wait_for(inside.wait(), 10)
            await admin.execute("SELECT pg_terminate_backend($1)", pids[0])
            task.cancel()
            done, _ = await asyncio.wait({task}, timeout=5)
            if not done:
                outcome = "kept running"
                while not task.done():
                    task.cancel()
                    await asyncio.wait({task}, timeout=0.5)
            else:
                outcome = "cancelled" if task.cancelled() else repr(task.exception())
            after_cut = await _rows(sink, entity_id)
            await sink._pool.execute("UPDATE notification_inbox SET available_at = now() WHERE entity_id = $1", entity_id)
            await consumer.run_once()
            return outcome, after_cut, await _rows(sink, entity_id)
        finally:
            await admin.close()
            await _cleanup(sink, entity_id)

    try:
        assert asyncio.run(scenario()) == ("cancelled", (0, 0, 1), (1, 1, 0))
    finally:
        _teardown()


LATE = "2026-10-01T12:00:00Z"
LATE_AT = datetime.fromisoformat(LATE.replace("Z", "+00:00"))
# A literal range, so TimescaleDB plans only that week's chunk of each hypertable.
OLD_WEEK = "observed_at >= '2026-10-01' AND observed_at < '2026-10-08'"


async def _compress_week(sink):
    return await sink._pool.fetchval(
        """SELECT count(compress_chunk(format('%I.%I', chunk_schema, chunk_name)::regclass, if_not_compressed => true))
           FROM timescaledb_information.chunks
           WHERE hypertable_name IN ('telemetry_events', 'telemetry_measurements')
             AND range_start <= $1 AND range_end > $1""", LATE_AT)


async def _old_week_compressed(sink, seed):
    """A chunk of each hypertable at LATE, compressed (as the policy leaves a closed week)."""
    await sink.write(_late_event(seed, LATE))
    assert await _compress_week(sink) == 2


async def _late_cleanup(sink, entity_id, seed):
    # Leave no compressed chunk behind (a DELETE touching one fails on 2.10).
    await sink._pool.execute(
        """SELECT decompress_chunk(format('%I.%I', chunk_schema, chunk_name)::regclass, if_compressed => true)
           FROM timescaledb_information.chunks
           WHERE hypertable_name IN ('telemetry_events', 'telemetry_measurements') AND is_compressed
             AND range_start <= $1 AND range_end > $1""", LATE_AT)
    await sink._pool.execute("DELETE FROM telemetry_events_dlq WHERE entity_id = $1", entity_id)
    await sink._pool.execute("DELETE FROM notification_inbox_dead WHERE entity_id = $1", entity_id)
    await _delete_readings(sink, seed, LATE)
    await _cleanup(sink, entity_id, LATE)


async def _enqueue_late(inbox, entity_id):
    entity = _dm(entity_id)
    entity["dateObserved"]["value"] = LATE
    await inbox.enqueue(TENANT, [entity], NOTIFIED)


async def _dlq(sink, entity_id):
    return await sink._pool.fetchval("SELECT count(*) FROM telemetry_events_dlq WHERE entity_id = $1", entity_id)


@db
def test_a_late_reading_closes_no_lock_cycle_with_a_reader_of_both_old_weeks():
    """A reader holds a read of the old week of telemetry_measurements, then reads the old week of
    telemetry_events while the consumer writes a late reading into that week. The decompression runs
    outside the write's transaction, so no chunk lock outlives its statement and the consumer holds
    nothing the reader needs: no deadlock, and the reading is written once (never dead-lettered)."""
    import asyncpg

    entity_id = f"urn:ngsi-ld:DeviceMeasurement:acme:pyr-01:{uuid.uuid4().hex[:8]}"
    seed = f"{entity_id}-seed"

    async def scenario():
        sink, inbox, consumer = await _setup()
        reader = await asyncpg.connect(DSN)
        try:
            await _old_week_compressed(sink, seed)
            await _enqueue_late(inbox, entity_id)
            tr = reader.transaction()
            await tr.start()
            await reader.fetchval(f"SELECT count(*) FROM telemetry_measurements WHERE {OLD_WEEK}")
            task = asyncio.create_task(consumer.run_once())
            waiting = 0
            for _ in range(400):  # until the consumer waits on the reader's lock
                waiting = await sink._pool.fetchval(
                    "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND pid <> $1",
                    reader.get_server_pid())
                if waiting or task.done():
                    break
                await asyncio.sleep(0.05)
            try:
                await reader.fetchval(f"SELECT count(*) FROM telemetry_events WHERE {OLD_WEEK}")
                outcome = "read"
                await tr.commit()
            except asyncpg.exceptions.DeadlockDetectedError:
                outcome = "deadlock"
                await tr.rollback()
            await asyncio.wait_for(task, 60)
            return waiting, outcome, await _dlq(sink, entity_id), await _rows(sink, entity_id)
        finally:
            await reader.close()
            await _late_cleanup(sink, entity_id, seed)

    try:
        assert asyncio.run(scenario()) == (1, "read", 0, (1, 1, 0))
    finally:
        _teardown()


@db
def test_a_chunk_compressed_again_before_the_retry_is_a_transient_failure_that_keeps_the_row(monkeypatch):
    """The write's transaction after the decompression meets a compressed chunk again (the policy
    compressed it in between, or another chunk): a transient failure. The row stays in the inbox
    with a backoff, nothing is written or dead-lettered, and the pass does not try a third time."""
    entity_id = f"urn:ngsi-ld:DeviceMeasurement:acme:pyr-01:{uuid.uuid4().hex[:8]}"
    seed = f"{entity_id}-seed"

    async def scenario():
        sink, inbox, consumer = await _setup()
        try:
            await _old_week_compressed(sink, seed)
            await _enqueue_late(inbox, entity_id)
            decompress = PostgreSQLSink._decompress_at
            calls = []

            async def compressed_again_in_between(self, conn, event):
                calls.append(event.entity_id)
                await decompress(self, conn, event)
                await _compress_week(sink)

            monkeypatch.setattr(PostgreSQLSink, "_decompress_at", compressed_again_in_between)
            await consumer.run_once()
            row = await sink._pool.fetchrow(
                "SELECT attempts, available_at > now() AS later FROM notification_inbox WHERE entity_id = $1", entity_id)
            first = (len(calls), row["attempts"], row["later"], await _dlq(sink, entity_id), await _rows(sink, entity_id))
            monkeypatch.setattr(PostgreSQLSink, "_decompress_at", decompress)
            await sink._pool.execute("UPDATE notification_inbox SET available_at = now() WHERE entity_id = $1", entity_id)
            await consumer.run_once()
            return first, await _rows(sink, entity_id)
        finally:
            await _late_cleanup(sink, entity_id, seed)

    try:
        assert asyncio.run(scenario()) == ((1, 1, True, 0, (0, 0, 1)), (1, 1, 0))
    finally:
        _teardown()


@db
def test_a_cancel_between_the_rollback_and_the_retry_keeps_the_row_and_writes_nothing(monkeypatch):
    """The worker stops after the write's transaction rolled back on the compressed chunk and the chunk
    was decompressed, before the transaction runs again: the pass ends as cancelled, the row stays and
    nothing is written; the next pass writes the reading once. (No other consumer takes the row
    meanwhile: one consumer per queue, held by the advisory lock, see inbox_consumer.)"""
    entity_id = f"urn:ngsi-ld:DeviceMeasurement:acme:pyr-01:{uuid.uuid4().hex[:8]}"
    seed = f"{entity_id}-seed"

    async def scenario():
        sink, inbox, consumer = await _setup()
        try:
            await _old_week_compressed(sink, seed)
            await _enqueue_late(inbox, entity_id)
            decompress = PostgreSQLSink._decompress_at
            inside = asyncio.Event()

            async def held_after_decompressing(self, conn, event):
                found = await decompress(self, conn, event)
                if not inside.is_set():
                    inside.set()
                    await asyncio.sleep(3600)  # between the decompression and the second run
                return found

            monkeypatch.setattr(PostgreSQLSink, "_decompress_at", held_after_decompressing)
            task = asyncio.create_task(consumer.run_once())
            await asyncio.wait_for(inside.wait(), 30)
            task.cancel()
            done, _ = await asyncio.wait({task}, timeout=5)
            outcome = ("cancelled" if task.cancelled() else repr(task.exception())) if done else "kept running"
            after_cancel = await _rows(sink, entity_id)
            await consumer.run_once()  # the next pass, after the restart
            return outcome, after_cancel, await _rows(sink, entity_id), await _dlq(sink, entity_id)
        finally:
            await _late_cleanup(sink, entity_id, seed)  # ends with sink.stop(): no connection left in use

    try:
        assert asyncio.run(scenario()) == ("cancelled", (0, 0, 1), (1, 1, 0), 0)
    finally:
        _teardown()


@db
def test_a_failed_decompression_is_a_transient_failure_that_keeps_the_row(monkeypatch):
    """The decompression itself fails with a server error (a lock or statement timeout, a deadlock):
    not the record's fault. The row stays with a backoff and nothing is written or dead-lettered."""
    entity_id = f"urn:ngsi-ld:DeviceMeasurement:acme:pyr-01:{uuid.uuid4().hex[:8]}"
    seed = f"{entity_id}-seed"

    async def scenario():
        sink, inbox, consumer = await _setup()
        try:
            await _old_week_compressed(sink, seed)
            await _enqueue_late(inbox, entity_id)
            monkeypatch.setattr(PostgreSQLSink, "DECOMPRESS_SQL", "SELECT 1 / 0 WHERE $1::regclass IS NOT NULL")
            await consumer.run_once()
            row = await sink._pool.fetchrow(
                "SELECT attempts, last_error FROM notification_inbox WHERE entity_id = $1", entity_id)
            dead = await sink._pool.fetchval(
                "SELECT count(*) FROM notification_inbox_dead WHERE entity_id = $1", entity_id)
            first = (row and row["attempts"], row and "division by zero" in row["last_error"], dead,
                     await _dlq(sink, entity_id), await _rows(sink, entity_id))
            monkeypatch.undo()
            await sink._pool.execute("UPDATE notification_inbox SET available_at = now() WHERE entity_id = $1", entity_id)
            await consumer.run_once()
            return first, await _rows(sink, entity_id)
        finally:
            await _late_cleanup(sink, entity_id, seed)

    try:
        assert asyncio.run(scenario()) == ((1, True, 0, 0, (0, 0, 1)), (1, 1, 0))
    finally:
        _teardown()
