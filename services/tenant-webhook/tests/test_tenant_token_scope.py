"""Tenant token routes: who may use them, and which rows they read or rotate."""
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import pytest

TENANT = "tenant-a"
KEY_ID = "00000000-0000-0000-0000-000000000001"
HEADERS = {"Authorization": "Bearer test-token", "Content-Type": "application/json"}


@pytest.fixture
def client(webhook_module):
    return webhook_module.app.test_client()


@contextmanager
def _session(webhook_module, roles, conn):
    payload = {
        "sub": "user-1",
        "preferred_username": "user@test",
        "realm_access": {"roles": list(roles)},
        "resource_access": {},
    }
    with patch.object(webhook_module, "KEYCLOAK_AUTH_AVAILABLE", True), patch.object(
        webhook_module, "validate_keycloak_token", return_value=payload
    ), patch.object(webhook_module, "extract_tenant_id", return_value=TENANT), patch.object(
        webhook_module, "POSTGRES_URL", "postgresql://test"
    ), patch.object(webhook_module.webhook_service, "get_db_connection", return_value=conn):
        yield


def _conn(fetchall=(), fetchone=None):
    cur = MagicMock()
    cur.fetchall.return_value = list(fetchall)
    cur.fetchone.return_value = fetchone
    conn = MagicMock()
    conn.cursor.return_value = cur
    return conn, cur


def _call(client, method):
    if method == "list":
        return client.get("/api/tenant/api-keys", headers=HEADERS)
    if method == "create":
        return client.post("/api/tenant/api-keys", json={"name": "t"}, headers=HEADERS)
    return client.delete(f"/api/tenant/api-keys/{KEY_ID}", headers=HEADERS)


@pytest.mark.parametrize("method", ["list", "create", "revoke"])
@pytest.mark.parametrize("roles", [("Farmer",), ("TechnicalConsultant",), ()])
def test_without_a_manager_role_the_routes_refuse_and_touch_nothing(
    client, webhook_module, method, roles
):
    conn, cur = _conn()
    with _session(webhook_module, roles, conn):
        r = _call(client, method)
    assert r.status_code == 403, r.get_json()
    cur.execute.assert_not_called()


@pytest.mark.parametrize("role", sorted({"TenantAdmin", "PlatformAdmin"}))
def test_listing_reads_only_the_session_tenant(client, webhook_module, role):
    conn, cur = _conn(fetchall=[])
    with _session(webhook_module, (role,), conn):
        r = client.get("/api/tenant/api-keys", headers=HEADERS)
    assert r.status_code == 200, r.get_json()
    sql, params = cur.execute.call_args.args
    assert "tenant_id = %s" in sql
    assert params == (TENANT,)


def test_manager_can_create_and_revoke(client, webhook_module):
    conn, cur = _conn(fetchone={"id": KEY_ID, "created_at": None})
    with _session(webhook_module, ("TenantAdmin",), conn), patch.object(
        webhook_module, "_account_is_active", return_value=True
    ) as active:
        assert _call(client, "create").status_code == 201
        assert _call(client, "revoke").status_code == 200
    active.assert_called_once_with("user-1")


@pytest.mark.parametrize("role", ["TenantAdmin", "PlatformAdmin"])
def test_revoke_is_bound_to_the_session_tenant(client, webhook_module, role):
    """A key of another tenant is not found, whatever the manager role."""
    conn, cur = _conn(fetchone=None)
    with _session(webhook_module, (role,), conn):
        r = _call(client, "revoke")
    assert r.status_code == 404, r.get_json()
    sql, params = cur.execute.call_args.args
    assert "tenant_id = %s" in sql and "key_type = 'pat'" in sql
    assert params == (KEY_ID, TENANT)


def test_tenant_key_rotation_skips_personal_tokens_only(webhook_module):
    """Rotation may pick any active non-personal key of the tenant (NULL type
    included), never a personal access token. Exercised against PostgreSQL in
    the local rehearsal; here the statement is pinned."""
    cur = MagicMock()
    cur.fetchone.side_effect = [None, {"column_name": "key_type"}]
    conn = MagicMock()
    conn.cursor.return_value = cur
    with patch.object(webhook_module, "POSTGRES_URL", "postgresql://test"), patch.object(
        webhook_module.psycopg2, "connect", return_value=conn
    ):
        assert webhook_module.webhook_service.generate_api_key("acme")
    select = " ".join(cur.execute.call_args_list[0].args[0].split())
    assert "SELECT id FROM api_keys" in select
    assert "key_type IS DISTINCT FROM 'pat'" in select


class _KcResp:
    def __init__(self, status, body=None):
        self.status_code, self._body = status, body or {}

    def json(self):
        return self._body


@contextmanager
def _admin_delete(webhook_module, conns, kc_delete_status=204):
    payload = {"sub": "admin-1", "realm_access": {"roles": ["PlatformAdmin"]}, "resource_access": {}}
    kc_deletes = []

    def kc_delete(url, headers=None, timeout=None):
        kc_deletes.append(url)
        return _KcResp(kc_delete_status)

    with patch.object(webhook_module, "KEYCLOAK_AUTH_AVAILABLE", True), patch.object(
        webhook_module, "validate_keycloak_token", return_value=payload
    ), patch.object(webhook_module, "extract_tenant_id", return_value=None), patch.object(
        webhook_module.webhook_service, "get_keycloak_token", return_value="kc"
    ), patch.object(
        webhook_module.webhook_service, "_get_keycloak_base_url", return_value="http://kc"
    ), patch.object(
        webhook_module.webhook_service, "get_db_connection", side_effect=list(conns)
    ), patch.object(
        webhook_module.requests, "get", return_value=_KcResp(200, {"email": "u@test"})
    ), patch.object(webhook_module.requests, "delete", side_effect=kc_delete), patch.object(
        webhook_module, "audit_log", MagicMock()
    ):
        yield kc_deletes


def test_deleting_a_user_revokes_their_tokens_before_the_account_goes(client, webhook_module):
    revoke_conn, revoke_cur = _conn()
    revoke_cur.rowcount = 2
    others = [_conn()[0], _conn()[0]]
    with _admin_delete(webhook_module, [revoke_conn, *others]) as kc_deletes:
        r = client.delete("/api/admin/users/user-9", headers=HEADERS)
    assert r.status_code == 200, r.get_json()
    sql, params = revoke_cur.execute.call_args_list[0].args
    assert sql.startswith("UPDATE api_keys SET is_active = false")
    assert "key_type = 'pat'" in sql and "created_by_sub = %s" in sql
    assert params == ("user-9",)
    revoke_conn.commit.assert_called_once()
    assert kc_deletes  # the account deletion still happens


def test_user_is_kept_when_their_tokens_cannot_be_revoked(client, webhook_module):
    revoke_conn, revoke_cur = _conn()
    revoke_cur.execute.side_effect = RuntimeError("db down")
    with _admin_delete(webhook_module, [revoke_conn]) as kc_deletes:
        r = client.delete("/api/admin/users/user-9", headers=HEADERS)
    assert r.status_code == 500
    assert kc_deletes == []
    revoke_conn.commit.assert_not_called()


@pytest.mark.parametrize("check,status", [
    ({"return_value": False}, 403),
    ({"side_effect": RuntimeError("identity service down")}, 502),
], ids=["account-gone-or-disabled", "lookup-failed"])
def test_no_token_is_created_for_an_account_that_is_not_active(
    client, webhook_module, check, status
):
    conn, cur = _conn(fetchone={"id": KEY_ID, "created_at": None})
    with _session(webhook_module, ("TenantAdmin",), conn), patch.object(
        webhook_module, "_account_is_active", **check
    ):
        r = _call(client, "create")
    assert r.status_code == status, r.get_json()
    cur.execute.assert_not_called()


def test_no_token_is_created_without_a_subject(client, webhook_module):
    conn, cur = _conn(fetchone={"id": KEY_ID, "created_at": None})
    with _session(webhook_module, ("TenantAdmin",), conn), patch.object(
        webhook_module, "_account_is_active", return_value=True
    ), patch.object(webhook_module, "validate_keycloak_token", return_value={
        "preferred_username": "user@test", "realm_access": {"roles": ["TenantAdmin"]},
        "resource_access": {},
    }):
        r = _call(client, "create")
    assert r.status_code == 403, r.get_json()
    cur.execute.assert_not_called()


@pytest.mark.parametrize("status,body,expected", [
    (200, {"id": "user-1", "enabled": True}, True),
    (200, {"id": "user-1", "enabled": False}, False),
    (200, {"id": "user-1"}, False),
    (404, None, False),
])
def test_account_is_active_reads_the_identity_service(webhook_module, status, body, expected):
    resp = MagicMock(status_code=status)
    resp.json.return_value = body
    with patch.object(webhook_module.webhook_service, "get_keycloak_token", return_value="t"), \
            patch.object(webhook_module.webhook_service, "_get_keycloak_base_url",
                         return_value="http://kc"), \
            patch.object(webhook_module.requests, "get", return_value=resp) as get:
        assert webhook_module._account_is_active("user-1") is expected
    assert get.call_args.args[0].endswith("/users/user-1")


@pytest.mark.parametrize("token,status", [(None, 200), ("t", 500), ("t", 401)])
def test_account_check_fails_closed(webhook_module, token, status):
    resp = MagicMock(status_code=status)
    resp.json.return_value = {"enabled": True}
    with patch.object(webhook_module.webhook_service, "get_keycloak_token", return_value=token), \
            patch.object(webhook_module.webhook_service, "_get_keycloak_base_url",
                         return_value="http://kc"), \
            patch.object(webhook_module.requests, "get", return_value=resp):
        with pytest.raises(RuntimeError):
            webhook_module._account_is_active("user-1")
