"""
EventSink abstraction for telemetry persistence.

Current implementation: PostgreSQL/TimescaleDB via asyncpg connection pool.
Future: swap in KafkaSink when scale demands it (>2000 devices).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import asyncpg
from prometheus_client import Counter

from .log_throttle import ThrottledWarnings

logger = logging.getLogger(__name__)

# Startup: limit of one connection attempt (a frozen server accepts and never answers),
# pause between attempts, and how often a long wait is repeated in the log.
CONNECT_TIMEOUT_SECONDS = 10
CONNECT_RETRY_SECONDS = 3
WAIT_LOG_SECONDS = 30

# Poison telemetry records isolated into telemetry_events_dlq instead of
# failing the whole batch (see write_batch()). Labelled by tenant/entity_type
# so a spike in one tenant/device-type is visible without reading logs.
TELEMETRY_DLQ_TOTAL = Counter(
    "telemetry_dlq_total",
    "Total telemetry records dead-lettered after failing individual insert",
    ["tenant_id", "entity_type"],
)

# Readings not written because their tenant's telemetry was erased up to a later instant
# (telemetry_tenant_cutoffs, migration 135). `path`: inbox (the row went to the dead table as
# BEFORE_CUTOFF) or direct (a write without an inbox row: nothing else records it).
TELEMETRY_BEFORE_CUTOFF = Counter(
    "telemetry_before_cutoff_total",
    "Readings refused because they are older than their tenant's telemetry cutoff",
    ["path"],
)
for _path in ("inbox", "direct"):
    TELEMETRY_BEFORE_CUTOFF.labels(path=_path)

# last_error of an inbox row refused by its tenant's cutoff; redrive never sends these back.
BEFORE_CUTOFF = "before_tenant_cutoff"
# A burst of late readings is one WARNING per entity and window, not one per reading: the project's
# throttle (summary of what it held back, bounded keys, eviction reported); the counter stays exact.
REFUSAL_WINDOW_S = 60.0
_refusal_warnings = ThrottledWarnings(logger, window_s=REFUSAL_WINDOW_S)

# InterfaceError subclasses that report bad input or a client/server capability, not a
# lost connection: they keep the per-record dead-letter path. ValueError covers the
# InterfaceError-based DataError of asyncpg.exceptions._base (shadowed by the public,
# PostgresError-based asyncpg.DataError, which is a data error anyway).
_INTERFACE_NON_CONNECTION_ERRORS = (
    ValueError,
    asyncpg.exceptions.ClientConfigurationError,
    asyncpg.exceptions.UnsupportedClientFeatureError,
    asyncpg.exceptions.UnsupportedServerFeatureError,
)


# Server states that refuse or end the connection without saying anything about the
# record: starting up / in recovery (57P03), out of connection slots (53300), shut down
# by an administrator (57P01) or after a crash of another backend (57P02).
_SERVER_STATE_ERRORS = (
    asyncpg.exceptions.CannotConnectNowError,
    asyncpg.exceptions.TooManyConnectionsError,
    asyncpg.exceptions.AdminShutdownError,
    asyncpg.exceptions.CrashShutdownError,
)


class SinkNotStartedError(RuntimeError):
    """The sink's pool does not exist yet (or any more): nothing can be written now."""


class WriteConnectionLostError(ConnectionError):
    """The write's connection ended under it. asyncpg can report that as a protocol error
    (InternalClientError, "cannot switch to state ...") when the server's goodbye arrives
    between two statements; the connection is closed by then. A connection error: retried."""


class TransientWriteError(Exception):
    """The database cannot take this write right now; the record itself is fine. Like a
    connection error it propagates out of write() (is_connection_error) and the caller
    retries it later; it is never dead-lettered."""


class _CompressedChunkInTransaction(TransientWriteError):
    """A write inside the ack transaction met a compressed chunk. The transaction rolls back
    and write() reports it as CompressedChunkError (see write)."""


class CompressedChunkError(Exception):
    """A write with an inbox ack met a compressed chunk: late data. Nothing was written and the
    inbox row is untouched (the ack transaction rolled back). Not a connection error and not a
    record error: never retried as one, never dead-lettered. The inbox consumer moves the row to
    the late queue (InboxConsumer `defer_to`), or retries it when it has none.

    `chunks` names the compressed chunks covering the event's instant (empty when the catalogue
    lists none any more); `observed_at` is that instant, the one the write used."""

    def __init__(self, message: str, chunks: Tuple[str, ...], observed_at: Optional[datetime] = None):
        super().__init__(message)
        self.chunks = chunks
        self.observed_at = observed_at


# What TimescaleDB 2.10.2 answers to an insert into a compressed chunk (measured): SQLSTATE 0A000 with
# one of these messages, the first from the insert into telemetry_events (it has a primary key), the
# second from the measurements trigger's ON CONFLICT insert. Only these mean late data: any other
# 0A000 is a record the database refuses (dead-lettered), never parked in the late queue or a reason
# to decompress. Matched by their start, so a longer wording of the same error still counts.
_COMPRESSED_CHUNK_MESSAGES = (
    "insert into a compressed chunk that has primary or unique constraint is not supported",
    "insert with ON CONFLICT clause is not supported on compressed chunks",
)


def _is_compressed_chunk_insert(err: BaseException) -> bool:
    # asyncpg raises SQLSTATE 0A000 (and only it) as FeatureNotSupportedError: the class is the check.
    return isinstance(err, asyncpg.exceptions.FeatureNotSupportedError) and str(err).startswith(
        _COMPRESSED_CHUNK_MESSAGES
    )


def _connection_closed(conn: Any) -> bool:
    try:
        return conn.is_closed()
    except asyncpg.exceptions.InterfaceError:  # the pool took a connection the server ended back
        return True


def is_connection_error(err: BaseException) -> bool:
    """True when `err` means the database cannot take writes now, not that the record is bad.

    These propagate out of write()/write_batch() instead of being dead-lettered: a
    dead connection says nothing about the record, and dead-lettering on it would
    drop the record silently. The caller retries.
    ASSUMPTION: an InterfaceError counts unless it is one of the bad-input/capability
    subclasses above (precaution; asyncpg raises plain InterfaceError for a closed
    connection).
    """
    if isinstance(err, asyncpg.exceptions.InterfaceError):
        return not isinstance(err, _INTERFACE_NON_CONNECTION_ERRORS)
    return isinstance(
        err,
        (
            asyncpg.PostgresConnectionError,
            OSError,
            asyncio.TimeoutError,
            SinkNotStartedError,
            TransientWriteError,
            *_SERVER_STATE_ERRORS,
        ),
    )


class TelemetryEvent:
    """Single telemetry event ready for persistence."""

    __slots__ = (
        "tenant_id",
        "observed_at",
        "device_id",
        "entity_id",
        "entity_type",
        "payload",
        "quality_flag",  # NEW
    )

    def __init__(
        self,
        tenant_id: Optional[str],
        observed_at: datetime,
        device_id: str,
        entity_id: str,
        entity_type: str,
        payload: Dict[str, Any],
        quality_flag: Optional[str] = None,  # NEW
    ):
        self.tenant_id = tenant_id
        self.observed_at = observed_at
        self.device_id = device_id
        self.entity_id = entity_id
        self.entity_type = entity_type
        self.payload = payload
        self.quality_flag = quality_flag  # NEW

    def as_tuple(self) -> tuple:
        """Return values as a tuple for batch insertion."""
        return (
            self.tenant_id,
            self.observed_at,
            self.device_id,
            self.entity_id,
            self.entity_type,
            json.dumps(self.payload),
            self.quality_flag,  # NEW
        )


@dataclass(frozen=True)
class InboxAck:
    """The inbox row an event comes from: its removal commits with the event (see write)."""

    queue: str
    row_id: int


def _savepoint(conn: asyncpg.Connection, active: bool):
    """A savepoint inside an open transaction (a failed statement leaves it usable); else nothing."""
    return conn.transaction() if active else contextlib.nullcontext()


class EventSink(ABC):
    """Abstract interface for telemetry event persistence."""

    @abstractmethod
    async def start(self) -> None:
        """Initialize resources (connection pools, etc.)."""

    @abstractmethod
    async def stop(self) -> None:
        """Release resources."""

    @abstractmethod
    async def write(self, event: TelemetryEvent, ack: Optional[InboxAck] = None) -> bool:
        """Persist a single event. True only when it was inserted now.

        With `ack`, the event (inserted or dead-lettered) and the removal of that inbox row
        commit together; a row no longer in the inbox writes nothing (False).
        """

    @abstractmethod
    async def write_batch(self, events: List[TelemetryEvent]) -> List[TelemetryEvent]:
        """Persist a batch of events. Returns the events actually inserted (not dead-lettered)."""


class PostgreSQLSink(EventSink):
    """
    Async PostgreSQL/TimescaleDB sink using asyncpg connection pool.

    - Pool: 5-20 connections (configurable)
    - Batch: uses copy_records_to_table for high throughput
    - Single events: prepared statement for low latency
    """

    INSERT_SQL = """
        INSERT INTO telemetry_events (
            tenant_id, observed_at, device_id,
            entity_id, entity_type, payload,
            quality_flag
        )
        VALUES ($1, $2, $3, $4, $5, $6::jsonb, $7)
    """

    # Dead-letter queue for records that fail their individual insert during
    # the write_batch() COPY fallback. Same column shape as INSERT_SQL plus
    # error_message. See migration 098_telemetry_events_dlq.sql.
    INSERT_DLQ_SQL = """
        INSERT INTO telemetry_events_dlq (
            tenant_id, observed_at, device_id,
            entity_id, entity_type, payload,
            quality_flag, error_message
        )
        VALUES ($1, $2, $3, $4, $5, $6::jsonb, $7, $8)
    """

    # Compressed chunks that cover an instant (for late data, see _insert_one): the
    # event's own chunk and the one of telemetry_measurements, which the AFTER INSERT
    # trigger fills with an ON CONFLICT insert (also unsupported on compressed chunks).
    CHUNKS_AT_SQL = """
        SELECT format('%I.%I', chunk_schema, chunk_name) AS chunk
        FROM timescaledb_information.chunks
        WHERE hypertable_name IN ('telemetry_events', 'telemetry_measurements')
          AND is_compressed
          AND range_start <= $1 AND range_end > $1
        ORDER BY hypertable_name
    """
    DECOMPRESS_SQL = "SELECT decompress_chunk($1::regclass, if_compressed => true)"

    # The inbox row of the event being written (write with `ack`), in the same transaction.
    TAKE_INBOX_ROW_SQL = "DELETE FROM notification_inbox WHERE queue = $1 AND id = $2"

    # A tenant's telemetry erased up to an instant (migration 135): no reading observed before it
    # is written again, on any path. Read on the write's connection right before it (inside the
    # transaction that takes an inbox row), never cached. A cutoff set while a write is in flight
    # does not stop that write: after setting one, recount what is older before calling it erased.
    CUTOFF_TABLE = "public.telemetry_tenant_cutoffs"
    CUTOFF_KEY_FUNCTION = "public.telemetry_tenant_key(text)"
    # The reading's tenant in any form (case, '_' or '-') meets its cutoff: one key function, in SQL.
    CUTOFF_SQL = ("SELECT cutoff FROM telemetry_tenant_cutoffs "
                  "WHERE tenant_id = telemetry_tenant_key($1) AND retired_at IS NULL")
    CUTOFFS_SQL = ("SELECT t AS tenant_id, c.cutoff FROM unnest($1::text[]) AS t "
                   "JOIN telemetry_tenant_cutoffs c ON c.tenant_id = telemetry_tenant_key(t) "
                   "AND c.retired_at IS NULL")
    # The inbox row of a refused reading goes to the dead table with its payload emptied: nothing
    # of the erased reading is kept, only which entity sent one and for when.
    BURY_BEFORE_CUTOFF_SQL = f"""
        WITH moved AS (
            DELETE FROM notification_inbox WHERE queue = $1 AND id = $2
            RETURNING id, queue, tenant_id, entity_id, entity_type, notified_at, received_at,
                      observed_at, attempts, available_at
        )
        INSERT INTO notification_inbox_dead (id, queue, tenant_id, entity_id, entity_type, notified_at,
                                             received_at, observed_at, payload, attempts, available_at,
                                             last_error)
        SELECT id, queue, tenant_id, entity_id, entity_type, notified_at, received_at, $3,
               '{{}}'::jsonb, attempts, available_at, '{BEFORE_CUTOFF}'
        FROM moved
    """

    COLUMNS = [
        "tenant_id",
        "observed_at",
        "device_id",
        "entity_id",
        "entity_type",
        "payload",
        "quality_flag",
    ]

    def __init__(
        self,
        dsn: str,
        max_pool: int = 20,
    ):
        self._dsn = dsn
        self._max_pool = max_pool
        self._pool: Optional[asyncpg.Pool] = None

    async def start(self) -> None:
        """Create the connection pool, waiting for the database while it is not there yet.

        After a restart of the server PostgreSQL may come up minutes after this service.
        Exiting would leave the retry to the orchestrator, whose pause between restarts
        doubles up to 5 minutes, and the broker does not repeat the notifications it could
        not deliver meanwhile. Only is_connection_error() waits: a wrong password or an
        unknown database is raised at once, and so is a plain InterfaceError, which while
        connecting comes from the authentication exchange (an unsupported method, a
        server signature that does not verify). An unknown host name waits (after a
        restart the DNS may also be missing), and so do a TLS fault and a refused TLS
        upgrade (asyncpg raises the same plain ConnectionError for a dropped handshake):
        they show in the log every WAIT_LOG_SECONDS and the service is never ready.
        """
        started = time.monotonic()
        logged_at: Optional[float] = None
        attempts = 1
        while True:
            try:
                self._pool = await self._open_pool()
                break
            except Exception as err:
                if not is_connection_error(err) or type(err) is asyncpg.exceptions.InterfaceError:
                    raise
                now = time.monotonic()
                if logged_at is None or now - logged_at >= WAIT_LOG_SECONDS:
                    logged_at = now
                    logger.warning(
                        f"postgres_not_ready attempts={attempts} waited_s={now - started:.0f} "
                        f"retry_s={CONNECT_RETRY_SECONDS} error={type(err).__name__}: {err}"
                    )
            await asyncio.sleep(CONNECT_RETRY_SECONDS)
            attempts += 1
        logger.info(
            f"postgres_ready attempts={attempts} waited_s={time.monotonic() - started:.0f} "
            f"pool_max={self._max_pool}"
        )

    async def require_cutoffs(self) -> None:
        """Raise unless the telemetry cutoffs table exists (migration 135); called at startup.

        Without it every write would fail on the cutoff lookup, and a worker that wrote without the
        check could write an erased reading again: the worker does not start.
        """
        if await self._pool.fetchval("SELECT to_regclass($1)", self.CUTOFF_TABLE) is None:
            raise RuntimeError(f"{self.CUTOFF_TABLE} does not exist: apply migration 135 first")
        # Every lookup goes through the tenant key: without it every write would fail.
        if await self._pool.fetchval("SELECT to_regprocedure($1)", self.CUTOFF_KEY_FUNCTION) is None:
            raise RuntimeError(f"{self.CUTOFF_KEY_FUNCTION} does not exist: apply migration 135 first")
        # Row security hiding the cutoffs from this role would read as "no cutoff" and write.
        if await self._pool.fetchval("SELECT row_security_active($1)", self.CUTOFF_TABLE):
            raise RuntimeError(f"row security hides {self.CUTOFF_TABLE} from this role: it must own the table")

    async def _open_pool(self) -> asyncpg.Pool:
        pool = asyncpg.create_pool(
            dsn=self._dsn,
            # One connection tells whether the database answers; the rest open on demand.
            # With more, asyncpg opens the others at once and, when one fails, leaves open
            # the ones still on their way: each retry would take more slots of the server.
            min_size=1,
            max_size=self._max_pool,
            timeout=CONNECT_TIMEOUT_SECONDS,
            command_timeout=30,
        )
        try:
            return await pool
        except BaseException:
            pool.terminate()
            raise

    async def stop(self) -> None:
        """Close the connection pool."""
        if self._pool:
            await self._pool.close()
            logger.info("PostgreSQLSink pool closed")

    async def write(self, event: TelemetryEvent, ack: Optional[InboxAck] = None) -> bool:
        """Persist a single event; a record that cannot be stored is dead-lettered.

        Returns True when the event was inserted, False when it was dead-lettered.
        Connection failures (is_connection_error) propagate as-is, never dead-lettered.
        A failed dead-letter insert propagates too (see _dead_letter).

        With `ack` (the inbox consumer), the event and the removal of its inbox row commit
        in one transaction: a pass stopped before its round's ack, or cancelled with the
        insert already run on the server, leaves both or neither, so the next pass never
        writes the reading again. A row no longer in the inbox (already applied) writes
        nothing and returns False. Any error rolls both back: the row stays in the inbox.
        An error that left the connection closed is raised as WriteConnectionLostError.

        Late data in a compressed chunk, with `ack`: the transaction rolls back (the row stays,
        nothing is written) and CompressedChunkError names the chunks; the sink never
        decompresses for the inbox consumer. A decompression cut by the pool's 30 s
        command_timeout leaves the chunk's whole heap as dead tuples, which autovacuum never
        reclaims (TimescaleDB turns it off on compressed chunks), and each attempt holds the
        entity's live readings back and locks the chunk's week. The consumer moves the row to
        the late queue, whose own consumer decompresses in a window.
        """
        if not self._pool:
            raise SinkNotStartedError("PostgreSQLSink not started")

        record = event.as_tuple()
        async with self._pool.acquire() as conn:
            if ack is None:
                if await self._before_cutoff(conn, event):
                    self._refused(event, "direct")
                    return False
                return await self._store(conn, record, event, in_transaction=False)
            try:
                try:
                    return await self._write_with_ack(conn, record, event, ack)
                except _CompressedChunkInTransaction as err:
                    # Rolled back: the row is still in the inbox and nothing is written.
                    chunks = tuple(r["chunk"] for r in await conn.fetch(self.CHUNKS_AT_SQL, event.observed_at))
                    raise CompressedChunkError(str(err), chunks, observed_at=event.observed_at) from err
            except CompressedChunkError:
                raise
            except Exception as exc:
                if not is_connection_error(exc) and _connection_closed(conn):
                    raise WriteConnectionLostError(
                        f"connection lost during the write: {exc!r}") from exc
                raise

    async def _write_with_ack(
        self, conn: asyncpg.Connection, record: tuple, event: TelemetryEvent, ack: InboxAck
    ) -> bool:
        """write() with `ack`: take the inbox row and store the event in one transaction.

        A reading older than its tenant's cutoff is not stored: its row goes to the dead table
        (BURY_BEFORE_CUTOFF_SQL) in the same transaction.
        """
        async with conn.transaction():
            if await self._before_cutoff(conn, event):
                moved = await conn.execute(self.BURY_BEFORE_CUTOFF_SQL, ack.queue, ack.row_id, event.observed_at)
                if moved == "INSERT 0 1":
                    self._refused(event, "inbox", ack)
                return False
            taken = await conn.execute(self.TAKE_INBOX_ROW_SQL, ack.queue, ack.row_id)
            if taken != "DELETE 1":
                logger.warning(
                    f"inbox_row_already_applied queue={ack.queue} inbox_row_id={ack.row_id} "
                    f"tenant_id={event.tenant_id} entity_id={event.entity_id}"
                )
                return False
            return await self._store(conn, record, event, in_transaction=True)

    async def _before_cutoff(self, conn: asyncpg.Connection, event: TelemetryEvent) -> bool:
        """True when the event is older than its tenant's telemetry cutoff."""
        if not event.tenant_id:
            return False
        cutoff = await conn.fetchval(self.CUTOFF_SQL, event.tenant_id)
        return cutoff is not None and event.observed_at < cutoff

    @staticmethod
    def _refused(event: TelemetryEvent, path: str, ack: Optional[InboxAck] = None) -> None:
        TELEMETRY_BEFORE_CUTOFF.labels(path=path).inc()
        row = f" queue={ack.queue} inbox_row_id={ack.row_id}" if ack else ""
        _refusal_warnings.warning(
            (event.tenant_id, event.entity_id),
            "telemetry_before_cutoff path=%s%s tenant_id=%s entity_id=%s observed_at=%s",
            path, row, event.tenant_id, event.entity_id, event.observed_at.isoformat(),
        )

    async def _store(
        self, conn: asyncpg.Connection, record: tuple, event: TelemetryEvent, in_transaction: bool
    ) -> bool:
        """Insert one record, or dead-letter it when it cannot be stored. True when inserted."""
        try:
            async with _savepoint(conn, in_transaction):
                await self._insert_one(conn, record, event, in_transaction)
        except Exception as insert_err:
            if is_connection_error(insert_err):
                raise
            logger.warning(
                "Telemetry record not stored (entity_id=%s, device_id=%s, tenant_id=%s): %s - dead-lettering",
                event.entity_id, event.device_id, event.tenant_id, insert_err,
            )
            await self._dead_letter(conn, record, str(insert_err), event)
            return False
        return True

    async def _insert_one(
        self, conn: asyncpg.Connection, record: tuple, event: TelemetryEvent, in_transaction: bool = False
    ) -> None:
        """
        INSERT one record. Late data (a lab sample dated weeks ago) can fall in a chunk
        the compression policy already compressed; before TimescaleDB 2.11 inserting
        there fails on hypertables with a primary key, and the measurements trigger's
        ON CONFLICT insert fails the same way. Then the compressed chunks covering the
        event time are decompressed and the insert retried once; the compression
        policy recompresses them on its next run. Anything else raises.

        `in_transaction` (the ack transaction): the attempt runs in a savepoint and a
        compressed chunk raises _CompressedChunkInTransaction instead of decompressing
        (see write: with an ack nothing is ever decompressed).
        """
        try:
            async with _savepoint(conn, in_transaction):
                await conn.execute(self.INSERT_SQL, *record)
            return
        except asyncpg.exceptions.FeatureNotSupportedError as err:
            if not _is_compressed_chunk_insert(err):
                raise
            if in_transaction:
                raise _CompressedChunkInTransaction(str(err)) from err
            if not await self._decompress_at(conn, event):
                raise
        await conn.execute(self.INSERT_SQL, *record)

    async def _decompress_at(self, conn: asyncpg.Connection, event: TelemetryEvent) -> int:
        """Decompress the compressed chunks covering the event's instant; how many there were.

        Writes without an inbox ack only (write_batch, the legacy single-event path). Never inside
        a transaction: each decompress_chunk is its own statement and its locks (AccessExclusiveLock
        on the chunk's indexes and on its compressed chunk) end with it.
        """
        chunks = [r["chunk"] for r in await conn.fetch(self.CHUNKS_AT_SQL, event.observed_at)]
        for chunk in chunks:
            logger.warning(
                "Decompressing chunk %s for late telemetry (entity_id=%s, tenant_id=%s, observed_at=%s)",
                chunk, event.entity_id, event.tenant_id, event.observed_at.isoformat(),
            )
            await conn.execute(self.DECOMPRESS_SQL, chunk)
        return len(chunks)

    async def write_batch(self, events: List[TelemetryEvent]) -> List[TelemetryEvent]:
        """
        Persist a batch of events using copy_records_to_table for maximum throughput.

        Falls back to per-record inserts if COPY fails (e.g., schema mismatch).
        Each fallback insert is its own error boundary (no wrapping
        conn.transaction()): a poison record — bad data, constraint
        violation — must not roll back the other, valid records in the same
        batch. A record whose individual insert still fails is dead-lettered
        into telemetry_events_dlq (see _dead_letter()) and processing
        continues with the rest of the batch. If its dead-letter insert fails
        too, the record is stored nowhere: that error propagates and ends the
        batch (records inserted before it stay inserted).

        Connection failures (is_connection_error) from COPY, an individual
        insert or the dead-letter insert propagate as-is: nothing is
        dead-lettered for them and the caller retries the batch.

        Returns the events actually inserted (every event when COPY succeeds; the
        non-dead-lettered ones after the fallback).
        """
        if not self._pool:
            raise SinkNotStartedError("PostgreSQLSink not started")

        if not events:
            return []

        async with self._pool.acquire() as conn:
            tenants = sorted({e.tenant_id for e in events if e.tenant_id})
            cutoffs = {r["tenant_id"]: r["cutoff"] for r in await conn.fetch(self.CUTOFFS_SQL, tenants)} \
                if tenants else {}
            kept: List[TelemetryEvent] = []
            for e in events:
                cutoff = cutoffs.get(e.tenant_id)
                if cutoff is not None and e.observed_at < cutoff:
                    self._refused(e, "direct")
                else:
                    kept.append(e)
            events = kept
            if not events:
                return []
            records = [e.as_tuple() for e in events]
            stored: List[TelemetryEvent] = list(events)
            try:
                await conn.copy_records_to_table(
                    "telemetry_events",
                    records=records,
                    columns=self.COLUMNS,
                )
            except Exception as e:
                if is_connection_error(e):
                    raise
                logger.warning(f"COPY failed ({e}), falling back to per-record inserts")
                stored = []
                dlq_count = 0
                for event, record in zip(events, records):
                    try:
                        await self._insert_one(conn, record, event)
                        stored.append(event)
                    except Exception as insert_err:
                        if is_connection_error(insert_err):
                            raise
                        logger.warning(
                            "Poison telemetry record (entity_id=%s, device_id=%s, "
                            "tenant_id=%s): %s - dead-lettering",
                            event.entity_id,
                            event.device_id,
                            event.tenant_id,
                            insert_err,
                        )
                        await self._dead_letter(conn, record, str(insert_err), event)
                        dlq_count += 1

                if dlq_count:
                    logger.warning(
                        "Batch fallback complete: %d/%d persisted, %d dead-lettered",
                        len(events) - dlq_count,
                        len(events),
                        dlq_count,
                    )

        logger.debug(f"Batch persisted {len(stored)} events")
        return stored

    async def _dead_letter(
        self,
        conn: asyncpg.Connection,
        record: tuple,
        error_message: str,
        event: TelemetryEvent,
    ) -> None:
        """
        Insert a single poison record into telemetry_events_dlq.

        Last-resort path: this record already failed to persist into
        telemetry_events. If this insert fails as well, the record would exist
        nowhere, so the error is logged and re-raised, never swallowed: a
        connection failure (is_connection_error) is retried by the caller; any
        other one (including a missing telemetry_events_dlq table, migration
        098 not applied) reaches the caller as a permanent failure, and the
        inbox buries the row (notification_inbox_dead), from where it can be
        redriven.
        """
        try:
            await conn.execute(self.INSERT_DLQ_SQL, *record, error_message)
            TELEMETRY_DLQ_TOTAL.labels(
                tenant_id=event.tenant_id or "unknown",
                entity_type=event.entity_type or "unknown",
            ).inc()
        except asyncpg.exceptions.UndefinedTableError:
            logger.error(
                "telemetry_events_dlq table does not exist (pending migration "
                "098_telemetry_events_dlq.sql) - poison record not stored, raising "
                "(entity_id=%s, device_id=%s, tenant_id=%s, original error: %s)",
                event.entity_id,
                event.device_id,
                event.tenant_id,
                error_message,
            )
            raise
        except Exception as dlq_err:
            if is_connection_error(dlq_err):
                raise
            logger.error(
                "Failed to dead-letter poison record, raising (entity_id=%s, device_id=%s, "
                "tenant_id=%s): %s (original error: %s)",
                event.entity_id,
                event.device_id,
                event.tenant_id,
                dlq_err,
                error_message,
            )
            raise
