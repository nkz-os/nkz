"""Gateway proxy for John Deere connect module (/api/jd/*)."""


def _patch_auth(monkeypatch, gw, tenant="acmefarm"):
    monkeypatch.setattr(gw, "get_request_token", lambda: "tok")
    monkeypatch.setattr(gw, "validate_jwt_token", lambda t: {"tenant_id": tenant})
    monkeypatch.setattr(gw, "extract_tenant_id", lambda p: tenant)
    monkeypatch.setattr(gw, "rate_limit", lambda t: True)
    monkeypatch.setattr(gw, "KEYCLOAK_AUTH_AVAILABLE", True)
    monkeypatch.setattr(gw, "generate_hmac_signature", lambda t, ten: "sig123")


class _Resp:
    content = b'{"ok": true}'
    status_code = 200
    headers = {"Content-Type": "application/json"}


def test_jd_status_forwards_with_hmac(monkeypatch):
    import fiware_api_gateway as gw

    captured = {}

    def fake_request(method, url, headers=None, params=None, data=None, timeout=None):
        captured.update(method=method, url=url, headers=headers)
        return _Resp()

    _patch_auth(monkeypatch, gw)
    monkeypatch.setattr(gw.requests, "request", fake_request)
    with gw.app.test_request_context("/api/jd/status", method="GET"):
        resp = gw.proxy_jd_connect()
    assert resp.status_code == 200
    assert captured["url"] == f"{gw.JD_CONNECT_URL}/api/jd/status"
    assert captured["headers"]["X-Auth-Signature"] == "sig123"
    assert captured["headers"]["X-Tenant-ID"] == "acmefarm"


def test_jd_machines_requires_tenant(monkeypatch):
    import fiware_api_gateway as gw

    monkeypatch.setattr(gw, "get_request_token", lambda: "tok")
    monkeypatch.setattr(gw, "validate_jwt_token", lambda t: {"tenant_id": "acmefarm"})
    monkeypatch.setattr(gw, "extract_tenant_id", lambda p: None)
    monkeypatch.setattr(gw, "rate_limit", lambda t: True)
    monkeypatch.setattr(gw, "KEYCLOAK_AUTH_AVAILABLE", True)
    with gw.app.test_request_context(
        "/api/jd/machines", method="GET", headers={}
    ):
        resp = gw.proxy_jd_connect()
    status = resp[1] if isinstance(resp, tuple) else resp.status_code
    assert status == 403


def test_jd_header_tenant_is_never_used(monkeypatch):
    """A token without tenant must not borrow the client's X-Tenant-ID."""
    import fiware_api_gateway as gw

    captured = {}

    def fake_request(method, url, headers=None, params=None, data=None, timeout=None):
        captured.update(headers=headers)
        return _Resp()

    _patch_auth(monkeypatch, gw, tenant=None)
    monkeypatch.setattr(gw.requests, "request", fake_request)
    with gw.app.test_request_context(
        "/api/jd/machines", method="GET", headers={"X-Tenant-ID": "tenant-b"}
    ):
        resp = gw.proxy_jd_connect()
    status = resp[1] if isinstance(resp, tuple) else resp.status_code
    assert status == 403
    assert captured == {}


def test_jd_callback_forwards_without_signature(monkeypatch):
    import fiware_api_gateway as gw

    captured = {}

    def fake_request(method, url, headers=None, params=None, data=None, timeout=None):
        captured.update(method=method, url=url, headers=headers or {})
        return _Resp()

    monkeypatch.setattr(gw, "get_request_token", lambda: None)
    monkeypatch.setattr(gw.requests, "request", fake_request)
    with gw.app.test_request_context(
        "/api/jd/oauth/callback?code=x&state=y", method="GET"
    ):
        resp = gw.proxy_jd_callback()
    assert resp.status_code == 200
    assert captured["url"] == f"{gw.JD_CONNECT_URL}/api/jd/oauth/callback"
    assert "X-Auth-Signature" not in captured["headers"]


def test_jd_user_id_comes_from_the_token(monkeypatch):
    import fiware_api_gateway as gw

    captured = {}

    def fake_request(method, url, headers=None, params=None, data=None, timeout=None):
        captured.update(headers=headers)
        return _Resp()

    _patch_auth(monkeypatch, gw)
    monkeypatch.setattr(gw, "validate_jwt_token", lambda t: {"tenant_id": "acmefarm", "sub": "user-1"})
    monkeypatch.setattr(gw.requests, "request", fake_request)
    with gw.app.test_request_context(
        "/api/jd/oauth/start", method="GET",
        headers={"X-User-ID": "someone-else", "X-Tenant-ID": "tenant-b"},
    ):
        resp = gw.proxy_jd_connect()
    assert resp.status_code == 200
    assert captured["headers"]["X-User-ID"] == "user-1"
    assert captured["headers"]["X-Tenant-ID"] == "acmefarm"


def test_jd_callback_forwards_no_client_identity(monkeypatch):
    import fiware_api_gateway as gw

    captured = {}

    def fake_request(method, url, headers=None, params=None, data=None, timeout=None):
        captured.update(headers=headers or {})
        return _Resp()

    monkeypatch.setattr(gw, "get_request_token", lambda: "tok")
    monkeypatch.setattr(gw.requests, "request", fake_request)
    with gw.app.test_request_context(
        "/api/jd/oauth/callback?code=x&state=y", method="GET",
        headers={"X-Tenant-ID": "tenant-b", "X-User-ID": "u", "Authorization": "Bearer tok"},
    ):
        resp = gw.proxy_jd_callback()
    assert resp.status_code == 200
    for name in ("X-Tenant-ID", "X-User-ID", "Authorization", "X-Auth-Signature", "Cookie"):
        assert name not in captured["headers"]
