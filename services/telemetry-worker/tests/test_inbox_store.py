"""Durable notification inbox store: pure helpers and Postgres-backed queue."""

import dataclasses
import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from telemetry_worker.inbox import InboxRow, NotificationInbox, observed_at_for

UTC = timezone.utc
T1 = datetime(2026, 11, 1, 10, 0, tzinfo=UTC)
T2 = datetime(2026, 11, 1, 11, 0, tzinfo=UTC)
RECEIVED = datetime(2026, 11, 2, 0, 0, tzinfo=UTC)
NOTIFIED = datetime(2026, 11, 1, 9, 0, tzinfo=UTC)


def dm(entity_id, when):
    return {
        "id": entity_id,
        "type": "DeviceMeasurement",
        "dateObserved": {"type": "Property", "value": when.isoformat()},
    }


def parcel(entity_id):
    return {"id": entity_id, "type": "AgriParcel", "name": {"type": "Property", "value": "x"}}


# --- pure -------------------------------------------------------------------


def test_observed_at_device_measurement_uses_date_observed():
    assert observed_at_for(dm("urn:dm:1", T1), NOTIFIED, RECEIVED) == T1


def test_observed_at_other_type_uses_notified_at():
    assert observed_at_for(parcel("urn:p:1"), NOTIFIED, RECEIVED) == NOTIFIED


def test_observed_at_other_type_prefers_attribute_observed_at():
    ent = parcel("urn:p:1")
    ent["temp"] = {"type": "Property", "value": 1, "observedAt": T2.isoformat()}
    assert observed_at_for(ent, NOTIFIED, RECEIVED) == T2


def test_observed_at_nothing_falls_back_to_received_at():
    assert observed_at_for(parcel("urn:p:1"), None, RECEIVED) == RECEIVED


def test_observed_at_device_measurement_without_date_falls_back():
    ent = {"id": "urn:dm:1", "type": "DeviceMeasurement"}
    assert observed_at_for(ent, NOTIFIED, RECEIVED) == NOTIFIED
    assert observed_at_for(ent, None, RECEIVED) == RECEIVED


def test_observed_at_unparseable_observed_at_does_not_fail():
    ent = parcel("urn:p:1")
    ent["temp"] = {"type": "Property", "value": 1, "observedAt": "garbage"}
    assert observed_at_for(ent, None, RECEIVED) == RECEIVED


def test_inbox_row_is_frozen():
    row = InboxRow(1, "acme", "e", "t", T1, {}, 0)
    with pytest.raises(Exception):
        row.attempts = 3  # type: ignore[misc]


# --- enqueue without Postgres: dropped entities, acquire timeout ---------------


class _Tx:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeEnqueueConn:
    def transaction(self):
        return _Tx()

    async def execute(self, sql, *args):
        return f"INSERT 0 {len(args[4])}"  # $5 = entity ids


class _Acquire:
    def __init__(self, conn, error):
        self.conn, self.error = conn, error

    async def __aenter__(self):
        if self.error is not None:
            raise self.error
        return self.conn

    async def __aexit__(self, *exc):
        return False


class FakeEnqueuePool:
    """`acquire(timeout=...)` records the timeout; raises `error` on enter when set."""

    def __init__(self, error=None):
        self.error = error
        self.timeouts = []

    def acquire(self, timeout=None):
        self.timeouts.append(timeout)
        return _Acquire(FakeEnqueueConn(), self.error)


def _sample(name, **labels):
    from prometheus_client import REGISTRY

    return REGISTRY.get_sample_value(name, labels) or 0.0


def _drop_logs(caplog):
    return [r.getMessage() for r in caplog.records if "inbox_enqueue_dropped" in r.getMessage()]


def test_dropped_malformed_entity_is_named_in_the_log_and_counted(caplog):
    inbox = NotificationInbox(FakeEnqueuePool(), queue="q-drop-malformed")
    with caplog.at_level("WARNING"):
        n = asyncio.run(inbox.enqueue("acme", [{"type": "T"}, dm("ok", T1)], None))
    assert n == 1
    [msg] = _drop_logs(caplog)
    for part in ("tenant_id=acme", "queue=q-drop-malformed", "entity_id=None", "reason=malformed"):
        assert part in msg
    assert _sample("inbox_enqueue_dropped_total", queue="q-drop-malformed", reason="malformed") == 1


def test_dropped_unstorable_entity_is_named_in_the_log_and_counted(caplog):
    inbox = NotificationInbox(FakeEnqueuePool(), queue="q-drop-unstorable")
    nan = {"id": "urn:ngsi-ld:T:acme:nan1", "type": "T",
           "v": {"type": "Property", "value": float("nan")}}
    with caplog.at_level("WARNING"):
        n = asyncio.run(inbox.enqueue("acme", [nan, dm("ok", T1)], None))
    assert n == 1
    [msg] = _drop_logs(caplog)
    for part in ("tenant_id=acme", "queue=q-drop-unstorable",
                 "entity_id='urn:ngsi-ld:T:acme:nan1'", "reason=unstorable"):
        assert part in msg
    assert _sample("inbox_enqueue_dropped_total", queue="q-drop-unstorable", reason="unstorable") == 1


def test_drop_not_counted_when_the_enqueue_fails():
    """Orion redelivers after the 503: the drop is counted on the attempt that stores."""
    inbox = NotificationInbox(FakeEnqueuePool(error=OSError("db down")), queue="q-drop-failed")
    with pytest.raises(OSError):
        asyncio.run(inbox.enqueue("acme", [{"type": "T"}, dm("ok", T1)], None))
    assert _sample("inbox_enqueue_dropped_total", queue="q-drop-failed", reason="malformed") == 0


def test_enqueue_acquires_with_a_timeout_and_raises_on_it():
    """A saturated pool must not hang the receiver until Orion's own timeout."""
    from telemetry_worker.inbox import ENQUEUE_ACQUIRE_TIMEOUT_SECONDS

    pool = FakeEnqueuePool(error=asyncio.TimeoutError())
    inbox = NotificationInbox(pool, queue="q-acquire-timeout")
    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(inbox.enqueue("acme", [dm("ok", T1)], None))
    assert pool.timeouts == [ENQUEUE_ACQUIRE_TIMEOUT_SECONDS] == [5]
    assert _sample("inbox_enqueue_failed_total", queue="q-acquire-timeout") == 1


# --- Postgres ---------------------------------------------------------------

DSN = os.getenv("INBOX_TEST_DSN")
MIGRATION = (
    Path(__file__).resolve().parents[3] / "config/timescaledb/migrations/119_notification_inbox.sql"
)
db = pytest.mark.skipif(not DSN, reason="INBOX_TEST_DSN not set")


@pytest.fixture(scope="module")
def dbname():
    """Fresh database per module, migration 119 applied, dropped afterwards."""
    import asyncpg

    name = f"inbox_test_{uuid.uuid4().hex[:8]}"

    async def setup():
        admin = await asyncpg.connect(DSN)
        try:
            exists = await admin.fetchval("SELECT 1 FROM pg_roles WHERE rolname='nkz_core'")
            if not exists:
                await admin.execute("CREATE ROLE nkz_core NOLOGIN")
            await admin.execute(f'CREATE DATABASE "{name}"')
        finally:
            await admin.close()
        conn = await asyncpg.connect(DSN, database=name)
        try:
            await conn.execute(MIGRATION.read_text())
        finally:
            await conn.close()

    async def teardown():
        admin = await asyncpg.connect(DSN)
        try:
            await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        finally:
            await admin.close()

    asyncio.run(setup())
    yield name
    asyncio.run(teardown())


def run(dbname, scenario):
    """Run `scenario(inbox, pool)` on a clean inbox in its own event loop."""
    import asyncpg

    async def main():
        pool = await asyncpg.create_pool(DSN, database=dbname, min_size=1, max_size=4)
        try:
            await pool.execute("TRUNCATE notification_inbox, notification_inbox_dead")
            return await scenario(NotificationInbox(pool), pool)
        finally:
            await pool.close()

    return asyncio.run(main())


def key(row):
    return (row.entity_id, row.observed_at)


@db
def test_enqueue_three_entities(dbname):
    async def s(inbox, pool):
        n = await inbox.enqueue("acme", [dm("e1", T1), dm("e2", T1), parcel("p1")], NOTIFIED)
        return n, await pool.fetchval("SELECT count(*) FROM notification_inbox")

    assert run(dbname, s) == (3, 3)


@db
def test_enqueue_skips_malformed(dbname):
    async def s(inbox, pool):
        bad = [{"type": "DeviceMeasurement"}, {"id": "x"}, {"id": 5, "type": "T"}]
        n = await inbox.enqueue("acme", [dm("e1", T1), *bad, dm("e2", T1)], None)
        return n, await pool.fetchval("SELECT count(*) FROM notification_inbox")

    assert run(dbname, s) == (2, 2)


@db
def test_enqueue_drops_unstorable_keeps_rest(dbname):
    async def s(inbox, pool):
        nan = {"id": "n", "type": "T", "v": {"type": "Property", "value": float("nan")}}
        inf = {"id": "i", "type": "T", "v": {"type": "Property", "value": float("inf")}}
        nul = {"id": "u", "type": "T", "v": {"type": "Property", "value": "a\x00b"}}
        nulkey = {"id": "k", "type": "T", "a\x00b": 1}
        backslash = {"id": "b", "type": "T", "v": {"type": "Property", "value": "\\u0000"}}
        n = await inbox.enqueue("acme", [dm("ok", T1), nan, inf, nul, nulkey, backslash], None)
        ids = [r["entity_id"] for r in await pool.fetch(
            "SELECT entity_id FROM notification_inbox ORDER BY id")]
        return n, ids

    assert run(dbname, s) == (2, ["ok", "b"])


@db
def test_enqueue_isolates_lone_surrogate(dbname):
    async def s(inbox, pool):
        sur = {"id": "s", "type": "T", "v": {"type": "Property", "value": "\ud800"}}
        n = await inbox.enqueue("acme", [dm("ok1", T1), sur, dm("ok2", T2)], None)
        ids = [r["entity_id"] for r in await pool.fetch(
            "SELECT entity_id FROM notification_inbox ORDER BY id")]
        return n, ids

    assert run(dbname, s) == (2, ["ok1", "ok2"])


@db
def test_enqueue_isolated_drop_is_named_in_the_log_and_counted(dbname, caplog):
    before = _sample("inbox_enqueue_dropped_total", queue="telemetry", reason="unstorable")

    async def s(inbox, pool):
        sur = {"id": "urn:ngsi-ld:T:acme:sur1", "type": "T",
               "v": {"type": "Property", "value": "\ud800"}}
        return await inbox.enqueue("acme", [dm("ok1", T1), sur], None)

    with caplog.at_level("WARNING"):
        assert run(dbname, s) == 1
    [msg] = _drop_logs(caplog)
    for part in ("tenant_id=acme", "queue=telemetry",
                 "entity_id='urn:ngsi-ld:T:acme:sur1'", "reason=unstorable"):
        assert part in msg
    assert _sample("inbox_enqueue_dropped_total", queue="telemetry", reason="unstorable") == before + 1


@db
def test_enqueue_empty_and_all_bad_insert_nothing(dbname):
    async def s(inbox, pool):
        return await inbox.enqueue("acme", [], None), await inbox.enqueue("acme", [{}], None)

    assert run(dbname, s) == (0, 0)


@db
def test_enqueue_stores_fields(dbname):
    async def s(inbox, pool):
        await inbox.enqueue("acme", [parcel("p1")], NOTIFIED)
        return await pool.fetchrow("SELECT * FROM notification_inbox")

    r = run(dbname, s)
    assert (r["queue"], r["tenant_id"], r["entity_id"], r["entity_type"]) == (
        "telemetry", "acme", "p1", "AgriParcel")
    assert r["observed_at"] == NOTIFIED and r["notified_at"] == NOTIFIED
    assert r["attempts"] == 0 and r["payload"]


@db
def test_enqueue_raises_on_db_failure(dbname):
    async def s(inbox, pool):
        await pool.close()
        with pytest.raises(Exception):
            await inbox.enqueue("acme", [dm("e1", T1)], None)

    import asyncpg

    async def main():
        pool = await asyncpg.create_pool(DSN, database=dbname, min_size=1, max_size=1)
        await s(NotificationInbox(pool), pool)

    asyncio.run(main())


@db
def test_claim_round_orders_out_of_order_arrivals(dbname):
    async def s(inbox, pool):
        await inbox.enqueue("acme", [dm("E", T2)], None)
        await inbox.enqueue("acme", [dm("E", T1), dm("F", T1)], None)
        return await inbox.claim_round(100)

    rounds = run(dbname, s)
    assert [[key(r) for r in rd] for rd in rounds] == [[("E", T1), ("F", T1)], [("E", T2)]]
    assert all(isinstance(r, InboxRow) and r.attempts == 0 for rd in rounds for r in rd)


@db
def test_claim_round_ties_break_by_id(dbname):
    async def s(inbox, pool):
        await inbox.enqueue("acme", [dm("E", T1), dm("F", T1), dm("E", T1)], None)
        return await inbox.claim_round(100)

    rounds = run(dbname, s)
    assert [[r.entity_id for r in rd] for rd in rounds] == [["E", "F"], ["E"]]
    assert rounds[0][0].id < rounds[1][0].id


@db
def test_claim_round_limit_keeps_entity_order(dbname):
    async def s(inbox, pool):
        await inbox.enqueue("acme", [dm("E", T2), dm("E", T1), dm("F", T2)], None)
        return await inbox.claim_round(2)

    rounds = run(dbname, s)
    flat = [key(r) for rd in rounds for r in rd]
    assert flat == [("E", T1), ("E", T2)]


@db
def test_claim_round_empty(dbname):
    async def s(inbox, pool):
        return await inbox.claim_round(10)

    assert run(dbname, s) == []


@db
def test_tenants_are_separate_entities(dbname):
    async def s(inbox, pool):
        await inbox.enqueue("acme", [dm("E", T1)], None)
        await inbox.enqueue("tenant-a", [dm("E", T2)], None)
        return await inbox.claim_round(10)

    rounds = run(dbname, s)
    assert len(rounds) == 1 and len(rounds[0]) == 2


@db
def test_retry_holds_back_entity_later_rows(dbname):
    async def s(inbox, pool):
        await inbox.enqueue("acme", [dm("E", T1), dm("E", T2), dm("F", T1)], None)
        first = (await inbox.claim_round(10))[0]
        e1 = next(r for r in first if r.entity_id == "E")
        await inbox.retry(e1, "pg down")
        after = await inbox.claim_round(10)
        row = await pool.fetchrow("SELECT attempts, last_error, available_at - now() AS wait "
                                  "FROM notification_inbox WHERE id=$1", e1.id)
        return after, row

    after, row = run(dbname, s)
    assert [[key(r) for r in rd] for rd in after] == [[("F", T1)]]
    assert row["attempts"] == 1 and row["last_error"] == "pg down"
    assert timedelta(seconds=0) < row["wait"] <= timedelta(seconds=2)


@db
def test_retry_backoff_is_capped(dbname):
    async def s(inbox, pool):
        await inbox.enqueue("acme", [dm("E", T1)], None)
        row = (await inbox.claim_round(10))[0][0]
        waits = []
        for n in range(1, 12):
            await inbox.retry(row, "x")
            w = await pool.fetchval(
                "SELECT extract(epoch FROM available_at - now()) FROM notification_inbox")
            waits.append(round(w))
            row = InboxRow(row.id, row.tenant_id, row.entity_id, row.entity_type,
                           row.observed_at, row.payload, n)
        return waits

    waits = run(dbname, s)
    expected = [2, 4, 8, 16, 32, 64, 128, 256, 300, 300, 300]
    assert all(abs(w - e) <= 1 for w, e in zip(waits, expected)), waits


@db
def test_twelfth_retry_buries(dbname):
    async def s(inbox, pool):
        await inbox.enqueue("acme", [dm("E", T1)], None)
        row = (await inbox.claim_round(10))[0][0]
        for _ in range(11):
            await inbox.retry(row, "x")
        live_before = await pool.fetchval("SELECT count(*) FROM notification_inbox")
        await inbox.retry(row, "last")
        return (live_before,
                await pool.fetchval("SELECT count(*) FROM notification_inbox"),
                await pool.fetchrow("SELECT id, attempts, last_error, died_at FROM notification_inbox_dead"),
                row.id)

    live_before, live_after, dead, rid = run(dbname, s)
    assert live_before == 1 and live_after == 0
    assert dead["id"] == rid and dead["attempts"] == 12 and dead["last_error"] == "last"
    assert dead["died_at"] is not None


@db
def test_bury_moves_row_atomically_and_is_idempotent(dbname):
    async def s(inbox, pool):
        await inbox.enqueue("acme", [dm("E", T1)], None)
        row = (await inbox.claim_round(10))[0][0]
        await inbox.bury(row, "boom")
        await inbox.bury(row, "boom")
        return (await pool.fetchval("SELECT count(*) FROM notification_inbox"),
                await pool.fetchval("SELECT count(*) FROM notification_inbox_dead"))

    assert run(dbname, s) == (0, 1)


@db
def test_burying_a_row_no_longer_in_the_inbox_counts_nothing(dbname):
    """A row whose write committed left the inbox with it; a later error buries nothing."""
    async def s(inbox, pool):
        await inbox.enqueue("acme", [dm("E", T1)], None)
        row = (await inbox.claim_round(10))[0][0]
        await inbox.bury(row, "boom")
        before = _sample("inbox_dead_total", queue=inbox.queue)
        await inbox.bury(row, "boom again")
        return _sample("inbox_dead_total", queue=inbox.queue) - before

    assert run(dbname, s) == 0


@db
def test_redrive_brings_dead_back_with_attempts_zero(dbname):
    async def s(inbox, pool):
        await inbox.enqueue("acme", [dm("E", T1), dm("F", T1)], None)
        rows = (await inbox.claim_round(10))[0]
        for r in rows:
            await inbox.bury(r, "boom")
        e = next(r for r in rows if r.entity_id == "E")
        moved = await inbox.redrive(None, "E")
        dead_left = await pool.fetchval("SELECT count(*) FROM notification_inbox_dead")
        back = await inbox.claim_round(10)
        moved_all = await inbox.redrive(datetime.now(UTC) - timedelta(hours=1), None)
        return e.id, moved, dead_left, back, moved_all

    eid, moved, dead_left, back, moved_all = run(dbname, s)
    assert moved == 1 and dead_left == 1 and moved_all == 1
    assert [[(r.id, r.attempts) for r in rd] for rd in back] == [[(eid, 0)]]


@db
def test_redrive_since_filters_by_died_at(dbname):
    async def s(inbox, pool):
        await inbox.enqueue("acme", [dm("E", T1)], None)
        row = (await inbox.claim_round(10))[0][0]
        await inbox.bury(row, "boom")
        future = datetime.now(UTC) + timedelta(hours=1)
        return await inbox.redrive(future, None)

    assert run(dbname, s) == 0


@db
def test_ack_deletes(dbname):
    async def s(inbox, pool):
        await inbox.enqueue("acme", [dm("E", T1), dm("F", T1)], None)
        rows = (await inbox.claim_round(10))[0]
        await inbox.ack([rows[0].id])
        await inbox.ack([])
        return await pool.fetchval("SELECT count(*) FROM notification_inbox")

    assert run(dbname, s) == 1


@db
def test_stats_empty_and_with_rows(dbname):
    async def s(inbox, pool):
        empty = await inbox.stats()
        await inbox.enqueue("acme", [dm("E", T1), dm("F", T1)], None)
        await pool.execute("UPDATE notification_inbox SET received_at = now() - interval '30 seconds'")
        return empty, await inbox.stats()

    empty, (depth, age) = run(dbname, s)
    assert empty == (0, 0.0)
    assert depth == 2 and 29 <= age < 40


@db
def test_stats_counts_backed_off_rows(dbname):
    async def s(inbox, pool):
        await inbox.enqueue("acme", [dm("E", T1)], None)
        row = (await inbox.claim_round(10))[0][0]
        await inbox.retry(row, "x")
        await pool.execute("UPDATE notification_inbox SET received_at = now() - interval '60 seconds'")
        return await inbox.stats()

    depth, age = run(dbname, s)
    assert depth == 1 and 59 <= age < 70


@db
def test_queues_are_isolated(dbname):
    async def s(inbox, pool):
        other = NotificationInbox(pool, queue="other")
        await inbox.enqueue("acme", [dm("E", T1)], None)
        return await other.claim_round(10), await other.stats()

    assert run(dbname, s) == ([], (0, 0.0))


@db
def test_defer_moves_the_row_to_the_late_queue_as_a_fresh_row(dbname):
    """A late row (compressed chunk) leaves the live queue for the late one: attempts 0, ready now,
    the reason kept; the live queue no longer serves it and the late queue does, in order."""
    async def s(inbox, pool):
        late = NotificationInbox(pool, queue="telemetry_late")
        await inbox.enqueue("acme", [dm("E", T1)], None)
        row = (await inbox.claim_round(10))[0][0]
        await inbox.retry(row, "an earlier attempt")  # attempts 1, backing off
        before = _sample("inbox_deferred_total", queue=inbox.queue, to="telemetry_late")
        moved = await inbox.defer(row, "telemetry_late", "deferred: compressed chunk c1")
        counted = _sample("inbox_deferred_total", queue=inbox.queue, to="telemetry_late") - before
        rec = await pool.fetchrow(
            "SELECT queue, attempts, available_at <= now() AS ready, last_error FROM notification_inbox WHERE id = $1",
            row.id)
        return (moved, counted, dict(rec), await inbox.claim_round(10),
                [[r.id for r in rnd] for rnd in await late.claim_round(10)])

    moved, counted, rec, live, late_rounds = run(dbname, s)
    assert (moved, counted) == (True, 1)
    assert rec == {"queue": "telemetry_late", "attempts": 0, "ready": True,
                   "last_error": "deferred: compressed chunk c1"}
    assert live == []
    assert len(late_rounds) == 1 and len(late_rounds[0]) == 1


@db
def test_deferring_a_row_no_longer_in_the_queue_moves_and_counts_nothing(dbname):
    """A row already written (its write took it out) or already moved: nothing to move."""
    async def s(inbox, pool):
        await inbox.enqueue("acme", [dm("E", T1)], None)
        row = (await inbox.claim_round(10))[0][0]
        await inbox.ack([row.id])
        before = _sample("inbox_deferred_total", queue=inbox.queue, to="telemetry_late")
        moved = await inbox.defer(row, "telemetry_late", "deferred: compressed chunk c1")
        return moved, _sample("inbox_deferred_total", queue=inbox.queue, to="telemetry_late") - before, \
            await pool.fetchval("SELECT count(*) FROM notification_inbox")

    assert run(dbname, s) == (False, 0, 0)


# --- late queue (phase B) -----------------------------------------------------------


def test_a_new_store_exports_its_dead_series_at_zero():
    """TelemetryInboxDeadLetters is increase(inbox_dead_total[1h]): a series that first
    appears at 1 shows no increase, so the first dead row after a start would not alert."""
    from prometheus_client import REGISTRY

    assert REGISTRY.get_sample_value("inbox_dead_total", {"queue": "q-dead-zero"}) is None
    NotificationInbox(pool=None, queue="q-dead-zero")
    assert REGISTRY.get_sample_value("inbox_dead_total", {"queue": "q-dead-zero"}) == 0.0


@db
def test_the_first_ready_row_is_the_one_waiting_longest_then_the_oldest_reading(dbname):
    async def s(inbox, pool):
        await inbox.enqueue("acme", [dm("A", T2), dm("B", T1), dm("C", T1 - timedelta(days=30))], None)
        await pool.execute("UPDATE notification_inbox SET available_at = now() - interval '1 hour' WHERE entity_id IN ('A', 'B')")
        await pool.execute("UPDATE notification_inbox SET available_at = now() + interval '1 hour' WHERE entity_id = 'C'")
        first = await inbox.first_ready_observed_at()
        await pool.execute("UPDATE notification_inbox SET available_at = now() + interval '1 hour'")
        return first, await inbox.first_ready_observed_at()

    assert run(dbname, s) == (T1, None)  # C is older but not ready; A and B tie: the older reading


@db
def test_ready_rows_between_two_instants_come_by_entity_then_instant(dbname):
    async def s(inbox, pool):
        await inbox.enqueue("acme", [dm("E", T2), dm("D", T2), dm("E", T1), dm("OUT", T2 + timedelta(days=7))], None)
        other = NotificationInbox(pool, queue="other")
        await other.enqueue("acme", [dm("OTHER", T1)], None)
        rows = await inbox.ready_between(T1, T2 + timedelta(minutes=1), limit=10)
        cut = await inbox.ready_between(T1, T2 + timedelta(minutes=1), limit=2)
        return [(r.entity_id, r.observed_at) for r in rows], [r.entity_id for r in cut]

    rows, cut = run(dbname, s)
    assert rows == [("D", T2), ("E", T1), ("E", T2)]
    assert cut == ["D", "E"]


@db
def test_postponing_a_week_counts_one_failed_window_for_each_row_and_buries_at_the_limit(dbname):
    """A failed window (no lock, a cut, no budget left) counts for every row of the week at
    once; at the limit the rows go to the dead table (the dead-letter alert sees them)."""
    async def s(inbox, pool):
        await inbox.enqueue("acme", [dm("E", T1), dm("F", T1)], None)
        await pool.execute("UPDATE notification_inbox SET attempts = 23 WHERE entity_id = 'F'")
        rows = await inbox.ready_between(T1, T2, limit=10)
        until = await pool.fetchval("SELECT date_trunc('hour', now()) + interval '76 minutes'")
        before = _sample("inbox_dead_total", queue=inbox.queue)
        postponed, buried = await inbox.postpone_week(rows, until, "lock timeout", max_attempts=24)
        left = await pool.fetch(
            "SELECT entity_id, attempts, available_at = $1 AS at_until, last_error FROM notification_inbox", until)
        dead = await pool.fetch("SELECT entity_id, attempts, last_error FROM notification_inbox_dead")
        return (postponed, buried, _sample("inbox_dead_total", queue=inbox.queue) - before,
                [tuple(r) for r in left], [tuple(r) for r in dead])

    postponed, buried, counted, left, dead = run(dbname, s)
    assert (postponed, buried, counted) == (1, 1, 1)
    assert left == [("E", 1, True, "lock timeout")]
    assert dead == [("F", 24, "late: lock timeout")]


@db
def test_postponing_untried_rows_uncounted_keeps_their_attempts_and_buries_none(dbname):
    """The untried rest of a week that made progress: it waits for the next window without an
    attempt, so a week too big for one window never kills its own tail."""
    async def s(inbox, pool):
        await inbox.enqueue("acme", [dm("E", T1)], None)
        await pool.execute("UPDATE notification_inbox SET attempts = 23")
        rows = await inbox.ready_between(T1, T2, limit=10)
        until = await pool.fetchval("SELECT date_trunc('hour', now()) + interval '76 minutes'")
        result = await inbox.postpone_week(rows, until, "budget", max_attempts=23, count=False)  # at the limit
        left = await pool.fetch("SELECT attempts, available_at = $1 AS at_until, last_error FROM notification_inbox", until)
        dead = await pool.fetchval("SELECT count(*) FROM notification_inbox_dead")
        return result, [tuple(r) for r in left], dead

    result, left, dead = run(dbname, s)
    assert result == (1, 0) and left == [(23, True, "budget")] and dead == 0


@db
def test_postponing_between_moves_every_ready_row_of_the_week_of_this_queue_only_uncounted(dbname):
    async def s(inbox, pool):
        other = NotificationInbox(pool, queue=inbox.queue + "-other")
        await inbox.enqueue("acme", [dm("E", T1), dm("F", T1), dm("G", T3)], None)
        await other.enqueue("acme", [dm("E", T1)], None)
        await pool.execute("UPDATE notification_inbox SET available_at = now() + interval '1 day' WHERE entity_id = 'F'")
        until = await pool.fetchval("SELECT date_trunc('hour', now()) + interval '76 minutes'")
        n = await inbox.postpone_between(T1, T2, until, "week failed")
        rows = await pool.fetch(
            "SELECT queue = $2 AS mine, entity_id, attempts, available_at = $1 AS at_until, last_error "
            "FROM notification_inbox ORDER BY queue, entity_id", until, inbox.queue)
        return n, [tuple(r) for r in rows]

    n, rows = run(dbname, s)
    assert n == 1  # E only: F not ready, G in another week, the other queue untouched
    assert (True, "E", 0, True, "week failed") in rows
    assert (True, "F", 0, False, None) in rows and (True, "G", 0, False, None) in rows
    assert (False, "E", 0, False, None) in rows


@db
def test_postponing_rows_no_longer_in_the_queue_counts_nothing(dbname):
    async def s(inbox, pool):
        await inbox.enqueue("acme", [dm("E", T1)], None)
        rows = await inbox.ready_between(T1, T2, limit=10)
        await pool.execute("DELETE FROM notification_inbox")
        return await inbox.postpone_week(rows, datetime.now(UTC), "cut", max_attempts=24)

    assert run(dbname, s) == (0, 0)


T3 = T1 + timedelta(days=9)


@db
def test_a_row_moved_to_the_week_of_its_reading_keeps_its_attempts(dbname):
    """The handler wrote at another instant than the column (attributes with different observedAt):
    the row takes that instant, waits for the next window and counts no attempt; ready again, it is
    found in that week and no longer in the old one."""
    until = datetime.now(UTC) - timedelta(seconds=1)

    async def s(inbox, pool):
        await inbox.enqueue("acme", [dm("E", T1)], None)
        [r] = await inbox.ready_between(T1, T2, limit=10)
        moved = await inbox.rekey(r, T3, until, "late: reading in the week of x")
        rec = await pool.fetchrow("SELECT observed_at, attempts, available_at, last_error FROM notification_inbox")
        return (moved, rec["observed_at"], rec["attempts"], rec["available_at"], rec["last_error"],
                len(await inbox.ready_between(T1, T2, 10)), len(await inbox.ready_between(T3, T3 + timedelta(seconds=1), 10)),
                await inbox.rekey(dataclasses.replace(r, id=r.id + 999), T3, until, "gone"))

    assert run(dbname, s) == (True, T3, 0, until, "late: reading in the week of x", 0, 1, False)
