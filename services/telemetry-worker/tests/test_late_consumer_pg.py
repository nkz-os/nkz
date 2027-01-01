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
    the chunks stay compressed with no heap, and the row waits for the next window, uncounted (a
    failure of the week, not of the row)."""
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
        assert rec["attempts"] == 0 and rec["available_at"] == datetime(2026, 12, 30, 10, 16, tzinfo=timezone.utc)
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


class CountingOps(WeekOnlyOps):
    def __init__(self, pool):
        super().__init__(pool)
        self.decompressed = 0

    async def decompress(self, chunk, seconds):
        self.decompressed += 1
        return await super().decompress(chunk, seconds)


@db
def test_a_week_whose_rows_are_all_before_their_tenants_cutoff_is_emptied_without_decompressing():
    """A reading deferred to the late queue before its tenant's cutoff was set: in its window the row
    goes to the dead table as refused by the cutoff (no payload) and the week is never decompressed."""
    tenant = f"acme-{uuid.uuid4().hex[:8]}"
    entity_id = f"urn:ngsi-ld:DeviceMeasurement:{tenant}:pyr-01:{uuid.uuid4().hex[:8]}"
    seed = f"{entity_id}-seed"

    async def scenario():
        sink, inbox, consumer = await _setup()
        try:
            await _old_week_compressed(sink, seed)
            entity = _dm(entity_id)
            entity["dateObserved"]["value"] = LATE
            await inbox.enqueue(tenant, [entity], NOTIFIED)
            await consumer.run_once()  # compressed week: moved to the late queue
            await sink._pool.execute(
                "INSERT INTO telemetry_tenant_cutoffs (tenant_id, cutoff, set_by, reason) "
                "VALUES ($1, '2026-12-30T00:00:00Z', 'test', 'test')", tenant)
            late_inbox = NotificationInbox(sink._pool, queue=f"{inbox.queue}-late")
            ops = CountingOps(sink._pool)
            late = lc.LateQueueConsumer(
                late_inbox, lock_pool=None, ops=ops, gate=OpenGate(),
                process=functools.partial(nh.process_entities, late=True), clock=lambda: WINDOW)
            written = await late.run_once()
            dead = await sink._pool.fetch(
                "SELECT last_error, payload::text AS payload FROM notification_inbox_dead WHERE entity_id = $1",
                entity_id)
            return (written, ops.decompressed, (await late_inbox.stats())[0],
                    [(r["last_error"], r["payload"]) for r in dead], await _old_week_state(sink))
        finally:
            await _late_cleanup(sink, entity_id, seed)

    try:
        written, decompressed, depth, dead, week = asyncio.run(scenario())
        # Handled counts the refused row, as in the live queue; nothing reached the hypertables.
        assert (written, decompressed, depth) == (1, 0, 0)
        assert dead == [("before_tenant_cutoff", "{}")]
        assert [compressed for compressed, _ in week] == [True, True]
    finally:
        _teardown()


async def _counts(sink, tenant, entity_id, at):
    return tuple([await sink._pool.fetchval(
        f"SELECT count(*) FROM {table} WHERE tenant_id = $1 AND entity_id = $2 AND observed_at = $3",
        tenant, entity_id, at) for table in ("telemetry_events", "telemetry_measurements")])


async def _dead_errors(sink, entity_id):
    return [r[0] for r in await sink._pool.fetch(
        "SELECT last_error FROM notification_inbox_dead WHERE entity_id = $1", entity_id)]


@db
def test_a_week_with_rows_of_a_tenant_without_cutoff_is_decompressed_and_only_the_refused_row_dies():
    """Mixed week: the reading of a tenant without cutoff is written into the decompressed week; the
    one older than its tenant's cutoff goes to the dead table; the week is compressed again."""
    cut = f"acme-{uuid.uuid4().hex[:8]}"
    refused = f"urn:ngsi-ld:DeviceMeasurement:{cut}:pyr-01:{uuid.uuid4().hex[:8]}"
    kept = f"urn:ngsi-ld:DeviceMeasurement:acme:pyr-01:{uuid.uuid4().hex[:8]}"
    seed = f"{kept}-seed"

    async def scenario():
        sink, inbox, consumer = await _setup()
        try:
            await _old_week_compressed(sink, seed)
            for tenant, entity_id in ((cut, refused), (TENANT, kept)):
                entity = _dm(entity_id)
                entity["dateObserved"]["value"] = LATE
                await inbox.enqueue(tenant, [entity], NOTIFIED)
            await consumer.run_once()  # both deferred
            await sink._pool.execute(
                "INSERT INTO telemetry_tenant_cutoffs (tenant_id, cutoff, set_by, reason) "
                "VALUES ($1, '2026-12-30T00:00:00Z', 'test', 'test')", cut)
            late_inbox = NotificationInbox(sink._pool, queue=f"{inbox.queue}-late")
            ops = CountingOps(sink._pool)
            late = lc.LateQueueConsumer(
                late_inbox, lock_pool=None, ops=ops, gate=OpenGate(),
                process=functools.partial(nh.process_entities, late=True), clock=lambda: WINDOW)
            await late.run_once()
            return (ops.decompressed, await _counts(sink, TENANT, kept, LATE_AT),
                    await _counts(sink, cut, refused, LATE_AT), await _dead_errors(sink, refused),
                    await _dead_errors(sink, kept), (await late_inbox.stats())[0], await _old_week_state(sink))
        finally:
            await sink._pool.execute("DELETE FROM notification_inbox_dead WHERE entity_id = $1", refused)
            await _late_cleanup(sink, kept, seed)  # closes the pool

    try:
        decompressed, kept_rows, refused_rows, refused_dead, kept_dead, depth, week = asyncio.run(scenario())
        assert decompressed == 2 and kept_rows == (1, 1) and refused_rows == (0, 0)
        assert refused_dead == ["before_tenant_cutoff"] and kept_dead == [] and depth == 0
        assert [compressed for compressed, _ in week] == [True, True]
    finally:
        _teardown()


@db
def test_a_row_keyed_before_the_cutoff_whose_reading_is_newer_is_written_not_lost():
    """The queue's key is the entity as notified; the write's instant comes from the payload read back
    from jsonb (other key order). A row keyed before its tenant's cutoff whose reading is in fact newer
    takes the no-decompression path and its reading is still written, in its own (open) week."""
    tenant = f"acme-{uuid.uuid4().hex[:8]}"
    entity_id = f"urn:ngsi-ld:AgriSensor:{tenant}:{uuid.uuid4().hex[:8]}"
    seed = f"urn:ngsi-ld:DeviceMeasurement:acme:pyr-01:{uuid.uuid4().hex[:8]}-seed"
    recent = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=1)
    entity = {  # as notified, `temperature` (LATE) first; read back from jsonb, `t` (recent) first
        "id": entity_id, "type": "AgriSensor",
        "temperature": {"type": "Property", "value": 21.5, "observedAt": LATE},
        "t": {"type": "Property", "value": 1.0, "observedAt": recent.isoformat().replace("+00:00", "Z")},
    }

    async def scenario():
        sink, inbox, _consumer = await _setup()
        try:
            await _old_week_compressed(sink, seed)
            late_inbox = NotificationInbox(sink._pool, queue=f"{inbox.queue}-late")
            await late_inbox.enqueue(tenant, [entity], NOTIFIED)  # as a deferral before the cutoff left it
            key = await sink._pool.fetchval("SELECT observed_at FROM notification_inbox WHERE entity_id = $1", entity_id)
            await sink._pool.execute(
                "INSERT INTO telemetry_tenant_cutoffs (tenant_id, cutoff, set_by, reason) "
                "VALUES ($1, '2026-12-30T00:00:00Z', 'test', 'test')", tenant)
            ops = CountingOps(sink._pool)
            late = lc.LateQueueConsumer(
                late_inbox, lock_pool=None, ops=ops, gate=OpenGate(),
                process=functools.partial(nh.process_entities, late=True), clock=lambda: WINDOW)
            await late.run_once()
            return (key, ops.decompressed, await _counts(sink, tenant, entity_id, recent),
                    await _dead_errors(sink, entity_id), (await late_inbox.stats())[0])
        finally:
            for table in ("telemetry_measurements", "telemetry_events"):
                await sink._pool.execute(
                    f"DELETE FROM {table} WHERE tenant_id = $1 AND entity_id = $2 AND observed_at = $3",
                    tenant, entity_id, recent)
            await _late_cleanup(sink, entity_id, seed)

    try:
        key, decompressed, rows, dead, depth = asyncio.run(scenario())
        assert key == LATE_AT  # keyed before the cutoff
        assert decompressed == 0 and rows[0] == 1 and rows[1] >= 1 and dead == [] and depth == 0
    finally:
        _teardown()


@db
def test_a_compression_waits_for_a_reader_at_most_the_lock_timeout_and_leaves_the_chunk_decompressed():
    """An open reader of a decompressed chunk: the compression gives up after the lock timeout instead
    of queueing every new reader behind it for its whole cap; once the reader is gone it compresses."""
    seed = f"urn:ngsi-ld:DeviceMeasurement:acme:pyr-01:{uuid.uuid4().hex[:8]}-seed"

    async def scenario():
        sink, _inbox, _consumer = await _setup()
        try:
            await _old_week_compressed(sink, seed)
            ops = lc.ChunkOps(sink._pool)
            start, end = await ops.week_of(LATE_AT)
            chunk = (await ops.chunks_between(start, end))[0].name
            assert await ops.decompress(chunk, 60) == "ok"
            reader = await sink._pool.acquire()
            tx = reader.transaction()
            await tx.start()
            await reader.fetchval(f"SELECT count(*) FROM {chunk}")
            t0 = asyncio.get_running_loop().time()
            blocked = await ops.compress(chunk, 60)
            took = asyncio.get_running_loop().time() - t0
            still = await sink._pool.fetchval(lc.IS_COMPRESSED_SQL, chunk)
            await tx.rollback()
            await sink._pool.release(reader)
            return blocked, took, still, await ops.compress(chunk, 60), await sink._pool.fetchval(lc.IS_COMPRESSED_SQL, chunk)
        finally:
            await _late_cleanup(sink, seed, seed)

    try:
        blocked, took, still, after, compressed = asyncio.run(scenario())
        assert blocked == "lock_timeout" and took < lc.LOCK_TIMEOUT_SECONDS + 3 and still is False
        assert after == "ok" and compressed is True
    finally:
        _teardown()


@db
def test_compressing_a_chunk_that_no_longer_exists_says_gone():
    async def scenario():
        sink, _inbox, _consumer = await _setup()
        try:
            return await lc.ChunkOps(sink._pool).compress("_timescaledb_internal._hyper_999999_999999_chunk", 10)
        finally:
            await sink.stop()

    try:
        assert asyncio.run(scenario()) == "gone"
    finally:
        _teardown()
