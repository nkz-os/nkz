"""The late queue's consumer against PostgreSQL + TimescaleDB (TELEMETRY_TEST_DSN, the hypertables'
owner, no superuser, as in production): the real chunk operations, the real handler and sink."""

import asyncio
import functools
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from telemetry_worker import late_consumer as lc
from telemetry_worker import notification_handler as nh
from telemetry_worker.inbox import NotificationInbox
from test_inbox_ack_with_write import (
    DSN,
    LATE,
    LATE_AT,
    NOTIFIED,
    OLD_WEEK,
    TENANT,
    _delete_readings,
    _dm,
    _enqueue_late,
    _late_cleanup,
    _old_week_compressed,
    _old_week_state,
    _readings_at,
    _setup,
    _teardown,
)

db = pytest.mark.skipif(not DSN, reason="TELEMETRY_TEST_DSN not set")
WINDOW = datetime(2026, 12, 30, 9, 16, tzinfo=timezone.utc)  # a :16 outside every blackout


class OpenGate:
    async def check(self):
        return True, "open"


class WeekOnlyOps(lc.ChunkOps):
    """The real operations; repairs limited to the test's week (LATE), so the repair never touches
    another test's chunk in the shared database."""

    async def repair_candidates(self, now):
        start, end = await self.week_of(LATE_AT)
        mine = {c.name for c in await self.chunks_between(start, end)}
        return [(a, c) for a, c in await super().repair_candidates(now) if c in mine]


def _late_consumer(sink, inbox):
    late_inbox = NotificationInbox(sink._pool, queue=f"{inbox.queue}-late")
    return late_inbox, lc.LateQueueConsumer(
        late_inbox, lock_pool=None, ops=WeekOnlyOps(sink._pool), gate=OpenGate(),
        process=functools.partial(nh.process_entities, late=True), clock=lambda: WINDOW)


async def _values_at(sink, entity_id, at):
    return [r[0] for r in await sink._pool.fetch(
        "SELECT payload->'measurements' FROM telemetry_events WHERE tenant_id = $1 AND entity_id = $2 AND observed_at = $3",
        TENANT, entity_id, at)]


@db
def test_a_deferred_reading_is_written_by_the_late_consumer_and_its_week_compressed_again():
    """The whole path: the live consumer moves the late row; in its window the late consumer
    decompresses the week, writes the reading once, compresses the week again (no heap left) and the
    late queue is empty. A later live reading of the same entity, already written, stays as it was."""
    entity_id = f"urn:ngsi-ld:DeviceMeasurement:acme:pyr-01:{uuid.uuid4().hex[:8]}"
    seed = f"{entity_id}-seed"
    live_at = datetime(2026, 12, 20, 11, 40, tzinfo=timezone.utc)

    async def scenario():
        sink, inbox, consumer = await _setup()
        try:
            await _old_week_compressed(sink, seed)
            live = _dm(entity_id, value=7.0)
            live["dateObserved"]["value"] = live_at.isoformat().replace("+00:00", "Z")
            await inbox.enqueue(TENANT, [live], NOTIFIED)
            await consumer.run_once()  # the live reading, written first
            live_before = await _values_at(sink, entity_id, live_at)
            await _enqueue_late(inbox, entity_id)
            await consumer.run_once()  # the late one: moved to the late queue
            late_inbox, late = _late_consumer(sink, inbox)
            written = await late.run_once()
            again = await late.run_once()  # same window: nothing more
            return (written, again, await _readings_at(sink, entity_id, LATE_AT),
                    live_before, await _values_at(sink, entity_id, live_at),
                    await _readings_at(sink, entity_id, live_at), await _old_week_state(sink),
                    await late_inbox.stats())
        finally:
            await _delete_readings(sink, entity_id, live_at.isoformat())
            await _late_cleanup(sink, entity_id, seed)

    try:
        written, again, late_rows, live_before, live_after, live_rows, week, (depth, _) = asyncio.run(scenario())
        assert (written, again, late_rows) == (1, 0, (1, 1))
        assert live_after == live_before and len(live_after) == 1 and live_rows == (1, 1)
        assert [compressed for compressed, _ in week] == [True, True]
        assert depth == 0
    finally:
        _teardown()


@db
def test_a_reader_of_the_week_keeps_it_the_lock_fails_before_writing_and_the_week_waits():
    """A reader holds the old week: LOCK TABLE (lock_timeout 5 s) fails before anything is written,
    the chunks stay compressed with no heap, and the row waits for the next window, one attempt."""
    import asyncpg

    entity_id = f"urn:ngsi-ld:DeviceMeasurement:acme:pyr-01:{uuid.uuid4().hex[:8]}"
    seed = f"{entity_id}-seed"

    async def scenario():
        sink, inbox, consumer = await _setup()
        reader = await asyncpg.connect(DSN)
        try:
            await _old_week_compressed(sink, seed)
            await _enqueue_late(inbox, entity_id)
            await consumer.run_once()
            late_inbox, late = _late_consumer(sink, inbox)
            tr = reader.transaction()
            await tr.start()
            await reader.fetchval(f"SELECT count(*) FROM telemetry_events WHERE {OLD_WEEK}")
            try:
                written = await asyncio.wait_for(late.run_once(), 120)
            finally:
                await tr.rollback()
            rec = await sink._pool.fetchrow(
                "SELECT attempts, available_at, last_error FROM notification_inbox WHERE entity_id = $1", entity_id)
            return written, await _readings_at(sink, entity_id, LATE_AT), await _old_week_state(sink), dict(rec)
        finally:
            await reader.close()
            await _late_cleanup(sink, entity_id, seed)

    try:
        written, rows, week, rec = asyncio.run(scenario())
        assert written == 0 and rows == (0, 0)
        assert week == [(True, 0), (True, 0)]
        assert rec["attempts"] == 1 and rec["available_at"] == datetime(2026, 12, 30, 10, 16, tzinfo=timezone.utc)
        assert rec["last_error"].startswith("lock timeout on _timescaledb_internal.")
    finally:
        _teardown()


@db
def test_the_chunk_operations_decompress_and_compress_a_real_week_as_its_owner():
    entity_id = f"urn:ngsi-ld:DeviceMeasurement:acme:pyr-01:{uuid.uuid4().hex[:8]}"
    seed = f"{entity_id}-seed"

    async def scenario():
        sink, inbox, _ = await _setup()
        try:
            await _old_week_compressed(sink, seed)
            ops = lc.ChunkOps(sink._pool)
            start, end = await ops.week_of(LATE_AT)
            chunks = await ops.chunks_between(start, end)
            dec = [await ops.decompress(c.name, 60) for c in chunks]
            mid = await _old_week_state(sink)
            comp = [await ops.compress(c.name, 60) for c in chunks]
            heap = [await ops.vacuum_if_dead(c.name, 60) for c in chunks]
            return (start <= LATE_AT < end, [c.compressed for c in chunks], dec, [m[0] for m in mid], comp,
                    await _old_week_state(sink), heap)
        finally:
            await _late_cleanup(sink, entity_id, seed)

    try:
        inside, compressed, dec, mid, comp, after, heap = asyncio.run(scenario())
        assert inside and compressed == [True, True]
        assert dec == ["ok", "ok"] and mid == [False, False]
        assert comp == ["ok", "ok"] and after == [(True, 0), (True, 0)] and heap == [0, 0]
    finally:
        _teardown()


@db
def test_the_catalog_shows_a_week_left_decompressed_and_a_dead_heap_and_a_new_consumer_repairs_both():
    """No memory: what a stop in the middle leaves (a decompressed week; a decompression rolled
    back, whose heap stays as dead tuples on a chunk still compressed) is found in the catalog and
    repaired by a consumer that never saw it happen, with an empty queue."""
    entity_id = f"urn:ngsi-ld:DeviceMeasurement:acme:pyr-01:{uuid.uuid4().hex[:8]}"
    seed = f"{entity_id}-seed"

    async def scenario():
        sink, inbox, _ = await _setup()
        try:
            await _old_week_compressed(sink, seed)
            plain = lc.ChunkOps(sink._pool)
            start, end = await plain.week_of(LATE_AT)
            ev, me = [c.name for c in await plain.chunks_between(start, end)]
            assert await plain.decompress(ev, 60) == "ok"  # left decompressed (a stop before compressing)
            async with sink._pool.acquire() as conn:  # a decompression rolled back (a cut)
                tr = conn.transaction()
                await tr.start()
                await conn.execute("SELECT decompress_chunk($1::regclass)", me)
                await tr.rollback()
            ops = WeekOnlyOps(sink._pool)
            found = await ops.repair_candidates(datetime.now(timezone.utc))
            before = await _old_week_state(sink)
            _, late = _late_consumer(sink, inbox)
            written = await late.run_once()
            return found, before, written, await _old_week_state(sink), await ops.repair_candidates(datetime.now(timezone.utc))
        finally:
            await _late_cleanup(sink, entity_id, seed)

    try:
        found, before, written, after, left = asyncio.run(scenario())
        assert [a for a, _ in found] == ["compress", "vacuum"]
        assert before[0][0] is False and before[1][0] is True and before[1][1] > 0
        assert written == 0 and after == [(True, 0), (True, 0)] and left == []
    finally:
        _teardown()


@db
def test_a_late_reading_whose_attributes_carry_different_instants_is_written_in_its_own_week():
    """The queue's column comes from the entity as notified, the write's instant from the row's payload
    read back from jsonb, whose key order differs: with attributes of different observedAt the two can
    fall in different weeks. The first window meets the compressed chunk of the write's week, moves the
    row there uncounted; the next window writes it."""
    entity_id = f"urn:ngsi-ld:AgriSensor:acme:{uuid.uuid4().hex[:8]}"
    seed = f"urn:ngsi-ld:DeviceMeasurement:acme:pyr-01:{uuid.uuid4().hex[:8]}-seed"
    recent = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=1)
    entity = {  # as notified, `temperature` first; read back from jsonb, `t` (shorter key) first
        "id": entity_id, "type": "AgriSensor",
        "temperature": {"type": "Property", "value": 21.5, "observedAt": recent.isoformat().replace("+00:00", "Z")},
        "t": {"type": "Property", "value": 1.0, "observedAt": LATE},
    }

    async def scenario():
        sink, inbox, consumer = await _setup()
        try:
            await _old_week_compressed(sink, seed)
            await inbox.enqueue(TENANT, [entity], NOTIFIED)
            column = await sink._pool.fetchval("SELECT observed_at FROM notification_inbox WHERE entity_id = $1", entity_id)
            await consumer.run_once()  # the write meets the compressed week: deferred
            late_inbox, late = _late_consumer(sink, inbox)
            first = await late.run_once()
            rec1 = dict(await sink._pool.fetchrow(
                "SELECT queue, observed_at, attempts FROM notification_inbox WHERE entity_id = $1", entity_id))
            late._clock = lambda: WINDOW + timedelta(hours=1)
            second = await late.run_once()
            return (column, first, rec1, second, await _readings_at(sink, entity_id, LATE_AT),
                    await _old_week_state(sink), await late_inbox.stats())
        finally:
            await _late_cleanup(sink, entity_id, seed)  # decompresses, then deletes the readings at LATE

    try:
        column, first, rec1, second, rows, week, (depth, _) = asyncio.run(scenario())
        assert column == recent  # the column: not the week the write needs
        assert first == 0 and rec1["queue"].endswith("-late") and rec1["observed_at"] == LATE_AT and rec1["attempts"] == 0
        assert second == 1 and rows == (1, 2) and [c for c, _ in week] == [True, True] and depth == 0  # 2 attributes
    finally:
        _teardown()
