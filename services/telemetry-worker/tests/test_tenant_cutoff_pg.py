"""No reading of a tenant observed before its telemetry cutoff is written again (migration 135).

A tenant whose telemetry was erased up to an instant has a row in telemetry_tenant_cutoffs. The sink
checks it in the transaction of every write: an inbox row whose reading is older goes to
notification_inbox_dead as `before_tenant_cutoff` with its payload emptied (nothing of the erased
reading is kept, only what tells that it came and when), and redrive never sends it back.

Needs a database with the full schema (init.sql and every migration, TimescaleDB 2.10.2 as in
production): TELEMETRY_TEST_DSN. Skipped without it. A cutoff is never removed, so every test has
a tenant of its own.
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

from telemetry_worker import event_sink
from telemetry_worker import notification_handler as nh
from telemetry_worker.config import Settings
from telemetry_worker.event_sink import PostgreSQLSink, TelemetryEvent
from telemetry_worker.inbox import NotificationInbox
from telemetry_worker.inbox_consumer import InboxConsumer
from telemetry_worker.inbox_redrive import count_dead
from test_device_measurement_notification import FakeProfileService

DSN = os.getenv("TELEMETRY_TEST_DSN")
db = pytest.mark.skipif(not DSN, reason="TELEMETRY_TEST_DSN not set")

CUTOFF = datetime(2026, 12, 30, tzinfo=timezone.utc)
BEFORE = "2026-12-29T11:35:00Z"   # inside the last week: never in a compressed chunk in these tests
AFTER = "2026-12-31T11:35:00Z"
NOTIFIED = datetime(2027, 1, 1, 9, 0, tzinfo=timezone.utc)


def _tenant():
    return f"acme-{uuid.uuid4().hex[:8]}"


def _dm(tenant, entity_id, at, value=412.0):
    return {
        "id": entity_id,
        "type": "DeviceMeasurement",
        "refDevice": {"type": "Relationship", "object": f"urn:ngsi-ld:Device:{tenant}:pyr-01"},
        "name": {"type": "Property", "value": "irradiance"},
        "controlledProperty": {"type": "Property", "value": "solarRadiation"},
        "measurementType": {"type": "Property", "value": "instant"},
        "numValue": {"type": "Property", "value": value},
        "dateObserved": {"type": "Property", "value": at},
    }


def _counted(path):
    return event_sink.TELEMETRY_BEFORE_CUTOFF._metrics[(path,)]._value.get()


async def _setup():
    sink = PostgreSQLSink(dsn=DSN, max_pool=4)
    await sink.start()
    nh.init_handler(
        settings=Settings(postgres_url=DSN),
        profile_service=FakeProfileService(),
        event_sink=sink,
        dedup=None,
    )
    inbox = NotificationInbox(sink._pool, queue=f"q-{uuid.uuid4().hex[:8]}")
    return sink, inbox, InboxConsumer(inbox, lock_pool=None, defer_to=f"{inbox.queue}-late")


async def _set_cutoff(sink, tenant, cutoff=CUTOFF):
    await sink._pool.execute(
        "INSERT INTO telemetry_tenant_cutoffs (tenant_id, cutoff, set_by, reason) VALUES ($1, $2, 'test', 'test')",
        tenant, cutoff)


async def _state(sink, tenant, entity_id):
    events = await sink._pool.fetchval(
        "SELECT count(*) FROM telemetry_events WHERE tenant_id = $1 AND entity_id = $2", tenant, entity_id)
    measurements = await sink._pool.fetchval(
        "SELECT count(*) FROM telemetry_measurements WHERE tenant_id = $1 AND entity_id = $2", tenant, entity_id)
    left = await sink._pool.fetchval("SELECT count(*) FROM notification_inbox WHERE entity_id = $1", entity_id)
    dead = await sink._pool.fetch(
        "SELECT queue, last_error, payload::text AS payload, observed_at FROM notification_inbox_dead "
        "WHERE entity_id = $1", entity_id)
    return events, measurements, left, [dict(r) for r in dead]


async def _cleanup(sink, tenant, entity_id):
    for table in ("telemetry_measurements", "telemetry_events"):
        for at in (BEFORE, AFTER):
            await sink._pool.execute(
                f"DELETE FROM {table} WHERE tenant_id = $1 AND entity_id = $2 AND observed_at = '{at}'::timestamptz",
                tenant, entity_id)
    await sink._pool.execute("DELETE FROM notification_inbox WHERE entity_id = $1", entity_id)
    await sink._pool.execute("DELETE FROM notification_inbox_dead WHERE entity_id = $1", entity_id)
    await asyncio.wait_for(sink.stop(), 10)


def _teardown():
    nh.init_handler(
        settings=Settings(postgres_url="postgresql://test:test@localhost/test"),
        profile_service=FakeProfileService(), event_sink=None,
    )


def _run(scenario):
    try:
        return asyncio.run(scenario())
    finally:
        _teardown()


@db
def test_a_reading_older_than_its_tenant_cutoff_goes_to_the_dead_table_emptied_and_is_not_written():
    tenant = _tenant()
    entity_id = f"urn:ngsi-ld:DeviceMeasurement:{tenant}:pyr-01:{uuid.uuid4().hex[:8]}"

    async def scenario():
        sink, inbox, consumer = await _setup()
        try:
            await _set_cutoff(sink, tenant)
            await inbox.enqueue(tenant, [_dm(tenant, entity_id, BEFORE)], NOTIFIED)
            before = _counted("inbox")
            await consumer.run_once()
            return await _state(sink, tenant, entity_id), _counted("inbox") - before, inbox.queue
        finally:
            await _cleanup(sink, tenant, entity_id)

    (events, measurements, left, dead), counted, queue = _run(scenario)
    assert (events, measurements, left) == (0, 0, 0)
    assert len(dead) == 1 and dead[0]["queue"] == queue
    assert dead[0]["last_error"] == "before_tenant_cutoff"
    assert dead[0]["payload"] == "{}"                      # nothing of the erased reading is kept
    assert dead[0]["observed_at"] == datetime(2026, 12, 29, 11, 35, tzinfo=timezone.utc)
    assert counted == 1


@db
def test_a_reading_of_the_same_tenant_from_the_cutoff_on_is_written():
    tenant = _tenant()
    entity_id = f"urn:ngsi-ld:DeviceMeasurement:{tenant}:pyr-01:{uuid.uuid4().hex[:8]}"

    async def scenario():
        sink, inbox, consumer = await _setup()
        try:
            await _set_cutoff(sink, tenant)
            await inbox.enqueue(tenant, [_dm(tenant, entity_id, AFTER)], NOTIFIED)
            await consumer.run_once()
            return await _state(sink, tenant, entity_id)
        finally:
            await _cleanup(sink, tenant, entity_id)

    assert _run(scenario) == (1, 1, 0, [])


@db
def test_a_reading_exactly_at_the_cutoff_is_written():
    tenant = _tenant()
    entity_id = f"urn:ngsi-ld:DeviceMeasurement:{tenant}:pyr-01:{uuid.uuid4().hex[:8]}"
    at_cutoff = "2026-12-30T00:00:00Z"

    async def scenario():
        sink, inbox, consumer = await _setup()
        try:
            await _set_cutoff(sink, tenant)
            await inbox.enqueue(tenant, [_dm(tenant, entity_id, at_cutoff)], NOTIFIED)
            await consumer.run_once()
            return await _state(sink, tenant, entity_id)
        finally:
            for table in ("telemetry_measurements", "telemetry_events"):
                await sink._pool.execute(
                    f"DELETE FROM {table} WHERE tenant_id = $1 AND entity_id = $2 "
                    f"AND observed_at = '{at_cutoff}'::timestamptz", tenant, entity_id)
            await _cleanup(sink, tenant, entity_id)

    assert _run(scenario) == (1, 1, 0, [])


@db
def test_another_tenant_without_a_cutoff_writes_the_same_old_reading():
    tenant, other = _tenant(), _tenant()
    entity_id = f"urn:ngsi-ld:DeviceMeasurement:{other}:pyr-01:{uuid.uuid4().hex[:8]}"

    async def scenario():
        sink, inbox, consumer = await _setup()
        try:
            await _set_cutoff(sink, tenant)
            await inbox.enqueue(other, [_dm(other, entity_id, BEFORE)], NOTIFIED)
            await consumer.run_once()
            return await _state(sink, other, entity_id)
        finally:
            await _cleanup(sink, other, entity_id)

    assert _run(scenario) == (1, 1, 0, [])


@db
def test_redrive_never_sends_a_row_refused_by_the_cutoff_back():
    tenant = _tenant()
    entity_id = f"urn:ngsi-ld:DeviceMeasurement:{tenant}:pyr-01:{uuid.uuid4().hex[:8]}"

    async def scenario():
        sink, inbox, consumer = await _setup()
        try:
            await _set_cutoff(sink, tenant)
            await inbox.enqueue(tenant, [_dm(tenant, entity_id, BEFORE)], NOTIFIED)
            await consumer.run_once()
            dry_run = await count_dead(sink._pool, inbox.queue, None, entity_id)
            redriven = await inbox.redrive(None, entity_id)
            await consumer.run_once()
            return dry_run, redriven, await _state(sink, tenant, entity_id)
        finally:
            await _cleanup(sink, tenant, entity_id)

    dry_run, redriven, (events, measurements, left, dead) = _run(scenario)
    assert dry_run == 0 and redriven == 0                  # the dry run promises what redrive moves
    assert (events, measurements, left, len(dead)) == (0, 0, 0, 1)


@db
def test_a_write_without_an_inbox_row_drops_the_old_reading_and_counts_it():
    tenant = _tenant()
    entity_id = f"urn:ngsi-ld:DeviceMeasurement:{tenant}:pyr-01:{uuid.uuid4().hex[:8]}"

    def event(at, value):
        return TelemetryEvent(tenant_id=tenant, observed_at=datetime.fromisoformat(at.replace("Z", "+00:00")),
                              device_id="pyr-01", entity_id=entity_id, entity_type="DeviceMeasurement",
                              payload={"numValue": value})

    async def scenario():
        sink, _, _ = await _setup()
        try:
            await _set_cutoff(sink, tenant)
            before = _counted("direct")
            single = await sink.write(event(BEFORE, 1.0))
            stored = await sink.write_batch([event(BEFORE, 2.0), event(AFTER, 3.0)])
            events = await sink._pool.fetch(
                "SELECT observed_at FROM telemetry_events WHERE tenant_id = $1 AND entity_id = $2", tenant, entity_id)
            dlq = await sink._pool.fetchval(
                "SELECT count(*) FROM telemetry_events_dlq WHERE tenant_id = $1 AND entity_id = $2", tenant, entity_id)
            return single, [e.observed_at for e in stored], [r["observed_at"] for r in events], dlq, \
                _counted("direct") - before
        finally:
            await _cleanup(sink, tenant, entity_id)

    single, stored, events, dlq, counted = _run(scenario)
    after = datetime(2026, 12, 31, 11, 35, tzinfo=timezone.utc)
    assert single is False and stored == [after] and events == [after]
    assert dlq == 0 and counted == 2


@db
def test_the_worker_does_not_start_without_the_cutoff_table(monkeypatch):
    monkeypatch.setattr(PostgreSQLSink, "CUTOFF_TABLE", "public.telemetry_tenant_cutoffs_missing")

    async def scenario():
        sink = PostgreSQLSink(dsn=DSN, max_pool=2)
        await sink.start()
        try:
            await sink.require_cutoffs()
        finally:
            await asyncio.wait_for(sink.stop(), 10)

    with pytest.raises(RuntimeError, match="telemetry_tenant_cutoffs_missing"):
        asyncio.run(scenario())


@db
def test_a_tenant_without_a_cutoff_writes_old_readings_directly_as_before():
    """Every tenant but the erased one: write and write_batch store old readings and count nothing."""
    tenant, erased = _tenant(), _tenant()
    entity_id = f"urn:ngsi-ld:DeviceMeasurement:{tenant}:pyr-01:{uuid.uuid4().hex[:8]}"

    def event(at, value):
        return TelemetryEvent(tenant_id=tenant, observed_at=datetime.fromisoformat(at.replace("Z", "+00:00")),
                              device_id="pyr-01", entity_id=entity_id, entity_type="DeviceMeasurement",
                              payload={"numValue": value})

    async def scenario():
        sink, _, _ = await _setup()
        try:
            await _set_cutoff(sink, erased)
            before = _counted("direct")
            single = await sink.write(event(BEFORE, 1.0))
            await sink._pool.execute(
                "DELETE FROM telemetry_events WHERE tenant_id = $1 AND entity_id = $2", tenant, entity_id)
            stored = await sink.write_batch([event(BEFORE, 2.0), event(AFTER, 3.0)])
            events = await sink._pool.fetchval(
                "SELECT count(*) FROM telemetry_events WHERE tenant_id = $1 AND entity_id = $2", tenant, entity_id)
            return single, len(stored), events, _counted("direct") - before
        finally:
            await _cleanup(sink, tenant, entity_id)

    assert _run(scenario) == (True, 2, 2, 0)


@db
def test_the_worker_does_not_start_when_row_security_would_hide_the_cutoffs(monkeypatch):
    """A cutoffs table the worker's role reads through forced row security reads as "no cutoff"."""
    hidden = f"public.cutoffs_forced_rls_{uuid.uuid4().hex[:8]}"

    async def scenario():
        sink = PostgreSQLSink(dsn=DSN, max_pool=2)
        await sink.start()
        try:
            await sink.require_cutoffs()                       # the real table: starts
            await sink._pool.execute(f"CREATE TABLE {hidden} (tenant_id text)")
            await sink._pool.execute(f"ALTER TABLE {hidden} ENABLE ROW LEVEL SECURITY")
            await sink._pool.execute(f"ALTER TABLE {hidden} FORCE ROW LEVEL SECURITY")
            monkeypatch.setattr(PostgreSQLSink, "CUTOFF_TABLE", hidden)
            await sink.require_cutoffs()
        finally:
            await sink._pool.execute(f"DROP TABLE IF EXISTS {hidden}")
            await asyncio.wait_for(sink.stop(), 10)

    with pytest.raises(RuntimeError, match="row security"):
        asyncio.run(scenario())


@db
def test_a_retired_cutoff_no_longer_applies_and_an_old_reading_is_written():
    """The history load after a retirement: the tenant writes readings older than the old cutoff again."""
    tenant = _tenant()
    entity_id = f"urn:ngsi-ld:DeviceMeasurement:{tenant}:pyr-01:{uuid.uuid4().hex[:8]}"

    async def scenario():
        sink, inbox, consumer = await _setup()
        try:
            await _set_cutoff(sink, tenant)
            await sink._pool.execute(
                "UPDATE telemetry_tenant_cutoffs SET retired_by = 'role:test', retire_reason = 'history load' "
                "WHERE tenant_id = $1", tenant)
            await inbox.enqueue(tenant, [_dm(tenant, entity_id, BEFORE)], NOTIFIED)
            await consumer.run_once()
            return await _state(sink, tenant, entity_id)
        finally:
            await _cleanup(sink, tenant, entity_id)

    assert _run(scenario) == (1, 1, 0, [])


@db
@pytest.mark.parametrize("form", ["upper", "underscore"])
def test_a_reading_in_another_form_of_the_tenant_meets_the_same_cutoff(form):
    """The notification may carry the tenant in another case or with '_': the cutoff still applies."""
    tenant = _tenant()
    sent_as = tenant.upper() if form == "upper" else tenant.replace("-", "_")
    entity_id = f"urn:ngsi-ld:DeviceMeasurement:{tenant}:pyr-01:{uuid.uuid4().hex[:8]}"

    def event(at, value):
        return TelemetryEvent(tenant_id=sent_as, observed_at=datetime.fromisoformat(at.replace("Z", "+00:00")),
                              device_id="pyr-01", entity_id=entity_id, entity_type="DeviceMeasurement",
                              payload={"numValue": value})

    async def scenario():
        sink, inbox, consumer = await _setup()
        try:
            await _set_cutoff(sink, tenant)
            await inbox.enqueue(sent_as, [_dm(sent_as, entity_id, BEFORE)], NOTIFIED)
            await consumer.run_once()
            single = await sink.write(event(BEFORE, 1.0))
            stored = await sink.write_batch([event(BEFORE, 2.0), event(AFTER, 3.0)])
            state = await _state(sink, sent_as, entity_id)
            return single, len(stored), state
        finally:
            await _cleanup(sink, sent_as, entity_id)

    single, stored, (events, _measurements, left, dead) = _run(scenario)
    assert single is False and stored == 1          # only the reading after the cutoff
    assert (events, left, len(dead)) == (1, 0, 1) and dead[0]["last_error"] == "before_tenant_cutoff"


@db
def test_the_worker_does_not_start_without_the_tenant_key_function(monkeypatch):
    monkeypatch.setattr(PostgreSQLSink, "CUTOFF_KEY_FUNCTION", "public.telemetry_tenant_key_missing(text)")

    async def scenario():
        sink = PostgreSQLSink(dsn=DSN, max_pool=2)
        await sink.start()
        try:
            await sink.require_cutoffs()
        finally:
            await asyncio.wait_for(sink.stop(), 10)

    with pytest.raises(RuntimeError, match="telemetry_tenant_key_missing"):
        asyncio.run(scenario())
