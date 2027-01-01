"""Durable notification inbox (Postgres store).

A delivery buffer, not a time-series store: the receiver inserts one row per
notified entity before answering, a single consumer processes the rows in
per-entity `(observed_at, id)` order and deletes them. After MAX_ATTEMPTS
infrastructure failures a row moves to `notification_inbox_dead`, from where
`redrive` sends it back. Schema: migration 119.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import asyncpg
from prometheus_client import Counter

from telemetry_worker.event_sink import PostgreSQLSink
from telemetry_worker.notification_handler import _date_observed, _extract_observed_at
from telemetry_worker.scenes import is_scene_type

logger = logging.getLogger(__name__)

INBOX_ENQUEUED = Counter(
    "inbox_enqueued_total", "Rows inserted into the inbox.", ["queue"])
INBOX_ENQUEUE_FAILED = Counter(
    "inbox_enqueue_failed_total", "Enqueue calls that raised (receiver answers 503).", ["queue"])
INBOX_ACKED = Counter(
    "inbox_acked_total", "Rows processed and deleted from the inbox.", ["queue"])
INBOX_RETRIED = Counter(
    "inbox_retried_total", "Rows put back with backoff after an infrastructure failure.", ["queue"])
INBOX_DEAD = Counter(
    "inbox_dead_total", "Rows moved to the dead table (12th attempt or permanent failure).", ["queue"])
INBOX_DEFERRED = Counter(
    "inbox_deferred_total",
    "Rows moved to another queue (late data in a compressed chunk, see InboxConsumer defer_to).",
    ["queue", "to"])
INBOX_ENQUEUE_DROPPED = Counter(
    "inbox_enqueue_dropped_total",
    "Notified entities not stored by a successful enqueue (malformed: no string id/type; "
    "unstorable: a value JSON/Postgres cannot hold).",
    ["queue", "reason"])

# Late data in a compressed chunk waits here; the live queue's consumer never decompresses.
LATE_QUEUE = "telemetry_late"

MAX_ATTEMPTS = 12
BACKOFF_CAP_SECONDS = 300
# The receiver shares the sink pool with the consumer: when the pool is exhausted,
# give up after this and answer 503 (Orion retries) instead of hanging.
ENQUEUE_ACQUIRE_TIMEOUT_SECONDS = 5

# A NUL escape in the serialized JSON (jsonb rejects it); an even run of
# backslashes before `u0000` is an escaped literal backslash, not a NUL.
_NUL_ESCAPE = re.compile(r"(?<!\\)(?:\\\\)*\\u0000")

_COLUMNS = (
    "id, queue, tenant_id, entity_id, entity_type, notified_at, received_at, "
    "observed_at, payload, attempts, available_at, last_error"
)


def _is_data_error(exc: BaseException) -> bool:
    """Data-caused failure (bad value), as opposed to connection/infrastructure."""
    if isinstance(exc, asyncpg.DataError):
        return True
    return isinstance(exc, asyncpg.PostgresError) and str(exc.sqlstate or "").startswith("22")


@dataclass(frozen=True)
class InboxRow:
    id: int
    tenant_id: str
    entity_id: str
    entity_type: str
    observed_at: datetime
    payload: dict
    attempts: int


def _has_attribute_observed_at(entity: Dict[str, Any]) -> bool:
    """True when some attribute carries a parseable `observedAt` instant."""
    for attr in entity.values():
        if isinstance(attr, dict) and isinstance(attr.get("observedAt"), str):
            try:
                datetime.fromisoformat(attr["observedAt"].replace("Z", "+00:00"))
                return True
            except ValueError:
                continue
    return False


def observed_at_for(
    entity: Dict[str, Any], notified_at: Optional[datetime], received_at: datetime
) -> datetime:
    """Ordering instant of an entity. Pure; never fails.

    DeviceMeasurement: `dateObserved`. A satellite scene: the notification time, else
    receive time, never an attribute instant (see scenes.py). Otherwise (and as
    fallback): an attribute `observedAt` if one parses, else the notification time,
    else receive time.
    """
    if is_scene_type(entity.get("type")):
        return notified_at if notified_at is not None else received_at
    if entity.get("type") == "DeviceMeasurement":
        found = _date_observed(entity)
        if found is not None:
            return found
    if _has_attribute_observed_at(entity):
        return _extract_observed_at(entity)
    return notified_at if notified_at is not None else received_at


CUTOFFS_SQL = PostgreSQLSink.CUTOFFS_SQL  # one statement for the sink and the queues


def _row(rec: asyncpg.Record) -> InboxRow:
    payload = rec["payload"]
    if isinstance(payload, str):
        payload = json.loads(payload)
    return InboxRow(
        id=rec["id"],
        tenant_id=rec["tenant_id"],
        entity_id=rec["entity_id"],
        entity_type=rec["entity_type"],
        observed_at=rec["observed_at"],
        payload=payload,
        attempts=rec["attempts"],
    )


class NotificationInbox:
    def __init__(self, pool: asyncpg.Pool, queue: str = "telemetry"):
        self._pool = pool
        self._queue = queue
        # Exported at 0 from the start: increase() over a series that first appears at 1
        # is 0, so the first dead row after a start would not reach the dead-letter alert.
        INBOX_DEAD.labels(queue=queue)

    @property
    def queue(self) -> str:
        return self._queue

    async def enqueue(
        self, tenant_id: str, entities: List[Dict[str, Any]], notified_at: Optional[datetime]
    ) -> int:
        """Insert one row per entity (see `_enqueue`); counts rows stored, drops and failures.

        Drops are counted only when the enqueue succeeds: after a failure (503) Orion
        redelivers, and the drop is counted on the attempt that stores the rest.
        """
        drops: List[str] = []
        try:
            stored = await self._enqueue(tenant_id, entities, notified_at, drops)
        except Exception:
            INBOX_ENQUEUE_FAILED.labels(queue=self._queue).inc()
            raise
        if stored:
            INBOX_ENQUEUED.labels(queue=self._queue).inc(stored)
        for reason in drops:
            INBOX_ENQUEUE_DROPPED.labels(queue=self._queue, reason=reason).inc()
        return stored

    def _log_drop(self, reason: str, tenant_id: str, entity_id: Any, error: str = "") -> None:
        """Details in the message text: the log format does not render `extra`."""
        suffix = f" error={error}" if error else ""
        logger.warning(
            f"inbox_enqueue_dropped_{reason} tenant_id={tenant_id} queue={self._queue} "
            f"entity_id={entity_id!r} reason={reason}{suffix}",
            extra={"tenant_id": tenant_id, "queue": self._queue, "entity_id": entity_id,
                   "reason": reason, **({"error": error} if error else {})},
        )

    async def _enqueue(
        self,
        tenant_id: str,
        entities: List[Dict[str, Any]],
        notified_at: Optional[datetime],
        drops: List[str],
    ) -> int:
        """Insert one row per entity in one transaction; raises on DB failure.

        Entities without a string id/type can never be processed: logged, dropped (the
        reason appended to `drops`). The connection is acquired with a timeout
        (ENQUEUE_ACQUIRE_TIMEOUT_SECONDS); a timeout raises.
        """
        received_at = datetime.now(timezone.utc)
        ids: List[str] = []
        types: List[str] = []
        observed: List[datetime] = []
        payloads: List[str] = []
        for entity in entities:
            eid = entity.get("id") if isinstance(entity, dict) else None
            etype = entity.get("type") if isinstance(entity, dict) else None
            if not isinstance(eid, str) or not eid or not isinstance(etype, str) or not etype:
                self._log_drop("malformed", tenant_id, eid)
                drops.append("malformed")
                continue
            try:
                text = json.dumps(entity, allow_nan=False)
            except (ValueError, TypeError):
                text = None
            if text is None or _NUL_ESCAPE.search(text):
                self._log_drop("unstorable", tenant_id, eid)
                drops.append("unstorable")
                continue
            ids.append(eid)
            types.append(etype)
            observed.append(observed_at_for(entity, notified_at, received_at))
            payloads.append(text)
        if not ids:
            return 0
        async with self._pool.acquire(timeout=ENQUEUE_ACQUIRE_TIMEOUT_SECONDS) as conn:
            try:
                async with conn.transaction():
                    return await self._insert(
                        conn, tenant_id, notified_at, received_at, ids, types, observed, payloads)
            except Exception as exc:
                if not _is_data_error(exc):
                    raise
                logger.warning(
                    "inbox_enqueue_batch_data_error_isolating",
                    extra={"tenant_id": tenant_id, "queue": self._queue, "error": repr(exc)},
                )
            # Safety net: a value Postgres cannot store (e.g. a lone surrogate) must
            # not fail the other entities. Retry one by one, a savepoint each.
            stored = 0
            async with conn.transaction():
                for i, eid in enumerate(ids):
                    try:
                        async with conn.transaction():
                            stored += await self._insert(
                                conn, tenant_id, notified_at, received_at,
                                ids[i:i + 1], types[i:i + 1], observed[i:i + 1], payloads[i:i + 1])
                    except Exception as exc:
                        if not _is_data_error(exc):
                            raise
                        self._log_drop("unstorable", tenant_id, eid, repr(exc))
                        drops.append("unstorable")
            return stored

    async def _insert(self, conn, tenant_id, notified_at, received_at, ids, types, observed, payloads) -> int:
        status = await conn.execute(
            """
            INSERT INTO notification_inbox
                (queue, tenant_id, entity_id, entity_type, notified_at,
                 received_at, observed_at, payload)
            SELECT $1, $2, u.entity_id, u.entity_type, $3, $4, u.observed_at, u.payload::jsonb
            FROM unnest($5::text[], $6::text[], $7::timestamptz[], $8::text[])
                AS u(entity_id, entity_type, observed_at, payload)
            """,
            self._queue, tenant_id, notified_at, received_at, ids, types, observed, payloads,
        )
        return int(status.split()[-1])

    async def claim_round(self, limit: int) -> List[List[InboxRow]]:
        """Ready rows as rounds: round k = the k-th row of each entity.

        A row is excluded while an older row of its entity (by observed_at, id)
        is not ready (backing off). Takes the first `limit` by (observed_at, id),
        so a cut never skips an entity's earlier row. Does not lock: a single
        consumer is guaranteed by an advisory lock outside this class.
        """
        records = await self._pool.fetch(
            """
            SELECT s.*, row_number() OVER (
                       PARTITION BY s.tenant_id, s.entity_id ORDER BY s.observed_at, s.id) AS rn
            FROM (
                SELECT i.id, i.tenant_id, i.entity_id, i.entity_type, i.observed_at,
                       i.payload, i.attempts
                FROM notification_inbox i
                WHERE i.queue = $1 AND i.available_at <= now()
                  AND NOT EXISTS (
                      SELECT 1 FROM notification_inbox o
                      WHERE o.queue = i.queue AND o.tenant_id = i.tenant_id
                        AND o.entity_id = i.entity_id
                        AND (o.observed_at, o.id) < (i.observed_at, i.id)
                        AND o.available_at > now())
                ORDER BY i.observed_at, i.id
                LIMIT $2
            ) s
            ORDER BY rn, s.observed_at, s.id
            """,
            self._queue, limit,
        )
        rounds: List[List[InboxRow]] = []
        for rec in records:
            while len(rounds) < rec["rn"]:
                rounds.append([])
            rounds[rec["rn"] - 1].append(_row(rec))
        return rounds

    async def ack(self, ids: List[int]) -> None:
        if not ids:
            return
        await self._pool.execute(
            "DELETE FROM notification_inbox WHERE queue = $1 AND id = ANY($2::bigint[])",
            self._queue, ids,
        )
        INBOX_ACKED.labels(queue=self._queue).inc(len(ids))

    async def retry(self, row: InboxRow, error: str) -> None:
        """attempts+1 and back off `min(2^attempts, 300)` s; at MAX_ATTEMPTS bury."""
        buried = False
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                attempts = await conn.fetchval(
                    "UPDATE notification_inbox SET attempts = attempts + 1, last_error = $3 "
                    "WHERE queue = $1 AND id = $2 RETURNING attempts",
                    self._queue, row.id, error,
                )
                if attempts is None:
                    return
                if attempts >= MAX_ATTEMPTS:
                    await self._bury(conn, row.id, error)
                    buried = True
                else:
                    delay = min(2 ** attempts, BACKOFF_CAP_SECONDS)
                    await conn.execute(
                        "UPDATE notification_inbox SET available_at = now() + make_interval(secs => $2) "
                        "WHERE id = $1",
                        row.id, float(delay),
                    )
        # Counted after the transaction commits; a buried row is dead, not retried.
        (INBOX_DEAD if buried else INBOX_RETRIED).labels(queue=self._queue).inc()

    async def defer(self, row: InboxRow, to_queue: str, reason: str) -> bool:
        """Move the row to `to_queue` as a fresh row: attempts 0, ready now, `reason` as last_error.

        Its id, payload and instants are kept, so that queue's consumer processes it like any row
        of its own, in its entity's (observed_at, id) order. False (nothing counted) when the row
        is no longer in this queue: already written, moved or buried.
        """
        status = await self._pool.execute(
            "UPDATE notification_inbox SET queue = $3, attempts = 0, available_at = now(), last_error = $4 "
            "WHERE queue = $1 AND id = $2",
            self._queue, row.id, to_queue, reason,
        )
        moved = status == "UPDATE 1"
        if moved:
            INBOX_DEFERRED.labels(queue=self._queue, to=to_queue).inc()
        return moved

    async def _bury(self, conn: asyncpg.Connection, row_id: int, error: str) -> bool:
        """Move the row to the dead table; False when it is no longer in the inbox."""
        status = await conn.execute(
            f"""
            WITH moved AS (
                DELETE FROM notification_inbox WHERE queue = $1 AND id = $2 RETURNING {_COLUMNS}
            )
            INSERT INTO notification_inbox_dead ({_COLUMNS})
            SELECT id, queue, tenant_id, entity_id, entity_type, notified_at, received_at,
                   observed_at, payload, attempts, available_at, $3 FROM moved
            """,
            self._queue, row_id, error,
        )
        return status != "INSERT 0 0"

    async def bury(self, row: InboxRow, error: str) -> None:
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                moved = await self._bury(conn, row.id, error)
        # A row whose write already committed left the inbox with it (EventSink.write):
        # an error after that commit buries nothing, and nothing is counted.
        if moved:
            INBOX_DEAD.labels(queue=self._queue).inc()

    async def redrive(self, since: Optional[datetime], entity_id: Optional[str]) -> int:
        """Move dead rows (optionally died since / of one entity) back, attempts 0.

        Never a row refused by its tenant's telemetry cutoff (event_sink.BEFORE_CUTOFF): its
        reading was erased on purpose and the row keeps nothing of it.
        """
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                rows = await conn.fetch(
                    f"""
                    WITH moved AS (
                        DELETE FROM notification_inbox_dead
                        WHERE queue = $1
                          AND ($2::timestamptz IS NULL OR died_at >= $2)
                          AND ($3::text IS NULL OR entity_id = $3)
                          AND last_error IS DISTINCT FROM 'before_tenant_cutoff'
                        RETURNING {_COLUMNS}
                    )
                    INSERT INTO notification_inbox ({_COLUMNS})
                    SELECT id, queue, tenant_id, entity_id, entity_type, notified_at, received_at,
                           observed_at, payload, 0, now(), last_error FROM moved
                    RETURNING id
                    """,
                    self._queue, since, entity_id,
                )
        return len(rows)

    # --- the late queue's consumer (one week at a time, see late_consumer) -------------

    async def cutoffs_for(self, tenants: List[str]) -> Dict[str, datetime]:
        """The in-force telemetry cutoff of each tenant that has one, keyed by the tenant as given."""
        if not tenants:
            return {}
        rows = await self._pool.fetch(CUTOFFS_SQL, sorted(set(tenants)))
        return {r["tenant_id"]: r["cutoff"] for r in rows}

    async def first_ready_observed_at(self) -> Optional[datetime]:
        """Instant of the ready row waiting longest (then the oldest reading); None if none.

        A week that failed waits for the next window (postpone_week), so the weeks that were
        ready before it come first: weeks take turns and none holds the others back.
        """
        return await self._pool.fetchval(
            "SELECT observed_at FROM notification_inbox WHERE queue = $1 AND available_at <= now() "
            "ORDER BY available_at, observed_at, id LIMIT 1",
            self._queue,
        )

    async def ready_between(self, start: datetime, end: datetime, limit: int) -> List[InboxRow]:
        """Ready rows observed in [start, end), by entity and then instant (writing order)."""
        records = await self._pool.fetch(
            "SELECT id, tenant_id, entity_id, entity_type, observed_at, payload, attempts "
            "FROM notification_inbox WHERE queue = $1 AND available_at <= now() "
            "AND observed_at >= $2 AND observed_at < $3 "
            "ORDER BY tenant_id, entity_id, observed_at, id LIMIT $4",
            self._queue, start, end, limit,
        )
        return [_row(rec) for rec in records]

    async def postpone_week(
        self, rows: List[InboxRow], until: datetime, reason: str, max_attempts: int, count: bool = True
    ) -> Tuple[int, int]:
        """One failed window for each row: attempts+1, wait until `until`, keep the reason.

        Rows that reach `max_attempts` go to the dead table with `late: <reason>`. A row never
        tried is never counted, so it never dies. With `count=False` (the untried rest of a window
        that made progress) the rows only wait: no attempt, none buried. Returns (postponed,
        buried); rows no longer in the queue count for neither.
        """
        if not rows:
            return 0, 0
        buried = 0
        step = 1 if count else 0
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                counted = await conn.fetch(
                    "UPDATE notification_inbox SET attempts = attempts + $5, available_at = $3, last_error = $4 "
                    "WHERE queue = $1 AND id = ANY($2::bigint[]) RETURNING id, attempts",
                    self._queue, [r.id for r in rows], until, reason, step,
                )
                for rec in counted:
                    if count and rec["attempts"] >= max_attempts and await self._bury(conn, rec["id"], f"late: {reason}"):
                        buried += 1
        postponed = len(counted) - buried
        if postponed:
            INBOX_RETRIED.labels(queue=self._queue).inc(postponed)
        if buried:
            INBOX_DEAD.labels(queue=self._queue).inc(buried)
        return postponed, buried

    POSTPONE_BETWEEN_TIMEOUT_SECONDS = 30

    async def postpone_between(self, start: datetime, end: datetime, until: datetime, reason: str) -> int:
        """Every READY row observed in [start, end) waits until `until`, no attempt counted: a week
        that failed, or made no progress, gives its turn to the others also for the rows past the
        read limit. One statement with its own time cap: cut, it changes nothing (no week left half
        postponed); it touches only this queue's rows, never the live queue's."""
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(f"SET LOCAL statement_timeout = '{self.POSTPONE_BETWEEN_TIMEOUT_SECONDS}s'")
                status = await conn.execute(
                    "UPDATE notification_inbox SET available_at = $4, last_error = $5 "
                    "WHERE queue = $1 AND available_at <= now() AND observed_at >= $2 AND observed_at < $3",
                    self._queue, start, end, until, reason,
                    timeout=self.POSTPONE_BETWEEN_TIMEOUT_SECONDS + 5,
                )
        return int(status.split()[-1])

    async def rekey(self, row: InboxRow, observed_at: datetime, until: datetime, reason: str) -> bool:
        """Move a row to the instant its write used (another week than its column): it waits until
        `until` and counts NO attempt, since it was never tried in its own week. False when the row
        is no longer in the queue."""
        status = await self._pool.execute(
            "UPDATE notification_inbox SET observed_at = $3, available_at = $4, last_error = $5 "
            "WHERE queue = $1 AND id = $2",
            self._queue, row.id, observed_at, until, reason,
        )
        return status != "UPDATE 0"

    async def stats(self) -> Tuple[int, float]:
        """(depth, age in seconds of the oldest row) over ALL rows of the queue, backed-off ones included; (0, 0.0) if empty."""
        rec = await self._pool.fetchrow(
            "SELECT count(*) AS depth, "
            "COALESCE(EXTRACT(EPOCH FROM now() - min(received_at)), 0)::float8 AS age "
            "FROM notification_inbox WHERE queue = $1",
            self._queue,
        )
        return int(rec["depth"]), float(rec["age"])
