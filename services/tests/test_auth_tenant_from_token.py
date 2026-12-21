"""Tenant resolution in require_auth: a user token's tenant is its claim.

The gateway's service token delegates one (X-Delegated-Tenant-ID).
"""
import os
import sys

import pytest
from flask import Flask, g, jsonify

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import common.auth_middleware as auth_middleware  # noqa: E402
import keycloak_auth  # noqa: E402  (the module auth_middleware imported it as)

SECRET = "s3cret"
TOKENS = {
    "no-tenant": {"sub": "u-x", "realm_access": {"roles": ["offline_access", "uma_authorization"]}},
    "acme": {"sub": "u-a", "tenant_id": "acme", "realm_access": {"roles": ["Farmer"]}},
    "gateway": {"sub": "svc", "realm_access": {"roles": [keycloak_auth.SYSTEM_GATEWAY_ROLE]}},
}


def _app():
    app = Flask(__name__)

    @app.route("/signed", methods=["GET", "DELETE"])
    @auth_middleware.require_auth
    def signed():
        return jsonify({"tenant": g.tenant})

    @app.route("/unsigned", methods=["GET", "DELETE"])
    @auth_middleware.require_auth(require_hmac=False)
    def unsigned():
        return jsonify({"tenant": g.tenant})

    return app.test_client()


@pytest.fixture(autouse=True)
def _auth(monkeypatch):
    monkeypatch.setattr(auth_middleware, "validate_jwt_token", lambda t: dict(TOKENS[t]) if t in TOKENS else None)
    monkeypatch.setattr(auth_middleware, "REQUIRE_HMAC_SIGNATURE", True)
    monkeypatch.setattr(auth_middleware, "HMAC_SECRET", SECRET)
    monkeypatch.setattr(keycloak_auth, "HMAC_SECRET", SECRET)


def _headers(token, **extra):
    return {"Authorization": f"Bearer {token}", **extra}


@pytest.mark.parametrize("method", ["get", "delete"])
def test_token_without_tenant_claim_is_refused(method):
    resp = getattr(_app(), method)("/unsigned", headers=_headers("no-tenant", **{"X-Tenant-ID": "other"}))
    assert resp.status_code == 401


def test_signed_token_without_tenant_claim_is_refused():
    sig = keycloak_auth.generate_hmac_signature("no-tenant", "other")
    resp = _app().get("/signed", headers=_headers("no-tenant", **{"X-Tenant-ID": "other", "X-Auth-Signature": sig}))
    assert resp.status_code == 401


@pytest.mark.parametrize("header", ["X-Tenant-ID", "NGSILD-Tenant", "Fiware-Service", "X-Delegated-Tenant-ID"])
def test_tenant_comes_from_claim(header):
    resp = _app().get("/unsigned", headers=_headers("acme", **{header: "other"}))
    assert resp.status_code == 200
    assert resp.get_json()["tenant"] == "acme"


def test_token_without_tenant_claim_or_headers_is_refused():
    assert _app().get("/unsigned", headers=_headers("no-tenant")).status_code == 401


def test_gateway_service_token_delegates_tenant():
    resp = _app().get("/signed", headers=_headers("gateway", **{"X-Delegated-Tenant-ID": "acme"}))
    assert resp.status_code == 200
    assert resp.get_json()["tenant"] == "acme"


def _cookie_client(token):
    client = _app()
    client.set_cookie("nkz_token", token)
    return client


def test_cookie_token_without_tenant_claim_is_refused():
    resp = _cookie_client("no-tenant").get("/unsigned", headers={"X-Tenant-ID": "other"})
    assert resp.status_code == 401


def test_cookie_token_tenant_comes_from_claim():
    resp = _cookie_client("acme").get("/unsigned", headers={"X-Tenant-ID": "other"})
    assert resp.status_code == 200
    assert resp.get_json()["tenant"] == "acme"


def test_legacy_tenant_claim(monkeypatch):
    monkeypatch.setitem(TOKENS, "legacy", {"sub": "u-l", "tenant-id": "acme"})
    resp = _app().get("/unsigned", headers=_headers("legacy", **{"X-Tenant-ID": "other"}))
    assert resp.status_code == 200
    assert resp.get_json()["tenant"] == "acme"


def test_invalid_tenant_claim_is_refused(monkeypatch):
    monkeypatch.setitem(TOKENS, "bad", {"sub": "u-b", "tenant_id": "!!"})
    assert _app().get("/unsigned", headers=_headers("bad", **{"X-Tenant-ID": "other"})).status_code == 401


def test_signature_must_match_claim_tenant():
    sig = keycloak_auth.generate_hmac_signature("acme", "other")
    resp = _app().get("/signed", headers=_headers("acme", **{"X-Tenant-ID": "other", "X-Auth-Signature": sig}))
    assert resp.status_code == 401


def test_gateway_service_token_without_delegated_tenant_is_refused():
    resp = _app().get("/signed", headers=_headers("gateway", **{"X-Tenant-ID": "acme"}))
    assert resp.status_code == 401


def test_no_default_tenant_without_token_validation(monkeypatch):
    monkeypatch.setattr(auth_middleware, "KEYCLOAK_AUTH_AVAILABLE", False)
    resp = _app().get("/unsigned", headers=_headers("no-tenant", **{"X-Tenant-ID": "other"}))
    assert resp.status_code == 401
