"""PostgreSQLSink.write with an inbox ack: the row's removal and the event share one transaction.

A double that records statements and transaction boundaries (the real-database behaviour,
compressed chunks and rollbacks included, is in test_inbox_ack_with_write.py).
"""

import asyncio
import os
import sys
from datetime import datetime, timezone

import asyncpg
import pytest

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_SVC_DIR = os.path.normpath(os.path.join(_TEST_DIR, ".."))
_SERVICES_DIR = os.path.normpath(os.path.join(_SVC_DIR, ".."))
for _p in [_SVC_DIR, _SERVICES_DIR, os.path.join(_SERVICES_DIR, "common")]:
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

from telemetry_worker.event_sink import (
    ChunkStillCompressedError, InboxAck, PostgreSQLSink, TelemetryEvent, is_connection_error)

ACK = InboxAck("telemetry", 42)


def _event():
    return TelemetryEvent(
        tenant_id="acme", observed_at=datetime(2026, 12, 20, 11, 35, tzinfo=timezone.utc), device_id="s1",
        entity_id="urn:ngsi-ld:DeviceMeasurement:acme:s1:t", entity_type="DeviceMeasurement",
        payload={"measurements": {"t": 1.0}},
    )


class _Tx:
    def __init__(self, conn):
        self._conn = conn

    async def __aenter__(self):
        self._conn.log.append("begin")
        outermost = self._conn.depth == 0
        self._conn.depth += 1
        if outermost and self._conn.begin_error is not None:  # BEGIN, not a SAVEPOINT
            self._conn.depth -= 1
            self._conn.fail(self._conn.begin_error)

    async def __aexit__(self, exc_type, *a):
        self._conn.depth -= 1
        if exc_type is None and self._conn.depth == 0 and self._conn.commit_error is not None:
            self._conn.log.append("commit-failed")  # COMMIT, not a RELEASE SAVEPOINT
            self._conn.fail(self._conn.commit_error)
        self._conn.log.append("rollback" if exc_type else "commit")
        return False


class Conn:
    def __init__(self, row_there=True, insert_error=None, begin_error=None, commit_error=None,
                 error_closes=False, compressed_inserts=0, decompress_error=None):
        self.row_there = row_there
        self.compressed_inserts = compressed_inserts  # the first N inserts meet a compressed chunk
        self.decompress_error = decompress_error
        self.insert_error = insert_error
        self.begin_error = begin_error
        self.commit_error = commit_error
        self.error_closes = error_closes  # asyncpg aborts the connection on a protocol error
        self.closed = False
        self.released_by_pool = False  # asyncpg gives a connection the server ended back to its pool
        self.depth = 0
        self.log = []

    def fail(self, err):
        if self.error_closes:
            self.closed = True
        raise err

    def is_closed(self):
        if self.closed and self.released_by_pool:
            raise asyncpg.exceptions.InterfaceError(
                "cannot call Connection.is_closed(): connection has been released back to the pool")
        return self.closed

    def transaction(self):
        return _Tx(self)

    async def execute(self, sql, *args):
        if self.closed:
            raise asyncpg.exceptions.InterfaceError("connection is closed")
        if "DELETE FROM notification_inbox" in sql:
            self.log.append(("take", args))
            return "DELETE 1" if self.row_there else "DELETE 0"
        if "INSERT INTO telemetry_events_dlq" in sql:
            self.log.append("dlq")
            return "INSERT 0 1"
        if "decompress_chunk" in sql:
            self.log.append(("decompress", self.depth))  # depth 0: outside any transaction
            if self.decompress_error is not None:
                self.fail(self.decompress_error)
            return "SELECT 1"
        if "INSERT INTO telemetry_events" in sql:
            self.log.append("insert")
            if self.compressed_inserts:
                self.compressed_inserts -= 1
                self.fail(asyncpg.exceptions.FeatureNotSupportedError(
                    "insert into a compressed chunk that has primary or unique constraint is not supported"))
            if self.insert_error is not None:
                self.fail(self.insert_error)
            return "INSERT 0 1"
        raise AssertionError(sql)

    async def fetch(self, sql, *args):
        assert "timescaledb_information.chunks" in sql
        return [{"chunk": "_timescaledb_internal._hyper_3_3_chunk"}]


class _Acquire:
    def __init__(self, conn):
        self._conn = conn

    async def __aenter__(self):
        return self._conn

    async def __aexit__(self, *a):
        return False


class Pool:
    def __init__(self, conn):
        self.conn = conn

    def acquire(self):
        return _Acquire(self.conn)


def _write(conn, ack=ACK):
    sink = PostgreSQLSink(dsn="postgresql://unused")
    sink._pool = Pool(conn)
    return asyncio.run(sink.write(_event(), ack=ack))


def test_the_row_is_taken_and_the_event_inserted_in_one_transaction():
    conn = Conn()
    assert _write(conn) is True
    assert conn.log == ["begin", ("take", ("telemetry", 42)), "begin", "begin", "insert", "commit", "commit", "commit"]


def test_a_row_already_applied_writes_nothing():
    conn = Conn(row_there=False)
    assert _write(conn) is False
    assert conn.log == ["begin", ("take", ("telemetry", 42)), "commit"]


def test_a_poison_record_is_dead_lettered_in_the_same_transaction():
    conn = Conn(insert_error=asyncpg.exceptions.NotNullViolationError("null tenant"))
    assert _write(conn) is False
    assert conn.log == [
        "begin", ("take", ("telemetry", 42)), "begin", "begin", "insert", "rollback", "rollback", "dlq", "commit"]


def test_a_connection_error_rolls_everything_back():
    conn = Conn(insert_error=ConnectionResetError("reset"))
    with pytest.raises(ConnectionResetError):
        _write(conn)
    assert conn.log[-1] == "rollback" and "dlq" not in conn.log


def test_without_an_ack_no_transaction_is_opened():
    conn = Conn()
    assert _write(conn, ack=None) is True
    assert conn.log == ["insert"]


# A server that ends the connection (restart, terminate) while it is idle in the transaction:
# asyncpg's next step fails with InternalClientError, before anything reaches the server.
PROTOCOL_ERROR = asyncpg.exceptions.InternalClientError(
    "cannot switch to state 15; another operation (12) is in progress")


@pytest.mark.parametrize("where", ["begin_error", "commit_error"])
def test_a_protocol_error_that_ended_the_connection_at_begin_or_commit_is_retried(where):
    conn = Conn(error_closes=True, **{where: PROTOCOL_ERROR})
    with pytest.raises(Exception) as raised:
        _write(conn)
    assert is_connection_error(raised.value)  # the row stays in the inbox for a retry
    assert raised.value.__cause__ is PROTOCOL_ERROR
    assert "dlq" not in conn.log


@pytest.mark.parametrize("where", ["begin_error", "commit_error"])
def test_a_protocol_error_on_an_open_connection_is_not_taken_for_a_lost_one(where):
    conn = Conn(error_closes=False, **{where: PROTOCOL_ERROR})
    with pytest.raises(asyncpg.exceptions.InternalClientError):
        _write(conn)


def test_a_protocol_error_that_ended_the_connection_on_the_insert_is_retried():
    conn = Conn(error_closes=True, insert_error=PROTOCOL_ERROR)
    with pytest.raises(Exception) as raised:
        _write(conn)
    assert is_connection_error(raised.value)
    assert "dlq" not in conn.log and conn.log[-1] == "rollback"


def test_a_protocol_error_alone_is_not_a_connection_error():
    # The startup wait relies on it: a DSN without an address fails at once, never waits.
    assert not is_connection_error(PROTOCOL_ERROR)


def test_a_connection_the_pool_already_took_back_counts_as_closed():
    conn = Conn(error_closes=True, commit_error=PROTOCOL_ERROR)
    conn.released_by_pool = True
    with pytest.raises(Exception) as raised:
        _write(conn)
    assert is_connection_error(raised.value) and raised.value.__cause__ is PROTOCOL_ERROR


def test_a_compressed_chunk_is_decompressed_outside_the_transaction_and_the_write_runs_again():
    conn = Conn(compressed_inserts=1)
    assert _write(conn) is True
    assert conn.log == [
        "begin", ("take", ("telemetry", 42)), "begin", "begin", "insert", "rollback", "rollback", "rollback",
        ("decompress", 0),
        "begin", ("take", ("telemetry", 42)), "begin", "begin", "insert", "commit", "commit", "commit"]


def test_a_chunk_compressed_again_before_the_second_run_is_transient_and_writes_nothing():
    conn = Conn(compressed_inserts=2)
    with pytest.raises(ChunkStillCompressedError) as raised:
        _write(conn)
    assert is_connection_error(raised.value)  # the row stays in the inbox for a retry, never dead-lettered
    assert conn.log.count(("decompress", 0)) == 1 and conn.log.count("insert") == 2
    assert "dlq" not in conn.log and conn.log[-1] == "rollback"


def test_without_an_ack_a_compressed_chunk_is_decompressed_and_the_insert_retried_as_before():
    conn = Conn(compressed_inserts=1)
    assert _write(conn, ack=None) is True
    assert conn.log == ["insert", ("decompress", 0), "insert"]


@pytest.mark.parametrize("error", [
    asyncpg.exceptions.DeadlockDetectedError("deadlock detected"),
    asyncpg.exceptions.LockNotAvailableError("canceling statement due to lock timeout"),
    asyncpg.exceptions.QueryCanceledError("canceling statement due to statement timeout"),
])
def test_a_failed_decompression_with_an_ack_is_transient_and_writes_nothing(error):
    conn = Conn(compressed_inserts=1, decompress_error=error)
    with pytest.raises(Exception) as raised:
        _write(conn)
    assert is_connection_error(raised.value)  # the row stays in the inbox for a retry, never dead-lettered
    assert raised.value.__cause__ is error
    assert "dlq" not in conn.log and conn.log.count("insert") == 1
