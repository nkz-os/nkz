"""Redis may come up after this service: its clients must start working by themselves."""

import asyncio
import logging
from datetime import datetime, timezone
from types import SimpleNamespace

from redis.exceptions import ConnectionError as RedisConnectionError

from telemetry_worker import dedup as dedup_module
from telemetry_worker import profiles as profiles_module
from telemetry_worker.calibration import CalibrationService
from telemetry_worker.dedup import NotificationDedup
from telemetry_worker.health_checker import HealthChecker
from telemetry_worker.profiles import ProcessingProfile, ProfileService

AT = datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc)


class _Server:
    def __init__(self):
        self.up = False
        self.store = {}
        self.options = {}
        self.calls = 0

    def _check(self):
        self.calls += 1
        if not self.up:
            raise RedisConnectionError("refused")

    def do_ping(self):
        self._check()

    def do_get(self, key):
        self._check()
        return self.store.get(key)

    def do_set(self, key, value, **_):
        self._check()
        self.store[key] = value
        return True


class _AsyncClient:
    def __init__(self, server):
        self._s = server

    async def ping(self):
        self._s.do_ping()

    async def get(self, key):
        return self._s.do_get(key)

    async def set(self, key, value, **kw):
        return self._s.do_set(key, value, **kw)


class _SyncClient:
    def __init__(self, server):
        self._s = server

    def ping(self):
        self._s.do_ping()

    def get(self, key):
        return self._s.do_get(key)

    def setex(self, key, _ttl, value):
        return self._s.do_set(key, value)


def _serve(monkeypatch, module, name, client):
    server = _Server()

    def from_url(_url, **options):
        server.options = options
        return client(server)

    monkeypatch.setattr(module, name, SimpleNamespace(from_url=from_url, Redis=object))
    return server


def _assert_bounded(server):
    """These calls run once per reading: a hung Redis must not hold ingestion."""
    assert 0 < server.options["socket_timeout"] <= 2
    assert 0 < server.options["socket_connect_timeout"] <= 2


def test_dedup_works_once_redis_is_up(monkeypatch):
    server = _serve(monkeypatch, dedup_module, "aioredis", _AsyncClient)
    dedup = NotificationDedup("redis://cache:6379/0")
    reading = ("tenant-a", "urn:ngsi-ld:Device:d1", AT, {"t": 21})

    async def scenario():
        await dedup.start()
        await dedup.mark(*reading)
        while_down = await dedup.seen(*reading)  # fail open
        server.up = True
        await dedup.mark(*reading)
        return while_down, await dedup.seen(*reading)

    assert asyncio.run(scenario()) == (False, True)
    _assert_bounded(server)


def _clock(monkeypatch):
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(profiles_module, "time", SimpleNamespace(monotonic=lambda: clock.now))
    return clock


def test_readings_do_not_wait_one_by_one_for_a_redis_that_fails(monkeypatch):
    """The profile calls are synchronous: each one that times out also holds the reception
    of notifications, and the broker does not repeat those."""
    server = _serve(monkeypatch, profiles_module, "redis", _SyncClient)
    clock = _clock(monkeypatch)
    service = ProfileService(SimpleNamespace(redis_url="redis://cache:6379/0", redis_password=""))

    def reading():
        service.get_profile("T", "d1", "tenant-a")
        assert service._check_delta("d1", {"t": 21}, {"t": 5}) is True  # stored, not filtered out
        assert service._check_throttle("d1", 60) is True
        service.update_last_values("d1", {"t": 21})

    for _ in range(50):
        reading()
    assert server.calls == 1  # the one of the start
    clock.now += profiles_module.REDIS_PAUSE_SECONDS
    for _ in range(50):
        reading()
    assert server.calls == 2


def test_profile_cache_works_once_redis_is_up(monkeypatch):
    server = _serve(monkeypatch, profiles_module, "redis", _SyncClient)
    clock = _clock(monkeypatch)
    service = ProfileService(SimpleNamespace(redis_url="redis://cache:6379/0", redis_password=""))
    profile = ProcessingProfile(device_type="T", device_id=None, tenant_id="tenant-a", config={"a": 1})

    service._cache_profile(profile)
    assert service._get_from_cache("T", None, "tenant-a") is None

    server.up = True
    clock.now += profiles_module.REDIS_PAUSE_SECONDS
    service._cache_profile(profile)
    assert service._get_from_cache("T", None, "tenant-a").config == {"a": 1}
    _assert_bounded(server)


def test_a_redis_that_accepts_and_never_answers_does_not_hold_the_start():
    """Notifications are only received after every start() has returned."""

    async def scenario():
        async def silent(_reader, writer):
            try:
                await asyncio.sleep(3600)
            finally:
                writer.close()

        server = await asyncio.start_server(silent, "127.0.0.1", 0)
        url = f"redis://127.0.0.1:{server.sockets[0].getsockname()[1]}/0"
        services = [
            HealthChecker(orion_url="http://broker", redis_url=url, context_url="http://context"),
            CalibrationService(redis_url=url, pg_pool=None),
            NotificationDedup(url),
        ]
        for service in services:
            await asyncio.wait_for(service.start(), 5)
            assert service._redis is not None
        for service in services:
            await service.stop()
        server.close()

    asyncio.run(scenario())


def test_a_malformed_redis_url_is_an_error_not_a_debug_line(caplog):
    """The client cannot even be built, so the cache never comes back: say it loudly."""
    with caplog.at_level(logging.DEBUG):
        service = ProfileService(SimpleNamespace(redis_url="http://cache:6379/0", redis_password=""))
    assert service._redis is None
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errors) == 1 and "profile_cache_misconfigured" in errors[0].getMessage()
