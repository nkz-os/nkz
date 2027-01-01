"""The late queue's consumer: one week per window, decompressed only inside its budget.

Fakes for the store, the chunk operations, the load gate and the clock; the real database runs in
test_late_consumer_pg.py.
"""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from prometheus_client import REGISTRY

from telemetry_worker import late_consumer as lc
from telemetry_worker.event_sink import CompressedChunkError
from telemetry_worker.inbox import InboxRow
from telemetry_worker.notification_handler import TransientProcessingError

UTC = timezone.utc
W0 = datetime(2026, 10, 1, tzinfo=UTC)
W1 = W0 + timedelta(days=7)
EV = "_timescaledb_internal._hyper_3_1_chunk"
ME = "_timescaledb_internal._hyper_9_2_chunk"


def at(hh, mm, ss=0, day=30):
    return datetime(2026, 12, day, hh, mm, ss, tzinfo=UTC)


def row(n, entity, minute=0, attempts=0):
    return InboxRow(id=n, tenant_id="acme", entity_id=entity, entity_type="DeviceMeasurement",
                    observed_at=W0 + timedelta(days=1, minutes=minute), payload={"n": n}, attempts=attempts)


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += timedelta(seconds=seconds)


class Inbox:
    queue = "telemetry_late"

    def __init__(self, rows, ack_raises=None):
        self.rows = list(rows)
        self.calls = []
        self.range_calls = []
        self.ack_raises = ack_raises

    async def cutoffs_for(self, tenants):
        return {}

    async def first_ready_observed_at(self):
        return min((r.observed_at for r in self.rows), default=None)

    async def ready_between(self, start, end, limit):
        return sorted((r for r in self.rows if start <= r.observed_at < end),
                      key=lambda r: (r.tenant_id, r.entity_id, r.observed_at, r.id))[:limit]

    async def postpone_week(self, rows, until, reason, max_attempts, count=True):
        self.calls.append(("postpone", sorted(r.id for r in rows), until, reason, max_attempts)
                          + (() if count else ("uncounted",)))
        self.rows = [r for r in self.rows if r.id not in {x.id for x in rows}]
        return len(rows), 0

    async def ack(self, ids):
        self.calls.append(("ack", sorted(ids)))
        if self.ack_raises is not None:
            raise self.ack_raises

    async def rekey(self, r, observed_at, until, reason):
        self.calls.append(("rekey", r.id, observed_at, until, reason))
        return True

    async def bury(self, r, error):
        self.calls.append(("bury", r.id, error))

    async def postpone_between(self, start, end, until, reason):
        self.range_calls.append((start, end, until, reason))  # apart: `calls` keeps the row-level story
        return 0

    async def stats(self):
        return len(self.rows), 12.0


class Ops:
    """Chunk operations; each takes `took[op]` seconds of the fake clock and returns `results`."""

    def __init__(self, clock, chunks=((EV, True), (ME, True)), results=None, took=None, repairs=(),
                 vacuum_raises=None):
        self.clock = clock
        self.chunks = [lc.Chunk(name, compressed) for name, compressed in chunks]
        self.results = results or {}
        self.took = took or {}
        self.repairs = list(repairs)
        self.vacuum_raises = vacuum_raises
        self.calls = []
        self.repair_reads = []  # catalog reads, not operations

    repair_raises = None

    async def repair_candidates(self, now):
        self.repair_reads.append(now)
        if self.repair_raises is not None:
            raise self.repair_raises
        return list(self.repairs)

    async def week_of(self, instant):
        self.calls.append(("week_of", instant))
        return W0, W1

    async def chunks_between(self, start, end):
        return list(self.chunks)

    async def _op(self, op, chunk, seconds):
        self.calls.append((op, chunk, seconds))
        self.clock.advance(self.took.get((op, chunk), 1))
        return self.results.get((op, chunk), "ok")

    async def decompress(self, chunk, seconds):
        return await self._op("decompress", chunk, seconds)

    async def compress(self, chunk, seconds):
        return await self._op("compress", chunk, seconds)

    async def vacuum_if_dead(self, chunk, seconds):
        self.calls.append(("vacuum", chunk, seconds))
        self.clock.advance(self.took.get(("vacuum", chunk), 1))
        if self.vacuum_raises is not None:
            raise self.vacuum_raises
        return 0

    def ops(self):
        return [c[:2] for c in self.calls if c[0] != "week_of"]


class Gate:
    def __init__(self, open_=True):
        self.open_ = open_
        self.checks = 0

    async def check(self):
        self.checks += 1
        return self.open_, "open" if self.open_ else "live queue not empty"


class Process:
    """Records each row written (and its ack); raises per row number; may take clock time."""

    def __init__(self, clock=None, raises=None, took=0):
        self.clock, self.raises, self.took = clock, raises or {}, took
        self.written, self.acks = [], []

    async def __call__(self, entities, tenant_id, fallback_observed_at=None, ack=None):
        if self.clock is not None:
            self.clock.advance(self.took)
        exc = self.raises.get(entities[0]["n"])
        if exc is not None:
            raise exc
        self.written.append(entities[0]["n"])
        self.acks.append(ack)


def make(rows, now, gate=None, process=None, ack_raises=None, **ops_kw):
    clock = Clock(now)
    inbox, ops = Inbox(rows, ack_raises=ack_raises), Ops(clock, **ops_kw)
    proc = process(clock) if callable(process) and not isinstance(process, Process) else (process or Process())
    c = lc.LateQueueConsumer(inbox, lock_pool=None, ops=ops, gate=gate or Gate(), process=proc, clock=clock)
    return c, inbox, ops, proc, clock


def once(c):
    return asyncio.run(c.run_once())


# --- when a week may start ------------------------------------------------------------


@pytest.mark.parametrize("now", [at(10, 15, 59), at(10, 26), at(10, 39), at(10, 0)])
def test_outside_the_start_minutes_nothing_is_touched(now):
    c, inbox, ops, proc, _ = make([row(1, "E")], now)
    assert once(c) == 0
    assert ops.calls == [] and inbox.calls == [] and proc.written == []


def test_a_closed_load_gate_starts_nothing_and_is_checked_again_in_the_next_pass():
    gate = Gate(open_=False)
    c, inbox, ops, proc, clock = make([row(1, "E")], at(10, 16), gate=gate)
    assert once(c) == 0
    gate.open_ = True
    clock.advance(30)
    assert once(c) == 1
    assert gate.checks == 2 and proc.written == [1]


def test_a_blackout_window_starts_nothing():
    clock = Clock(at(10, 16))
    inbox, ops = Inbox([row(1, "E")]), Ops(clock)
    c = lc.LateQueueConsumer(inbox, lock_pool=None, ops=ops, gate=Gate(), process=Process(), clock=clock,
                             blackouts=(("10:10", "10:20"),))
    assert once(c) == 0 and ops.calls == []


def test_the_default_blackouts_are_the_backup_windows_and_parse_from_text():
    assert lc.parse_blackouts("04:45-05:15,10:45-11:15,16:45-17:15") == lc.DEFAULT_BLACKOUTS
    with pytest.raises(ValueError):
        lc.parse_blackouts("04:45")


def test_no_ready_row_touches_no_chunk():
    c, inbox, ops, proc, _ = make([], at(10, 16))
    assert once(c) == 0 and ops.calls == []


# --- one week, in order ----------------------------------------------------------------


def test_a_week_is_decompressed_written_and_compressed_again_in_that_order():
    c, inbox, ops, proc, _ = make([row(1, "E"), row(2, "F"), row(3, "E", minute=1)], at(10, 16))
    assert once(c) == 3
    assert ops.ops() == [("decompress", EV), ("decompress", ME), ("compress", EV), ("compress", ME)]
    assert [s for op, _, s in ops.calls[1:3]] == [lc.DECOMPRESS_CAP_SECONDS] * 2
    assert [s for op, _, s in ops.calls[3:]] == [lc.COMPRESS_CAP_SECONDS] * 2
    assert proc.written == [1, 3, 2]  # by entity, then instant
    assert {a.queue for a in proc.acks} == {"telemetry_late"} and sorted(a.row_id for a in proc.acks) == [1, 2, 3]
    assert inbox.calls == [("ack", [1, 2, 3])]


def test_only_the_compressed_chunks_of_the_week_are_decompressed():
    c, inbox, ops, proc, _ = make([row(1, "E")], at(10, 16), chunks=((EV, False), (ME, True)))
    assert once(c) == 1
    assert ops.ops() == [("decompress", ME), ("compress", ME)]


def test_one_week_per_window_and_the_next_one_in_the_next_window():
    c, inbox, ops, proc, clock = make([row(1, "E")], at(10, 16))
    assert once(c) == 1
    inbox.rows = [row(2, "F")]
    clock.now = at(10, 20)
    assert once(c) == 0  # same window: nothing more
    clock.now = at(11, 16)
    assert once(c) == 1
    assert proc.written == [1, 2]


# --- failures: the week waits for the next window, one failed window for each row --------


def test_a_lock_that_does_not_come_writes_nothing_and_the_week_waits():
    c, inbox, ops, proc, _ = make([row(1, "E"), row(2, "F")], at(10, 16), results={("decompress", EV): "lock_timeout"})
    assert once(c) == 0
    assert proc.written == [] and ops.ops() == [("decompress", EV)]
    assert inbox.calls == [("postpone", [1, 2], at(11, 16), f"lock timeout on {EV}", lc.MAX_LATE_ATTEMPTS, "uncounted")]
    assert inbox.range_calls == [(W0, W1, at(11, 16), f"lock timeout on {EV}")]  # also the rows past the read limit


def test_a_cut_decompression_is_vacuumed_and_the_chunk_already_decompressed_compressed_again():
    c, inbox, ops, proc, _ = make([row(1, "E")], at(10, 16), results={("decompress", ME): "cut"})
    assert once(c) == 0
    assert ops.ops() == [("decompress", EV), ("decompress", ME), ("vacuum", ME), ("compress", EV)]
    assert proc.written == []
    assert inbox.calls == [("postpone", [1], at(11, 16), f"decompression cut on {ME}", lc.MAX_LATE_ATTEMPTS, "uncounted")]


def test_the_second_decompression_does_not_start_when_it_no_longer_fits():
    # Started at :25; the first took 3 min: 12 min left < 5 + 2 + 2 x 3.
    c, inbox, ops, proc, _ = make([row(1, "E")], at(10, 25), took={("decompress", EV): 180})
    assert once(c) == 0
    assert ops.ops() == [("decompress", EV), ("compress", EV)]
    assert inbox.calls == [("postpone", [1], at(11, 16), "window budget used up before decompressing " + ME,
                            lc.MAX_LATE_ATTEMPTS, "uncounted")]


def test_a_one_chunk_week_still_starts_late_in_the_start_minutes():
    # :25:30 with one compressed chunk: 14.5 min left >= 5 + 2 + 3, so it starts.
    c, inbox, ops, proc, _ = make([row(1, "E")], at(10, 25, 30), chunks=((EV, True),))
    assert once(c) == 1


def test_rows_stop_at_the_recompression_reserve_and_the_rest_waits():
    # Each row takes 60 s: from :16 + 2 x 1 s of decompression, the write budget (2 min) ends after two rows.
    c, inbox, ops, proc, _ = make([row(n, f"E{n}") for n in range(1, 6)], at(10, 16),
                                  process=lambda clock: Process(clock, took=60))
    assert once(c) == 2
    assert ops.ops()[-2:] == [("compress", EV), ("compress", ME)]
    # Never tried: the rest counts no attempt (it never dies of a week too big for one window).
    assert inbox.calls[-1] == ("postpone", [3, 4, 5], at(11, 16), "window budget used up while writing",
                               lc.MAX_LATE_ATTEMPTS, "uncounted")


def test_a_window_that_writes_no_row_before_its_budget_ends_counts_no_attempt():
    # Two 10-minute decompressions from :16: at :36, 4 min left < the 2 x 3 min recompression
    # reserve, so no row is tried: a failure of the week, no row counts an attempt.
    c, inbox, ops, proc, _ = make([row(n, f"E{n}") for n in range(1, 4)], at(10, 16),
                                  took={("decompress", EV): 600, ("decompress", ME): 600})
    assert once(c) == 0 and proc.written == []
    assert inbox.calls[-1] == ("postpone", [1, 2, 3], at(11, 16), "window budget used up while writing",
                               lc.MAX_LATE_ATTEMPTS, "uncounted")
    assert inbox.range_calls == [(W0, W1, at(11, 16), "no row of the week could be written")]


def test_a_transient_row_waits_with_its_entity_later_rows_and_other_entities_go_on():
    proc = Process(raises={1: TransientProcessingError("pg down")})
    c, inbox, ops, _, _ = make([row(1, "E"), row(2, "E", minute=1), row(3, "F")], at(10, 16), process=proc)
    assert once(c) == 1
    assert proc.written == [3]
    assert ("postpone", [1], at(11, 16), "pg down", lc.MAX_LATE_ATTEMPTS) in inbox.calls  # tried: counted
    assert ("postpone", [2], at(11, 16), "waiting behind a failed row of its entity", lc.MAX_LATE_ATTEMPTS,
            "uncounted") in inbox.calls  # behind it, never tried
    assert ops.ops()[-2:] == [("compress", EV), ("compress", ME)]


def test_a_permanent_row_failure_is_buried_and_the_entity_goes_on():
    proc = Process(raises={1: ValueError("bad payload")})
    c, inbox, ops, _, _ = make([row(1, "E"), row(2, "E", minute=1)], at(10, 16), process=proc)
    assert once(c) == 1
    assert proc.written == [2]
    assert ("bury", 1, "ValueError('bad payload')") in inbox.calls


def test_what_the_catalog_shows_left_over_is_repaired_before_the_week():
    """Stateless: a chunk left decompressed or a dead heap (a failed recompression, a cut, a restart
    in the middle) is found in the catalog at the start of a window, by any consumer instance."""
    c, inbox, ops, proc, _ = make([row(1, "E")], at(10, 16), repairs=[("compress", ME), ("vacuum", EV)])
    assert once(c) == 1
    assert ops.ops() == [("compress", ME), ("vacuum", EV),
                         ("decompress", EV), ("decompress", ME), ("compress", EV), ("compress", ME)]
    assert [c[2] for c in ops.calls if c[0] != "week_of"][:2] == [lc.COMPRESS_CAP_SECONDS, lc.VACUUM_CAP_SECONDS]


def test_a_failed_recompression_is_left_to_the_next_window_s_repair():
    c, inbox, ops, proc, clock = make([row(1, "E")], at(10, 16), results={("compress", ME): "cut"})
    assert once(c) == 1
    assert ops.ops()[-2:] == [("compress", EV), ("compress", ME)]
    # Kept in memory: the catalog shows it only once overdue (after a restart, that is the record).
    assert c._left_decompressed == [ME]
    left = REGISTRY.get_sample_value("late_chunks_left_decompressed", {"queue": "telemetry_late"})
    assert left == 1.0  # what an alert reads
    ops.results = {}
    clock.now = at(11, 16)
    once(c)
    assert REGISTRY.get_sample_value("late_chunks_left_decompressed", {"queue": "telemetry_late"}) == 0.0


def test_the_repair_runs_with_an_empty_queue_and_only_once_per_window():
    c, inbox, ops, proc, clock = make([], at(10, 16), repairs=[("compress", ME)])
    assert once(c) == 0
    clock.now = at(10, 17)
    assert once(c) == 0
    assert ops.ops() == [("compress", ME)]
    assert ops.repair_reads == [at(10, 16)]


def test_with_nothing_to_repair_the_catalog_is_read_once_per_window_not_in_every_pass():
    c, inbox, ops, proc, clock = make([], at(10, 16))
    for minute in (16, 17, 18):
        clock.now = at(10, minute)
        assert once(c) == 0
    clock.now = at(11, 16)
    once(c)
    assert ops.repair_reads == [at(10, 16), at(11, 16)]


def test_a_repair_that_uses_up_the_window_leaves_the_week_untried_and_uncounted():
    c, inbox, ops, proc, _ = make([row(1, "E")], at(10, 16), repairs=[("compress", ME)],
                                  took={("compress", ME): 900})
    assert once(c) == 0
    assert ops.ops() == [("compress", ME)]
    assert inbox.calls == []  # the rows were not tried: no attempt counted


def test_a_repair_starts_only_when_its_cap_fits_before_the_deadline():
    c, inbox, ops, proc, _ = make([], at(10, 25, 30), repairs=[("compress", ME), ("vacuum", EV)],
                                  took={("compress", ME): 14 * 60 + 30 - lc.VACUUM_CAP_SECONDS + 1})
    once(c)
    assert ops.ops() == [("compress", ME)]


def test_an_error_after_decompressing_compresses_the_week_again_and_propagates():
    c, inbox, ops, proc, _ = make([row(1, "E")], at(10, 16), ack_raises=RuntimeError("store gone"))
    with pytest.raises(RuntimeError, match="store gone"):
        once(c)
    assert ops.ops() == [("decompress", EV), ("decompress", ME), ("compress", EV), ("compress", ME)]


def test_an_error_while_failing_a_week_still_compresses_what_was_decompressed():
    c, inbox, ops, proc, _ = make([row(1, "E")], at(10, 16), results={("decompress", ME): "cut"},
                                  vacuum_raises=RuntimeError("catalog gone"))
    with pytest.raises(RuntimeError, match="catalog gone"):
        once(c)
    assert ops.ops() == [("decompress", EV), ("decompress", ME), ("vacuum", ME), ("compress", EV)]


def test_a_reading_in_another_week_moves_to_that_week_without_an_attempt():
    """The handler's instant can differ from the queue's column (an entity whose attributes carry
    different observedAt): the write meets a compressed chunk of another week. The row is moved to
    that week, uncounted; the entity's other rows go on."""
    elsewhere = W1 + timedelta(days=3)
    proc = Process(raises={1: CompressedChunkError("compressed", (EV,), observed_at=elsewhere)})
    c, inbox, ops, _, _ = make([row(1, "E"), row(2, "E", minute=1)], at(10, 16), process=proc)
    assert once(c) == 1
    assert proc.written == [2]
    assert ("rekey", 1, elsewhere, at(11, 16), f"late: reading in the week of {elsewhere.isoformat()}") in inbox.calls
    assert not [x for x in inbox.calls if x[0] == "postpone"]


def test_a_compressed_chunk_at_the_row_s_own_instant_is_a_failed_window_for_it():
    same = row(1, "E").observed_at
    proc = Process(raises={1: CompressedChunkError("compressed", (EV,), observed_at=same)})
    c, inbox, ops, _, _ = make([row(1, "E")], at(10, 16), process=proc)
    assert once(c) == 0
    assert inbox.calls == [("postpone", [1], at(11, 16), f"compressed chunk: {EV}", lc.MAX_LATE_ATTEMPTS)]


# --- what it publishes ----------------------------------------------------------------


def test_the_late_consumer_never_publishes_the_live_consumer_series():
    """TelemetryInboxNoConsumer is max(consumer_active) and TelemetryInboxBacklog is
    max(inbox_oldest_age_seconds), over every queue: a late consumer feeding them would hide a
    dead live consumer or fire on rows waiting for their window."""
    c, inbox, ops, proc, _ = make([row(1, "E")], at(10, 16))
    c._set_active(True)
    asyncio.run(c._refresh_stats())
    q = {"queue": "telemetry_late"}
    assert REGISTRY.get_sample_value("consumer_active", q) is None
    assert REGISTRY.get_sample_value("inbox_depth", q) is None
    assert REGISTRY.get_sample_value("inbox_oldest_age_seconds", q) is None
    assert REGISTRY.get_sample_value("late_consumer_active", q) == 1.0
    assert REGISTRY.get_sample_value("late_queue_depth", q) == 1.0
    assert REGISTRY.get_sample_value("late_queue_oldest_age_seconds", q) == 12.0
    c._set_active(False)
    assert REGISTRY.get_sample_value("late_consumer_active", q) == 0.0


def test_the_chunk_operation_series_exist_at_zero_from_the_start():
    make([], at(10, 16))
    for op, result in (("decompress", "ok"), ("decompress", "lock_timeout"), ("decompress", "cut"),
                       ("compress", "ok"), ("vacuum", "ok")):
        assert REGISTRY.get_sample_value("late_chunk_operations_total", {"operation": op, "result": result}) is not None


# --- the chunk operations: explicit timeouts, lock first ----------------------------------


class Conn:
    def __init__(self, fail=None):
        self.calls = []
        self.fail = fail or {}

    def transaction(self):
        conn = self

        class Tx:
            async def __aenter__(self):
                conn.calls.append(("BEGIN", None))

            async def __aexit__(self, exc_type, exc, tb):
                conn.calls.append(("ROLLBACK" if exc_type else "COMMIT", None))
                return False
        return Tx()

    async def execute(self, sql, *args, timeout=None):
        self.calls.append((sql, timeout))
        for key, err in self.fail.items():
            if sql.startswith(key):
                raise err

    async def fetchval(self, sql, *args, timeout=None):
        self.calls.append((sql, timeout))
        return 0


class Pool:
    def __init__(self, conn):
        self.conn = conn

    def acquire(self):
        conn = self.conn

        class Acq:
            async def __aenter__(self):
                return conn

            async def __aexit__(self, *a):
                return False
        return Acq()


def test_decompression_takes_the_lock_first_and_every_long_call_has_its_own_client_timeout():
    """The pool's command_timeout (30 s) would cut a 40 s decompression and leave its whole heap dead. Every
    long call carries a client timeout above its server statement_timeout."""
    conn = Conn()
    assert asyncio.run(lc.ChunkOps(Pool(conn)).decompress(EV, 300)) == "ok"
    sqls = [s for s, _ in conn.calls]
    assert sqls[0] == "BEGIN" and sqls[-1] == "COMMIT"
    lock = sqls.index(f"LOCK TABLE {EV} IN ACCESS EXCLUSIVE MODE")
    assert sqls[lock - 1] == f"SET LOCAL lock_timeout = '{lc.LOCK_TIMEOUT_SECONDS}s'"
    dec = next(i for i, s in enumerate(sqls) if s.startswith("SELECT decompress_chunk"))
    assert "SET LOCAL statement_timeout = '300s'" in sqls[lock:dec]
    assert conn.calls[dec][1] == 300 + lc.CLIENT_MARGIN_SECONDS
    assert conn.calls[lock][1] == lc.LOCK_TIMEOUT_SECONDS + lc.CLIENT_MARGIN_SECONDS
    assert all(t is not None and t > 30 for s, t in conn.calls if s not in ("BEGIN", "COMMIT"))


def test_compression_and_vacuum_have_their_own_client_timeouts():
    conn = Conn()
    assert asyncio.run(lc.ChunkOps(Pool(conn)).compress(EV, 180)) == "ok"
    comp = next(c for c in conn.calls if c[0].startswith("SELECT compress_chunk"))
    assert comp[1] == 180 + lc.CLIENT_MARGIN_SECONDS
    conn2 = Conn()
    asyncio.run(lc.ChunkOps(Pool(conn2))._vacuum(EV, 120))
    vac = next(c for c in conn2.calls if c[0].startswith("VACUUM"))
    assert vac[1] == 120 + lc.CLIENT_MARGIN_SECONDS


@pytest.mark.parametrize("err, result", [
    (lambda: __import__("asyncpg").exceptions.LockNotAvailableError("canceling statement due to lock timeout"), "lock_timeout"),
    (lambda: __import__("asyncpg").exceptions.QueryCanceledError("canceling statement due to statement timeout"), "cut"),
    (lambda: asyncio.TimeoutError(), "cut"),
    (lambda: RuntimeError("other"), "error"),
])
def test_a_failed_decompression_is_named_by_its_cause(err, result):
    fail_on = "LOCK TABLE" if result == "lock_timeout" else "SELECT decompress_chunk"
    conn = Conn(fail={fail_on: err()})
    assert asyncio.run(lc.ChunkOps(Pool(conn)).decompress(EV, 300)) == result
    assert conn.calls[-1][0] == "ROLLBACK"


def test_by_default_rows_are_written_through_the_handler_in_late_mode():
    from telemetry_worker.notification_handler import process_entities

    c = lc.LateQueueConsumer(Inbox([]), lock_pool=None, ops=None, gate=Gate())
    assert c._process.func is process_entities and c._process.keywords == {"late": True}


# --- nothing new is decompressed while something is left to repair (I2) -------------------


def test_a_chunk_left_decompressed_is_compressed_first_next_window_and_no_week_starts_until_it_is():
    c, inbox, ops, proc, clock = make([row(1, "E")], at(10, 16), results={("compress", ME): "lock_timeout"})
    assert once(c) == 1
    assert ops.ops() == [("decompress", EV), ("decompress", ME), ("compress", EV), ("compress", ME)]
    inbox.rows = [row(2, "F")]
    clock.now = at(11, 16)
    assert once(c) == 0  # ME still left: compressed again, fails again, no week decompressed
    assert ops.ops()[4:] == [("compress", ME)]
    clock.advance(60)
    assert once(c) == 0 and ops.ops()[5:] == []  # same window: still nothing new
    ops.results = {}
    clock.now = at(12, 16)
    assert once(c) == 1
    assert ops.ops()[5:] == [("compress", ME), ("decompress", EV), ("decompress", ME), ("compress", EV), ("compress", ME)]


def test_a_repair_that_fails_starts_no_week_in_that_window():
    c, inbox, ops, proc, _ = make([row(1, "E")], at(10, 16), repairs=[("compress", EV)],
                                  results={("compress", EV): "error"})
    assert once(c) == 0
    assert ops.ops() == [("compress", EV)] and proc.written == [] and inbox.calls == []


def test_a_failed_catalog_read_starts_no_week_and_the_next_pass_reads_it_again_first():
    c, inbox, ops, proc, clock = make([row(1, "E")], at(10, 16))
    ops.repair_raises = RuntimeError("catalog unavailable")
    with pytest.raises(RuntimeError):
        once(c)
    assert ops.ops() == []
    ops.repair_raises = None
    clock.advance(30)
    assert once(c) == 1
    assert len(ops.repair_reads) == 2


def test_a_chunk_left_decompressed_that_no_longer_exists_is_dropped_and_weeks_go_on():
    c, inbox, ops, proc, clock = make([row(1, "E")], at(10, 16), results={("compress", ME): "lock_timeout"})
    assert once(c) == 1 and c._left_decompressed == [ME]
    ops.results = {("compress", ME): "gone"}  # dropped meanwhile (a manual operation)
    inbox.rows = [row(2, "F")]
    clock.now = at(11, 16)
    assert once(c) == 1 and c._left_decompressed == []
    assert ops.ops()[4] == ("compress", ME) and ops.ops()[5] == ("decompress", EV)


def test_the_left_gauge_is_exported_by_the_lock_holder_only():
    c, *_ = make([], at(10, 16))
    q = {"queue": "telemetry_late"}
    lc.LATE_CHUNKS_LEFT.labels(queue="telemetry_late").set(5)  # a stale value from before
    c._set_active(True)
    assert REGISTRY.get_sample_value("late_chunks_left_decompressed", q) == 0.0
    c._set_active(False)
    assert REGISTRY.get_sample_value("late_chunks_left_decompressed", q) is None


# --- only a row that was tried counts an attempt ------------------------------------------


class StatefulInbox(Inbox):
    """Rows stay in the queue with their attempts; a counted postponement buries at the limit."""

    def __init__(self, rows):
        super().__init__(rows)
        self.attempts = {r.id: 0 for r in rows}
        self.dead = []

    async def postpone_week(self, rows, until, reason, max_attempts, count=True):
        self.calls.append(("postpone", sorted(r.id for r in rows), count))
        for r in rows:
            if count:
                self.attempts[r.id] += 1
                if self.attempts[r.id] >= max_attempts:
                    self.dead.append(r.id)
                    self.rows = [x for x in self.rows if x.id != r.id]
        return len(rows), 0

    async def ack(self, ids):
        await super().ack(ids)
        self.rows = [x for x in self.rows if x.id not in set(ids)]


def test_rows_waiting_behind_a_failing_row_of_their_entity_count_nothing_and_are_written_once_it_dies():
    clock = Clock(at(10, 16))
    inbox, ops = StatefulInbox([row(1, "E"), row(2, "E", minute=1)]), Ops(clock)
    proc = Process(raises={1: TransientProcessingError("always")})
    c = lc.LateQueueConsumer(inbox, lock_pool=None, ops=ops, gate=Gate(), process=proc, clock=clock)
    for hour in range(lc.MAX_LATE_ATTEMPTS):
        clock.now = datetime(2027, 1, 1, hour % 24, 16, tzinfo=UTC) + timedelta(days=hour // 24)
        once(c)
    assert inbox.dead == [1] and inbox.attempts[2] == 0 and proc.written == []
    assert ("postpone", [2], False) in inbox.calls and ("postpone", [2], True) not in inbox.calls
    clock.now = datetime(2027, 1, 2, 1, 16, tzinfo=UTC)
    assert once(c) == 1 and proc.written == [2]


def test_a_failed_week_postpones_its_rows_without_counting_an_attempt():
    clock = Clock(at(10, 16))
    inbox, ops = StatefulInbox([row(1, "E")]), Ops(clock, results={("decompress", EV): "lock_timeout"})
    c = lc.LateQueueConsumer(inbox, lock_pool=None, ops=ops, gate=Gate(), process=Process(), clock=clock)
    for hour in range(lc.MAX_LATE_ATTEMPTS + 2):
        clock.now = datetime(2027, 1, 1, hour % 24, 16, tzinfo=UTC) + timedelta(days=hour // 24)
        once(c)
    assert inbox.dead == [] and inbox.attempts[1] == 0 and len(inbox.rows) == 1


# --- a week that keeps failing never holds the others back (R1) ----------------------------


class QueueLikeInbox(Inbox):
    """The late queue as NotificationInbox queries it, on the consumer's clock: ready = available_at
    <= now; first_ready by (available_at, observed_at, id); ready_between by (tenant, entity,
    observed_at, id) up to the limit; postponing sets available_at, never removes a row."""

    def __init__(self, rows, clock):
        super().__init__(rows)
        self.clock = clock
        self.available = {r.id: clock() - timedelta(hours=1) for r in rows}

    def _ready(self):
        return [r for r in self.rows if self.available[r.id] <= self.clock()]

    async def first_ready_observed_at(self):
        ready = sorted(self._ready(), key=lambda r: (self.available[r.id], r.observed_at, r.id))
        return ready[0].observed_at if ready else None

    async def ready_between(self, start, end, limit):
        return sorted((r for r in self._ready() if start <= r.observed_at < end),
                      key=lambda r: (r.tenant_id, r.entity_id, r.observed_at, r.id))[:limit]

    async def postpone_week(self, rows, until, reason, max_attempts, count=True):
        self.calls.append(("postpone", sorted(r.id for r in rows)))
        for r in rows:
            self.available[r.id] = until
        return len(rows), 0

    async def postpone_between(self, start, end, until, reason):
        moved = [r for r in self._ready() if start <= r.observed_at < end]
        for r in moved:
            self.available[r.id] = until
        self.calls.append(("postpone_between", start, end, len(moved)))
        return len(moved)

    async def ack(self, ids):
        await super().ack(ids)
        self.rows = [r for r in self.rows if r.id not in set(ids)]


class TwoWeekOps(Ops):
    """Week W0 (chunk EV) and week W1 (chunk ME), by the instant; EV never locks."""

    async def week_of(self, instant):
        self.calls.append(("week_of", instant))
        return (W0, W1) if instant < W1 else (W1, W1 + timedelta(days=7))

    async def chunks_between(self, start, end):
        return [lc.Chunk(EV if start == W0 else ME, True)]


def _week_w1_row(n):
    return InboxRow(id=n, tenant_id="acme", entity_id="Z", entity_type="DeviceMeasurement",
                    observed_at=W1 + timedelta(days=1), payload={"n": n}, attempts=0)


def test_a_week_bigger_than_a_window_that_keeps_failing_lets_the_next_week_have_its_turn(monkeypatch):
    monkeypatch.setattr(lc, "WEEK_ROW_LIMIT", 2)
    clock = Clock(at(9, 16))
    inbox = QueueLikeInbox([row(1, "E"), row(2, "E", minute=1), row(3, "E", minute=2), _week_w1_row(9)], clock)
    ops = TwoWeekOps(clock, results={("decompress", EV): "lock_timeout"})
    proc = Process()
    c = lc.LateQueueConsumer(inbox, lock_pool=None, ops=ops, gate=Gate(), process=proc, clock=clock)
    for hour in range(9, 13):
        clock.now = at(hour, 16)
        once(c)
    assert proc.written == [9]  # W1 had its turn although W0 (3 rows > the limit of 2) never locks


def test_an_entity_whose_first_row_keeps_failing_does_not_hold_the_other_weeks(monkeypatch):
    monkeypatch.setattr(lc, "WEEK_ROW_LIMIT", 2)
    clock = Clock(at(9, 16))
    inbox = QueueLikeInbox([row(1, "E"), row(2, "E", minute=1), row(3, "E", minute=2), _week_w1_row(9)], clock)
    ops = TwoWeekOps(clock)
    proc = Process(raises={1: TransientProcessingError("always")})
    c = lc.LateQueueConsumer(inbox, lock_pool=None, ops=ops, gate=Gate(), process=proc, clock=clock)
    for hour in range(9, 13):
        clock.now = at(hour, 16)
        once(c)
    assert 9 in proc.written and 2 not in proc.written and 3 not in proc.written


W2 = W1 + timedelta(days=7)
CH = {W0: EV, W1: ME, W2: "_timescaledb_internal._hyper_3_7_chunk"}


class ThreeWeekOps(Ops):
    async def week_of(self, instant):
        self.calls.append(("week_of", instant))
        start = W0 if instant < W1 else W1 if instant < W2 else W2
        return start, start + timedelta(days=7)

    async def chunks_between(self, start, end):
        return [lc.Chunk(CH[start], True)]


def test_two_weeks_that_always_fail_let_a_healthy_week_arriving_later_be_written_in_bounded_windows(monkeypatch):
    monkeypatch.setattr(lc, "WEEK_ROW_LIMIT", 2)
    clock = Clock(at(9, 16))
    failing = [row(n, "E", minute=n) for n in range(1, 5)] + [
        InboxRow(id=10 + n, tenant_id="acme", entity_id="F", entity_type="DeviceMeasurement",
                 observed_at=W1 + timedelta(days=1, minutes=n), payload={"n": 10 + n}, attempts=0) for n in range(4)]
    inbox = QueueLikeInbox(failing, clock)
    ops = ThreeWeekOps(clock, results={("decompress", EV): "lock_timeout", ("decompress", ME): "lock_timeout"})
    proc = Process()
    c = lc.LateQueueConsumer(inbox, lock_pool=None, ops=ops, gate=Gate(), process=proc, clock=clock)
    clock.now = at(9, 16)
    once(c)
    healthy = InboxRow(id=99, tenant_id="acme", entity_id="H", entity_type="DeviceMeasurement",
                       observed_at=W2 + timedelta(days=1), payload={"n": 99}, attempts=0)
    inbox.rows.append(healthy)
    inbox.available[99] = at(9, 30)  # arrives after the first window
    for hour in range(10, 14):
        clock.now = at(hour, 16)
        once(c)
    assert proc.written == [99]  # within 3 windows of its arrival: the two failing weeks take turns with it


class _Conn:
    def __init__(self, exists):
        self.exists = exists

    def transaction(self):
        conn = self

        class _Tx:
            async def __aenter__(self):
                return conn

            async def __aexit__(self, *exc):
                return False
        return _Tx()

    async def execute(self, sql, *args, timeout=None):
        if "compress_chunk" in sql:
            import asyncpg
            raise asyncpg.exceptions.UndefinedTableError("relation does not exist")

    async def fetchval(self, sql, *args, timeout=None):
        assert "to_regclass" in sql
        return args[0] if self.exists else None


class _Pool:
    def __init__(self, exists):
        self.exists = exists

    def acquire(self):
        pool = self

        class _Acq:
            async def __aenter__(self):
                return _Conn(pool.exists)

            async def __aexit__(self, *exc):
                return False
        return _Acq()


@pytest.mark.parametrize("exists, expected", [(False, "gone"), (True, "error")])
def test_a_missing_relation_is_gone_only_when_the_chunk_itself_no_longer_exists(exists, expected):
    assert asyncio.run(lc.ChunkOps(_Pool(exists)).compress(EV, 10)) == expected
