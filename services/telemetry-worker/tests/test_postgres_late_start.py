"""PostgreSQL may come up after this service: the start waits for it instead of exiting."""

import asyncio
import logging
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit, urlunsplit

import asyncpg
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from telemetry_worker import event_sink, subscription_manager
from telemetry_worker.event_sink import PostgreSQLSink

DSN = os.getenv("TELEMETRY_PG_TEST_DSN")
needs_postgres = pytest.mark.skipif(not DSN, reason="TELEMETRY_PG_TEST_DSN not set")

NOT_YET = [
    ConnectionRefusedError("refused"),
    OSError("no route to host"),
    asyncio.TimeoutError(),
    asyncpg.exceptions.CannotConnectNowError("the database system is starting up"),
    asyncpg.exceptions.TooManyConnectionsError("too many clients"),
    asyncpg.exceptions.ConnectionDoesNotExistError("closed in the middle"),
]
WRONG = [
    asyncpg.exceptions.InvalidPasswordError("password authentication failed"),
    asyncpg.exceptions.InvalidAuthorizationSpecificationError("no such role"),
    asyncpg.exceptions.InvalidCatalogNameError("database does not exist"),
    asyncpg.exceptions.ClientConfigurationError("bad DSN"),
    # Raised by the protocol while authenticating: a configuration fault, never "not yet".
    asyncpg.exceptions.InterfaceError("unsupported authentication method requested by the server: 'gss'"),
    asyncpg.exceptions.InterfaceError("could not verify server signature for SCRAM authentication"),
]


class _Pool:
    """Stands in for asyncpg.Pool: awaited to connect, terminated when that fails."""

    def __init__(self, error):
        self.error = error
        self.terminated = False

    def __await__(self):
        async def connect():
            if self.error is not None:
                raise self.error
            return self

        return connect().__await__()

    def terminate(self):
        self.terminated = True


@pytest.fixture
def database(monkeypatch):
    """The outcomes of the next connection attempts, in order; None = connected."""
    state = type("State", (), {"outcomes": [], "pools": [], "options": []})()

    def create_pool(**options):
        pool = _Pool(state.outcomes[len(state.pools)])
        state.pools.append(pool)
        state.options.append(options)
        return pool

    monkeypatch.setattr(event_sink.asyncpg, "create_pool", create_pool)
    monkeypatch.setattr(event_sink, "CONNECT_RETRY_SECONDS", 0)
    return state


def _start(sink, limit=10):
    asyncio.run(asyncio.wait_for(sink.start(), limit))


def test_waits_while_the_database_is_not_there_yet(database):
    database.outcomes = [*NOT_YET, None]
    sink = PostgreSQLSink(dsn="postgresql://x")
    _start(sink)
    assert sink._pool is database.pools[-1]
    assert len(database.pools) == len(NOT_YET) + 1


def test_every_failed_attempt_closes_what_it_opened(database):
    database.outcomes = [NOT_YET[0], NOT_YET[3], None]
    _start(PostgreSQLSink(dsn="postgresql://x"))
    assert [p.terminated for p in database.pools] == [True, True, False]


@pytest.mark.parametrize("error", WRONG, ids=lambda e: type(e).__name__)
def test_a_wrong_configuration_still_fails_at_once(database, error):
    database.outcomes = [error, None]
    sink = PostgreSQLSink(dsn="postgresql://x")
    with pytest.raises(type(error)):
        _start(sink)
    assert len(database.pools) == 1
    assert sink._pool is None


def test_a_wrong_configuration_fails_after_a_wait_too(database):
    database.outcomes = [NOT_YET[0], NOT_YET[3], WRONG[0]]
    with pytest.raises(asyncpg.exceptions.InvalidPasswordError):
        _start(PostgreSQLSink(dsn="postgresql://x"))


def test_the_wait_is_in_the_log_without_the_password(database, caplog):
    database.outcomes = [NOT_YET[0], NOT_YET[0], None]
    with caplog.at_level(logging.INFO):
        _start(PostgreSQLSink(dsn="postgresql://user:s3cret@db/x"))
    waiting = [r for r in caplog.records if "postgres_not_ready" in r.message]
    assert waiting and waiting[0].levelno == logging.WARNING
    assert "ConnectionRefusedError" in waiting[0].message
    assert any("postgres_ready" in r.message and "attempts=3" in r.message for r in caplog.records)
    assert "s3cret" not in caplog.text


def test_a_long_wait_does_not_flood_the_log(database, caplog, monkeypatch):
    clock = iter(range(0, 10_000, 3))
    # The module's own name, not time.monotonic itself: the event loop uses that one.
    monkeypatch.setattr(event_sink, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    database.outcomes = [NOT_YET[0]] * 200 + [None]
    with caplog.at_level(logging.WARNING):
        _start(PostgreSQLSink(dsn="postgresql://x"))
    lines = sum("postgres_not_ready" in r.message for r in caplog.records)
    assert 5 <= lines <= 60


def test_a_shutdown_during_the_wait_is_not_swallowed(database, monkeypatch):
    monkeypatch.setattr(event_sink, "CONNECT_RETRY_SECONDS", 30)
    database.outcomes = [NOT_YET[0], None]

    async def run():
        task = asyncio.create_task(PostgreSQLSink(dsn="postgresql://x").start())
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())


def test_one_free_connection_is_enough_and_nothing_stays_open(monkeypatch):
    """A server with almost every connection taken. Opening several at once would fail and
    leave open the ones still on their way, so the service itself would keep it full."""
    free, opened = 1, []

    class _Connection:
        def terminate(self):
            opened.remove(self)

        def is_closed(self):  # asyncpg >= 0.32 asks the holder's connection
            return self not in opened

    async def connect(holder):
        if len(opened) >= free:
            await asyncio.sleep(0)
            raise asyncpg.exceptions.TooManyConnectionsError("too many clients")
        holder._con = _Connection()
        opened.append(holder._con)

    monkeypatch.setattr(asyncpg.pool.PoolConnectionHolder, "connect", connect)
    monkeypatch.setattr(event_sink, "CONNECT_RETRY_SECONDS", 0.01)

    async def run():
        sink = PostgreSQLSink(dsn="postgresql://x")
        await asyncio.wait_for(sink.start(), 1)
        assert len(opened) == 1
        sink._pool.terminate()

    asyncio.run(run())


def test_the_tenant_list_does_not_hang_on_a_silent_server(monkeypatch):
    """It is read during the start, before the port opens."""
    monkeypatch.setattr(subscription_manager, "POSTGRES_CONNECT_TIMEOUT_SECONDS", 2)

    async def run():
        gate = _Gate()
        port = await gate.listen()
        monkeypatch.setattr(
            subscription_manager, "POSTGRES_URL", f"postgresql://u:p@127.0.0.1:{port}/x?sslmode=disable"
        )
        tenants = await asyncio.wait_for(asyncio.to_thread(subscription_manager._get_active_tenants), 8)
        assert tenants == [] and gate.seen == 1
        await gate.close()

    asyncio.run(run())


class _Gate:
    """A TCP port in front of the real server: closed, silent (accepts, never answers) or open."""

    def __init__(self, target=None):
        self.target = target
        self.mode = "silent"
        self.seen = 0
        self._server = None
        self._tasks = set()

    async def listen(self, port=0):
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", port)
        return self._server.sockets[0].getsockname()[1]

    async def close(self):
        if self._server is not None:
            self._server.close()
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    async def _serve(self, reader, writer):
        self._tasks.add(asyncio.current_task())
        self.seen += 1
        try:
            if self.mode == "silent":
                await asyncio.sleep(3600)
            up_reader, up_writer = await asyncio.open_connection(*self.target)
            await asyncio.gather(_copy(reader, up_writer), _copy(up_reader, writer))
        finally:
            writer.close()


async def _copy(reader, writer):
    while data := await reader.read(65536):
        writer.write(data)
        await writer.drain()
    writer.close()


def test_a_server_that_accepts_and_never_answers_is_tried_again(monkeypatch):
    monkeypatch.setattr(event_sink, "CONNECT_TIMEOUT_SECONDS", 0.2)
    monkeypatch.setattr(event_sink, "CONNECT_RETRY_SECONDS", 0.05)

    async def run():
        gate = _Gate()
        port = await gate.listen()
        task = asyncio.create_task(PostgreSQLSink(dsn=f"postgresql://u:p@127.0.0.1:{port}/x?sslmode=disable").start())
        await asyncio.sleep(1.5)
        assert not task.done()
        assert gate.seen >= 3
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await gate.close()

    asyncio.run(run())


def _through(port, **changes):
    parts = urlsplit(DSN)
    user = changes.get("user", parts.username)
    password = changes.get("password", parts.password)
    path = changes.get("path", parts.path)
    return urlunsplit((parts.scheme, f"{user}:{password}@127.0.0.1:{port}", path, "sslmode=disable", ""))


@needs_postgres
def test_real_server_closed_then_silent_then_up(monkeypatch):
    monkeypatch.setattr(event_sink, "CONNECT_TIMEOUT_SECONDS", 2)
    monkeypatch.setattr(event_sink, "CONNECT_RETRY_SECONDS", 0.1)
    parts = urlsplit(DSN)

    async def run():
        gate = _Gate((parts.hostname, parts.port or 5432))
        port = await gate.listen()
        await gate.close()
        sink = PostgreSQLSink(dsn=_through(port), max_pool=4)
        task = asyncio.create_task(sink.start())
        await asyncio.sleep(0.5)
        assert not task.done()
        gate = _Gate((parts.hostname, parts.port or 5432))
        await gate.listen(port)
        await asyncio.sleep(2.5)
        assert not task.done() and gate.seen >= 1
        gate.mode = "open"
        await asyncio.wait_for(task, 10)
        assert await sink._pool.fetchval("SELECT 1") == 1
        await sink.stop()
        await gate.close()

    asyncio.run(run())


@needs_postgres
@pytest.mark.parametrize("changes, error", [
    ({"password": "wrong"}, asyncpg.exceptions.InvalidPasswordError),
    ({"path": "/no_such_database"}, asyncpg.exceptions.InvalidCatalogNameError),
])
def test_real_server_refusing_this_client_fails_at_once(changes, error):
    parts = urlsplit(DSN)

    async def run():
        gate = _Gate((parts.hostname, parts.port or 5432))
        gate.mode = "open"
        port = await gate.listen()
        try:
            with pytest.raises(error):
                await asyncio.wait_for(PostgreSQLSink(dsn=_through(port, **changes)).start(), 10)
        finally:
            await gate.close()

    asyncio.run(run())
