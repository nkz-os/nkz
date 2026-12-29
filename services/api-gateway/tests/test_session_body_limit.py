"""The session endpoint takes one token in a small JSON object."""

import io
import time

import pytest


@pytest.fixture
def seen(app, monkeypatch):
    tokens = []
    payload = {"tenant_id": "tenant-a", "sub": "user-1", "exp": time.time() + 300}
    monkeypatch.setattr(app, "validate_jwt_token", lambda t, **kw: tokens.append(t) or payload)
    monkeypatch.setattr(app, "extract_tenant_id", lambda p: "tenant-a")
    monkeypatch.setattr(app, "_is_tenant_suspended", lambda t: False)
    return tokens


def _body(size):
    return b'{"token": "' + b"x" * (size - 13) + b'"}'


def test_body_at_the_limit_is_accepted(app, client, seen):
    body = _body(app._SESSION_MAX_BODY)
    assert len(body) == app._SESSION_MAX_BODY
    resp = client.post("/api/auth/session", data=body, content_type="application/json")
    assert resp.status_code == 200
    assert len(seen) == 1


def test_body_over_the_limit_is_refused(app, client, seen):
    resp = client.post("/api/auth/session", data=_body(app._SESSION_MAX_BODY + 1), content_type="application/json")
    assert resp.status_code == 413
    assert resp.get_json() == {"error": "Payload too large"}
    assert seen == []


@pytest.mark.parametrize("body", [["x"], "x", 5])
def test_body_that_is_not_an_object_is_a_bad_request(client, seen, body):
    assert client.post("/api/auth/session", json=body).status_code == 400
    assert seen == []


def test_undeclared_length_uses_the_same_limit(app, client, seen):
    stream = io.BytesIO(_body(1024 * 1024))
    resp = client.post(
        "/api/auth/session", input_stream=stream, content_type="application/json",
        environ_overrides={"wsgi.input_terminated": True, "HTTP_TRANSFER_ENCODING": "chunked"},
    )
    assert resp.status_code == 400  # cut at the limit, so no longer valid JSON
    assert stream.tell() == app._SESSION_MAX_BODY
    assert seen == []


def test_other_routes_keep_the_general_limit(app):
    assert app.app.config["MAX_CONTENT_LENGTH"] > app._SESSION_MAX_BODY
    with app.app.test_request_context("/api/entities", method="POST"):
        assert app.request.max_content_length == app.app.config["MAX_CONTENT_LENGTH"]


def test_largest_accepted_token_fits_in_the_body(app):
    from keycloak_auth import MAX_TOKEN_LENGTH

    assert MAX_TOKEN_LENGTH + len('{"token": ""}') <= app._SESSION_MAX_BODY
