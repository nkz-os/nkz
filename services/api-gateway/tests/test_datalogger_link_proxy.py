"""Datalogger link route: forwards four calls to entity-manager and nothing else."""
import hashlib
import io
import logging

import pytest

import fiware_api_gateway as gw

CRED = "nkz_dl_" + "a" * 43
BASE = "/api/datalogger-link/v1/"


@pytest.fixture(autouse=True)
def _fresh_limiter():
    for t in (gw._dl_link_window, gw._dl_pair_window, gw._dl_addr_window):
        t.clear()
    yield
    for t in (gw._dl_link_window, gw._dl_pair_window, gw._dl_addr_window):
        t.clear()


def _capture(monkeypatch, status=200, body=b'{"ok": true}', ctype="application/json"):
    seen = {"calls": 0}

    class R:
        content = body
        status_code = status
        headers = {"Content-Type": ctype}

    def fake(method, url, headers=None, params=None, data=None, timeout=None, allow_redirects=True):
        seen.update(method=method, url=url, headers=headers, params=params, data=data, timeout=timeout,
                    allow_redirects=allow_redirects)
        seen["calls"] += 1
        return R()

    monkeypatch.setattr(gw.requests, "request", fake)
    monkeypatch.setenv("INTERNAL_SERVICE_SECRET", "s3")
    return seen


def _no_catch_all(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("module catch-all reached")

    monkeypatch.setattr(gw, "auto_proxy_module", boom)
    for name, fn in list(gw.app.view_functions.items()):
        if fn is not gw.auto_proxy_module and getattr(fn, "__name__", "") == "auto_proxy_module":
            monkeypatch.setitem(gw.app.view_functions, name, boom)
    monkeypatch.setitem(gw.app.view_functions, "auto_proxy_module", boom)


def test_pair_forwards_without_session(client, monkeypatch):
    seen = _capture(monkeypatch)
    r = client.post(BASE + "pair", json={"code": "NKZ-AAAA-AAAA-AAAA-AAAA"})
    assert r.status_code == 200
    assert seen["url"] == f"{gw.ENTITY_MANAGER_URL}/internal/datalogger-link/v1/pair"
    assert seen["method"] == "POST" and seen["timeout"] == 30


def test_only_three_headers_reach_upstream(client, monkeypatch):
    seen = _capture(monkeypatch)
    client.put(BASE + "declaration", json={}, headers={
        "X-Datalogger-Credential": CRED, "Authorization": "Bearer x", "Cookie": "nkz_token=y",
        "X-Tenant-ID": "tenant-b", "X-User-ID": "u", "X-User-Roles": "PlatformAdmin",
        "X-Internal-Service-Secret": "client"})
    assert set(seen["headers"]) == {"Content-Type", "X-Datalogger-Credential", "X-Internal-Service-Secret"}
    assert seen["headers"]["X-Internal-Service-Secret"] == "s3"
    assert seen["headers"]["X-Datalogger-Credential"] == CRED


def test_routing_forwards_query(client, monkeypatch):
    seen = _capture(monkeypatch)
    r = client.get(BASE + "routing?version=3&hash=h&declarationHash=d", headers={"X-Datalogger-Credential": CRED})
    assert r.status_code == 200
    assert dict(seen["params"]) == {"version": "3", "hash": "h", "declarationHash": "d"}
    assert seen["method"] == "GET"


@pytest.mark.parametrize("call,method", [("declaration", "put"), ("routing", "get"), ("applied", "post")])
def test_credentialed_calls_need_the_header(client, monkeypatch, call, method):
    seen = _capture(monkeypatch)
    r = getattr(client, method)(BASE + call)
    assert r.status_code == 401 and seen["calls"] == 0


def test_unknown_call_and_wrong_method(client, monkeypatch):
    seen = _capture(monkeypatch)
    h = {"X-Datalogger-Credential": CRED}
    assert client.get(BASE + "other", headers=h).status_code == 404
    assert client.get(BASE + "pair", headers=h).status_code == 405
    assert client.post(BASE + "routing", headers=h).status_code == 405
    assert client.delete(BASE + "applied", headers=h).status_code == 405
    assert seen["calls"] == 0


@pytest.mark.parametrize("path", [
    "/api/datalogger-link/v1/pair/x", "/api/datalogger-link/v1/", "/api/datalogger-link/v1",
    "/api/datalogger-link/v2/pair", "/api/datalogger-link/", "/api/datalogger-link",
    "/api/datalogger-link//v1/pair", "/api/datalogger-link//v1/routing", "/api/datalogger-link///",
    "/api/datalogger-link//", "/api/datalogger-link/v1//pair",
    "/api/datalogger-link/v1/pair/", "/api/datalogger-link/V1/pair", "/api/datalogger-link/v1/Pair",
    "/api/datalogger-link/v1/pair%2Fx", "/api/datalogger-link/v1%2Fpair", "/api/datalogger-link/v1/pair%00",
])
@pytest.mark.parametrize("method", ["get", "post", "put", "patch", "delete"])
@pytest.mark.parametrize("with_header", [True, False])
def test_deeper_or_bare_paths_never_reach_the_module_catch_all(client, monkeypatch, path, method, with_header):
    seen = _capture(monkeypatch)
    _no_catch_all(monkeypatch)
    headers = {"X-Datalogger-Credential": CRED} if with_header else {}
    r = getattr(client, method)(path, headers=headers)
    assert r.status_code in (404, 405)
    assert seen["calls"] == 0


def test_encoded_request_target_is_refused(client, monkeypatch):
    """The server decodes %2F in the path; the raw request target still shows it."""
    seen = _capture(monkeypatch)
    r = client.post(BASE + "pair", environ_overrides={"RAW_URI": "/api/datalogger-link/v1%2Fpair"})
    assert r.status_code == 404 and seen["calls"] == 0
    r = client.post(BASE + "pair", environ_overrides={"RAW_URI": "/api/datalogger-link/v1/pair?x=%20"})
    assert r.status_code == 200


@pytest.mark.parametrize("path", [
    "/api/datalogger-link/v1/../sensors", "/api/datalogger-link/v1/%2e%2e/pair",
    "/api/datalogger-link/v1/%252e%252e/pair", "/api/datalogger-link/v1/./pair",
])
def test_dot_segments_refused(client, monkeypatch, path):
    seen = _capture(monkeypatch)
    r = client.post(path, headers={"X-Datalogger-Credential": CRED})
    assert r.status_code == 400 and seen["calls"] == 0


@pytest.mark.parametrize("path", ["/api/sensors/dataloggers", "/api/ngsi-ld/v1/entities", "/health",
                                  "/api/datalogger-linkx/v1/pair", "/api/datalogger-links/v1/pair",
                                  "/api//datalogger-link/v1/pair", "/api/modules/x"])
def test_credential_refused_on_any_other_path(client, monkeypatch, path):
    seen = _capture(monkeypatch)
    r = client.get(path, headers={"X-Datalogger-Credential": CRED})
    assert r.status_code == 401 and r.get_json() == {"error": "unauthorized"}
    assert seen["calls"] == 0
    assert CRED not in r.get_data(as_text=True)


def test_credential_refused_even_when_empty_and_for_options(client, monkeypatch):
    seen = _capture(monkeypatch)
    assert client.get("/health", headers={"X-Datalogger-Credential": ""}).status_code == 401
    assert client.options("/api/sensors/x", headers={"X-Datalogger-Credential": CRED}).status_code == 401
    assert seen["calls"] == 0


def test_requests_without_the_header_are_untouched(client):
    assert client.get("/health").status_code == 200


def test_missing_internal_secret_is_503(client, monkeypatch):
    seen = _capture(monkeypatch)
    monkeypatch.setenv("INTERNAL_SERVICE_SECRET", "")
    r = client.post(BASE + "pair", json={})
    assert r.status_code == 503 and seen["calls"] == 0


def test_pair_limit_per_origin(client, monkeypatch):
    _capture(monkeypatch)
    codes = [client.post(BASE + "pair", json={}).status_code for _ in range(11)]
    assert codes[:10] == [200] * 10 and codes[10] == 429


def test_pair_limit_is_per_address_not_per_credential(client, monkeypatch):
    _capture(monkeypatch)
    for i in range(10):
        client.post(BASE + "pair", json={}, headers={"X-Datalogger-Credential": f"nkz_dl_{i}" * 5})
    assert client.post(BASE + "pair", json={}).status_code == 429


def test_credentialed_limit_per_key(client, monkeypatch):
    seen = _capture(monkeypatch)
    h = {"X-Datalogger-Credential": CRED}
    codes = [client.get(BASE + "routing", headers=h).status_code for _ in range(31)]
    assert codes[:30] == [200] * 30 and codes[30] == 429
    other = {"X-Datalogger-Credential": "nkz_dl_" + "b" * 43}
    assert client.get(BASE + "routing", headers=other).status_code == 200
    assert seen["calls"] == 31
    keys = list(gw._dl_link_window)
    assert keys.count(hashlib.sha256(CRED.encode()).hexdigest()) == 1 and CRED not in " ".join(keys)


def test_limit_holds_within_a_window_and_resets_after(monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(gw.time, "monotonic", lambda: t[0])
    assert all(gw._dl_link_allow("k", 2) for _ in range(2))
    assert not gw._dl_link_allow("k", 2)
    t[0] += 59.9
    assert not gw._dl_link_allow("k", 2)
    t[0] += 0.2
    assert gw._dl_link_allow("k", 2) and gw._dl_link_allow("k", 2) and not gw._dl_link_allow("k", 2)


def test_window_uses_the_monotonic_clock(monkeypatch):
    """A wall-clock step cannot pin or expire a window."""
    monkeypatch.setattr(gw.time, "time", lambda: 1e12)
    assert gw._dl_link_allow("k", 1)
    monkeypatch.setattr(gw.time, "time", lambda: 0.0)
    assert not gw._dl_link_allow("k", 1)


@pytest.mark.parametrize("table_name", ["_dl_link_window", "_dl_pair_window", "_dl_addr_window"])
def test_key_state_is_fixed_size(monkeypatch, table_name):
    table = getattr(gw, table_name)
    for _ in range(600):
        assert gw._dl_link_allow("k", 10**6, table)
    state = table["k"]
    assert isinstance(state, tuple) and len(state) == 2 and state[1] == 600
    assert not hasattr(state, "append")


def test_eviction_drops_the_oldest_key_at_the_cap():
    for i in range(gw._DL_LINK_MAX_KEYS):
        gw._dl_link_allow(f"k{i}", 10)
    gw._dl_link_allow("k0", 10)  # touched: now the newest
    gw._dl_link_allow("new", 10)
    assert "k1" not in gw._dl_link_window and "k0" in gw._dl_link_window and "new" in gw._dl_link_window
    assert len(gw._dl_link_window) == gw._DL_LINK_MAX_KEYS


@pytest.mark.parametrize("call,method,path_q", [("pair", "post", "pair?x=1"), ("declaration", "put", "declaration?x=1"),
                                                ("applied", "post", "applied?x=1")])
def test_query_is_forwarded_only_on_routing(client, monkeypatch, call, method, path_q):
    seen = _capture(monkeypatch)
    getattr(client, method)(BASE + path_q, json={}, headers={"X-Datalogger-Credential": CRED})
    assert seen["calls"] == 1 and seen["params"] is None


def test_limiter_keys_are_bounded(monkeypatch):
    for i in range(gw._DL_LINK_MAX_KEYS + 50):
        gw._dl_link_allow(f"k{i}", 10)
    assert len(gw._dl_link_window) <= gw._DL_LINK_MAX_KEYS
    assert "k0" not in gw._dl_link_window and f"k{gw._DL_LINK_MAX_KEYS + 49}" in gw._dl_link_window


def test_body_over_limit_is_413(client, monkeypatch):
    seen = _capture(monkeypatch)
    h = {"X-Datalogger-Credential": CRED}
    r = client.put(BASE + "declaration", data=b"x" * (1048576 + 1), headers=h)
    assert r.status_code == 413 and seen["calls"] == 0
    r = client.put(BASE + "declaration", data=b"x" * 1048576, headers=h)
    assert r.status_code == 200 and len(seen["data"]) == 1048576


def test_body_limit_checked_before_reading(client, monkeypatch):
    """Declared length over the limit is refused without reading a byte of the body."""
    seen = _capture(monkeypatch)

    class Unreadable(io.BytesIO):
        def read(self, *a, **k):
            raise AssertionError("body read")

        readline = readinto = read

    r = client.put(BASE + "declaration", headers={"X-Datalogger-Credential": CRED}, input_stream=Unreadable(b"x"),
                   environ_overrides={"CONTENT_LENGTH": "1048577"})
    assert r.status_code == 413 and seen["calls"] == 0


def test_chunked_body_over_limit_is_413(client, monkeypatch):
    seen = _capture(monkeypatch)
    r = client.put(BASE + "declaration", input_stream=io.BytesIO(b"x" * 1200000),
                   headers={"X-Datalogger-Credential": CRED}, environ_overrides={"CONTENT_LENGTH": "", "wsgi.input_terminated": True})
    assert r.status_code == 413 and seen["calls"] == 0


@pytest.mark.parametrize("status,body", [(401, b'{"error":"pairing_failed"}'), (409, b'{"error":"mqtt_username_mismatch"}'),
                                        (422, b'{"error":"declaration_rejected","reason":"invalid"}'), (204, b""),
                                        (200, b'{"status":"unchanged"}')])
def test_upstream_status_and_body_pass_through(client, monkeypatch, status, body):
    _capture(monkeypatch, status=status, body=body)
    r = client.post(BASE + "pair", json={})
    assert r.status_code == status and r.get_data() == body
    assert r.headers["Content-Type"].startswith("application/json")


def test_upstream_failure_is_502_without_url_or_credential(client, monkeypatch, caplog):
    def fail(*a, **k):
        raise gw.requests.exceptions.ConnectionError(f"boom {gw.ENTITY_MANAGER_URL} {CRED}")

    monkeypatch.setattr(gw.requests, "request", fail)
    monkeypatch.setenv("INTERNAL_SERVICE_SECRET", "s3")
    with caplog.at_level(logging.DEBUG):
        r = client.put(BASE + "declaration", json={}, headers={"X-Datalogger-Credential": CRED})
    assert r.status_code == 502 and r.get_json() == {"error": "Internal service connection error"}
    assert gw.ENTITY_MANAGER_URL not in r.get_data(as_text=True)
    assert CRED not in caplog.text and gw.ENTITY_MANAGER_URL not in caplog.text


def test_upstream_timeout_is_502(client, monkeypatch):
    def fail(*a, **k):
        raise gw.requests.exceptions.Timeout("t")

    monkeypatch.setattr(gw.requests, "request", fail)
    monkeypatch.setenv("INTERNAL_SERVICE_SECRET", "s3")
    assert client.post(BASE + "pair", json={}).status_code == 502


def test_no_cors_headers_on_link_routes(client, monkeypatch):
    _capture(monkeypatch)
    origin = sorted(gw.ALLOWED_ORIGINS)[0]
    r = client.post(BASE + "pair", json={}, headers={"Origin": origin})
    assert "Access-Control-Allow-Origin" not in r.headers
    r = client.options(BASE + "pair", headers={"Origin": origin})
    assert "Access-Control-Allow-Origin" not in r.headers


def test_log_filter_redacts_credential():
    rec = logging.LogRecord("x", logging.INFO, "f", 1, f"cred {CRED}", None, None)
    gw.PatSanitizingFilter().filter(rec)
    assert CRED not in rec.getMessage() and "nkz_dl_[REDACTED]" in rec.getMessage()


def test_log_filter_redacts_credential_in_args():
    rec = logging.LogRecord("x", logging.INFO, "f", 1, "cred %s", (CRED,), None)
    gw.PatSanitizingFilter().filter(rec)
    assert CRED not in rec.getMessage()


def test_pat_redaction_still_works():
    pat = "nkz_pat_" + "b" * 40
    rec = logging.LogRecord("x", logging.INFO, "f", 1, f"tok {pat}", None, None)
    gw.PatSanitizingFilter().filter(rec)
    assert pat not in rec.getMessage() and "nkz_pat_[REDACTED]" in rec.getMessage()


def test_filter_is_on_the_root_handlers():
    """A filter on the root logger alone never sees records from named loggers."""
    assert any(isinstance(f, gw.PatSanitizingFilter) for h in logging.getLogger().handlers for f in h.filters)


def test_pair_exchange_leaves_no_secret_in_logs(client, monkeypatch, caplog):
    secrets = ["nkz_dl_" + "z" * 43, "mqtt-pass-Zq81xk", "NKZ-ABCD-EFGH-JKMN-PQRS"]
    _capture(monkeypatch, status=200, body=('{"credential": "%s", "mqtt": {"password": "%s"}}' % (secrets[0], secrets[1])).encode())
    with caplog.at_level(logging.DEBUG):
        client.post(BASE + "pair", json={"code": secrets[2]})
        client.put(BASE + "declaration?code=" + secrets[2], json={}, headers={"X-Datalogger-Credential": secrets[0]})
        client.get(BASE + "other", headers={"X-Datalogger-Credential": secrets[0]})
        client.get("/health", headers={"X-Datalogger-Credential": secrets[0]})
    for s in secrets:
        assert s not in caplog.text


# ---- fix round 1 -----------------------------------------------------------

def _addr(ip):
    return {"environ_overrides": {"REMOTE_ADDR": ip}}


def test_garbage_credentials_do_not_reset_the_pair_counter(client, monkeypatch):
    seen = _capture(monkeypatch)
    monkeypatch.setattr(gw, "_DL_LINK_ADDRESS_LIMIT", 10**9)
    for _ in range(10):
        assert client.post(BASE + "pair", json={}).status_code == 200
    assert client.post(BASE + "pair", json={}).status_code == 429
    for i in range(gw._DL_LINK_MAX_KEYS + 50):
        client.get(BASE + "routing", headers={"X-Datalogger-Credential": f"nkz_dl_{i:040d}"})
    assert client.post(BASE + "pair", json={}).status_code == 429


def test_address_limit_stops_rotating_credentials(client, monkeypatch):
    seen = _capture(monkeypatch)
    monkeypatch.setattr(gw, "_DL_LINK_ADDRESS_LIMIT", 20)
    codes = [client.get(BASE + "routing", headers={"X-Datalogger-Credential": f"nkz_dl_{i:040d}"}).status_code
             for i in range(25)]
    assert codes == [200] * 20 + [429] * 5
    assert seen["calls"] == 20
    assert client.post(BASE + "pair", json={}).status_code == 429 and seen["calls"] == 20


def test_address_limit_applies_before_body_read(client, monkeypatch):
    seen = _capture(monkeypatch)
    monkeypatch.setattr(gw, "_DL_LINK_ADDRESS_LIMIT", 1)
    client.post(BASE + "pair", json={})

    class Unreadable(io.BytesIO):
        def read(self, *a, **k):
            raise AssertionError("body read")

        readline = readinto = read

    r = client.put(BASE + "declaration", headers={"X-Datalogger-Credential": CRED}, input_stream=Unreadable(b"x"),
                   environ_overrides={"CONTENT_LENGTH": "1"})
    assert r.status_code == 429 and seen["calls"] == 1


def test_addresses_are_independent(client, monkeypatch):
    seen = _capture(monkeypatch)
    monkeypatch.setattr(gw, "_DL_LINK_ADDRESS_LIMIT", 3)
    for _ in range(3):
        assert client.post(BASE + "pair", json={}, **_addr("203.0.113.1")).status_code == 200
    assert client.post(BASE + "pair", json={}, **_addr("203.0.113.1")).status_code == 429
    assert client.post(BASE + "pair", json={}, **_addr("203.0.113.2")).status_code == 200


def test_flooding_other_keys_does_not_reset_an_address_counter(monkeypatch):
    for _ in range(5):
        gw._dl_link_allow("a", 5, gw._dl_addr_window)
    assert not gw._dl_link_allow("a", 5, gw._dl_addr_window)
    for i in range(gw._DL_LINK_MAX_KEYS + 50):
        gw._dl_link_allow(f"k{i}", 10)
        gw._dl_link_allow(f"p{i}", 10, gw._dl_pair_window)
    assert not gw._dl_link_allow("a", 5, gw._dl_addr_window)


@pytest.mark.parametrize("raw,expected", [(None, 600), ("", 600), ("abc", 600), ("0", 600), ("-5", 600),
                                          ("1.5", 600), ("250", 250), (" 7 ", 7)])
def test_address_limit_variable(raw, expected):
    assert gw._dl_link_address_limit(raw) == expected
    assert gw._DL_LINK_ADDRESS_LIMIT == 600


class _ShortReader(io.RawIOBase):
    """A stream whose reads return at most 1000 bytes."""

    def __init__(self, data):
        self._buf = io.BytesIO(data)

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self._buf.tell()

    def seek(self, *a):
        return self._buf.seek(*a)

    def readinto(self, b):
        chunk = self._buf.read(min(len(b), 1000))
        b[: len(chunk)] = chunk
        return len(chunk)

    def read(self, n=-1):
        return self._buf.read(1000 if n < 0 else min(n, 1000))


def test_short_reading_stream_is_read_whole(client, monkeypatch):
    seen = _capture(monkeypatch)
    data = bytes(range(256)) * 20
    r = client.put(BASE + "declaration", input_stream=_ShortReader(data),
                   headers={"X-Datalogger-Credential": CRED},
                   environ_overrides={"CONTENT_LENGTH": str(len(data))})
    assert r.status_code == 200 and seen["data"] == data


def test_short_reading_oversized_stream_is_413(client, monkeypatch):
    seen = _capture(monkeypatch)
    data = b"x" * (1048576 + 5000)
    r = client.put(BASE + "declaration", input_stream=_ShortReader(data),
                   headers={"X-Datalogger-Credential": CRED},
                   environ_overrides={"CONTENT_LENGTH": "", "wsgi.input_terminated": True})
    assert r.status_code == 413 and seen["calls"] == 0


def test_upstream_redirect_is_502_and_not_followed(client, monkeypatch):
    seen = _capture(monkeypatch, status=302, body=b"")
    r = client.put(BASE + "declaration", json={}, headers={"X-Datalogger-Credential": CRED})
    assert r.status_code == 502 and r.get_json() == {"error": "Internal service connection error"}
    assert seen["calls"] == 1 and seen["allow_redirects"] is False
    assert "Location" not in r.headers


def test_route_without_raw_target_in_environ(client, monkeypatch):
    seen = _capture(monkeypatch)
    env = {"RAW_URI": None, "REQUEST_URI": None}
    assert client.post(BASE + "pair", json={}, environ_overrides=env).status_code == 200
    assert client.post(BASE + "pair/x", environ_overrides=env).status_code == 404
    assert client.get(BASE + "other", environ_overrides=env).status_code == 404
    assert seen["calls"] == 1


# --- Cache-Control: no-store on every answer of the link endpoint ---

_ROUTE_CALLS = [("pair", "post"), ("declaration", "put"), ("routing", "get"), ("applied", "post")]


def _call(client, call, method, **kw):
    headers = kw.pop("headers", {})
    if call != "pair":
        headers = {"X-Datalogger-Credential": CRED, **headers}
    return getattr(client, method)(BASE + call, headers=headers, **kw)


@pytest.mark.parametrize("call,method", _ROUTE_CALLS)
@pytest.mark.parametrize("status", [200, 204, 404, 422, 500, 503])
def test_proxied_answers_are_no_store(client, monkeypatch, call, method, status):
    _capture(monkeypatch, status=status, body=b"" if status == 204 else b'{"a": 1}')
    r = _call(client, call, method)
    assert r.status_code == status
    assert r.headers.get("Cache-Control") == "no-store"


def test_own_answers_are_no_store(client, monkeypatch):
    # unreachable upstream
    def fail(*a, **k):
        raise gw.requests.exceptions.ConnectionError("x")

    monkeypatch.setattr(gw.requests, "request", fail)
    monkeypatch.setenv("INTERNAL_SERVICE_SECRET", "s3")
    r = _call(client, "pair", "post", json={})
    assert r.status_code == 502 and r.headers.get("Cache-Control") == "no-store"
    # timeout
    def slow(*a, **k):
        raise gw.requests.exceptions.Timeout("t")

    monkeypatch.setattr(gw.requests, "request", slow)
    r = _call(client, "pair", "post", json={})
    assert r.status_code == 502 and r.headers.get("Cache-Control") == "no-store"
    # oversized body
    _capture(monkeypatch)
    r = _call(client, "declaration", "put", data=b"x" * (1048576 + 1))
    assert r.status_code == 413 and r.headers.get("Cache-Control") == "no-store"
    # missing credential, unknown call, wrong method
    assert _call(client, "routing", "get", headers={"X-Datalogger-Credential": ""}).headers.get("Cache-Control") == "no-store"
    r = client.get(BASE + "other", headers={"X-Datalogger-Credential": CRED})
    assert r.status_code == 404 and r.headers.get("Cache-Control") == "no-store"
    r = client.get(BASE + "pair")
    assert r.status_code == 405 and r.headers.get("Cache-Control") == "no-store"
    # missing internal secret
    monkeypatch.delenv("INTERNAL_SERVICE_SECRET", raising=False)
    r = _call(client, "pair", "post", json={})
    assert r.status_code == 503 and r.headers.get("Cache-Control") == "no-store"


def test_rate_limited_answers_are_no_store(client, monkeypatch):
    _capture(monkeypatch)
    last = None
    for _ in range(gw._DL_LINK_PAIR_LIMIT + 1):
        last = client.post(BASE + "pair", json={})
    assert last.status_code == 429 and last.headers.get("Cache-Control") == "no-store"


def test_other_routes_do_not_get_the_header_from_this_change(client, monkeypatch):
    _capture(monkeypatch)
    r = client.get("/health")
    assert "no-store" not in r.headers.get("Cache-Control", "")
