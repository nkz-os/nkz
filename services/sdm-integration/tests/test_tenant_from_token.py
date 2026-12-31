"""The tenant is the token's claim: a valid token without one is refused, signed or not."""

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
_spec = importlib.util.spec_from_file_location("sdm_auth_middleware_tenant", os.path.join(_SVC_DIR, "auth_middleware.py"))
auth_middleware = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(auth_middleware)

SECRET = "test-hmac-secret"
PAYLOADS = {
    "with-tenant": {"sub": "u-a", "tenant_id": "tenant-a"},
    "no-tenant": {"sub": "u-x", "realm_access": {"roles": ["offline_access"]}},
}


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(keycloak_auth, "HMAC_SECRET", SECRET)
    monkeypatch.setattr(auth_middleware, "KEYCLOAK_AUTH_AVAILABLE", True)
    monkeypatch.setattr(auth_middleware, "validate_keycloak_token", lambda t: dict(PAYLOADS[t]))
    a = Flask(__name__)
    reached = []

    @a.route("/x")
    @auth_middleware.require_auth
    def x():
        reached.append(g.tenant)
        return g.tenant

    a.reached = reached
    return a


def _get(app, token, signature=None):
    headers = {"Authorization": f"Bearer {token}"}
    if signature is not None:
        headers["X-Auth-Signature"] = signature
    return app.test_client().get("/x", headers=headers)


@pytest.mark.parametrize("required", ["false", "true"])
def test_a_token_without_a_tenant_is_refused(app, monkeypatch, required):
    monkeypatch.setenv("REQUIRE_HMAC_SIGNATURE", required)
    r = _get(app, "no-tenant", keycloak_auth.generate_hmac_signature("no-tenant", ""))
    assert r.status_code == 401
    assert app.reached == []


def test_without_a_required_signature_the_tenant_is_the_claim(app, monkeypatch):
    monkeypatch.delenv("REQUIRE_HMAC_SIGNATURE", raising=False)
    r = _get(app, "with-tenant")
    assert r.status_code == 200
    assert app.reached == ["tenant-a"]


def test_with_a_required_signature_the_signed_tenant_is_the_claim(app, monkeypatch):
    monkeypatch.setenv("REQUIRE_HMAC_SIGNATURE", "true")
    r = _get(app, "with-tenant", keycloak_auth.generate_hmac_signature("with-tenant", "tenant-a"))
    assert r.status_code == 200
    assert app.reached == ["tenant-a"]
