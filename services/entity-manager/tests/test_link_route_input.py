"""The logger routes: the 401 body, the size and depth of the body `pair` reads, and the shape of an output uid."""
import io
import json

from tests.test_link_declaration import URL, put, run, seeded  # isort: skip
from tests.test_link_pairing import DL, PAIR, SECRET, UNIFORM, USER, app_client, linked, new_code, pair  # isort: skip
from tests.test_link_routing import (  # isort: skip
    APPLIED, CRED, DECLARATION, GATEWAY, ROUTING, decl_for_legacy, env, link, put as put_routing, report,
    stop, world)

DEEP = ("[" * 2000 + "]" * 2000).encode()      # 4000 bytes: within every cap, beyond the interpreter's recursion limit


# -- M2 -------------------------------------------------------------------------------

def test_the_401_body_is_exactly_lower_case_unauthorized(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        no_credential = {**GATEWAY}
        bad_credential = {**GATEWAY, "X-Datalogger-Credential": "nkz_dl_unknown"}
        answers = [
            c.put(URL, headers=no_credential, data=b"{}", content_type="application/json"),
            c.put(URL, headers=bad_credential, data=b"{}", content_type="application/json"),
            c.get(ROUTING, headers=no_credential),
            c.get(ROUTING, headers=bad_credential),
            c.post(APPLIED, headers=bad_credential, data=b"{}", content_type="application/json"),
            c.post(PAIR, headers=GATEWAY, data=b"{}", content_type="application/json"),   # right secret, bad body: pairing_failed
        ]
    assert [r.status_code for r in answers] == [401] * 6
    assert [r.get_json() for r in answers] == [{"error": "unauthorized"}] * 5 + [{"error": "pairing_failed"}]


class _Unreadable(io.BytesIO):
    """A request body that fails the test if anything reads it."""
    def read(self, *a, **k):
        raise AssertionError("the body was read before the internal-secret gate")


def test_a_failed_secret_check_is_a_503_gateway_auth_and_reads_nothing(monkeypatch):
    st = seeded()
    routes = [("put", URL), ("get", ROUTING), ("post", APPLIED), ("post", PAIR)]
    credential = {"X-Datalogger-Credential": "nkz_dl_unknown"}
    with linked(st, monkeypatch):
        c = app_client()
        for method, url in routes:
            for headers in ({}, {"X-Internal-Service-Secret": "nope"}, {"X-Internal-Service-Secret": ""}):
                r = getattr(c, method)(url, headers={**headers, **credential}, content_type="application/json",
                                       input_stream=_Unreadable(b"{}"))
                assert (r.status_code, r.get_json()) == (503, {"error": "gateway_auth"}), (method, url, headers)
        monkeypatch.delenv("INTERNAL_SERVICE_SECRET")                     # unset on this side
        for method, url in routes:
            r = getattr(c, method)(url, headers={**GATEWAY, **credential}, content_type="application/json",
                                   input_stream=_Unreadable(b"{}"))
            assert (r.status_code, r.get_json()) == (503, {"error": "gateway_auth"}), (method, url)


def test_a_right_secret_with_a_bad_credential_is_still_401(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        r = c.get(ROUTING, headers={**GATEWAY, "X-Datalogger-Credential": "nkz_dl_unknown"})
    assert (r.status_code, r.get_json()) == (401, {"error": "unauthorized"})


# -- M3 / M4: pair ---------------------------------------------------------------------

def post_pair(c, data=None, stream=None, length=None):
    headers = {"X-Internal-Service-Secret": SECRET}
    if length is not None:
        headers["Content-Length"] = str(length)
    if stream is not None:
        return c.post(PAIR, headers=headers, content_type="application/json", input_stream=io.BytesIO(stream))
    return c.post(PAIR, headers=headers, content_type="application/json", data=data)


def test_pair_refuses_a_body_over_4096_bytes_declared_or_streamed(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        code = new_code(c)["code"]
        padding = json.dumps({"code": code, "installId": "i", "software": {"name": "n", "version": "v"},
                              "pad": "x" * 5000})
        declared = post_pair(c, data=padding)                                   # Content-Length says it is large
        streamed = post_pair(c, stream=padding.encode())                        # no Content-Length at all
        assert (declared.status_code, declared.get_json()) == (413, {"error": "too_large"})
        assert (streamed.status_code, streamed.get_json()) == (413, {"error": "too_large"})
        assert all(row["used_at"] is None for row in st.pairing_codes.values())   # the code was not touched
        assert pair(c, code, username=USER).status_code == 200                                 # control: a normal body still pairs


def test_pair_with_deeply_nested_json_is_the_normal_pairing_failure(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        r = post_pair(app_client(), data=DEEP)
    assert (r.status_code, r.get_json()) == (401, UNIFORM)


# -- M4: declaration and applied ---------------------------------------------------------

def test_declaration_with_deeply_nested_json_is_422(monkeypatch):
    st = seeded()
    r = run(st, monkeypatch, lambda c: put(c, raw=DEEP))
    assert r.status_code == 422 and r.get_json()["error"] == "declaration_rejected"
    assert st.declared_sensors == {}


def test_applied_with_deeply_nested_json_is_400(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        r = report(c, None, raw=DEEP)
    assert (r.status_code, r.get_json()) == (400, {"error": "invalid_report"})


# -- M5 ------------------------------------------------------------------------------------

def test_stop_output_needs_the_uuid_shape(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        put_routing(c)
        routed = dict(st.routed_outputs)
        for bad in ("x", "never-routed-output", "11111111-1111-1111-1111", "z" * 36, "1" * 200):
            assert stop(c, bad).status_code == 400, bad
        assert st.routed_outputs == routed
        before = len(st.routing_history)
        assert stop(c, "aaaaaaaa-0000-4000-8000-0000000000aa").status_code == 204    # control
        assert len(st.routing_history) == before + 1


# -- answers that carry secrets are not stored --------------------------------------------

def _no_store(*responses):
    for r in responses:
        assert r.headers.get("Cache-Control") == "no-store", (r.status_code, dict(r.headers))


def test_pair_answers_are_not_storable(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        code = new_code(c)["code"]
        ok = pair(c, code, username=USER)
        refused = pair(c, "NKZ-AAAA-AAAA-AAAA-AAAA")
        gate = pair(c, code, secret=None)
        too_large = post_pair(c, data=json.dumps({"pad": "x" * 5000}))
    assert [r.status_code for r in (ok, refused, gate, too_large)] == [200, 401, 503, 413]
    _no_store(ok, refused, gate, too_large)


def test_declaration_answers_are_not_storable(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        ok = c.put(DECLARATION, headers={**GATEWAY, "X-Datalogger-Credential": CRED},
                   content_type="application/json", data=json.dumps(decl_for_legacy()))
        bad = c.put(DECLARATION, headers={**GATEWAY, "X-Datalogger-Credential": "nkz_dl_unknown"},
                    data=b"{}", content_type="application/json")
        gate = c.put(DECLARATION, headers={"X-Datalogger-Credential": CRED}, data=b"{}",
                     content_type="application/json")
    assert [r.status_code for r in (ok, bad, gate)] == [200, 401, 503]
    _no_store(ok, bad, gate)


def test_routing_answers_are_not_storable(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        put_routing(c)
        ok = c.get(ROUTING, headers={**GATEWAY, "X-Datalogger-Credential": CRED})
        bad = c.get(ROUTING, headers={**GATEWAY, "X-Datalogger-Credential": "nkz_dl_unknown"})
        gate = c.get(ROUTING)
    assert [r.status_code for r in (ok, bad, gate)] == [200, 401, 503]
    _no_store(ok, bad, gate)


def test_applied_answers_are_not_storable(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        put_routing(c)
        headers = {**GATEWAY, "X-Datalogger-Credential": CRED}
        ok = report(c, {"version": 1, "hash": link(st)["routing_hash"], "result": "applied",
                        "reason": None, "details": []})
        bad = c.post(APPLIED, headers={**GATEWAY, "X-Datalogger-Credential": "nkz_dl_unknown"},
                     data=b"{}", content_type="application/json")
        too_big = c.post(APPLIED, headers=headers, data=b"x" * 70000, content_type="application/json")
        gate = c.post(APPLIED, data=b"{}", content_type="application/json")
    assert [r.status_code for r in (ok, bad, too_big, gate)] == [204, 401, 413, 503]
    _no_store(ok, bad, too_big, gate)
