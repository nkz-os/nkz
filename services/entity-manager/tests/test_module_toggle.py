"""POST /api/modules/<id>/toggle: what it answers, stores and announces."""

from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest

from tests.test_module_publish import client  # noqa: F401

AUTH = {"Authorization": "Bearer t"}


class FakeDb:
    """The three tables the route touches, and the order of what it does."""

    def __init__(self, module=None, tenant_level=0, installed=None, tenant_exists=True):
        self.module = module
        self.tenant_level = tenant_level
        self.tenant_exists = tenant_exists
        self.contexts = []
        self.installed = dict(installed or {})
        self.installed_by = {}
        self.log = []

    @contextmanager
    def connect(self, tenant_id):
        self.contexts.append(tenant_id)
        conn = MagicMock()
        conn.cursor.return_value = FakeCursor(self)
        conn.commit.side_effect = lambda: self.log.append("commit")
        yield conn


class FakeCursor:
    def __init__(self, db):
        self.db, self.row = db, None

    def execute(self, sql, params=()):
        db, sql = self.db, " ".join(sql.split())
        if "FROM marketplace_modules" in sql:
            self.row = db.module
        elif "FROM tenants" in sql:
            db.tenant_sql = sql
            assert params == (db.contexts[-1],)
            self.row = {"plan_level": db.tenant_level} if db.tenant_exists else None
        elif sql.startswith("SELECT id, is_enabled FROM tenant_installed_modules"):
            self.row = {"id": 1, "is_enabled": db.installed[params]} if params in db.installed else None
        elif sql.startswith("UPDATE tenant_installed_modules"):
            db.installed[params[1:]] = params[0]
        elif sql.startswith("INSERT INTO tenant_installed_modules"):
            key = tuple(params[:2])
            if "DO NOTHING" in sql and key in db.installed:
                self.row = None
                return
            by = params[-1]
            db.installed[key] = params[2] if len(params) == 4 else True
            db.installed_by[key] = by
            self.row = {"id": 1}
        else:
            raise AssertionError(f"unexpected SQL: {sql}")

    def fetchone(self):
        return self.row

    def close(self):
        pass


def module(**over):
    return {"id": "weather", "name": "weather", "display_name": "Weather",
            "required_plan_level": 0, "is_active": True, **over}


@pytest.fixture
def wire(monkeypatch):
    import blueprints.modules as m

    def _wire(db, roles=("TenantAdmin",)):
        monkeypatch.setattr(m, "get_db_connection_with_tenant", db.connect)
        monkeypatch.setattr(m, "_get_user_roles", lambda: list(roles))
        monkeypatch.setattr(m, "AUDIT_LOGGER_AVAILABLE", True)
        monkeypatch.setattr(m, "get_limits_for_tenant", lambda t: {"planType": "pro"})
        monkeypatch.setattr(m, "log_module_toggle", lambda **kw: db.log.append(("audit", kw)))
        monkeypatch.setattr(m, "_dispatch_module_lifecycle_webhook_if_configured",
                            lambda **kw: db.log.append(("notify", kw)))
        return db

    return _wire


def toggle(client, body):  # noqa: F811
    return client.post("/api/modules/weather/toggle", json=body, headers=AUTH)


KEY = ("test-tenant", "weather")


@pytest.mark.parametrize("before, enabled", [({}, True), ({}, False), ({KEY: False}, True), ({KEY: True}, False)])
def test_stores_audits_and_announces_after_the_commit(client, wire, before, enabled):  # noqa: F811
    db = wire(FakeDb(module(), installed=before))
    r = toggle(client, {"enabled": enabled})
    word = "enabled" if enabled else "disabled"
    assert (r.status_code, r.get_json()) == (
        200, {"message": f"Module {word} successfully", "moduleId": "weather", "enabled": enabled})
    assert db.installed == {KEY: enabled}
    assert db.log == [
        "commit",
        ("audit", {"module_id": "weather", "enabled": enabled, "tenant_plan_type": "pro" if enabled else None}),
        ("notify", {"module_id": "weather", "tenant_id": "test-tenant", "enabled": enabled, "user_email": None}),
    ]


def test_enabling_is_the_default(client, wire):  # noqa: F811
    db = wire(FakeDb(module()))
    assert toggle(client, {}).get_json()["enabled"] is True
    assert db.installed == {KEY: True}


def test_enabling_again_announces_again(client, wire):  # noqa: F811
    db = wire(FakeDb(module(), installed={KEY: True}))
    assert toggle(client, {"enabled": True}).status_code == 200
    assert [e[0] for e in db.log if e != "commit"] == ["audit", "notify"]


@pytest.mark.parametrize("roles", [("Farmer",), ("TechnicalConsultant",), ()])
def test_only_an_administrator(client, wire, roles):  # noqa: F811
    db = wire(FakeDb(module()), roles)
    r = toggle(client, {"enabled": True})
    assert (r.status_code, r.get_json()) == (
        403, {"error": "Insufficient permissions. TenantAdmin or PlatformAdmin required."})
    assert db.installed == {} and db.log == []


def test_unknown_and_inactive_modules(client, wire):  # noqa: F811
    db = wire(FakeDb(None))
    r = toggle(client, {"enabled": True})
    assert (r.status_code, r.get_json()) == (404, {"error": "Module not found"})
    db = wire(FakeDb(module(is_active=False)))
    r = toggle(client, {"enabled": True})
    assert (r.status_code, r.get_json()) == (403, {"error": "Module is not active in marketplace"})
    assert db.installed == {} and db.log == []


def test_a_plan_below_the_module_is_refused_with_the_reason(client, wire):  # noqa: F811
    db = wire(FakeDb(module(required_plan_level=2), tenant_level=0))
    r = toggle(client, {"enabled": True})
    assert r.status_code == 403
    body = r.get_json()
    assert set(body) == {"error", "error_en", "reason", "reason_en", "required_plan", "current_plan", "action_required"}
    assert body["action_required"] == "upgrade_plan"
    assert body["error_en"] == "Insufficient plan to install this module"
    assert db.installed == {} and db.log == []


def test_the_plan_does_not_matter_to_switch_off_nor_to_the_platform_admin(client, wire):  # noqa: F811
    db = wire(FakeDb(module(required_plan_level=2), installed={KEY: True}))
    assert toggle(client, {"enabled": False}).status_code == 200
    assert db.installed == {KEY: False}
    db = wire(FakeDb(module(required_plan_level=2)), ("PlatformAdmin",))
    assert toggle(client, {"enabled": True}).status_code == 200
    assert db.installed == {KEY: True}


def test_an_audit_that_fails_changes_nothing_else(client, wire, monkeypatch):  # noqa: F811
    import blueprints.modules as m

    db = wire(FakeDb(module()))

    def boom(**kw):
        raise RuntimeError("audit down")

    monkeypatch.setattr(m, "log_module_toggle", boom)
    assert toggle(client, {"enabled": True}).status_code == 200
    assert [e[0] for e in db.log if e != "commit"] == ["notify"]


# --- POST /api/internal/tenants/<id>/default-modules -------------------------

SECRET = {"X-Internal-Service-Secret": "test-secret"}
NEW = ("acme", "weather")


def defaults(client, tenant="acme", headers=SECRET):  # noqa: F811
    r = client.post(f"/api/internal/tenants/{tenant}/default-modules", headers=headers)
    return r.status_code, r.get_json()


def test_default_modules_need_the_internal_secret(client, wire, monkeypatch):  # noqa: F811
    db = wire(FakeDb(module()))
    for headers in ({}, {"X-Internal-Service-Secret": "nope"}, {"X-Internal-Service-Secret": "ñ"}, AUTH):
        assert defaults(client, headers=headers)[0] == 401
    monkeypatch.setenv("INTERNAL_SERVICE_SECRET", "")
    assert defaults(client, headers={"X-Internal-Service-Secret": ""})[0] == 401
    assert db.installed == {}


def test_a_new_account_gets_them_and_the_module_is_told_once(client, wire):  # noqa: F811
    db = wire(FakeDb(module(), tenant_level=0))
    assert defaults(client) == (200, {"tenant_id": "acme", "modules": {"weather": "installed"}})
    assert defaults(client) == (200, {"tenant_id": "acme", "modules": {"weather": "already"}})
    assert db.installed == {NEW: True}
    assert db.installed_by == {NEW: "system:default-modules"}
    assert db.contexts == ["acme", "acme"]
    kinds = [e if e == "commit" else e[0] for e in db.log]
    assert kinds == ["commit", "audit", "notify", "commit"]
    assert db.log[2][1] == {"module_id": "weather", "tenant_id": "acme", "enabled": True, "user_email": None}


def test_a_module_switched_off_stays_off(client, wire):  # noqa: F811
    db = wire(FakeDb(module(), installed={NEW: False}))
    assert defaults(client)[1]["modules"] == {"weather": "already"}
    assert db.installed == {NEW: False}
    assert db.log == ["commit"]


def test_the_plan_counts_even_when_the_caller_has_a_platform_role(client, wire):  # noqa: F811
    db = wire(FakeDb(module(required_plan_level=2), tenant_level=1), ("PlatformAdmin",))
    assert defaults(client) == (200, {"tenant_id": "acme", "modules": {"weather": "skipped"}})
    assert db.installed == {} and db.log == []


@pytest.mark.parametrize("row", [None, module(is_active=False)])
def test_a_module_that_is_not_available_is_skipped(client, wire, row):  # noqa: F811
    db = wire(FakeDb(row))
    assert defaults(client) == (200, {"tenant_id": "acme", "modules": {"weather": "skipped"}})
    assert db.installed == {}


def test_no_tenant_no_row(client, wire):  # noqa: F811
    db = wire(FakeDb(module(), tenant_exists=False))
    assert defaults(client)[0] == 404
    assert "deleted_at IS NULL" in db.tenant_sql
    assert defaults(client, tenant="Not_Canonical")[0] == 400
    assert db.installed == {} and db.log == []


def test_a_failure_asks_to_be_called_again(client, wire, monkeypatch):  # noqa: F811
    import blueprints.modules as m

    wire(FakeDb(module()))

    def boom(tenant_id):
        raise RuntimeError("db down")

    monkeypatch.setattr(m, "get_db_connection_with_tenant", boom)
    assert defaults(client) == (503, {"tenant_id": "acme", "modules": {"weather": "failed"}})


def test_the_audit_says_which_account_and_that_nobody_did_it(client, wire, monkeypatch):  # noqa: F811
    import blueprints.modules as m
    from flask import g

    wire(FakeDb(module()))
    seen = []
    monkeypatch.setattr(m, "log_module_toggle", lambda **kw: seen.append((g.tenant, g.username)))
    defaults(client)
    assert seen == [("acme", "system:default-modules")]
