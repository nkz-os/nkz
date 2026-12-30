"""GET /api/v1/profiles: only a PlatformAdmin may choose the tenant to list."""
from unittest.mock import MagicMock

import fiware_api_gateway as gw

OTHER = "22222222-2222-2222-2222-222222222222"
OWN = "11111111-1111-1111-1111-111111111111"


def _run(client, monkeypatch, roles):
    executed = []
    cur = MagicMock()
    cur.execute.side_effect = lambda q, p=None: executed.append((q, list(p or [])))
    cur.fetchall.return_value = []
    conn = MagicMock()
    conn.cursor.return_value = cur
    payload = {"sub": "u1", "tenant_id": OWN, "realm_access": {"roles": roles}}
    monkeypatch.setattr(gw, "validate_keycloak_token", lambda token: dict(payload))
    monkeypatch.setattr(gw, "_is_tenant_suspended", lambda tenant: False)
    monkeypatch.setattr(gw, "POSTGRES_URL", "postgresql://test")
    monkeypatch.setattr(gw.psycopg2, "connect", lambda url: conn)
    monkeypatch.setattr(gw, "extract_tenant_id", lambda p: p.get("tenant_id"))
    monkeypatch.setattr(gw, "has_role", lambda role, p=None: role in roles)
    resp = client.get(f"/api/v1/profiles?tenant_id={OTHER}",
                      headers={"Authorization": "Bearer t"})
    return resp, executed


def test_tenant_admin_cannot_list_another_tenant(client, monkeypatch):
    resp, executed = _run(client, monkeypatch, ["TenantAdmin"])
    assert resp.status_code == 200
    params = executed[0][1]
    assert OTHER not in params
    assert OWN in params


def test_platform_admin_may_choose_the_tenant(client, monkeypatch):
    resp, executed = _run(client, monkeypatch, ["PlatformAdmin"])
    assert resp.status_code == 200
    assert OTHER in executed[0][1]


def _write(client, monkeypatch, roles, method, path, body):
    executed = []
    cur = MagicMock()
    cur.execute.side_effect = lambda q, p=None: executed.append((q, list(p or [])))
    cur.fetchone.return_value = {"id": "p1"}
    conn = MagicMock()
    conn.cursor.return_value = cur
    payload = {"sub": "u1", "tenant_id": OWN, "realm_access": {"roles": roles}}
    monkeypatch.setattr(gw, "validate_keycloak_token", lambda token: dict(payload))
    monkeypatch.setattr(gw, "_is_tenant_suspended", lambda tenant: False)
    monkeypatch.setattr(gw, "POSTGRES_URL", "postgresql://test")
    monkeypatch.setattr(gw.psycopg2, "connect", lambda url: conn)
    monkeypatch.setattr(gw, "extract_tenant_id", lambda p: p.get("tenant_id"))
    monkeypatch.setattr(gw, "has_role", lambda role, p=None: role in roles)
    resp = client.open(path, method=method, json=body,
                       headers={"Authorization": "Bearer t"})
    return resp, executed


CREATE = {"device_type": "x", "name": "n", "config": {}}


def test_tenant_admin_creates_only_for_own_tenant(client, monkeypatch):
    resp, executed = _write(client, monkeypatch, ["TenantAdmin"], "POST",
                            "/api/v1/profiles", dict(CREATE, tenant_id=OTHER))
    assert resp.status_code == 201
    params = executed[0][1]
    assert OTHER not in params and OWN in params


def test_tenant_admin_cannot_create_global_profile(client, monkeypatch):
    resp, executed = _write(client, monkeypatch, ["TenantAdmin"], "POST",
                            "/api/v1/profiles", dict(CREATE, tenant_id=None))
    assert executed[0][1][2] == OWN


def test_platform_admin_may_create_global_profile(client, monkeypatch):
    resp, executed = _write(client, monkeypatch, ["PlatformAdmin"], "POST",
                            "/api/v1/profiles", dict(CREATE, tenant_id=None))
    assert resp.status_code == 201
    assert executed[0][1][2] is None


def test_tenant_admin_update_is_scoped_to_own_tenant(client, monkeypatch):
    resp, executed = _write(client, monkeypatch, ["TenantAdmin"], "PUT",
                            "/api/v1/profiles/p1", {"name": "m"})
    query, params = executed[0]
    assert "tenant_id = %s::uuid" in query
    assert params[-1] == OWN


def test_platform_admin_update_is_not_scoped(client, monkeypatch):
    resp, executed = _write(client, monkeypatch, ["PlatformAdmin"], "PUT",
                            "/api/v1/profiles/p1", {"name": "m"})
    assert "tenant_id" not in executed[0][0]


def test_delete_stays_platform_admin_only(client, monkeypatch):
    resp, executed = _write(client, monkeypatch, ["TenantAdmin"], "DELETE",
                            "/api/v1/profiles/p1", None)
    assert resp.status_code == 403
    assert executed == []
