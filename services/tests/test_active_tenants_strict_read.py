"""read_active_tenant_ids: the strict read a subscription heal needs (raises, never guesses a tenant)."""
import sqlite3
import sys
import types

import pytest

from common import active_tenants


class _Conn:
    """sqlite stands in for PostgreSQL; the statement is the shared one."""

    def __init__(self, rows):
        self._db = sqlite3.connect(":memory:")
        self._db.executescript("CREATE TABLE tenants(tenant_id TEXT, deleted_at TEXT);")
        self._db.executemany("INSERT INTO tenants VALUES (?, ?)", rows)
        self.closed = False

    def cursor(self):
        return self._db.cursor()

    def close(self):
        self.closed = True


@pytest.fixture
def fake_psycopg2(monkeypatch):
    calls = {}
    mod = types.ModuleType("psycopg2")

    def connect(url, **kwargs):
        calls.update(url=url, **kwargs)
        if calls.get("fail"):
            raise RuntimeError("could not connect")
        calls["conn"] = _Conn([("acme", None), ("gone", "2026-01-01"), (None, None)])
        return calls["conn"]

    mod.connect = connect
    monkeypatch.setitem(sys.modules, "psycopg2", mod)
    return calls


def test_returns_the_active_tenants_and_closes(fake_psycopg2):
    assert active_tenants.read_active_tenant_ids("postgresql://db/x") == ["acme"]
    assert fake_psycopg2["conn"].closed


def test_bounds_the_connection_and_the_statement(fake_psycopg2):
    active_tenants.read_active_tenant_ids("postgresql://db/x")
    assert fake_psycopg2["connect_timeout"] == 10
    assert "statement_timeout=10000" in fake_psycopg2["options"]


def test_a_failed_read_raises_instead_of_answering(fake_psycopg2):
    fake_psycopg2["fail"] = True
    with pytest.raises(RuntimeError):
        active_tenants.read_active_tenant_ids("postgresql://db/x")


@pytest.mark.parametrize("url", ["", None])
def test_no_url_raises(url, fake_psycopg2):
    with pytest.raises(RuntimeError):
        active_tenants.read_active_tenant_ids(url)
    assert "url" not in fake_psycopg2
