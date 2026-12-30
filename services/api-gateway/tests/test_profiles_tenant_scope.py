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
