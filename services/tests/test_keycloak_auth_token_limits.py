"""Key set requests and token length in validate_keycloak_token."""

import base64
import json
import socketserver
import threading
import time
from http.server import BaseHTTPRequestHandler

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

KID = "key-1"


@pytest.fixture(scope="module")
def key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def jwks(key):
    """A local JWKS endpoint that counts the requests it receives."""
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    body = json.dumps({"keys": [{**jwk, "kid": KID, "use": "sig", "alg": "RS256"}]}).encode()

    class Handler(BaseHTTPRequestHandler):
        calls = 0

        def do_GET(self):
            type(self).calls += 1
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        Handler.url = f"http://127.0.0.1:{server.server_address[1]}"
        yield Handler
        server.shutdown()


@pytest.fixture
def auth(jwks, monkeypatch):
    import keycloak_auth

    monkeypatch.setattr(keycloak_auth, "KEYCLOAK_URL", f"{jwks.url}/auth")
    monkeypatch.setattr(keycloak_auth, "KEYCLOAK_REALM", "nekazari")
    monkeypatch.setattr(keycloak_auth, "JWKS_URL", f"{jwks.url}/auth/realms/nekazari/protocol/openid-connect/certs")
    monkeypatch.setattr(keycloak_auth, "_jwks_client", None)
    return keycloak_auth


def _token(key, jwks, kid=KID, **extra):
    now = int(time.time())
    claims = {"iss": f"{jwks.url}/auth/realms/nekazari", "azp": "nekazari-frontend",
              "sub": "user-1", "tenant_id": "tenant-a", "iat": now, "exp": now + 300, **extra}
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": kid})


def _b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _nested():
    header = _b64(json.dumps({"alg": "RS256", "kid": KID}).encode())
    return f"{header}.{_b64(b'[' * 5000)}.{_b64(b'x' * 256)}"


@pytest.mark.parametrize("kind", ["garbage", "nested", "foreign-signature", "unknown-key"])
def test_rejected_token_uses_the_cached_key_set(auth, jwks, key, kind):
    assert auth.validate_keycloak_token(_token(key, jwks))["sub"] == "user-1"
    assert jwks.calls == 1  # the key set, now cached
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    token = {
        "garbage": "a.b.c",
        "nested": _nested(),
        "foreign-signature": _token(other, jwks),
        "unknown-key": _token(other, jwks, kid="key-2"),
    }[kind]
    for _ in range(3):
        with pytest.raises(auth.TokenValidationError):
            auth.validate_keycloak_token(token)
    assert jwks.calls == 1
    assert auth.validate_keycloak_token(_token(key, jwks))["sub"] == "user-1"


def test_key_set_error_rejects_the_token(auth, jwks, monkeypatch):
    real = jwt.PyJWKClient.fetch_data

    def refuse(self):
        real(self)
        raise jwt.PyJWKClientConnectionError("unreachable")

    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", refuse)
    monkeypatch.setattr(jwt.jwks_client.JWKSetCache, "get", lambda self: None)
    header = _b64(json.dumps({"alg": "RS256", "kid": KID}).encode())
    with pytest.raises(auth.TokenValidationError):
        auth.validate_keycloak_token(f"{header}.{_b64(b'{}')}.{_b64(b'x')}")
    assert jwks.calls == 1


def test_token_length_limit(auth, jwks, key, monkeypatch):
    room = auth.MAX_TOKEN_LENGTH - len(_token(key, jwks, pad=""))
    longest = _token(key, jwks, pad="x" * (room * 3 // 4 - 2))
    assert auth.MAX_TOKEN_LENGTH - 8 <= len(longest) <= auth.MAX_TOKEN_LENGTH
    assert auth.validate_keycloak_token(longest)["sub"] == "user-1"

    parsed = []
    monkeypatch.setattr(auth, "get_jwks_client", lambda: parsed.append(1))
    too_long = _token(key, jwks, pad="x" * (room * 3 // 4 + 8))
    assert len(too_long) > auth.MAX_TOKEN_LENGTH
    with pytest.raises(auth.TokenValidationError):
        auth.validate_keycloak_token(too_long)
    assert parsed == []
