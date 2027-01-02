"""Consumer of the late queue: readings whose week was already compressed when they came.

The live consumer never decompresses: such a row moves to LATE_QUEUE (see InboxConsumer,
`defer_to`). This consumer writes them, ONE WEEK per window, the week being the events chunk and
the measurements chunk of that week (a reading needs both):

- It starts only between :16 and :25 UTC of an hour whose window (:16 to :40) is outside every
  blackout (the backups, configurable), and only when the load gate is open; the gate is checked
  again in every pass of the start minutes. :40 is a hard deadline.
- The week: the one of the ready row waiting longest (then the oldest reading). A week that fails
  waits for the next window, so the weeks take turns and none holds the others back.
- Each compressed chunk of the week: in one transaction, LOCK TABLE with a short lock_timeout first
  (it fails before anything is written: a reader of that week keeps it), then decompress_chunk
  with its own statement_timeout. A decompression starts only when its cap, the write and the
  recompression of every chunk it leaves decompressed still fit before :40.
- The rows of the week are written through the normal path (process_entities with late=True, the
  inbox row removed in the write's transaction), entity by entity; the writing stops when its
  budget ends or the recompression reserve is reached.
- The chunks decompressed are compressed again in the same window, also when an error ends it.
- Stateless repair first in every window: the catalog shows what a failed recompression, a cut or
  a restart in the middle left behind (a chunk still decompressed a full policy interval past the
  compression horizon; a compressed chunk with a heap, dead tuples), and it is compressed or
  vacuumed before any week, by whichever replica holds the lock. Kept in memory only: the chunks
  this consumer could not compress again (the catalog shows them once overdue) and what the last
  repair left; while either is not empty no week starts.
- A row whose write meets a compressed chunk of another week (the handler's instant is not the
  column's: attributes with different observedAt) moves to that week, uncounted.
- Only a row that was tried and failed counts an attempt: at MAX_LATE_ATTEMPTS it goes to the dead
  table (the dead-letter alert sees it). A failure of the WEEK (no lock, a cut, no budget left) and
  the rows waiting behind a failed row of their entity only wait for the next window, uncounted: a
  row never tried never dies. A week that never advances shows in late_queue_oldest_age_seconds.
- A cut decompression is rolled back; if the chunk is still compressed with a heap left (dead
  tuples), it is vacuumed and its heap measured.

Every statement on the maintenance connection carries a client timeout above its server limit: the
pool's command_timeout (30 s) would otherwise cut a decompression (measured 40-50 s on a
production-size week) and leave its whole heap dead.

Series of its own (late_*): the alerts on consumer_active and inbox_oldest_age_seconds take the
maximum over every queue, and the late queue must neither hide a dead live consumer nor fire on
rows waiting for their window.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

import asyncpg
from prometheus_client import Counter, Gauge

from telemetry_worker.inbox import InboxRow
from telemetry_worker.inbox_consumer import (
    STATS_TIMEOUT_SECONDS,
    InboxConsumer,
    _stop_if_cancel_requested,
)
from telemetry_worker.notification_handler import process_entities

logger = logging.getLogger(__name__)

WINDOW_FIRST_MINUTE = 16
LAST_START_MINUTE = 25
WINDOW_END_MINUTE = 40
LOCK_TIMEOUT_SECONDS = 5
DECOMPRESS_CAP_SECONDS = 300  # measured 40 s (events) and 51 s (measurements), production-size week
WRITE_CAP_SECONDS = 120
COMPRESS_CAP_SECONDS = 180  # measured 20 s and 2 s
VACUUM_CAP_SECONDS = 120
# The maintenance pool's own command timeout (BEGIN, COMMIT): above every cap, never the usual 30 s.
MAINTENANCE_COMMAND_TIMEOUT_SECONDS = DECOMPRESS_CAP_SECONDS + 30
CLIENT_MARGIN_SECONDS = 30  # client timeout = server limit + this
SET_TIMEOUT_SECONDS = 35  # a SET or a catalog read: above the pool's 30 s, so never inherited
MAX_LATE_ATTEMPTS = 24  # failed windows of the row's week before the dead table
WEEK_ROW_LIMIT = 5000
DEFAULT_BLACKOUTS: Tuple[Tuple[str, str], ...] = (("04:45", "05:15"), ("10:45", "11:15"), ("16:45", "17:15"))

LATE_CONSUMER_ACTIVE = Gauge(
    "late_consumer_active", "1 while this replica holds the late-queue consumer lock, else 0.", ["queue"])
LATE_QUEUE_DEPTH = Gauge("late_queue_depth", "Rows waiting in the late queue, written nowhere yet.", ["queue"])
LATE_QUEUE_OLDEST_AGE = Gauge(
    "late_queue_oldest_age_seconds", "Age of the oldest row in the late queue (0 when empty).", ["queue"])
LATE_CHUNKS_LEFT = Gauge(
    "late_chunks_left_decompressed",
    "Chunks the late-queue consumer decompressed and could not compress again, or that its last repair "
    "left; no week starts while above 0.", ["queue"])
LATE_CHUNK_OPS = Counter(
    "late_chunk_operations_total", "Chunk operations of the late-queue consumer, by result.", ["operation", "result"])
LATE_WINDOWS = Counter("late_windows_total", "Windows in which the late-queue consumer took a week.", ["result"])

_CHUNK_NAME = re.compile(r'^"?[A-Za-z0-9_]+"?\."?[A-Za-z0-9_]+"?$')

WEEK_SQL = (
    "SELECT range_start, range_end FROM timescaledb_information.chunks "
    "WHERE hypertable_name = 'telemetry_events' AND range_start <= $1 AND range_end > $1 LIMIT 1"
)
CHUNKS_SQL = (
    "SELECT format('%I.%I', chunk_schema, chunk_name) AS chunk, is_compressed "
    "FROM timescaledb_information.chunks "
    "WHERE hypertable_name IN ('telemetry_events', 'telemetry_measurements') "
    "AND range_start < $2 AND range_end > $1 ORDER BY hypertable_name, range_start"
)
IS_COMPRESSED_SQL = (
    "SELECT is_compressed FROM timescaledb_information.chunks "
    "WHERE format('%I.%I', chunk_schema, chunk_name) = $1"
)
HEAP_SQL = "SELECT pg_relation_size($1::regclass)"
# What a failure left behind, from the catalog alone: a chunk still decompressed one full policy
# interval past the compression horizon (the policy would have compressed it: something
# decompressed it), and a compressed chunk with a heap (dead tuples of a cut decompression).
REPAIR_SQL = (
    "SELECT format('%I.%I', c.chunk_schema, c.chunk_name) AS chunk, c.is_compressed, "
    "pg_relation_size(format('%I.%I', c.chunk_schema, c.chunk_name)::regclass) AS heap, "
    "c.range_end <= $1::timestamptz - (j.config->>'compress_after')::interval - j.schedule_interval AS overdue "
    "FROM timescaledb_information.chunks c "
    "JOIN timescaledb_information.jobs j ON j.proc_name = 'policy_compression' "
    "AND j.hypertable_schema = c.hypertable_schema AND j.hypertable_name = c.hypertable_name "
    "WHERE c.hypertable_name IN ('telemetry_events', 'telemetry_measurements') "
    "ORDER BY c.hypertable_name, c.range_start"
)


@dataclass(frozen=True)
class Chunk:
    name: str
    compressed: bool


def _checked(chunk: str) -> str:
    """A chunk name from the catalog (format('%I.%I')), the only text put into a statement."""
    if not _CHUNK_NAME.match(chunk):
        raise ValueError(f"not a chunk name: {chunk!r}")
    return chunk


class ChunkOps:
    """Catalog reads and chunk operations on a dedicated maintenance pool, explicit timeouts."""

    def __init__(self, pool: Any):
        self._pool = pool

    async def week_of(self, instant: datetime) -> Tuple[datetime, datetime]:
        """[start, end) of the events chunk holding `instant`; that instant alone if none does."""
        async with self._pool.acquire() as conn:
            rec = await conn.fetchrow(WEEK_SQL, instant, timeout=SET_TIMEOUT_SECONDS)
        if rec is None:
            return instant, instant + timedelta(microseconds=1)
        return rec["range_start"], rec["range_end"]

    async def chunks_between(self, start: datetime, end: datetime) -> List[Chunk]:
        """The chunks of both hypertables over [start, end): events first."""
        async with self._pool.acquire() as conn:
            records = await conn.fetch(CHUNKS_SQL, start, end, timeout=SET_TIMEOUT_SECONDS)
        return [Chunk(_checked(r["chunk"]), bool(r["is_compressed"])) for r in records]

    async def repair_candidates(self, now: datetime) -> List[Tuple[str, str]]:
        """[('compress' | 'vacuum', chunk)] of what a failure left behind (REPAIR_SQL)."""
        async with self._pool.acquire() as conn:
            records = await conn.fetch(REPAIR_SQL, now, timeout=SET_TIMEOUT_SECONDS)
        out: List[Tuple[str, str]] = []
        for r in records:
            if not r["is_compressed"] and r["overdue"]:
                out.append(("compress", _checked(r["chunk"])))
            elif r["is_compressed"] and r["heap"]:
                out.append(("vacuum", _checked(r["chunk"])))
        return out

    async def decompress(self, chunk: str, seconds: float) -> str:
        """'ok', 'lock_timeout' (nothing written), 'cut' (rolled back) or 'error'."""
        chunk, limit = _checked(chunk), int(seconds)
        try:
            async with self._pool.acquire() as conn:
                async with conn.transaction():
                    await conn.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT_SECONDS}s'", timeout=SET_TIMEOUT_SECONDS)
                    await conn.execute(f"LOCK TABLE {chunk} IN ACCESS EXCLUSIVE MODE",
                                       timeout=LOCK_TIMEOUT_SECONDS + CLIENT_MARGIN_SECONDS)
                    await conn.execute("SET LOCAL lock_timeout = 0", timeout=SET_TIMEOUT_SECONDS)
                    await conn.execute(f"SET LOCAL statement_timeout = '{limit}s'", timeout=SET_TIMEOUT_SECONDS)
                    await conn.execute("SELECT decompress_chunk($1::regclass, if_compressed => true)", chunk,
                                       timeout=limit + CLIENT_MARGIN_SECONDS)
            result = "ok"
        except asyncpg.exceptions.LockNotAvailableError:
            result = "lock_timeout"
        except (asyncpg.exceptions.QueryCanceledError, asyncio.TimeoutError):
            result = "cut"
        except Exception as exc:  # CancelledError is not an Exception: it propagates
            logger.error(f"late_chunk_operation_error operation=decompress chunk={chunk} error={exc!r}")
            result = "error"
        LATE_CHUNK_OPS.labels(operation="decompress", result=result).inc()
        return result

    async def compress(self, chunk: str, seconds: float) -> str:
        """'ok', 'lock_timeout', 'cut' or 'error' (the chunk then stays decompressed: tried again later);
        'gone' when the chunk no longer exists (dropped meanwhile): nothing left to compress.

        Every lock the compression waits for is bounded by the lock timeout: with an open reader of
        the chunk it gives up instead of queueing each new reader behind it for the whole cap."""
        chunk, limit = _checked(chunk), int(seconds)
        try:
            async with self._pool.acquire() as conn:
                async with conn.transaction():
                    await conn.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT_SECONDS}s'", timeout=SET_TIMEOUT_SECONDS)
                    await conn.execute(f"SET LOCAL statement_timeout = '{limit}s'", timeout=SET_TIMEOUT_SECONDS)
                    await conn.execute("SELECT compress_chunk($1::regclass, if_not_compressed => true)", chunk,
                                       timeout=limit + CLIENT_MARGIN_SECONDS)
            result = "ok"
        except asyncpg.exceptions.LockNotAvailableError:
            result = "lock_timeout"
        except asyncpg.exceptions.UndefinedTableError as exc:
            result = "gone" if await self._gone(chunk) else "error"
            if result == "gone":
                logger.warning(f"late_chunk_gone operation=compress chunk={chunk}")
            else:
                logger.error(f"late_chunk_operation_error operation=compress chunk={chunk} error={exc!r}")
        except (asyncpg.exceptions.QueryCanceledError, asyncio.TimeoutError):
            result = "cut"
        except Exception as exc:
            logger.error(f"late_chunk_operation_error operation=compress chunk={chunk} error={exc!r}")
            result = "error"
        LATE_CHUNK_OPS.labels(operation="compress", result=result).inc()
        return result

    async def _gone(self, chunk: str) -> bool:
        """The chunk itself no longer exists (not a relation missing inside the compression)."""
        try:
            async with self._pool.acquire() as conn:
                return await conn.fetchval("SELECT to_regclass($1)", chunk, timeout=SET_TIMEOUT_SECONDS) is None
        except Exception:
            return False

    async def vacuum_if_dead(self, chunk: str, seconds: float) -> Optional[int]:
        """After a cut: VACUUM a chunk still compressed with a heap left; the heap bytes after."""
        chunk = _checked(chunk)
        async with self._pool.acquire() as conn:
            compressed = await conn.fetchval(IS_COMPRESSED_SQL, chunk, timeout=SET_TIMEOUT_SECONDS)
            heap = await conn.fetchval(HEAP_SQL, chunk, timeout=SET_TIMEOUT_SECONDS)
        if not compressed or not heap:
            return heap
        await self._vacuum(chunk, seconds)
        async with self._pool.acquire() as conn:
            after = await conn.fetchval(HEAP_SQL, chunk, timeout=SET_TIMEOUT_SECONDS)
        logger.warning(f"late_chunk_vacuumed chunk={chunk} heap_before={heap} heap_after={after}")
        return after

    async def _vacuum(self, chunk: str, seconds: float) -> str:
        limit = int(seconds)
        try:
            async with self._pool.acquire() as conn:
                await conn.execute(f"SET statement_timeout = '{limit}s'", timeout=SET_TIMEOUT_SECONDS)
                try:
                    await conn.execute(f"VACUUM {chunk}", timeout=limit + CLIENT_MARGIN_SECONDS)
                finally:
                    await conn.execute("RESET statement_timeout", timeout=SET_TIMEOUT_SECONDS)
            result = "ok"
        except (asyncpg.exceptions.QueryCanceledError, asyncio.TimeoutError):
            result = "cut"
        except Exception as exc:
            logger.error(f"late_chunk_operation_error operation=vacuum chunk={chunk} error={exc!r}")
            result = "error"
        LATE_CHUNK_OPS.labels(operation="vacuum", result=result).inc()
        return result


# --- when a week may start ------------------------------------------------------------


def parse_blackouts(text: str) -> Tuple[Tuple[str, str], ...]:
    """'HH:MM-HH:MM,…' (UTC) into pairs; an interval may cross midnight."""
    out = []
    for part in (p.strip() for p in text.split(",") if p.strip()):
        bounds = part.split("-")
        if len(bounds) != 2:
            raise ValueError(f"blackout is not HH:MM-HH:MM: {part!r}")
        for b in bounds:
            datetime.strptime(b, "%H:%M")
        out.append((bounds[0], bounds[1]))
    return tuple(out)


def _minute_of_day(hhmm: str) -> int:
    t = datetime.strptime(hhmm, "%H:%M")
    return t.hour * 60 + t.minute


def _overlaps(start: int, end: int, blackout: Tuple[str, str]) -> bool:
    b0, b1 = _minute_of_day(blackout[0]), _minute_of_day(blackout[1])
    spans = [(b0, b1)] if b0 <= b1 else [(b0, 24 * 60), (0, b1)]
    return any(start < e and s < end for s, e in spans)


def _window_start(now: datetime) -> datetime:
    return now.replace(minute=WINDOW_FIRST_MINUTE, second=0, microsecond=0)


def _blacked_out(window_start: datetime, blackouts: Sequence[Tuple[str, str]]) -> bool:
    start = window_start.hour * 60 + WINDOW_FIRST_MINUTE
    end = window_start.hour * 60 + WINDOW_END_MINUTE
    return any(_overlaps(start, end, b) for b in blackouts)


def next_window_start(now: datetime, blackouts: Sequence[Tuple[str, str]]) -> datetime:
    candidate = _window_start(now)
    if candidate <= now:
        candidate += timedelta(hours=1)
    for _ in range(24):
        if not _blacked_out(candidate, blackouts):
            return candidate
        candidate += timedelta(hours=1)
    raise ValueError("every hour is blacked out")


# --- load gate -------------------------------------------------------------------------


class LiveQueueGate:
    """Open only when the live queue is empty: the store keeps up with the live readings."""

    def __init__(self, live_inbox: Any):
        self._live = live_inbox

    async def check(self) -> Tuple[bool, str]:
        depth, age = await self._live.stats()
        return depth == 0 and age == 0, f"live queue depth={depth} oldest_age_s={age:.0f}"


class CpuIdleGate:
    """Open when CPU idle is at least `min_idle` % in every one of `samples` intervals (/proc/stat).

    The same criterion as for heavy reads by hand. If /proc/stat cannot be read the gate says so
    once and leaves the decision to the other gates.
    """

    def __init__(self, min_idle: float = 40.0, samples: int = 3, interval_s: float = 5.0,
                 path: str = "/proc/stat"):
        self._min_idle, self._samples, self._interval_s, self._path = min_idle, samples, interval_s, path
        self._warned = False

    def _read(self) -> Tuple[int, int]:
        with open(self._path) as f:
            fields = [int(x) for x in f.readline().split()[1:]]
        return fields[3], sum(fields[:8])  # idle, total (user..steal)

    async def check(self) -> Tuple[bool, str]:
        try:
            idle0, total0 = self._read()
        except (OSError, ValueError, IndexError) as exc:
            if not self._warned:
                logger.warning(f"late_queue_cpu_gate_unreadable path={self._path} error={exc!r}")
                self._warned = True
            return True, "cpu idle unknown"
        seen = []
        for _ in range(self._samples):
            await asyncio.sleep(self._interval_s)
            idle1, total1 = self._read()
            pct = 100.0 * (idle1 - idle0) / max(total1 - total0, 1)
            seen.append(round(pct))
            if pct < self._min_idle:
                return False, f"cpu idle {seen} below {self._min_idle:.0f}"
            idle0, total0 = idle1, total1
        return True, f"cpu idle {seen}"


class AllGates:
    def __init__(self, gates: Iterable[Any]):
        self._gates = list(gates)

    async def check(self) -> Tuple[bool, str]:
        reasons = []
        for gate in self._gates:
            ok, reason = await gate.check()
            reasons.append(reason)
            if not ok:
                return False, reason
        return True, "; ".join(reasons)


# --- the consumer ----------------------------------------------------------------------


class LateQueueConsumer(InboxConsumer):
    def __init__(
        self,
        inbox: Any,
        lock_pool: Any,
        ops: ChunkOps,
        gate: Any,
        process: Optional[Callable[..., Any]] = None,
        clock: Optional[Callable[[], datetime]] = None,
        idle_s: float = 30.0,
        blackouts: Sequence[Tuple[str, str]] = DEFAULT_BLACKOUTS,
    ):
        super().__init__(
            inbox, lock_pool, process=process or functools.partial(process_entities, late=True),
            claim_limit=WEEK_ROW_LIMIT, concurrency=1, idle_s=idle_s,
        )
        self._ops = ops
        self._gate = gate
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._blackouts = tuple(blackouts)
        self._done_window: Optional[datetime] = None
        self._repaired_window: Optional[datetime] = None
        self._left_decompressed: List[str] = []  # chunks this consumer could not compress again
        self._unrepaired: List[str] = []  # what the last repair left: no week starts meanwhile
        for op, result in (("decompress", "ok"), ("decompress", "lock_timeout"), ("decompress", "cut"),
                           ("decompress", "error"), ("compress", "ok"), ("compress", "lock_timeout"), ("compress", "gone"), ("compress", "cut"),
                           ("compress", "error"), ("vacuum", "ok"), ("vacuum", "cut"), ("vacuum", "error")):
            LATE_CHUNK_OPS.labels(operation=op, result=result)  # exported at 0 from the start
        for result in ("ok", "lock_timeout", "cut", "error", "no_budget", "partial"):
            LATE_WINDOWS.labels(result=result)

    # Series of its own, never the live consumer's (see the module docstring).
    def _set_active(self, active: bool) -> None:
        self._holds_lock = active
        LATE_CONSUMER_ACTIVE.labels(queue=self._queue).set(1 if active else 0)
        if active:
            self._publish_left()  # exported from the lock on, 0 when nothing is left
        else:
            for gauge in (LATE_QUEUE_DEPTH, LATE_QUEUE_OLDEST_AGE, LATE_CHUNKS_LEFT):
                try:
                    gauge.remove(self._queue)
                except KeyError:
                    pass

    async def _postpone_rest(self, start: datetime, end: datetime, until: datetime, reason: str) -> None:
        """Every ready row of the week waits for the next window (see postpone_between). A failure is
        logged, not raised: the week is then chosen again next window, as before."""
        try:
            n = await self._inbox.postpone_between(start, end, until, reason)
        except Exception as exc:  # CancelledError is not an Exception: it propagates
            logger.warning(f"late_week_postpone_failed queue={self._queue} week={start.isoformat()} error={exc!r}")
            return
        if n:
            logger.info(f"late_week_postponed queue={self._queue} week={start.isoformat()} rows={n} reason={reason}")

    def _publish_left(self) -> None:
        LATE_CHUNKS_LEFT.labels(queue=self._queue).set(len(set(self._left_decompressed) | set(self._unrepaired)))

    async def _refresh_stats(self) -> None:
        try:
            async with asyncio.timeout(STATS_TIMEOUT_SECONDS):
                depth, age = await self._inbox.stats()
        except Exception as exc:  # CancelledError is not an Exception: it propagates
            _stop_if_cancel_requested(exc, self._queue)
            logger.warning(f"late_queue_stats_failed queue={self._queue} error={exc!r}")
            LATE_QUEUE_DEPTH.labels(queue=self._queue).set(math.nan)
            LATE_QUEUE_OLDEST_AGE.labels(queue=self._queue).set(math.nan)
            return
        LATE_QUEUE_DEPTH.labels(queue=self._queue).set(depth)
        LATE_QUEUE_OLDEST_AGE.labels(queue=self._queue).set(age)

    def _left(self, deadline: datetime) -> float:
        return (deadline - self._clock()).total_seconds()

    async def run_once(self) -> int:
        """At most one week per window; returns the rows written."""
        now = self._clock()
        window = _window_start(now)
        if not (WINDOW_FIRST_MINUTE <= now.minute <= LAST_START_MINUTE) or self._done_window == window:
            return 0
        if _blacked_out(window, self._blackouts):
            return 0
        ok, reason = await self._gate.check()
        if not ok:
            logger.info(f"late_window_gate_closed queue={self._queue} reason={reason}")
            return 0
        deadline = now.replace(minute=WINDOW_END_MINUTE, second=0, microsecond=0)
        until = next_window_start(now, self._blackouts)
        if self._repaired_window != window:
            # A catalog read that raises leaves the window unmarked: the next pass repairs first.
            done, self._unrepaired = await self._repair(window, deadline)
            self._repaired_window = window
            self._publish_left()
            if done and not self._unrepaired and (
                    self._left(deadline) < DECOMPRESS_CAP_SECONDS + WRITE_CAP_SECONDS + COMPRESS_CAP_SECONDS):
                logger.info(f"late_window_used_by_repair queue={self._queue}")
                return 0  # the rows were not tried: nothing counted
        if self._unrepaired:
            # Nothing more is decompressed while a chunk is left to repair: failures never pile up
            # decompressed weeks (disk, readers). The rows wait, uncounted.
            logger.warning(f"late_window_waits_for_repair queue={self._queue} left={','.join(self._unrepaired)}")
            return 0
        first = await self._inbox.first_ready_observed_at()
        if first is None:
            return 0
        self._done_window = window
        start, end = await self._ops.week_of(first)
        rows = await self._inbox.ready_between(start, end, WEEK_ROW_LIMIT)
        if not rows:
            return 0
        logger.info(f"late_window_started queue={self._queue} week={start.isoformat()} rows={len(rows)} "
                    f"gate={reason}")
        cutoffs = await self._inbox.cutoffs_for([r.tenant_id for r in rows])
        if all(r.tenant_id in cutoffs and r.observed_at < cutoffs[r.tenant_id] for r in rows):
            # Every row is older than its tenant's cutoff: the sink refuses them before any chunk is
            # touched, so the week is not decompressed. A reading of such a row that is in fact newer
            # meets its compressed chunk and is moved to its own week, as any other (_write_week).
            logger.info(f"late_window_before_cutoff queue={self._queue} week={start.isoformat()} rows={len(rows)}")
            return await self._write_week(rows, deadline, 0, until, start, end)
        decompressed: List[str] = []
        try:
            for chunk in [c.name for c in await self._ops.chunks_between(start, end) if c.compressed]:
                need = DECOMPRESS_CAP_SECONDS + WRITE_CAP_SECONDS + COMPRESS_CAP_SECONDS * (len(decompressed) + 1)
                if self._left(deadline) < need:
                    return await self._fail_week(rows, decompressed, deadline, until, start, end, "no_budget",
                                                 f"window budget used up before decompressing {chunk}")
                result = await self._ops.decompress(chunk, DECOMPRESS_CAP_SECONDS)
                if result == "ok":
                    decompressed.append(chunk)
                    continue
                if result == "cut":
                    await self._ops.vacuum_if_dead(chunk, VACUUM_CAP_SECONDS)
                text = {"lock_timeout": "lock timeout on", "cut": "decompression cut on"}.get(
                    result, "decompression error on")
                return await self._fail_week(rows, decompressed, deadline, until, start, end, result, f"{text} {chunk}")
            written = await self._write_week(rows, deadline, len(decompressed), until, start, end)
            await self._compress_all(decompressed, deadline)
            return written
        except Exception:  # CancelledError is not an Exception: a stop is left to the next repair
            if decompressed:
                logger.error(f"late_window_error queue={self._queue}: compressing again {decompressed}")
                await self._compress_all(decompressed, deadline)
            raise

    async def _repair(self, window: datetime, deadline: datetime) -> Tuple[bool, List[str]]:
        """What a failure left behind, each step only if its cap still fits: first the chunks this
        consumer could not compress again (kept in memory), then what the catalog shows (after a
        restart). (anything done — the window is then this consumer's —, chunks still left)."""
        candidates = [("compress", chunk) for chunk in self._left_decompressed]
        for action, chunk in await self._ops.repair_candidates(self._clock()):
            if (action, chunk) not in candidates:
                candidates.append((action, chunk))
        done, left = False, []
        for i, (action, chunk) in enumerate(candidates):
            cap = COMPRESS_CAP_SECONDS if action == "compress" else VACUUM_CAP_SECONDS
            if self._left(deadline) < cap:
                logger.warning(f"late_repair_postponed queue={self._queue} action={action} chunk={chunk}: "
                               "no budget left in this window")
                left += [c for _, c in candidates[i:]]
                break
            self._done_window, done = window, True
            logger.warning(f"late_repair queue={self._queue} action={action} chunk={chunk}")
            if action == "compress":
                if await self._ops.compress(chunk, cap) in ("ok", "gone"):
                    if chunk in self._left_decompressed:
                        self._left_decompressed.remove(chunk)
                else:
                    left.append(chunk)
            elif await self._ops.vacuum_if_dead(chunk, cap):
                left.append(chunk)  # still a heap after the VACUUM
        return done, list(dict.fromkeys(left))

    async def _write_week(self, rows: List[InboxRow], deadline: datetime, n_decompressed: int,
                          until: datetime, start: datetime, end: datetime) -> int:
        started = self._clock()
        blocked: Dict[Tuple[str, str], str] = {}
        waiting: Dict[str, List[InboxRow]] = {}  # tried and failed: each counts an attempt
        behind: List[InboxRow] = []
        buried_ids: List[int] = []
        ok_ids: List[int] = []
        moved: List[Tuple[InboxRow, datetime]] = []
        stopped_at: Optional[int] = None
        for i, r in enumerate(rows):
            if ((self._clock() - started).total_seconds() >= WRITE_CAP_SECONDS
                    or self._left(deadline) < COMPRESS_CAP_SECONDS * n_decompressed):
                stopped_at = i
                break
            key = (r.tenant_id, r.entity_id)
            if key in blocked:
                behind.append(r)  # never tried: its entity's older row failed first
                continue
            outcome = await self._row_outcome(r)
            if outcome.ok:
                ok_ids.append(r.id)
            elif outcome.compressed_at is not None and outcome.compressed_at != r.observed_at:
                moved.append((r, outcome.compressed_at))  # its reading is in another week
            elif outcome.transient:
                blocked[key] = outcome.error
                waiting.setdefault(outcome.error, []).append(r)
            else:
                await self._inbox.bury(r, outcome.error)
                buried_ids.append(r.id)
        if ok_ids:
            await self._inbox.ack(ok_ids)
        for r, instant in moved:
            await self._inbox.rekey(r, instant, until, f"late: reading in the week of {instant.isoformat()}")
        # The rows behind first: cut between the two, the older failed row is still the ready one.
        if behind:
            await self._inbox.postpone_week(behind, until, "waiting behind a failed row of its entity",
                                            MAX_LATE_ATTEMPTS, count=False)
        for reason, failed in waiting.items():
            await self._inbox.postpone_week(failed, until, reason, MAX_LATE_ATTEMPTS)
        if stopped_at is not None:
            # Never tried: no attempt (a week too big for one window never kills its own tail).
            await self._inbox.postpone_week(rows[stopped_at:], until, "window budget used up while writing",
                                            MAX_LATE_ATTEMPTS, count=False)
        if not ok_ids and not moved and not buried_ids:
            # Nothing left the week: it gives its turn, also for its rows past the read limit.
            await self._postpone_rest(start, end, until, "no row of the week could be written")
        result = "ok" if stopped_at is None and not waiting and not moved else "partial"
        LATE_WINDOWS.labels(result=result).inc()
        logger.info(f"late_window_written queue={self._queue} written={len(ok_ids)} "
                    f"waiting={sum(len(v) for v in waiting.values()) + len(behind) + (len(rows) - stopped_at if stopped_at is not None else 0)} "
                    f"moved_to_another_week={len(moved)} result={result}")
        return len(ok_ids)

    async def _fail_week(self, rows: List[InboxRow], decompressed: List[str], deadline: datetime,
                         until: datetime, start: datetime, end: datetime, result: str, reason: str) -> int:
        await self._compress_all(decompressed, deadline)
        # A failure of the week, not of a row: no row was tried, none counts an attempt.
        postponed, buried = await self._inbox.postpone_week(rows, until, reason, MAX_LATE_ATTEMPTS, count=False)
        await self._postpone_rest(start, end, until, reason)
        LATE_WINDOWS.labels(result=result).inc()
        logger.warning(f"late_window_failed queue={self._queue} result={result} reason={reason} "
                       f"postponed={postponed} buried={buried} next={until.isoformat()}")
        return 0

    async def _compress_all(self, chunks: List[str], deadline: datetime) -> None:
        """Compress each chunk, removing it from `chunks` once compressed (an error path then
        compresses only what is left). One that fails stays for the next window's repair."""
        for chunk in list(chunks):
            seconds = max(min(COMPRESS_CAP_SECONDS, self._left(deadline)), 1)
            if await self._ops.compress(chunk, seconds) in ("ok", "gone"):
                chunks.remove(chunk)
            else:
                if chunk not in self._left_decompressed:
                    self._left_decompressed.append(chunk)
                self._publish_left()
                logger.warning(f"late_chunk_left_decompressed queue={self._queue} chunk={chunk}: "
                               "compressed first by the next window, which starts no week until it is")
