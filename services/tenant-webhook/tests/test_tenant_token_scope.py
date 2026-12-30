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
    with _session(webhook_module, ("TenantAdmin",), conn):
        assert _call(client, "create").status_code == 201
        assert _call(client, "revoke").status_code == 200


def test_tenant_key_rotation_never_selects_another_key_type(webhook_module):
    """An active token of another type must not be the row rotated in place."""
    cur = MagicMock()
    cur.fetchone.side_effect = [None, {"column_name": "key_type"}]
    conn = MagicMock()
    conn.cursor.return_value = cur
    with patch.object(webhook_module, "POSTGRES_URL", "postgresql://test"), patch.object(
        webhook_module.psycopg2, "connect", return_value=conn
    ):
        assert webhook_module.webhook_service.generate_api_key("acme")
    select = cur.execute.call_args_list[0].args[0]
    assert "SELECT id FROM api_keys" in select
    assert "key_type = 'tenant'" in select
