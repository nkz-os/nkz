"""Upstream connection errors must not leak exception text to the client."""

import pytest
import requests

LEAK = "internal-host.example:9999/secret/path"


def _patch_auth(monkeypatch, gw, tenant="acme"):
    monkeypatch.setattr(gw, "get_request_token", lambda: "tok")
    monkeypatch.setattr(gw, "validate_jwt_token", lambda t: {"tenant_id": tenant})
    monkeypatch.setattr(gw, "extract_tenant_id", lambda p: tenant)
    monkeypatch.setattr(gw, "rate_limit", lambda t: True)
    monkeypatch.setattr(gw, "generate_hmac_signature", lambda t, ten: "sig")


def _boom(*args, **kwargs):
    raise requests.exceptions.ConnectionError(f"Failed to establish connection to {LEAK}")


@pytest.mark.parametrize(
    "path,handler",
    [
        ("/api/weather/parcels/x", "proxy_weather_requests"),
        ("/api/modules/some/path", "proxy_modules_requests"),
    ],
)
def test_502_body_is_neutral(monkeypatch, path, handler):
    import fiware_api_gateway as gw

    _patch_auth(monkeypatch, gw)
    monkeypatch.setattr(gw.requests, "get", _boom)
    subpath = path.split("/", 3)[3]
    with gw.app.test_request_context(path, method="GET"):
        resp = getattr(gw, handler)(subpath)
    body, status = resp if isinstance(resp, tuple) else (resp, resp.status_code)
    assert status == 502
    text = body.get_data(as_text=True)
    assert LEAK not in text
    assert "Failed to establish" not in text
    assert body.get_json() == {"error": "Failed to connect to entity-manager service"}


def test_module_route_502_body_is_neutral(monkeypatch):
    import httpx
    import module_routes
    from flask import Flask

    def _httpx_boom(*args, **kwargs):
        raise httpx.ConnectError(f"All connection attempts failed: {LEAK}")

    monkeypatch.setenv("MODULE_GATEWAY_ENABLED", "demo-mod")
    monkeypatch.setattr(module_routes.httpx, "request", _httpx_boom)
    app = Flask(__name__)
    app.register_blueprint(module_routes.module_bp)
    resp = app.test_client().get("/api/modules/demo-mod/some/path")
    assert resp.status_code == 502
    text = resp.get_data(as_text=True)
    assert LEAK not in text
    assert "connection attempts" not in text
    assert resp.get_json() == {"error": "Module backend unreachable"}
