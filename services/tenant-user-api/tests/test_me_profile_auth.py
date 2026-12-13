"""Auth for routes behind validate_authenticated_user (PND-680).

tenant-user-api has its own IngressRoute (gitops overlays/core/networking/
ingress.yaml), so requests reach it WITHOUT passing through the api-gateway.
PUT /api/tenant/users/me and GET /api/tenant/profile must therefore verify
the JWT signature themselves: a forged or unsigned token has to be rejected.

These tests exercise the real common.keycloak_auth.validate_keycloak_token
path (RS256, exp, iss, aud) with a local RSA key pair; only the JWKS fetch
is faked.
"""

import os
import sys
import time

import jwt as pyjwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_SVC_DIR = os.path.normpath(os.path.join(_TEST_DIR, ".."))
_SERVICES_DIR = os.path.normpath(os.path.join(_SVC_DIR, ".."))
for _p in [_SVC_DIR, _SERVICES_DIR, os.path.join(_SERVICES_DIR, "common")]:
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

import tenant_user_api as api  # noqa: E402
import common.keycloak_auth as kauth  # noqa: E402

# keycloak_auth defaults (env not set in tests): KEYCLOAK_URL without /auth
# and realm 'nekazari' → the validator's internal allowed issuer adds /auth.
ISSUER = "http://keycloak-service:8080/auth/realms/nekazari"
AUDIENCE = "nekazari-api-gateway"  # KEYCLOAK_CLIENT_ID default

_ME = "/api/tenant/users/me"
_PROFILE = "/api/tenant/profile"


@pytest.fixture(scope="module")
def trusted_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="module")
def attacker_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


class _FakeJWK:
    def __init__(self, key):
        self.key = key


class _FakeJWKS:
    """Stands in for PyJWKClient: always returns the trusted public key."""

    def __init__(self, public_key):
        self._jwk = _FakeJWK(public_key)

    def get_signing_key_from_jwt(self, token):
        return self._jwk


def _make_token(private_key, *, iss=ISSUER, exp_delta=3600, sub="user-1", extra=None):
    now = int(time.time())
    payload = {
        "sub": sub,
        "iss": iss,
        "aud": AUDIENCE,
        "azp": AUDIENCE,
        "exp": now + exp_delta,
        "iat": now,
        "email": "user@example.invalid",
        "preferred_username": "user",
        "given_name": "Ana",
        "family_name": "Garcia",
    }
    if extra:
        payload.update(extra)
    return pyjwt.encode(payload, private_key, algorithm="RS256")


def _unsigned_token():
    """Hand-crafted alg=none token with an empty signature."""
    import base64
    import json

    def _b64(obj):
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()

    header = _b64({"alg": "none", "typ": "JWT", "kid": "trusted"})
    body = _b64(
        {
            "sub": "user-1",
            "iss": ISSUER,
            "aud": AUDIENCE,
            "azp": AUDIENCE,
            "exp": int(time.time()) + 3600,
            "email": "user@example.invalid",
        }
    )
    return f"{header}.{body}."


@pytest.fixture
def client(monkeypatch, trusted_key):
    """Test client with the real validator but a local trusted JWKS."""
    monkeypatch.setattr(kauth, "get_jwks_client", lambda: _FakeJWKS(trusted_key.public_key()))
    api.app.config["TESTING"] = True
    return api.app.test_client()


# ── Dependency guard: RS256 verification needs `cryptography` ──────────────


def test_pyjwt_has_crypto_available():
    """The production image installs ONLY requirements.txt.

    PyJWT cannot verify RS256 signatures (PyJWKClient included) without the
    `cryptography` package: with has_crypto False every authenticated route
    fail-closes to 401 (profile editing included). CI masks a missing entry
    because requirements-test.txt also installs cryptography, so this guard
    is the failure you see FIRST in a clean environment.
    """
    from jwt import algorithms

    assert algorithms.has_crypto is True, (
        "PyJWT lacks RS256 support: add `cryptography` to "
        "services/tenant-user-api/requirements.txt (pinned)"
    )


# ── Negative controls: forged / unsigned / expired / foreign issuer ─────────


def test_put_me_rejects_token_signed_by_unknown_key(client, attacker_key):
    """PND-680 core: a token signed by any other key must be 401, not pass."""
    token = _make_token(attacker_key)
    r = client.put(_ME, json={"firstName": "Maligno"}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401, r.get_json()


def test_put_me_rejects_unsigned_token(client):
    r = client.put(_ME, json={"firstName": "Maligno"}, headers={"Authorization": f"Bearer {_unsigned_token()}"})
    assert r.status_code == 401, r.get_json()


def test_put_me_rejects_expired_token(client, trusted_key):
    token = _make_token(trusted_key, exp_delta=-600)
    r = client.put(_ME, json={"firstName": "Maligno"}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401, r.get_json()


def test_put_me_rejects_foreign_issuer(client, trusted_key):
    token = _make_token(trusted_key, iss="https://evil.example/auth/realms/nekazari")
    r = client.put(_ME, json={"firstName": "Maligno"}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401, r.get_json()


def test_profile_rejects_token_signed_by_unknown_key(client, attacker_key):
    token = _make_token(attacker_key)
    r = client.get(_PROFILE, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401, r.get_json()


def test_missing_authorization_header_is_401(client):
    r = client.put(_ME, json={"firstName": "X"})
    assert r.status_code == 401


# ── Positive: a correctly signed token still gets through auth ──────────────


def test_put_me_accepts_valid_token(client, trusted_key):
    """Auth passed → the handler runs and answers its own 400 (empty body)."""
    token = _make_token(trusted_key)
    r = client.put(_ME, json={}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 400, r.get_json()
    assert "body" in (r.get_json() or {}).get("error", "").lower()


def test_profile_accepts_valid_token(client, trusted_key):
    """Auth passed → the handler proceeds to its own validation (400: no
    tenant_id claim in the token, which proves the decorator let it through)."""
    token = _make_token(trusted_key)
    r = client.get(_PROFILE, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 400, r.get_json()
    assert "tenant" in (r.get_json() or {}).get("error", "").lower()
