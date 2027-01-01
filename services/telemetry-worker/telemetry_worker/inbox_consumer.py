"""Single consumer of the durable notification inbox.

One consumer per queue, guaranteed by a session-level Postgres advisory lock held
on a dedicated connection; the other replica waits for it. Each pass claims ready
rows in rounds (round k = the k-th row of each entity, see
NotificationInbox.claim_round) and runs them through the existing processing,
one entity per call (a multi-entity call that fails half-way would re-insert the
rows already written when retried).

Outcomes per row:
- success: deleted, by the sink in the transaction that writes the entity
  (see below), else (nothing written) by the round's `ack`, one call per round;
- TransientProcessingError (database unavailable, handler not ready): `retry`
  with backoff; `claim_round` then holds that entity's later rows back;
- CompressedChunkError (late data in a compressed chunk): with `defer_to`, the row
  moves to that queue (`defer`) and the entity's later rows go on in this same pass;
  without it (the late queue's own consumer), a transient failure like the above;
- any other exception (a bug): `bury` to the dead table, no retry.

A failed row (either kind) also skips that entity's rows in the later rounds of
the same claimed batch: `claim_round` only holds rows back between claims, and a
successor must never be processed before its predecessor's fate is recorded. A
buried row holds nothing back after that: it leaves the inbox, so its successors
are claimed in the next pass (a one-reading gap, visible in the dead table and
recoverable with redrive).

A row whose entity is written leaves the inbox in the transaction of that write
(`InboxAck`, see EventSink.write): a pass stopped after the write and before the
round's `ack`, or cancelled with the insert already run, never writes it again.
The round's `ack` removes the rows that wrote nothing (filtered, duplicate); for
those, delivery is at least once and harmless. `asyncio.CancelledError` always
propagates: a cancelled row is neither retried nor buried, it stays in the inbox
unless its write committed.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set, Tuple

import asyncpg
from prometheus_client import Counter, Gauge

from telemetry_worker.event_sink import CompressedChunkError, InboxAck
from telemetry_worker.inbox import INBOX_DEFERRED, InboxRow, NotificationInbox
from telemetry_worker.notification_handler import TransientProcessingError, process_entities

logger = logging.getLogger(__name__)

LOCK_RETRY_SECONDS = 5.0  # without the lock (or after losing it), try again after this
ERROR_SLEEP_SECONDS = 5.0  # after a failed pass (store unavailable)
LOCK_CHECK_SECONDS = 5.0  # ping the lock connection at most this often
LOCK_PING_TIMEOUT_SECONDS = 5.0
STATS_REFRESH_SECONDS = 15.0  # inbox_depth / inbox_oldest_age_seconds refresh period
STATS_TIMEOUT_SECONDS = 5.0

_LOCK_SQL = "SELECT pg_try_advisory_lock(hashtext('inbox:' || $1::text))"


def _stop_if_cancel_requested(exc: Exception, queue: str) -> None:
    """Raise CancelledError when the running task was asked to stop.

    Every `except Exception` that lets a loop go on calls this first: an error caught while
    a cancellation unwinds can be a cleanup step that failed and took the CancelledError's
    place (a lost connection refusing its rollback or release). Without this the loop would
    log it as a failure and go on, and a shutdown would never end. (The handler around the
    lock connection's release needs none: it only runs inside a `finally`, and the
    exception in flight there goes on after it.)
    """
    task = asyncio.current_task()
    if task is not None and task.cancelling() > 0:
        logger.warning(
            f"inbox_consumer_cancel_cleanup_failed queue={queue} error={exc!r}",
            extra={"queue": queue, "error": repr(exc)},
        )
        raise asyncio.CancelledError() from exc


def _lock_conn_closed(conn: Any) -> bool:
    """asyncpg (0.31 and 0.32 alike) gives a connection the server ended back to its pool by
    itself; the proxy still held then raises InterfaceError on every call. That is closed."""
    try:
        return conn.is_closed()
    except asyncpg.exceptions.InterfaceError:
        return True

CONSUMER_ACTIVE = Gauge(
    "consumer_active",
    "1 while this replica holds the inbox consumer lock for the queue, else 0.",
    ["queue"],
)

INBOX_DEPTH = Gauge(
    "inbox_depth", "Rows in the inbox, backed-off ones included.", ["queue"])
INBOX_OLDEST_AGE = Gauge(
    "inbox_oldest_age_seconds", "Age of the oldest row in the inbox (0 when empty).", ["queue"])

INBOX_STATS_FAILED = Counter(
    "inbox_stats_failed_total", "Failed inbox stats refreshes (gauges are NaN meanwhile).", ["queue"])

# process(entities, tenant_id, fallback_observed_at=..., ack=...): see process_entities.
ProcessFn = Callable[..., Awaitable[None]]


@dataclass(frozen=True)
class _Outcome:
    ok: bool
    transient: bool = False
    deferred: bool = False  # moved to the late queue: neither acked, retried nor buried here
    error: str = ""
    # A compressed chunk met with no late queue to move to: the instant the write used.
    compressed_at: Optional[datetime] = None


_OK = _Outcome(ok=True)


def _fmt(context: Dict[str, Any]) -> str:
    """key=value text: the log format does not render `extra`."""
    return " ".join(f"{k}={v}" for k, v in context.items())


class InboxConsumer:
    def __init__(
        self,
        inbox: NotificationInbox,
        lock_pool: Any,  # asyncpg.Pool; one connection is held for the lock tenure
        process: ProcessFn = process_entities,
        claim_limit: int = 500,
        concurrency: int = 8,  # the sink pool (max 20) also serves /notify
        idle_s: float = 0.5,
        defer_to: Optional[str] = None,  # where late rows go (LATE_QUEUE); None: retried here
    ):
        self._inbox = inbox
        self._defer_to = defer_to
        self._lock_pool = lock_pool
        self._process = process
        self._claim_limit = claim_limit
        self._semaphore = asyncio.Semaphore(concurrency)
        self._idle_s = idle_s
        self._queue: str = inbox.queue
        self._lock_retry_s = LOCK_RETRY_SECONDS
        self._error_sleep_s = ERROR_SLEEP_SECONDS
        self._lock_check_s = LOCK_CHECK_SECONDS
        self._stats_refresh_s = STATS_REFRESH_SECONDS
        self._holds_lock = False
        if defer_to is not None:
            # Exported at 0 from the start: increase() over a series that first appears at 1 is 0,
            # so the first late row after a start would not reach an alert.
            INBOX_DEFERRED.labels(queue=self._queue, to=defer_to)

    @property
    def holds_lock(self) -> bool:
        return self._holds_lock

    def _set_active(self, active: bool) -> None:
        self._holds_lock = active
        CONSUMER_ACTIVE.labels(queue=self._queue).set(1 if active else 0)
        if not active:
            self._clear_stats_gauges()

    def _clear_stats_gauges(self) -> None:
        """Without the lock this replica knows nothing about the queue: no series."""
        for gauge in (INBOX_DEPTH, INBOX_OLDEST_AGE):
            try:
                gauge.remove(self._queue)
            except KeyError:
                pass

    # --- one pass -----------------------------------------------------------------

    async def run_once(self) -> int:
        """Claim ready rows and process them round by round. Returns rows acked.

        A failure of the store itself (claim, ack, retry, bury) propagates and ends
        the pass; unacknowledged rows stay in the inbox and are claimed again.
        """
        rounds = await self._inbox.claim_round(self._claim_limit)
        blocked: Set[Tuple[str, str]] = set()
        acked = 0
        for round_rows in rounds:
            rows = [r for r in round_rows if (r.tenant_id, r.entity_id) not in blocked]
            if not rows:
                continue
            outcomes = await self._process_round(rows)
            failed = [(r, o) for r, o in zip(rows, outcomes) if not o.ok and not o.deferred]
            blocked.update((r.tenant_id, r.entity_id) for r, _ in failed)
            ok_ids = [r.id for r, o in zip(rows, outcomes) if o.ok]
            if ok_ids:
                await self._inbox.ack(ok_ids)
                acked += len(ok_ids)
            # A deferred row's fate is recorded before the entity's next round: it left this
            # queue, so its successors are not held back behind it.
            for r, outcome in zip(rows, outcomes):
                if outcome.deferred:
                    await self._inbox.defer(r, self._defer_to, outcome.error)
            for r, outcome in failed:
                if outcome.transient:
                    await self._inbox.retry(r, outcome.error)
                else:
                    await self._inbox.bury(r, outcome.error)
        return acked

    async def _process_round(self, rows: List[InboxRow]) -> List[_Outcome]:
        # One row per entity in a round: distinct entities, run concurrently. The
        # TaskGroup cancels and awaits every row if the pass is cancelled.
        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(self._row_outcome(r)) for r in rows]
        return [t.result() for t in tasks]

    async def _row_outcome(self, row: InboxRow) -> _Outcome:
        """_process_row that never raises an Exception out of its task.

        A row task that raised would make the TaskGroup cancel this pass's task, and before
        Python 3.13 that request is never withdrawn (`cancelling()` stays 1): the loop would
        take it for a shutdown and stop. An error escaping the row's own handling is not the
        row's fault: retried, bounded by MAX_ATTEMPTS.
        """
        try:
            return await self._process_row(row)
        except Exception as exc:  # CancelledError is not an Exception: it propagates
            logger.exception(
                f"inbox_row_handling_failed queue={self._queue} inbox_row_id={row.id} "
                f"error_type={type(exc).__name__}",
                extra={"queue": self._queue, "inbox_row_id": row.id, "error_type": type(exc).__name__},
            )
            return _Outcome(ok=False, transient=True, error=f"row handling failed: {type(exc).__name__}")

    async def _process_row(self, row: InboxRow) -> _Outcome:
        context = {
            "queue": self._queue,
            "inbox_row_id": row.id,
            "tenant_id": row.tenant_id,
            "entity_id": row.entity_id,
            "entity_type": row.entity_type,
            "attempts": row.attempts,
        }
        async with self._semaphore:
            try:
                # The row's observed_at stands in for an entity without its own instant:
                # reprocessing (backoff, crash before the ack, redrive) keeps the same time.
                await self._process(
                    [row.payload], row.tenant_id, fallback_observed_at=row.observed_at,
                    ack=InboxAck(self._queue, row.id))
            except TransientProcessingError as exc:
                logger.warning(
                    f"inbox_row_transient_failure {_fmt(context)} error={exc}",
                    extra={**context, "error": str(exc)},
                )
                return _Outcome(ok=False, transient=True, error=str(exc))
            except CompressedChunkError as exc:
                chunks = ",".join(exc.chunks) or "?"
                if self._defer_to is None:
                    logger.warning(
                        f"inbox_row_transient_failure {_fmt(context)} error=compressed chunk: {chunks}",
                        extra={**context, "error": f"compressed chunk: {chunks}"},
                    )
                    return _Outcome(ok=False, transient=True, error=f"compressed chunk: {chunks}",
                                    compressed_at=exc.observed_at)
                logger.warning(
                    f"inbox_row_deferred {_fmt(context)} to={self._defer_to} "
                    f"observed_at={row.observed_at.isoformat()} chunks={chunks}",
                    extra={**context, "to": self._defer_to, "chunks": chunks},
                )
                return _Outcome(ok=False, deferred=True, error=f"deferred: compressed chunk {chunks}")
            except Exception as exc:  # CancelledError is not an Exception: it propagates
                logger.error(
                    f"inbox_row_permanent_failure {_fmt(context)} error={exc!r}",
                    extra={**context, "error": repr(exc)},
                    exc_info=True,
                )
                return _Outcome(ok=False, transient=False, error=repr(exc))
        return _OK

    # --- the loop -------------------------------------------------------------------

    async def run(self) -> None:
        """Hold the queue's advisory lock and drain the inbox; runs until cancelled."""
        self._set_active(False)
        try:
            while True:
                try:
                    await self._hold_lock_and_drain()
                except Exception as exc:
                    _stop_if_cancel_requested(exc, self._queue)
                    logger.error(
                        f"inbox_consumer_lock_error queue={self._queue} error={exc!r}",
                        extra={"queue": self._queue, "error": repr(exc)},
                    )
                await asyncio.sleep(self._lock_retry_s)
        finally:
            self._set_active(False)

    async def _hold_lock_and_drain(self) -> None:
        """Returns when the lock is not available or its connection is lost.

        The connection stays checked out for the whole tenure. A tenure always ends
        by terminating the connection: the session ends and the lock with it, and the
        pool slot is freed even when the server dropped the connection unnoticed (a
        plain release of such a connection leaves the slot checked out in asyncpg, and
        the next acquire on the one-connection pool would wait forever). Only a
        healthy connection that did not get the lock goes back to the pool as is.
        """
        conn = await self._lock_pool.acquire()
        healthy = False
        try:
            if not await conn.fetchval(_LOCK_SQL, self._queue):
                healthy = True
                logger.debug(
                    f"inbox_consumer_lock_busy queue={self._queue}", extra={"queue": self._queue})
                return
            self._set_active(True)
            logger.info(
                f"inbox_consumer_lock_acquired queue={self._queue}", extra={"queue": self._queue})
            try:
                await self._drain(conn)
            finally:
                self._set_active(False)
                logger.warning(
                    f"inbox_consumer_lock_released queue={self._queue}", extra={"queue": self._queue})
        finally:
            if not healthy:
                try:
                    conn.terminate()
                except asyncpg.exceptions.InterfaceError as exc:  # the pool took it back already
                    logger.debug(
                        f"inbox_consumer_lock_conn_terminate_skipped queue={self._queue} error={exc!r}",
                        extra={"queue": self._queue, "error": repr(exc)},
                    )
            try:
                await self._lock_pool.release(conn)
            except Exception as exc:  # already detached by terminate(): nothing to give back
                logger.debug(
                    f"inbox_consumer_lock_conn_release_skipped queue={self._queue} error={exc!r}",
                    extra={"queue": self._queue, "error": repr(exc)},
                )

    # asyncio.timeout, not wait_for: on Python 3.11 wait_for can swallow a cancellation that
    # arrives as its inner call finishes, and the loop would then never stop.
    async def _refresh_stats(self) -> None:
        """Set the depth/age gauges; a failure is logged and never ends the loop."""
        try:
            async with asyncio.timeout(STATS_TIMEOUT_SECONDS):
                depth, age = await self._inbox.stats()
        except Exception as exc:  # CancelledError is not an Exception: it propagates
            _stop_if_cancel_requested(exc, self._queue)
            logger.warning(
                f"inbox_stats_failed queue={self._queue} error={exc!r}",
                extra={"queue": self._queue, "error": repr(exc)},
            )
            INBOX_STATS_FAILED.labels(queue=self._queue).inc()
            INBOX_DEPTH.labels(queue=self._queue).set(math.nan)
            INBOX_OLDEST_AGE.labels(queue=self._queue).set(math.nan)
            return
        INBOX_DEPTH.labels(queue=self._queue).set(depth)
        INBOX_OLDEST_AGE.labels(queue=self._queue).set(age)

    async def _drain(self, conn: Any) -> None:
        last_check = float("-inf")
        last_stats = float("-inf")
        while True:
            if time.monotonic() - last_stats >= self._stats_refresh_s:
                last_stats = time.monotonic()
                await self._refresh_stats()
            if time.monotonic() - last_check >= self._lock_check_s:
                if not await self._lock_alive(conn):
                    return
                last_check = time.monotonic()
            try:
                acked = await self.run_once()
            except Exception as exc:
                _stop_if_cancel_requested(exc, self._queue)
                logger.error(
                    f"inbox_consumer_pass_failed queue={self._queue} error={exc!r}",
                    extra={"queue": self._queue, "error": repr(exc)},
                    exc_info=True,
                )
                await asyncio.sleep(self._error_sleep_s)
                last_check = float("-inf")  # the store failed: check the lock before going on
                continue
            if acked == 0:
                await asyncio.sleep(self._idle_s)

    async def _lock_alive(self, conn: Any) -> bool:
        """The session-level lock lives as long as its connection does."""
        if _lock_conn_closed(conn):
            logger.warning(
                f"inbox_consumer_lock_lost queue={self._queue} reason=closed",
                extra={"queue": self._queue, "reason": "closed"},
            )
            return False
        try:
            async with asyncio.timeout(LOCK_PING_TIMEOUT_SECONDS):
                await conn.fetchval("SELECT 1")
        except Exception as exc:
            _stop_if_cancel_requested(exc, self._queue)
            logger.warning(
                f"inbox_consumer_lock_lost queue={self._queue} reason={exc!r}",
                extra={"queue": self._queue, "reason": repr(exc)},
            )
            return False
        return True
