"""Which users the management routes act on (Keycloak mocked)."""

import os
import sys

import pytest

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_SVC_DIR = os.path.normpath(os.path.join(_TEST_DIR, ".."))
_SERVICES_DIR = os.path.normpath(os.path.join(_SVC_DIR, ".."))
for _p in [_SVC_DIR, _SERVICES_DIR, os.path.join(_SERVICES_DIR, "common")]:
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

import tenant_user_api as api  # noqa: E402

ROUTES = {
    "reset": ("post", "/reset-password", None),
    "roles": ("put", "/roles", {"roles": ["Farmer"]}),
    "delete": ("delete", "", None),
}


class Resp:
    def __init__(self, status=200, data=None):
        self.status_code = status
        self._data = data

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class Keycloak:
    """One caller and one target, `u1`; records every write."""

    def __init__(self, caller, attributes=None, direct=("Farmer",), effective=None,
                 user_status=200, roles_status=200, user_id="u1"):
        self.caller = caller
        self.user = {"id": user_id, "attributes": attributes}
        self.direct = list(direct)
        self.effective = list(direct if effective is None else effective)
        self.user_status, self.roles_status = user_status, roles_status
        self.writes = []

    @staticmethod
    def _roles(names):
        return [{"id": n, "name": n} for n in names]

    def get(self, url, **_):
        if url.endswith("/userinfo"):
            return Resp(200, self.caller)
        if url.endswith("/role-mappings/realm/composite"):
            return Resp(self.roles_status, self._roles(self.effective))
        if url.endswith("/role-mappings/realm"):
            return Resp(200, self._roles(self.direct))
        if "/roles/" in url:
            return Resp(200, {"id": "r", "name": url.rsplit("/", 1)[1]})
        if self.user_status is None:
            raise ConnectionError("no answer")
        return Resp(self.user_status, self.user)

    def _write(self, method, url, json=None):
        self.writes.append((method, url.split("/users/")[1],
                            [r["name"] for r in json] if isinstance(json, list) else None))
        return Resp(204)

    def put(self, url, json=None, **_):
        return self._write("PUT", url, json)

    def post(self, url, json=None, **_):
        return self._write("POST", url, json)

    def delete(self, url, json=None, **_):
        return self._write("DELETE", url, json)


TENANT_ADMIN = {"sub": "a", "roles": ["TenantAdmin"], "tenant_id": "acme"}
PLATFORM_ADMIN = {"sub": "p", "roles": ["PlatformAdmin"], "tenant_id": "acme"}
PLATFORM_ADMIN_REALM = {"sub": "p", "realm_access": {"roles": ["PlatformAdmin"]},
                        "tenant_id": "acme"}
OWN = {"tenant_id": ["acme"]}


@pytest.fixture
def call(monkeypatch):
    def _call(route, kc, user_id="u1", body=None, revoke_stubbed=False):
        for name in ("get", "put", "post", "delete"):
            monkeypatch.setattr(api.requests, name, getattr(kc, name))
        monkeypatch.setattr(api.keycloak, "get_admin_token", lambda: "t")
        if not revoke_stubbed:
            monkeypatch.setattr(api, "_revoke_user_pats", lambda uid: 0, raising=False)
        method, suffix, default = ROUTES[route]
        return getattr(api.app.test_client(), method)(
            f"/api/tenant/users/{user_id}{suffix}", json=body or default,
            headers={"Authorization": "Bearer x"})
    return _call


every_route = pytest.mark.parametrize("route", sorted(ROUTES))


@every_route
@pytest.mark.parametrize("target", [
    {"attributes": {"tenant_id": ["tenant-b"]}},
    {"attributes": {"tenant": ["tenant-b"]}},
    {"attributes": {"tenant_id": ["tenant-b"], "tenant": ["acme"]}},
    {"attributes": {"tenant_id": ["acme", "tenant-b"]}},
    {"attributes": {"tenant_id": ["!"]}},
    {"attributes": {"tenant_id": []}},
    {"attributes": {}},
    {"attributes": None},
    {"attributes": OWN, "direct": ["PlatformAdmin"]},
    {"attributes": OWN, "direct": [], "effective": ["PlatformAdmin"]},
], ids=["other", "other-legacy", "other-with-legacy-own", "two", "invalid", "empty", "none",
        "no-attributes", "platform-admin", "platform-admin-by-group"])
def test_a_tenant_admin_is_refused(call, route, target):
    kc = Keycloak(TENANT_ADMIN, **target)
    resp = call(route, kc)
    assert resp.status_code == 403
    assert resp.get_json() == {"error": "Insufficient permissions"}
    assert kc.writes == []


@every_route
@pytest.mark.parametrize("attributes", [OWN, {"tenant": ["acme"]}, {"tenant_id": ["Acme"]}])
def test_a_tenant_admin_manages_the_own_users(call, route, attributes):
    kc = Keycloak(TENANT_ADMIN, attributes)
    resp = call(route, kc)
    assert resp.status_code == 200
    assert kc.writes and all(w[1].split("/")[0] == "u1" for w in kc.writes)
    assert ("temporaryPassword" in resp.get_json()) is (route == "reset")


@every_route
@pytest.mark.parametrize("caller", [PLATFORM_ADMIN, PLATFORM_ADMIN_REALM])
@pytest.mark.parametrize("target", [
    {"attributes": {"tenant_id": ["tenant-b"]}},
    {"attributes": None},
    {"attributes": OWN, "direct": ["PlatformAdmin"]},
], ids=["other", "none", "platform-admin"])
def test_a_platform_admin_manages_any_user(call, route, caller, target):
    kc = Keycloak(caller, **target)
    assert call(route, kc).status_code == 200
    assert kc.writes


@every_route
@pytest.mark.parametrize("caller", [TENANT_ADMIN, PLATFORM_ADMIN])
@pytest.mark.parametrize("failure, status", [
    ({"user_status": 404}, 404),
    ({"user_status": 500}, 502),
    ({"user_status": None}, 502),
    ({"user_id": "u2"}, 404),
], ids=["missing", "error", "no-answer", "another-id"])
def test_nothing_is_written_when_the_user_cannot_be_read(call, route, caller, failure, status):
    kc = Keycloak(caller, OWN, **failure)
    resp = call(route, kc)
    assert resp.status_code == status
    assert kc.writes == []


@every_route
def test_nothing_is_written_when_the_roles_cannot_be_read(call, route):
    kc = Keycloak(TENANT_ADMIN, OWN, roles_status=500)
    assert call(route, kc).status_code == 502
    assert kc.writes == []


@every_route
def test_other_roles_do_not_manage_users(call, route):
    kc = Keycloak({"sub": "f", "roles": ["Farmer"], "tenant_id": "acme"}, OWN)
    assert call(route, kc).status_code == 403
    assert kc.writes == []


@pytest.mark.parametrize("asked, status, given", [
    (["PlatformAdmin"], 400, []),
    (["TenantAdmin"], 400, []),
    (["PlatformAdmin", "Farmer"], 200, ["Farmer"]),
])
def test_a_tenant_admin_gives_only_the_assignable_roles(call, asked, status, given):
    kc = Keycloak(TENANT_ADMIN, OWN)
    assert call("roles", kc, body={"roles": asked}).status_code == status
    assert [n for m, _, names in kc.writes if m == "POST" for n in names] == given


def test_every_route_with_a_user_id_is_covered():
    found = {(m, r.rule) for r in api.app.url_map.iter_rules() if "user_id" in r.arguments
             for m in r.methods - {"HEAD", "OPTIONS"}}
    assert found == {(m.upper(), "/api/tenant/users/<user_id>" + suffix)
                     for m, suffix, _ in ROUTES.values()}


@pytest.mark.parametrize("caller", [TENANT_ADMIN, PLATFORM_ADMIN])
def test_deleting_a_user_revokes_their_tokens_before_the_account(call, monkeypatch, caller):
    kc = Keycloak(caller, OWN)
    order = []
    monkeypatch.setattr(api, "_revoke_user_pats", lambda uid: order.append(("revoke", uid)) or 3,
                        raising=False)
    real_delete = kc.delete
    kc.delete = lambda url, **kw: order.append(("delete", url.split("/users/")[1])) or real_delete(url, **kw)
    assert call("delete", kc, revoke_stubbed=True).status_code == 200
    # again after the account: a token created meanwhile is revoked too
    assert order == [("revoke", "u1"), ("delete", "u1"), ("revoke", "u1")]


def test_user_is_kept_when_their_tokens_cannot_be_revoked(call, monkeypatch):
    kc = Keycloak(TENANT_ADMIN, OWN)

    def fail(uid):
        raise RuntimeError("db down")

    monkeypatch.setattr(api, "_revoke_user_pats", fail, raising=False)
    resp = call("delete", kc, revoke_stubbed=True)
    assert resp.status_code == 500
    assert kc.writes == []


def test_revocation_updates_only_the_users_active_personal_tokens(monkeypatch):
    class Cur:
        rowcount = 2

        def execute(self, sql, params):
            self.sql, self.params = sql, params

        def close(self):
            pass

    class Conn:
        def __init__(self):
            self.cur, self.committed, self.closed = Cur(), False, False

        def cursor(self):
            return self.cur

        def commit(self):
            self.committed = True

        def rollback(self):
            pass

        def close(self):
            self.closed = True

    conn = Conn()
    monkeypatch.setattr(api, "POSTGRES_URL", "postgresql://test")
    monkeypatch.setattr(api.psycopg2, "connect", lambda url: conn)
    assert api._revoke_user_pats("u1") == 2
    assert conn.cur.sql.startswith("UPDATE api_keys SET is_active = false")
    assert "key_type = 'pat'" in conn.cur.sql and "created_by_sub = %s" in conn.cur.sql
    assert conn.cur.params == ("u1",)
    assert conn.committed and conn.closed


def test_revocation_refuses_without_a_database(monkeypatch):
    monkeypatch.setattr(api, "POSTGRES_URL", "")
    with pytest.raises(RuntimeError):
        api._revoke_user_pats("u1")


@pytest.mark.parametrize("target,status", [
    ({"attributes": {"tenant_id": ["tenant-b"]}}, 403),
    ({"attributes": OWN, "user_status": 404}, 404),
    ({"attributes": OWN, "user_status": None}, 502),
], ids=["other-tenant", "missing", "keycloak-down"])
def test_a_refused_deletion_revokes_nothing(call, monkeypatch, target, status):
    kc = Keycloak(TENANT_ADMIN, **target)
    revoked = []
    monkeypatch.setattr(api, "_revoke_user_pats", lambda uid: revoked.append(uid) or 0, raising=False)
    resp = call("delete", kc, revoke_stubbed=True)
    assert resp.status_code == status
    assert revoked == [] and kc.writes == []


@pytest.mark.parametrize("kc_status", [500, 403, 401])
def test_a_failed_account_deletion_is_reported(call, monkeypatch, kc_status):
    kc = Keycloak(TENANT_ADMIN, OWN)
    kc.delete = lambda url, **kw: Resp(kc_status)
    revoked = []
    monkeypatch.setattr(api, "_revoke_user_pats", lambda uid: revoked.append(uid) or 0, raising=False)
    resp = call("delete", kc, revoke_stubbed=True)
    assert resp.status_code == 502
    assert resp.get_json() == {"error": "Failed to delete the user"}
    assert revoked == ["u1"]


def test_an_account_already_gone_counts_as_deleted(call, monkeypatch):
    kc = Keycloak(TENANT_ADMIN, OWN)
    kc.delete = lambda url, **kw: Resp(404)
    monkeypatch.setattr(api, "_revoke_user_pats", lambda uid: 0, raising=False)
    assert call("delete", kc, revoke_stubbed=True).status_code == 200


def test_a_failed_second_revocation_says_the_user_was_deleted(call, monkeypatch):
    kc = Keycloak(TENANT_ADMIN, OWN)
    calls = []

    def revoke(uid):
        calls.append(uid)
        if len(calls) == 2:
            raise RuntimeError("db down")
        return 0

    monkeypatch.setattr(api, "_revoke_user_pats", revoke, raising=False)
    resp = call("delete", kc, revoke_stubbed=True)
    assert resp.status_code == 500
    assert resp.get_json()["deleted"] is True
    assert [w[0] for w in kc.writes] == ["DELETE"]


def test_an_unanswered_account_deletion_revokes_again_and_is_reported(call, monkeypatch):
    kc = Keycloak(TENANT_ADMIN, OWN)

    def no_answer(url, **kw):
        raise api.requests.Timeout("no answer")

    kc.delete = no_answer
    revoked = []
    monkeypatch.setattr(api, "_revoke_user_pats", lambda uid: revoked.append(uid) or 0, raising=False)
    resp = call("delete", kc, revoke_stubbed=True)
    assert resp.status_code == 502
    assert resp.get_json() == {"error": "Failed to delete the user"}
    assert revoked == ["u1", "u1"]
