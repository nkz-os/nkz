"""Inbox consumer: rounds, failure handling, concurrency, the single-consumer lock."""

import asyncio
import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import asyncpg
import pytest

from telemetry_worker.event_sink import InboxAck
from telemetry_worker.inbox import InboxRow, NotificationInbox
from telemetry_worker.inbox_consumer import CONSUMER_ACTIVE, InboxConsumer
from telemetry_worker.notification_handler import TransientProcessingError

UTC = timezone.utc
T0 = datetime(2026, 11, 1, 10, 0, tzinfo=UTC)


def row(row_id, entity_id, tenant="acme", minute=0, attempts=0):
    payload = {"id": entity_id, "type": "DeviceMeasurement", "n": row_id}
    return InboxRow(row_id, tenant, entity_id, "DeviceMeasurement",
                    T0 + timedelta(minutes=minute), payload, attempts)


class FakeInbox:
    """Serves claimed batches in order; records ack/retry/bury; optional failures."""

    def __init__(self, *batches, queue="telemetry"):
        self.queue = queue
        self.batches = list(batches)
        self.calls = []  # ("ack", ids) / ("retry", id, err) / ("bury", id, err)
        self.fail_claim = 0
        self.fail_ack = 0
        self.fail_defer = 0
        self.claimed_at = []  # time.monotonic() of each claim

    async def claim_round(self, limit):
        self.claimed_at.append(time.monotonic())
        if self.fail_claim:
            self.fail_claim -= 1
            raise OSError("db down")
        return self.batches.pop(0) if self.batches else []

    async def stats(self):
        return 0, 0.0

    async def ack(self, ids):
        if self.fail_ack:
            self.fail_ack -= 1
            raise OSError("db down")
        self.calls.append(("ack", sorted(ids)))

    async def retry(self, r, error):
        self.calls.append(("retry", r.id, error))

    async def bury(self, r, error):
        self.calls.append(("bury", r.id, error))

    async def defer(self, r, to_queue, error):
        if self.fail_defer:
            self.fail_defer -= 1
            raise OSError("db down")
        self.calls.append(("defer", r.id, to_queue, error))
        return True


class Recorder:
    """A `process` fake: records calls; raises per row number in the payload."""

    def __init__(self, raises=None, delay=0.0):
        self.calls = []
        self.fallbacks = []
        self.acks = []
        self.raises = raises or {}
        self.delay = delay
        self.in_flight = 0
        self.max_in_flight = 0

    async def __call__(self, entities, tenant_id, fallback_observed_at=None, ack=None):
        self.calls.append((entities, tenant_id))
        self.acks.append(ack)
        self.fallbacks.append(fallback_observed_at)
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
            exc = self.raises.get(entities[0]["n"])
            if exc is not None:
                raise exc
        finally:
            self.in_flight -= 1

    def rows(self):
        return [e[0]["n"] for e, _ in self.calls]


def consumer(inbox, process, **kw):
    return InboxConsumer(inbox, lock_pool=None, process=process, **kw)


# --- run_once -----------------------------------------------------------------


def test_transient_failure_retries_and_holds_back_only_that_entity():
    # Round 1: E(1) fails transiently, F(2) ok. Round 2: E(3) must not run, F(4) ok.
    inbox = FakeInbox([[row(1, "E"), row(2, "F")], [row(3, "E", minute=1), row(4, "F", minute=1)]])
    proc = Recorder(raises={1: TransientProcessingError("pg down")})
    acked = asyncio.run(consumer(inbox, proc).run_once())
    assert acked == 2
    assert sorted(proc.rows()) == [1, 2, 4]
    # Per round: blocked set updated, successes acked, then failures retried; row 3 untouched.
    assert inbox.calls == [("ack", [2]), ("retry", 1, "pg down"), ("ack", [4])]


def _late(*chunks):
    from telemetry_worker.event_sink import CompressedChunkError

    return CompressedChunkError("insert into a compressed chunk", chunks)


def test_a_late_row_moves_to_the_late_queue_and_its_entity_live_rows_go_on():
    """Late data in a compressed chunk: the row goes to the late queue at once, and the
    entity's next rows are written in this same pass instead of waiting behind it."""
    inbox = FakeInbox([[row(1, "E"), row(2, "F")], [row(3, "E", minute=1)]])
    proc = Recorder(raises={1: _late("_timescaledb_internal._hyper_3_1_chunk", "_timescaledb_internal._hyper_9_2_chunk")})
    acked = asyncio.run(consumer(inbox, proc, defer_to="telemetry_late").run_once())
    assert acked == 2
    assert sorted(proc.rows()) == [1, 2, 3]
    assert inbox.calls == [
        ("ack", [2]),
        ("defer", 1, "telemetry_late",
         "deferred: compressed chunk _timescaledb_internal._hyper_3_1_chunk,_timescaledb_internal._hyper_9_2_chunk"),
        ("ack", [3]),
    ]


def test_a_failed_defer_stops_the_pass_and_records_nothing_after_it():
    """The store fails while moving a late row: the pass stops there, as for a failed ack. Rows
    already written stay written (their ack is in their write's transaction); the late row and a
    failed row of the same round keep their state (no retry recorded, attempts untouched) and are
    served again by a later pass: nothing lost, nothing written twice."""
    inbox = FakeInbox([[row(1, "E"), row(2, "F"), row(3, "G")]])
    inbox.fail_defer = 1
    proc = Recorder(raises={1: _late("c1"), 3: TransientProcessingError("pg down")})
    with pytest.raises(OSError):
        asyncio.run(consumer(inbox, proc, defer_to="telemetry_late").run_once())
    assert sorted(proc.rows()) == [1, 2, 3]
    assert inbox.calls == [("ack", [2])]


def test_after_a_failed_defer_the_loop_waits_before_serving_the_row_again():
    """No hot loop: a failed pass is followed by the error sleep before the next claim, and the
    row is then moved."""
    inbox = FakeInbox([[row(1, "E")]], [[row(1, "E")]])
    inbox.fail_defer = 1
    proc = Recorder(raises={1: _late("c1")})

    async def main():
        c = fast(InboxConsumer(inbox, FakeLockPool(FakeConn()), process=proc, idle_s=0.01,
                               defer_to="telemetry_late"))
        c._error_sleep_s = 0.3
        task = asyncio.create_task(c.run())
        for _ in range(300):
            await asyncio.sleep(0.01)
            if any(call[0] == "defer" for call in inbox.calls):
                break
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(main())
    assert inbox.calls == [("defer", 1, "telemetry_late", "deferred: compressed chunk c1")]
    assert proc.rows() == [1, 1]
    assert inbox.claimed_at[1] - inbox.claimed_at[0] >= 0.3


def test_without_a_late_queue_a_late_row_is_retried_and_holds_its_entity_back():
    """A consumer with nowhere to move late rows (the late queue's own consumer) retries them with
    the usual backoff; the entity's next rows wait, as for any transient failure."""
    inbox = FakeInbox([[row(1, "E")], [row(2, "E", minute=1)]])
    proc = Recorder(raises={1: _late("c1")})
    acked = asyncio.run(consumer(inbox, proc).run_once())
    assert acked == 0
    assert proc.rows() == [1]
    assert inbox.calls == [("retry", 1, "compressed chunk: c1")]


def test_permanent_failure_buries_and_skips_entity_rest_of_batch():
    inbox = FakeInbox([[row(1, "E")], [row(2, "E", minute=1)]])
    proc = Recorder(raises={1: ValueError("bad")})
    acked = asyncio.run(consumer(inbox, proc).run_once())
    assert acked == 0
    assert proc.rows() == [1]
    assert inbox.calls == [("bury", 1, repr(ValueError("bad")))]


def test_rounds_run_in_order_for_one_entity():
    inbox = FakeInbox([[row(1, "E")], [row(2, "E", minute=1)], [row(3, "E", minute=2)]])
    proc = Recorder()
    acked = asyncio.run(consumer(inbox, proc).run_once())
    assert acked == 3
    assert proc.rows() == [1, 2, 3]
    assert inbox.calls == [("ack", [1]), ("ack", [2]), ("ack", [3])]


def test_one_entity_per_process_call_with_its_tenant():
    inbox = FakeInbox([[row(1, "E", tenant="acme"), row(2, "F", tenant="tenant-a")]])
    proc = Recorder()
    asyncio.run(consumer(inbox, proc).run_once())
    assert sorted((e[0]["n"], len(e), t) for e, t in proc.calls) == [
        (1, 1, "acme"), (2, 1, "tenant-a")]


def test_each_row_is_processed_with_its_inbox_ack():
    """The sink removes a written row in the transaction of its write (see EventSink.write)."""
    inbox = FakeInbox([[row(1, "E"), row(2, "F")]], queue="q1")
    proc = Recorder()
    asyncio.run(consumer(inbox, proc).run_once())
    assert sorted(proc.acks, key=lambda a: a.row_id) == [InboxAck("q1", 1), InboxAck("q1", 2)]


def test_row_observed_at_is_the_fallback_instant():
    """An entity without its own timestamp is stored at the row's observed_at (notifiedAt,
    else receive time), not at processing time."""
    inbox = FakeInbox([[row(1, "E", minute=7)]])
    proc = Recorder()
    asyncio.run(consumer(inbox, proc).run_once())
    assert proc.fallbacks == [T0 + timedelta(minutes=7)]


def test_same_entity_id_in_two_tenants_does_not_block_each_other():
    inbox = FakeInbox([[row(1, "E", tenant="acme"), row(2, "E", tenant="tenant-a")],
                       [row(3, "E", tenant="acme", minute=1), row(4, "E", tenant="tenant-a", minute=1)]])
    proc = Recorder(raises={1: TransientProcessingError("x")})
    acked = asyncio.run(consumer(inbox, proc).run_once())
    assert acked == 2
    assert sorted(proc.rows()) == [1, 2, 4]


def test_empty_claim_returns_zero():
    assert asyncio.run(consumer(FakeInbox(), Recorder()).run_once()) == 0


def test_distinct_entities_run_concurrently_bounded():
    batch = [row(i, f"E{i}") for i in range(1, 11)]
    proc = Recorder(delay=0.02)
    acked = asyncio.run(consumer(FakeInbox([batch]), proc, concurrency=3).run_once())
    assert acked == 10
    assert proc.max_in_flight == 3


def test_default_concurrency_leaves_pool_headroom_for_notify():
    """The sink pool (max 20) is shared with /notify: the consumer takes at most 8."""
    import inspect

    assert inspect.signature(InboxConsumer).parameters["concurrency"].default == 8


def test_cancellation_neither_retries_nor_buries():
    inbox = FakeInbox([[row(1, "E"), row(2, "F")]])
    proc = Recorder(delay=10)

    async def main():
        task = asyncio.create_task(consumer(inbox, proc).run_once())
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(main())
    assert inbox.calls == []


def test_store_failure_aborts_the_pass():
    inbox = FakeInbox([[row(1, "E")], [row(2, "F")]])
    inbox.fail_ack = 1
    proc = Recorder()
    with pytest.raises(OSError):
        asyncio.run(consumer(inbox, proc).run_once())
    assert proc.rows() == [1]


def _real_handler(monkeypatch, prepare):
    """The real process_entities, wired enough to pass its readiness guard."""
    from telemetry_worker import notification_handler as nh

    monkeypatch.setattr(nh, "_settings", object())
    monkeypatch.setattr(nh, "_profile_service", object())
    monkeypatch.setattr(nh, "_event_sink", object())
    monkeypatch.setattr(nh, "_prepare_entity", prepare)
    return nh.process_entities


def test_real_handler_permanent_prepare_error_is_buried(monkeypatch):
    async def prepare(entity, tenant_id, fallback_observed_at=None, late=False):
        raise ValueError("bad reading")

    inbox = FakeInbox([[row(1, "E")], [row(2, "E", minute=1)]])
    acked = asyncio.run(InboxConsumer(inbox, lock_pool=None,
                                      process=_real_handler(monkeypatch, prepare)).run_once())
    assert acked == 0
    assert inbox.calls == [("bury", 1, repr(ValueError("bad reading")))]


def test_real_handler_filtered_entity_is_acked(monkeypatch):
    async def prepare(entity, tenant_id, fallback_observed_at=None, late=False):
        return None  # throttled / delta-filtered / duplicate

    inbox = FakeInbox([[row(1, "E")]])
    acked = asyncio.run(InboxConsumer(inbox, lock_pool=None,
                                      process=_real_handler(monkeypatch, prepare)).run_once())
    assert acked == 1
    assert inbox.calls == [("ack", [1])]


def test_real_handler_late_entity_is_deferred_with_no_dedup_or_delta_state(monkeypatch):
    """The sink reports late data: the row moves to the late queue and the handler records no dedup
    key, no delta-filter last value and no replay state, so the late consumer still writes it."""
    from telemetry_worker import notification_handler as nh
    from telemetry_worker.event_sink import CompressedChunkError, TelemetryEvent

    recorded = []

    class Profiles:
        def update_last_values(self, device_id, measurements):
            recorded.append(("last_values", device_id))

    class Dedup:
        enabled = True

        async def mark(self, **kw):
            recorded.append(("dedup", kw["entity_id"]))

        async def record_processed(self, *a):
            recorded.append(("replay", a[1]))

    class LateSink:
        async def write(self, event, ack=None):
            raise CompressedChunkError("insert into a compressed chunk", ("c1",))

    async def prepare(entity, tenant_id, fallback_observed_at=None, late=False):
        event = TelemetryEvent(tenant_id, T0, "dev-1", entity["id"], "DeviceMeasurement",
                               {"measurements": {"v": 1}})
        return nh._PreparedEvent(event=event, device_id="dev-1", measurements={"v": 1}, filtered={"v": 1})

    monkeypatch.setattr(nh, "_settings", object())
    monkeypatch.setattr(nh, "_profile_service", Profiles())
    monkeypatch.setattr(nh, "_event_sink", LateSink())
    monkeypatch.setattr(nh, "_dedup", Dedup())
    monkeypatch.setattr(nh, "_prepare_entity", prepare)
    inbox = FakeInbox([[row(1, "E")]])
    acked = asyncio.run(InboxConsumer(inbox, lock_pool=None, process=nh.process_entities,
                                      defer_to="telemetry_late").run_once())
    assert acked == 0
    assert inbox.calls == [("defer", 1, "telemetry_late", "deferred: compressed chunk c1")]
    assert recorded == []


# --- run (lock + loop), with a fake lock pool ------------------------------------


async def _wait(predicate, timeout=5.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not reached")
        await asyncio.sleep(0.02)



class FakeConn:
    def __init__(self, lock_free=True):
        self.lock_free = lock_free
        self.closed = False
        self.queries = []
        self.terminated = 0

    async def fetchval(self, sql, *args):
        if self.closed:
            raise OSError("connection lost")
        self.queries.append((sql, args))
        if "pg_try_advisory_lock" in sql:
            return self.lock_free
        return 1

    def is_closed(self):
        return self.closed

    def terminate(self):
        self.terminated += 1


class FakeLockPool:
    def __init__(self, conn):
        self.conn = conn
        self.acquired = 0
        self.released = 0

    async def acquire(self):
        self.acquired += 1
        return self.conn

    async def release(self, conn):
        self.released += 1


def gauge(queue="telemetry"):
    return CONSUMER_ACTIVE.labels(queue=queue)._value.get()


def fast(c):
    c._lock_retry_s = 0.01
    c._error_sleep_s = 0.01
    c._lock_check_s = 0.0
    return c


def test_run_survives_store_failures_and_holds_gauge():
    inbox = FakeInbox([[row(1, "E")]], [[row(2, "F")]])
    inbox.fail_claim = 1
    inbox.fail_ack = 1
    conn = FakeConn()
    proc = Recorder()
    seen = {}

    async def main():
        c = fast(InboxConsumer(inbox, FakeLockPool(conn), process=proc, idle_s=0.01))
        task = asyncio.create_task(c.run())
        for _ in range(200):
            await asyncio.sleep(0.01)
            if ("ack", [2]) in inbox.calls:
                break
        seen["active"] = gauge()
        seen["holds"] = c.holds_lock
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        seen["after"] = gauge()
        seen["holds_after"] = c.holds_lock

    asyncio.run(main())
    assert proc.rows() == [1, 2]  # row 1 processed, ack failed; row 2 acked
    assert ("ack", [2]) in inbox.calls
    assert seen == {"active": 1, "holds": True, "after": 0, "holds_after": False}
    assert conn.terminated == 1  # the tenure ended by ending the session
    lock_sql = conn.queries[0][0]
    assert "pg_try_advisory_lock(hashtext('inbox:' || $1::text))" in lock_sql
    assert conn.queries[0][1] == ("telemetry",)


def test_run_without_lock_does_not_consume():
    inbox = FakeInbox([[row(1, "E")]])
    pool = FakeLockPool(FakeConn(lock_free=False))
    proc = Recorder()

    async def main():
        c = fast(InboxConsumer(inbox, pool, process=proc))
        task = asyncio.create_task(c.run())
        await _wait(lambda: pool.acquired >= 3)
        active = gauge()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return active

    assert asyncio.run(main()) == 0
    assert proc.calls == []
    assert pool.acquired >= 2 and pool.released == pool.acquired  # retried, never leaked
    assert pool.conn.terminated == 0  # a healthy connection without the lock goes back as is


def test_run_reacquires_after_lock_connection_closes():
    inbox = FakeInbox()
    conn = FakeConn()
    pool = FakeLockPool(conn)

    async def main():
        c = fast(InboxConsumer(inbox, pool, process=Recorder(), idle_s=0.01))
        task = asyncio.create_task(c.run())
        await _wait(lambda: c.holds_lock)
        conn.closed = True
        await _wait(lambda: not c.holds_lock)
        await asyncio.sleep(0.05)  # attempts while closed fail and never take the lock
        lost = c.holds_lock
        conn.closed = False
        await _wait(lambda: c.holds_lock)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return lost

    assert asyncio.run(main()) is False
    assert pool.acquired >= 2 and pool.released == pool.acquired
    assert conn.terminated == pool.acquired  # every tenure / failed attempt ends the session


# --- cancellation always stops the loop -------------------------------------------

POOL_TOOK_IT_BACK = "connection has been released back to the pool"


class ReleasedConn(FakeConn):
    """asyncpg (0.31 and 0.32): a connection the server ended goes back to its pool by itself,
    and the proxy the consumer still holds then raises on every call."""

    def __init__(self):
        super().__init__()
        self.released_by_pool = False

    def _check(self, name):
        if self.released_by_pool:
            raise asyncpg.exceptions.InterfaceError(f"cannot call Connection.{name}(): {POOL_TOOK_IT_BACK}")

    async def fetchval(self, sql, *args):
        self._check("fetchval")
        return await super().fetchval(sql, *args)

    def is_closed(self):
        self._check("is_closed")
        return super().is_closed()

    def terminate(self):
        self._check("terminate")
        super().terminate()


class FreshConnPool(FakeLockPool):
    """Each acquire hands out a working connection, as a real pool would after taking one back."""

    async def acquire(self):
        self.conn.released_by_pool = False
        return await super().acquire()


async def _stops_on_cancel(task, heal, timeout=1.0):
    """Cancel `task`: "cancelled" if it stops within `timeout`. If it keeps running, heal
    the fault so it can be stopped for real (no hung test) and report "kept running"."""
    task.cancel()
    done, _ = await asyncio.wait({task}, timeout=timeout)
    if done:
        return "cancelled" if task.cancelled() else f"ended: {task.exception()!r}"
    heal()
    while not task.done():
        task.cancel()
        await asyncio.wait({task}, timeout=0.5)
    return "kept running"


def test_a_lock_connection_the_pool_took_back_counts_as_lost(caplog):
    conn = ReleasedConn()

    async def main():
        pool = FreshConnPool(conn)
        c = fast(InboxConsumer(FakeInbox(), pool, process=Recorder(), idle_s=0.01))
        task = asyncio.create_task(c.run())
        await _wait(lambda: c.holds_lock)
        conn.released_by_pool = True
        await _wait(lambda: pool.acquired >= 2 and c.holds_lock)  # lost, then taken again
        return await _stops_on_cancel(task, heal=lambda: None)

    with caplog.at_level("DEBUG", logger="telemetry_worker.inbox_consumer"):
        assert asyncio.run(main()) == "cancelled"
    messages = [r.getMessage() for r in caplog.records]
    assert any("inbox_consumer_lock_lost" in m and "reason=closed" in m for m in messages)
    assert not any("inbox_consumer_lock_error" in m for m in messages)


def test_cancelling_a_consumer_whose_lock_connection_the_pool_took_back_stops_it():
    conn = ReleasedConn()

    async def main():
        c = fast(InboxConsumer(FakeInbox(), FreshConnPool(conn), process=Recorder(), idle_s=0.01))
        c._lock_check_s = 3600.0  # the loss is not seen before the cancel arrives
        task = asyncio.create_task(c.run())
        await _wait(lambda: c.holds_lock)
        conn.released_by_pool = True
        await asyncio.sleep(0.05)
        return await _stops_on_cancel(task, heal=lambda: setattr(conn, "released_by_pool", False))

    assert asyncio.run(main()) == "cancelled"


class CleanupFailsOnCancel(FakeInbox):
    """A store call whose cleanup, when the pass is cancelled, raises in place of the cancel."""

    def __init__(self):
        super().__init__()
        self.waiting = False
        self.faulty = True

    async def claim_round(self, limit):
        self.waiting = True
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            if self.faulty:
                raise OSError("connection lost while cleaning up")
            raise
        return []


def test_a_cancel_that_a_failed_cleanup_hides_still_stops_the_drain():
    inbox = CleanupFailsOnCancel()

    async def main():
        c = fast(InboxConsumer(inbox, FakeLockPool(FakeConn()), process=Recorder(), idle_s=0.01))
        task = asyncio.create_task(c.run())
        await _wait(lambda: inbox.waiting)
        return await _stops_on_cancel(task, heal=lambda: setattr(inbox, "faulty", False))

    assert asyncio.run(main()) == "cancelled"


class AcquireFailsOnCancel(FakeLockPool):
    """A lock pool whose acquire, when cancelled, raises in place of the cancel."""

    def __init__(self):
        super().__init__(FakeConn())
        self.waiting = False
        self.faulty = True

    async def acquire(self):
        self.waiting = True
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            if self.faulty:
                raise OSError("connection lost while cleaning up")
            raise
        return self.conn


def test_a_cancel_that_a_failed_cleanup_hides_still_stops_the_lock_loop():
    pool = AcquireFailsOnCancel()

    async def main():
        c = fast(InboxConsumer(FakeInbox(), pool, process=Recorder(), idle_s=0.01))
        task = asyncio.create_task(c.run())
        await _wait(lambda: pool.waiting)
        return await _stops_on_cancel(task, heal=lambda: setattr(pool, "faulty", False))

    assert asyncio.run(main()) == "cancelled"


def test_an_error_escaping_a_row_is_not_taken_for_a_shutdown(monkeypatch):
    # A row task that raises makes the TaskGroup cancel the pass's task, and on Python < 3.13
    # that request is never withdrawn: the loop must not read it as a shutdown.
    inbox = FakeInbox([[row(1, "E")]])

    async def escapes(self, r):
        raise RuntimeError("bug in the row's own error handling")

    monkeypatch.setattr(InboxConsumer, "_process_row", escapes)

    async def main():
        c = fast(InboxConsumer(inbox, FakeLockPool(FakeConn()), process=Recorder(), idle_s=0.01))
        task = asyncio.create_task(c.run())
        await _wait(lambda: any(call[0] == "retry" for call in inbox.calls) or task.done())
        await asyncio.sleep(0.1)
        state = ("stopped by itself" if task.done() else "running", task.cancelling())
        return state, await _stops_on_cancel(task, heal=lambda: None)

    assert asyncio.run(main()) == (("running", 0), "cancelled")
    assert [call[:2] for call in inbox.calls if call[0] != "ack"] == [("retry", 1)]


class StatsFailOnCancel(FakeInbox):
    """The depth/age read, when the drain is cancelled, raises in place of the cancel."""

    def __init__(self):
        super().__init__()
        self.waiting = False
        self.faulty = True

    async def stats(self):
        self.waiting = True
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            if self.faulty:
                raise OSError("connection lost while cleaning up")
            raise
        return 0, 0.0


def test_a_cancel_that_a_failed_stats_read_hides_still_stops_the_drain():
    inbox = StatsFailOnCancel()

    async def main():
        c = fast(InboxConsumer(inbox, FakeLockPool(FakeConn()), process=Recorder(), idle_s=0.01))
        task = asyncio.create_task(c.run())
        await _wait(lambda: inbox.waiting)
        return await _stops_on_cancel(task, heal=lambda: setattr(inbox, "faulty", False))

    assert asyncio.run(main()) == "cancelled"


class PingFailsOnCancel(FakeConn):
    """The lock ping, when the drain is cancelled, raises in place of the cancel."""

    def __init__(self):
        super().__init__()
        self.waiting = False
        self.faulty = True

    async def fetchval(self, sql, *args):
        if sql != "SELECT 1":
            return await super().fetchval(sql, *args)
        self.waiting = True
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            if self.faulty:
                raise OSError("connection lost while cleaning up")
            raise
        return 1


def test_a_cancel_that_a_failed_lock_ping_hides_still_stops_the_drain():
    conn = PingFailsOnCancel()

    async def main():
        c = fast(InboxConsumer(FakeInbox(), FakeLockPool(conn), process=Recorder(), idle_s=0.01))
        task = asyncio.create_task(c.run())
        await _wait(lambda: conn.waiting)
        return await _stops_on_cancel(task, heal=lambda: setattr(conn, "faulty", False))

    assert asyncio.run(main()) == "cancelled"


# --- Postgres: the advisory lock --------------------------------------------------

DSN = os.getenv("INBOX_TEST_DSN")
MIGRATION = (
    Path(__file__).resolve().parents[3] / "config/timescaledb/migrations/119_notification_inbox.sql"
)
db = pytest.mark.skipif(not DSN, reason="INBOX_TEST_DSN not set")

# The consumer's lock in this test's database: a bigint-key advisory lock (objsubid 1). The
# TimescaleDB job scheduler holds advisory locks too while a job runs (objsubid 29749), and
# other databases on the server may hold some: a server-wide query can pick those.
HOLDERS_SQL = (
    "SELECT pid FROM pg_locks WHERE locktype = 'advisory' AND granted AND objsubid = 1"
    " AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
)


@pytest.fixture(scope="module")
def dbname():
    """Fresh database per module, migration 119 applied, dropped afterwards."""
    import asyncpg

    name = f"inbox_consumer_test_{uuid.uuid4().hex[:8]}"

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


@db
def test_single_consumer_lock_and_handover(dbname):
    import asyncpg

    async def main():
        data_pool = await asyncpg.create_pool(DSN, database=dbname, min_size=1, max_size=2)
        lock_a = await asyncpg.create_pool(DSN, database=dbname, min_size=0, max_size=1)
        lock_b = await asyncpg.create_pool(DSN, database=dbname, min_size=0, max_size=1)
        admin = await asyncpg.connect(DSN, database=dbname)
        inbox = NotificationInbox(data_pool)
        a = InboxConsumer(inbox, lock_a, process=Recorder(), idle_s=0.02)
        b = InboxConsumer(inbox, lock_b, process=Recorder(), idle_s=0.02)
        for c in (a, b):
            c._lock_retry_s = 0.05
            c._lock_check_s = 0.0
        a._lock_retry_s = 30.0  # after losing it, A waits: the handover goes to B
        tasks = []
        try:
            tasks.append(asyncio.create_task(a.run()))
            await _wait(lambda: a.holds_lock)
            tasks.append(asyncio.create_task(b.run()))
            await asyncio.sleep(0.3)  # B retried several times
            assert (a.holds_lock, b.holds_lock) == (True, False)

            holders = await admin.fetch(
                HOLDERS_SQL)
            assert len(holders) == 1
            await admin.execute("SELECT pg_terminate_backend($1)", holders[0]["pid"])

            await _wait(lambda: b.holds_lock)
            await _wait(lambda: not a.holds_lock)  # A sees the loss at its next check, maybe after B took it
            new = await admin.fetch(
                HOLDERS_SQL)
            assert len(new) == 1 and new[0]["pid"] != holders[0]["pid"]

            # Cancelling the holder releases the lock (connection back to its pool).
            tasks[1].cancel()
            with pytest.raises(asyncio.CancelledError):
                await tasks[1]
            assert not b.holds_lock

            async def lock_count():
                return await admin.fetchval(
                    f"SELECT count(*) FROM ({HOLDERS_SQL}) AS held")

            for _ in range(100):
                if await lock_count() == 0:
                    break
                await asyncio.sleep(0.02)
            assert await lock_count() == 0
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await admin.close()
            for p in (lock_a, lock_b, data_pool):
                await asyncio.wait_for(p.close(), 5)  # a leaked lock connection hangs here

    asyncio.run(main())


@db
def test_lock_reacquired_after_server_drops_connection(dbname):
    """The one-connection lock pool must not stay checked out after a server-side drop."""
    import asyncpg

    async def main():
        data_pool = await asyncpg.create_pool(DSN, database=dbname, min_size=1, max_size=2)
        lock_pool = await asyncpg.create_pool(DSN, database=dbname, min_size=0, max_size=1)
        admin = await asyncpg.connect(DSN, database=dbname)
        c = InboxConsumer(NotificationInbox(data_pool), lock_pool, process=Recorder(), idle_s=0.02)
        c._lock_retry_s = 0.05
        c._lock_check_s = 0.0
        task = asyncio.create_task(c.run())
        try:
            for _ in range(3):
                await _wait(lambda: c.holds_lock)
                pid = await admin.fetchval(
                    HOLDERS_SQL)
                await admin.execute("SELECT pg_terminate_backend($1)", pid)
                await _wait(lambda: not c.holds_lock)
            await _wait(lambda: c.holds_lock)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await admin.close()
            await asyncio.wait_for(lock_pool.close(), 5)
            await data_pool.close()

    asyncio.run(main())


@db
def test_cancelling_a_holder_whose_connection_the_server_ended_stops_it(dbname):
    """Shutdown while the server has just ended the lock connection, before the holder saw it."""
    import asyncpg

    async def main():
        data_pool = await asyncpg.create_pool(DSN, database=dbname, min_size=1, max_size=2)
        lock_pool = await asyncpg.create_pool(DSN, database=dbname, min_size=0, max_size=1)
        admin = await asyncpg.connect(DSN, database=dbname)
        c = InboxConsumer(NotificationInbox(data_pool), lock_pool, process=Recorder(), idle_s=0.02)
        c._lock_retry_s = 0.05
        c._lock_check_s = 3600.0  # the loss is not seen before the cancel arrives
        task = asyncio.create_task(c.run())
        try:
            await _wait(lambda: c.holds_lock)
            pid = await admin.fetchval(
                HOLDERS_SQL)
            await admin.execute("SELECT pg_terminate_backend($1)", pid)
            await asyncio.sleep(0.3)  # the client has seen its connection end
            return await _stops_on_cancel(task, heal=lambda: None)
        finally:
            await admin.close()
            await asyncio.wait_for(lock_pool.close(), 5)
            await asyncio.wait_for(data_pool.close(), 5)

    assert asyncio.run(main()) == "cancelled"


def test_a_consumer_with_a_late_queue_exports_its_deferred_series_at_zero_from_the_start():
    """The alert on increase(inbox_deferred_total[1h]) cannot see a series that appears already at 1
    (no earlier sample): the first late row after a start, maybe the only one, would not alert.
    The series exists at 0 as soon as the consumer does."""
    from prometheus_client import REGISTRY

    labels = {"queue": "q-zero", "to": "q-zero-late"}
    assert REGISTRY.get_sample_value("inbox_deferred_total", labels) is None
    consumer(FakeInbox(queue="q-zero"), Recorder(), defer_to="q-zero-late")
    assert REGISTRY.get_sample_value("inbox_deferred_total", labels) == 0.0
    consumer(FakeInbox(queue="q-none"), Recorder())  # no late queue: no series
    assert REGISTRY.get_sample_value("inbox_deferred_total", {"queue": "q-none", "to": "None"}) is None
