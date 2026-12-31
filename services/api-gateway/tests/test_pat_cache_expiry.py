"""A cached personal access token stops resolving once its expiry has passed."""
import json
from datetime import datetime, timedelta, timezone

import pytest

import gateway_pat

RAW = "nkz_pat_test"


class _Redis:
    def __init__(self):
        self.store, self.ttls, self.deleted = {}, {}, []

    def get(self, key):
        return self.store.get(key)

    def setex(self, key, ttl, value):
        self.store[key], self.ttls[key] = value, ttl

    def delete(self, key):
        self.deleted.append(key)
        self.store.pop(key, None)


class _Resp:
    status_code = 200

    def __init__(self, body):
        self._body = body

    def json(self):
        return self._body


@pytest.fixture
def env(monkeypatch):
    redis = _Redis()
    calls = []
    monkeypatch.setattr(gateway_pat, "get_redis_client", lambda: redis)
    monkeypatch.setenv("INTERNAL_PAT_VALIDATE_SECRET", "s")

    def post(url, json=None, headers=None, timeout=None):
        calls.append(url)
        return _Resp(env.validate_body)

    monkeypatch.setattr(gateway_pat.requests, "post", post)

    class Env:
        pass

    env = Env()
    env.redis, env.calls = redis, calls
    env.key = f"{gateway_pat.REDIS_KEY_PREFIX}{gateway_pat.pat_token_hash(RAW)}"
    env.validate_body = {"valid": False}
    return env


def _iso(delta):
    return (datetime.now(timezone.utc) + delta).isoformat()


@pytest.mark.parametrize("expires_at", [_iso(timedelta(seconds=-5)), "not-a-date",
                                        "", 0, False, [], {}])
def test_expired_or_unreadable_cached_entry_is_refused_and_dropped(env, expires_at):
    env.redis.store[env.key] = json.dumps(
        {"tenant_id": "tenant-a", "scopes": ["timeseries"], "expires_at": expires_at}
    )
    assert gateway_pat.resolve_pat_info(RAW, "http://webhook") is None
    assert env.redis.deleted == [env.key]
    assert env.calls == []


@pytest.mark.parametrize("expires_at", [None, _iso(timedelta(days=1))])
def test_live_cached_entry_still_resolves_without_a_call(env, expires_at):
    info = {"tenant_id": "tenant-a", "scopes": ["timeseries"], "expires_at": expires_at}
    env.redis.store[env.key] = json.dumps(info)
    assert gateway_pat.resolve_pat_info(RAW, "http://webhook") == info
    assert env.calls == []


def test_cache_lifetime_never_outlasts_the_token(env):
    env.validate_body = {
        "valid": True,
        "tenant_id": "tenant-a",
        "scopes": ["timeseries"],
        "expires_at": _iso(timedelta(seconds=60)),
    }
    assert gateway_pat.resolve_pat_info(RAW, "http://webhook")
    assert 1 <= env.redis.ttls[env.key] <= 60


def test_token_without_expiry_keeps_the_default_lifetime(env):
    env.validate_body = {"valid": True, "tenant_id": "tenant-a", "scopes": [], "expires_at": None}
    assert gateway_pat.resolve_pat_info(RAW, "http://webhook")
    assert env.redis.ttls[env.key] == gateway_pat.PAT_CACHE_TTL_SEC


def test_fresh_answer_already_expired_is_refused_and_not_cached(env):
    env.validate_body = {
        "valid": True,
        "tenant_id": "tenant-a",
        "scopes": ["timeseries"],
        "expires_at": _iso(timedelta(seconds=-1)),
    }
    assert gateway_pat.resolve_pat_info(RAW, "http://webhook") is None
    assert env.key not in env.redis.store


def test_redis_errors_fall_back_to_the_webhook_and_fail_closed(env):
    def boom(key):
        raise ConnectionError("redis down")

    env.redis.get = boom
    env.validate_body = {"valid": False}
    assert gateway_pat.resolve_pat_info(RAW, "http://webhook") is None
    assert env.calls == ["http://webhook/internal/validate-pat"]


@pytest.mark.parametrize("cached", ["[]", "null", '"x"', "{bad json"])
def test_unreadable_cached_value_is_not_trusted(env, cached):
    env.redis.store[env.key] = cached
    env.validate_body = {"valid": False}
    assert gateway_pat.resolve_pat_info(RAW, "http://webhook") is None
    assert env.calls == ["http://webhook/internal/validate-pat"]


@pytest.mark.parametrize("cached", ["[]", "null", '"x"', '{"scopes": []}', '{"tenant_id": ""}',
                                    '{"tenant_id": 7}'])
def test_a_malformed_cached_entry_is_dropped_and_checked_again(env, cached):
    env.redis.store[env.key] = cached
    env.validate_body = {"valid": True, "tenant_id": "tenant-a", "scopes": [], "expires_at": None}
    assert gateway_pat.resolve_pat_info(RAW, "http://webhook")["tenant_id"] == "tenant-a"
    assert env.redis.deleted == [env.key]
    assert env.calls == ["http://webhook/internal/validate-pat"]
