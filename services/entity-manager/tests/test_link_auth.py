"""Datalogger link secrets and the two gates: pairing codes, credentials, internal secret."""
import logging
import re
from contextlib import contextmanager
from unittest.mock import patch

import pytest
from flask import Flask

from tests.telemetry_fakes import FakeConn, FakeState, fake_db, seed_datalogger

import dataloggers  # noqa: E402
import link_auth  # noqa: E402

DL_A = "11111111-1111-1111-1111-111111111111"
DL_B = "22222222-2222-2222-2222-222222222222"


class _Pool:
    """Records connections handed out and returned, as the pooled helpers do."""

    def __init__(self, state):
        self.state = state
        self.out = []
        self.back = []

    def get(self):
        conn = FakeConn(self.state)
        self.out.append(conn)
        return conn

    def put(self, conn):
        self.back.append(conn)


@contextmanager
def wired_link(state):
    pool = _Pool(state)
    with patch.object(link_auth, "get_db_connection_simple", pool.get), \
         patch.object(link_auth, "return_db_connection", pool.put), \
         patch.object(link_auth, "get_db_connection_with_tenant", fake_db(state)):
        yield pool


def _issue(state, dl_id, tenant):
    raw, h = link_auth.new_credential()
    state.credentials[h] = dict(datalogger_id=dl_id, tenant_id=tenant, credential_hash=h)
    return raw


def test_pairing_code_shape_and_entropy():
    code, h = link_auth.new_pairing_code()
    assert re.fullmatch(r"NKZ(-[0-9A-HJKMNP-TV-Z]{4}){4}", code) and len(h) == 64
    assert link_auth.hash_secret(link_auth.normalise_pairing_code(code.lower().replace("-", " "))) == h
    assert len({link_auth.new_pairing_code()[0] for _ in range(50)}) == 50


def test_normalise_accepts_every_written_form():
    body = "0123456789ABCDEF"
    assert link_auth.normalise_pairing_code("NKZ-0123-4567-89AB-CDEF") == body
    assert link_auth.normalise_pairing_code(body) == body
    assert link_auth.normalise_pairing_code("  nkz 0123 4567 89ab cdef ") == body
    # a body that itself starts with N, K, Z is not mistaken for the prefix
    assert link_auth.normalise_pairing_code("NKZ0123456789ABC") == "NKZ0123456789ABC"
    assert link_auth.normalise_pairing_code("NKZ-NKZ0-1234-5678-9ABC") == "NKZ0123456789ABC"


def test_normalise_rejects_wrong_length_or_alphabet():
    assert link_auth.normalise_pairing_code("NKZ-AAAA") is None
    assert link_auth.normalise_pairing_code("NKZ-IIII-AAAA-AAAA-AAAA") is None
    for bad in "ILOU":
        assert link_auth.normalise_pairing_code(f"NKZ-AAAA-AAAA-AAAA-AAA{bad}") is None
    assert link_auth.normalise_pairing_code("NKZ-AAAA-AAAA-AAAA-AAAA-AAAA") is None
    assert link_auth.normalise_pairing_code("") is None
    assert link_auth.normalise_pairing_code(None) is None
    assert link_auth.normalise_pairing_code(12345) is None
    assert link_auth.normalise_pairing_code("NKZ-AAAA-AAAA-AAAA-AAA!") is None


def test_credential_has_prefix_and_is_not_logged(caplog):
    raw, h = link_auth.new_credential()
    assert raw.startswith("nkz_dl_") and len(raw) >= 50
    assert h == link_auth.hash_secret(raw) and len(h) == 64
    assert raw != link_auth.new_credential()[0]
    st = FakeState()
    with wired_link(st), caplog.at_level(logging.DEBUG):
        assert link_auth.resolve_credential(raw) is None
    assert raw not in caplog.text and h not in caplog.text


def test_resolve_credential_unknown_or_malformed_is_none():
    st = FakeState()
    with wired_link(st) as pool:
        assert link_auth.resolve_credential(None) is None
        assert link_auth.resolve_credential("") is None
        assert link_auth.resolve_credential("nkz_pat_x") is None
        assert link_auth.resolve_credential(12345) is None
        assert link_auth.resolve_credential("nkz_dl_" + "x" * 5000) is None
        assert pool.out == []  # malformed input never reaches the database
        assert link_auth.resolve_credential("nkz_dl_unknown") is None
        assert len(pool.out) == 1 and pool.back == pool.out


def test_resolve_credential_returns_row_tenant_ignoring_headers():
    st = FakeState()
    dl_id = seed_datalogger(st, dl_id=DL_A, tenant="tenant-a")
    seed_datalogger(st, dl_id=DL_B, tenant="tenant-b")
    raw = _issue(st, dl_id, "tenant-a")
    app = Flask(__name__)
    headers = {"X-Tenant-ID": "tenant-b", "Fiware-Service": "tenant-b",
               "Authorization": "Bearer x", "X-API-Key": "k"}
    with wired_link(st), app.test_request_context("/", headers=headers):
        assert link_auth.resolve_credential(raw) == link_auth.LinkIdentity(dl_id, "tenant-a")


def test_resolve_credential_revoked_datalogger_is_none():
    st = FakeState()
    dl_id = seed_datalogger(st, dl_id=DL_A, tenant="tenant-a", status="revoked")
    raw = _issue(st, dl_id, "tenant-a")
    with wired_link(st):
        assert link_auth.resolve_credential(raw) is None


def test_resolve_credential_missing_datalogger_is_none():
    st = FakeState()
    raw = _issue(st, DL_A, "tenant-a")  # credential row without a datalogger row
    with wired_link(st):
        assert link_auth.resolve_credential(raw) is None


def test_resolve_credential_rechecks_the_hash(monkeypatch):
    # A lookup that answered with another row's hash must not authenticate.
    st = FakeState()
    dl_id = seed_datalogger(st, dl_id=DL_A, tenant="tenant-a")
    raw = _issue(st, dl_id, "tenant-a")
    other = dict(datalogger_id=dl_id, tenant_id="tenant-a", credential_hash="0" * 64)
    monkeypatch.setattr(link_auth, "lookup_by_hash", lambda *a: other)
    with wired_link(st):
        assert link_auth.resolve_credential(raw) is None


def test_lookup_sets_and_clears_gucs():
    st = FakeState()
    dl_id = seed_datalogger(st, dl_id=DL_A, tenant="tenant-a")
    raw = _issue(st, dl_id, "tenant-a")
    h = link_auth.hash_secret(raw)
    with wired_link(st) as pool:
        row = link_auth.lookup_by_hash("iot_datalogger_credentials", "credential_hash", h)
    assert row["tenant_id"] == "tenant-a"
    sets = [e for e in st.log if e[:2] == ("sql", "set_config")]
    assert sets == [("sql", "set_config", "app.current_tenant", "", True),
                    ("sql", "set_config", "app.datalogger_lookup_hash", h, True)]
    assert st.log[-1] == ("sql", "rollback")
    assert pool.out[0].gucs == {} and pool.back == pool.out
    assert ("sql", "commit") not in st.log


def test_lookup_returns_connection_and_rolls_back_on_error():
    st = FakeState()
    with wired_link(st) as pool:
        def boom(self, *a, **k):
            raise RuntimeError("db down")

        with patch.object(FakeConn, "cursor", boom):
            with pytest.raises(RuntimeError):
                link_auth.lookup_by_hash("iot_datalogger_credentials", "credential_hash", "a" * 64)
        assert pool.back == pool.out and st.log[-1] == ("sql", "rollback")


def test_lookup_pairing_code_table():
    st = FakeState()
    h = link_auth.hash_secret("0123456789ABCDEF")
    st.pairing_codes[h] = dict(id="c1", datalogger_id=DL_A, tenant_id="tenant-a", code_hash=h)
    with wired_link(st):
        assert link_auth.lookup_by_hash("iot_datalogger_pairing_codes", "code_hash", h)["id"] == "c1"
        assert link_auth.lookup_by_hash("iot_datalogger_pairing_codes", "code_hash", "f" * 64) is None


def test_lookup_rejects_any_other_table_or_column():
    st = FakeState()
    with wired_link(st) as pool:
        for table, column in (("iot_dataloggers", "id"),
                              ("iot_datalogger_credentials", "datalogger_id"),
                              ("iot_datalogger_credentials; DROP TABLE x", "credential_hash"),
                              ("iot_datalogger_credentials", "code_hash")):
            with pytest.raises(ValueError):
                link_auth.lookup_by_hash(table, column, "a" * 64)
        assert pool.out == []


def _gate(app, headers=None):
    with app.test_request_context("/", headers=headers or {}):
        with pytest.raises(dataloggers.ApiError) as exc:
            link_auth.require_gateway()
    return exc.value


def test_require_gateway(monkeypatch):
    app = Flask(__name__)
    monkeypatch.delenv("INTERNAL_SERVICE_SECRET", raising=False)
    unset = _gate(app, {"X-Internal-Service-Secret": "s3"})                   # unset secret
    assert unset.status == 503 and unset.body() == {"error": "gateway_auth"}
    monkeypatch.setenv("INTERNAL_SERVICE_SECRET", "s3")
    wrong = _gate(app, {"X-Internal-Service-Secret": "wrong"})                # wrong header
    assert wrong.status == 503 and wrong.body() == {"error": "gateway_auth"}
    missing = _gate(app)                                                      # missing header
    assert missing.status == 503 and missing.body() == {"error": "gateway_auth"}
    with app.test_request_context("/", headers={"X-Internal-Service-Secret": "s3"}):
        assert link_auth.require_gateway() is None


def test_require_gateway_empty_secret_never_passes(monkeypatch):
    app = Flask(__name__)
    monkeypatch.setenv("INTERNAL_SERVICE_SECRET", "")
    for headers in ({}, {"X-Internal-Service-Secret": ""}):
        assert _gate(app, headers).status == 503


def test_require_gateway_logs_one_error_without_the_secret_or_the_header(monkeypatch, caplog):
    app = Flask(__name__)
    monkeypatch.setenv("INTERNAL_SERVICE_SECRET", "expected-value-xyz")
    for headers in ({"X-Internal-Service-Secret": "presented-value-abc"}, {}):
        caplog.clear()
        with caplog.at_level(logging.DEBUG):
            _gate(app, headers)
        errors = [r for r in caplog.records if r.levelno == logging.ERROR]
        assert len(errors) == 1
        assert "expected-value-xyz" not in caplog.text and "presented-value-abc" not in caplog.text
        assert "expected_configured=True" in errors[0].getMessage()
        assert f"header_presented={bool(headers)}" in errors[0].getMessage()
    monkeypatch.delenv("INTERNAL_SERVICE_SECRET")
    caplog.clear()
    with caplog.at_level(logging.DEBUG):
        _gate(app, {"X-Internal-Service-Secret": "presented-value-abc"})
    assert "expected_configured=False" in caplog.text and "presented-value-abc" not in caplog.text
