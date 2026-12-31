"""The tenant a proxied request runs under comes from the validated token only.

A client-sent X-Tenant-ID must never become the tenant: the gateway signs the
tenant it forwards, so trusting the header would let any token holder act on
another tenant's data.
"""
from unittest.mock import MagicMock, patch

import fiware_api_gateway as gw

WITH_TENANT = {"sub": "u1", "tenant_id": "tenant-a", "exp": 9999999999}
WITHOUT_TENANT = {"sub": "u2", "exp": 9999999999}
AUTH = {"Authorization": "Bearer t", "X-Tenant-ID": "tenant-b"}


def _upstream_ok():
    r = MagicMock()
    r.status_code = 200
    r.content = b"{}"
    r.headers = {"Content-Type": "application/json"}
    r.json.return_value = {}
    r.raise_for_status.return_value = None
    return r


def _setup(monkeypatch, payload):
    monkeypatch.setattr(gw, "validate_keycloak_token", lambda token: dict(payload))
    monkeypatch.setattr(gw, "_is_tenant_suspended", lambda tenant: False)
    monkeypatch.setattr(gw, "rate_limit", lambda tenant: True)
    monkeypatch.setattr(gw, "KEYCLOAK_AUTH_AVAILABLE", True)
    monkeypatch.setattr(gw, "generate_hmac_signature", lambda token, tenant: f"sig:{tenant}")


def _forwarded(client, path, monkeypatch, payload, headers=AUTH):
    _setup(monkeypatch, payload)
    with patch.object(gw.requests, "request", return_value=_upstream_ok()) as req, \
            patch.object(gw.requests, "get", return_value=_upstream_ok()) as get:
        resp = client.get(path, headers=headers)
    calls = req.call_args_list + get.call_args_list
    return resp, [c.kwargs.get("headers") or {} for c in calls]


def test_weather_token_without_tenant_is_refused(client, monkeypatch):
    resp, sent = _forwarded(client, "/api/weather/observations/latest", monkeypatch, WITHOUT_TENANT)
    assert resp.status_code == 403
    assert sent == []


def test_weather_header_cannot_override_token_tenant(client, monkeypatch):
    resp, sent = _forwarded(client, "/api/weather/observations/latest", monkeypatch, WITH_TENANT)
    assert resp.status_code == 200
    assert sent[0]["X-Tenant-ID"] == "tenant-a"
    assert sent[0]["X-Auth-Signature"] == "sig:tenant-a"


def test_weather_municipality_search_stays_anonymous(client, monkeypatch):
    _setup(monkeypatch, WITH_TENANT)
    with patch.object(gw.requests, "request", return_value=_upstream_ok()) as req, \
            patch.object(gw.requests, "get", return_value=_upstream_ok()) as get:
        resp = client.get("/api/weather/municipalities/search?q=x",
                          headers={"X-Tenant-ID": "tenant-b"})
    sent = [c.kwargs.get("headers") or {} for c in req.call_args_list + get.call_args_list]
    assert resp.status_code == 200
    assert "X-Tenant-ID" not in sent[0]
    assert "Authorization" not in sent[0]
    assert "X-Auth-Signature" not in sent[0]


def test_weather_municipality_search_with_tenantless_token_is_anonymous(client, monkeypatch):
    resp, sent = _forwarded(client, "/api/weather/municipalities/search?q=x",
                            monkeypatch, WITHOUT_TENANT)
    assert resp.status_code == 200
    assert "X-Tenant-ID" not in sent[0]
    assert "Authorization" not in sent[0]
    assert "X-Auth-Signature" not in sent[0]


def test_geocode_token_without_tenant_is_refused(client, monkeypatch):
    resp, sent = _forwarded(client, "/api/geocode?q=x", monkeypatch, WITHOUT_TENANT)
    assert resp.status_code == 403
    assert sent == []


def test_weather_signature_verifies_for_the_token_tenant(client, monkeypatch):
    """Real HMAC round trip: what the gateway signs is what a service verifies."""
    import keycloak_auth
    monkeypatch.setattr(keycloak_auth, "HMAC_SECRET", "test-secret")
    monkeypatch.setattr(gw, "validate_keycloak_token", lambda token: dict(WITH_TENANT))
    monkeypatch.setattr(gw, "_is_tenant_suspended", lambda tenant: False)
    monkeypatch.setattr(gw, "rate_limit", lambda tenant: True)
    monkeypatch.setattr(gw, "KEYCLOAK_AUTH_AVAILABLE", True)
    monkeypatch.setattr(gw, "generate_hmac_signature", keycloak_auth.generate_hmac_signature)
    with patch.object(gw.requests, "get", return_value=_upstream_ok()) as get:
        resp = client.get("/api/weather/observations/latest", headers=AUTH)
    sent = get.call_args.kwargs["headers"]
    assert resp.status_code == 200
    assert keycloak_auth.verify_hmac_signature(sent["X-Auth-Signature"], "t", "tenant-a")
    assert not keycloak_auth.verify_hmac_signature(sent["X-Auth-Signature"], "t", "tenant-b")


def test_weather_municipality_search_with_invalid_token_is_anonymous(client, monkeypatch):
    _setup(monkeypatch, WITH_TENANT)
    monkeypatch.setattr(gw, "validate_keycloak_token", lambda token: None)
    with patch.object(gw.requests, "get", return_value=_upstream_ok()) as get:
        resp = client.get("/api/weather/municipalities/search?q=x", headers=AUTH)
    sent = get.call_args.kwargs["headers"]
    assert resp.status_code == 200
    assert "X-Tenant-ID" not in sent
    assert "Authorization" not in sent
    assert "X-Auth-Signature" not in sent


def test_weather_anonymous_rate_limit_never_uses_a_tenant_bucket(client, monkeypatch):
    keys = []
    _setup(monkeypatch, WITHOUT_TENANT)
    monkeypatch.setattr(gw, "rate_limit", lambda key: keys.append(key) or True)
    with patch.object(gw.requests, "get", return_value=_upstream_ok()):
        client.get("/api/weather/municipalities/search?q=x", headers=AUTH)
    assert keys and keys[0].startswith("anonymous:")


def test_weather_tenantless_refused_before_rate_limit(client, monkeypatch):
    keys = []
    _setup(monkeypatch, WITHOUT_TENANT)
    monkeypatch.setattr(gw, "rate_limit", lambda key: keys.append(key) or True)
    resp = client.get("/api/weather/observations/latest", headers=AUTH)
    assert resp.status_code == 403
    assert keys == []


def test_weather_path_tricks_do_not_reach_the_anonymous_branch(client, monkeypatch):
    _setup(monkeypatch, WITHOUT_TENANT)
    with patch.object(gw.requests, "get", return_value=_upstream_ok()) as get:
        for path in ("/api/weather/municipalities/search/../observations/latest",
                     "/api/weather/municipalities/search/",
                     "/api/weather/municipalities/searchx"):
            resp = client.get(path, headers=AUTH)
            assert resp.status_code in (400, 403, 404), path
    assert get.call_count == 0
