"""With REQUIRE_HMAC_SIGNATURE on, a request must carry the gateway's signature for its token and tenant."""

import importlib.util
import os
import sys

import pytest

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_SVC_DIR = os.path.normpath(os.path.join(_TEST_DIR, ".."))
_SERVICES_DIR = os.path.normpath(os.path.join(_SVC_DIR, ".."))
for _p in [_SVC_DIR, _SERVICES_DIR, os.path.join(_SERVICES_DIR, "common")]:
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

import keycloak_auth  # noqa: E402
from flask import Flask, g  # noqa: E402

# Load this service's middleware by path: services/common has a module with the same name.
_spec = importlib.util.spec_from_file_location("sdm_auth_middleware", os.path.join(_SVC_DIR, "auth_middleware.py"))
auth_middleware = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(auth_middleware)

SECRET = "test-hmac-secret"


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(keycloak_auth, "HMAC_SECRET", SECRET)
    monkeypatch.setattr(auth_middleware, "KEYCLOAK_AUTH_AVAILABLE", True)
    monkeypatch.setattr(auth_middleware, "validate_keycloak_token", lambda t: {"tenant_id": "tenant-a", "sub": "u1"})
    monkeypatch.setattr(auth_middleware, "extract_tenant_id", lambda p: p.get("tenant_id"))
    a = Flask(__name__)

    @a.route("/x")
    @auth_middleware.require_auth
    def x():
        return g.tenant

    return a


def _get(app, headers):
    return app.test_client().get("/x", headers={"Authorization": "Bearer tok", **headers})


def test_without_the_switch_nothing_changes(app, monkeypatch):
    monkeypatch.delenv("REQUIRE_HMAC_SIGNATURE", raising=False)
    assert _get(app, {}).status_code == 200


@pytest.mark.parametrize("signature", [None, "", "bad:1", "tenant-b"])
def test_with_the_switch_a_missing_or_foreign_signature_is_refused(app, monkeypatch, signature):
    monkeypatch.setenv("REQUIRE_HMAC_SIGNATURE", "true")
    if signature == "tenant-b":
        signature = keycloak_auth.generate_hmac_signature("tok", "tenant-b")
    headers = {} if signature is None else {"X-Auth-Signature": signature}
    resp = _get(app, headers)
    assert resp.status_code == 401


def test_with_the_switch_the_gateway_signature_passes(app, monkeypatch):
    monkeypatch.setenv("REQUIRE_HMAC_SIGNATURE", "true")
    resp = _get(app, {"X-Auth-Signature": keycloak_auth.generate_hmac_signature("tok", "tenant-a")})
    assert resp.status_code == 200
    assert resp.get_data(as_text=True) == "tenant-a"


def test_with_the_switch_a_token_without_tenant_is_refused(app, monkeypatch):
    monkeypatch.setenv("REQUIRE_HMAC_SIGNATURE", "true")
    monkeypatch.setattr(auth_middleware, "validate_keycloak_token", lambda t: {"sub": "u1"})
    resp = _get(app, {"X-Auth-Signature": keycloak_auth.generate_hmac_signature("tok", "master")})
    assert resp.status_code == 401
