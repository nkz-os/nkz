"""Datalogger pairing: an installer asks for a one-time code, the logger redeems it through the gateway."""
import json
import logging
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from flask import Flask, g

from tests.telemetry_fakes import (AUTH, TENANT, FakeConn, FakeState, fake_db, seed_datalogger,
                                   seed_device, wired)

import dataloggers  # noqa: E402
import link_auth  # noqa: E402
import link_routing  # noqa: E402
import link_store  # noqa: E402

DL = "11111111-1111-1111-1111-111111111111"
USER = "dl_aaaaaaaaaaaaaaaa"
SECRET = "internal-test-secret"
PAIR = "/internal/datalogger-link/v1/pair"
CODE_URL = f"/api/sensors/dataloggers/{DL}/pairing-code"
UNIFORM = {"error": "pairing_failed"}


class _Pool:
    def __init__(self, state):
        self.state = state

    def get(self):
        return FakeConn(self.state)

    def put(self, conn):
        pass


@contextmanager
def linked(state, monkeypatch):
    """`wired` plus the link modules on the same fake database."""
    monkeypatch.setenv("INTERNAL_SERVICE_SECRET", SECRET)
    pool = _Pool(state)
    with wired(state) as doubles, \
            patch.object(link_store, "get_db_connection_with_tenant", fake_db(state)), \
            patch.object(link_routing, "get_db_connection_with_tenant", fake_db(state)), \
            patch.object(link_auth, "get_db_connection_with_tenant", fake_db(state)), \
            patch.object(link_auth, "get_db_connection_simple", pool.get), \
            patch.object(link_auth, "return_db_connection", pool.put):
        yield doubles


def app_client(roles=("TenantAdmin",)):
    import blueprints.sensors as sensors
    from blueprints.datalogger_link import link_bp

    app = Flask(__name__)

    @app.before_request
    def _seed_identity():
        g.tenant = TENANT
        g.current_user = {"tenant_id": TENANT, "user_id": "u1"}
        g.user_id = "u1"
        g.roles = list(roles)

    app.register_blueprint(sensors.sensors_bp)
    app.register_blueprint(link_bp)
    return app.test_client()


def new_code(c, body=None):
    r = c.post(CODE_URL, headers=AUTH, content_type="application/json", data=json.dumps(body or {}))
    assert r.status_code == 201, r.get_json()
    return r.get_json()


def pair(c, code, username=None, install="inst-1", headers=None, secret=SECRET, dl=None):
    h = {"X-Internal-Service-Secret": secret} if secret is not None else {}
    h.update(headers or {})
    body = {"code": code, "installId": install, "mqttUsername": username,
            "software": {"name": "datak", "version": "1.0"}}
    return c.post(PAIR, headers=h, content_type="application/json", data=json.dumps(body))


def seeded():
    st = FakeState()
    seed_datalogger(st, dl_id=DL, username=USER)
    return st


def test_pairing_code_needs_installer(monkeypatch):
    import blueprints.sensors as sensors
    st = seeded()
    with linked(st, monkeypatch), patch.object(sensors, "_get_user_roles", return_value=["Farmer"]):
        r = app_client(roles=("Farmer",)).post(CODE_URL, headers=AUTH, content_type="application/json",
                                               data="{}")
    assert r.status_code == 403
    assert st.pairing_codes == {}


def test_new_logger_defaults_to_issue_password_and_platform_state(monkeypatch, caplog):
    st = seeded()
    with linked(st, monkeypatch), caplog.at_level(logging.DEBUG):
        c = app_client()
        issued = new_code(c)
        assert issued["defaultIssueMqttPassword"] is True and issued["issueMqttPassword"] is True
        r = pair(c, issued["code"])
        body = r.get_json()
    assert r.status_code == 200, body
    assert isinstance(body["mqtt"]["password"], str) and body["routingState"] == "platform"
    assert body["mqtt"]["username"] == USER and body["dataloggerId"] == DL
    stored = json.dumps(st.__dict__, default=str)
    for secret in (body["mqtt"]["password"], body["credential"], issued["code"]):
        assert secret not in stored and secret not in caplog.text
    assert body["credential"].startswith("nkz_dl_")


def test_publishing_logger_defaults_to_keep_password_and_declared_only(monkeypatch):
    st = seeded()
    seed_device(st, DL, "S1")
    with linked(st, monkeypatch):
        c = app_client()
        issued = new_code(c)
        assert issued["defaultIssueMqttPassword"] is False and issued["issueMqttPassword"] is False
        log_before = len(st.log)
        r = pair(c, issued["code"], username=USER)
        body = r.get_json()
    assert r.status_code == 200, body
    assert body["mqtt"]["password"] is None and body["routingState"] == "declared_only"
    assert not [e for e in st.log[log_before:] if e[0] == "dynsec"]  # the broker account is untouched


def test_keep_password_with_other_username_is_409_and_code_stays_valid(monkeypatch):
    st = seeded()
    seed_device(st, DL, "S1")
    with linked(st, monkeypatch):
        c = app_client()
        code = new_code(c)["code"]
        for wrong in ("dl_other", None):
            r = pair(c, code, username=wrong)
            assert r.status_code == 409 and r.get_json() == {"error": "mqtt_username_mismatch"}
        assert all(row["used_at"] is None for row in st.pairing_codes.values())
        assert st.credentials == {} and st.links == {}
        assert pair(c, code, username=USER).status_code == 200


def test_code_single_use(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        code = new_code(c)["code"]
        assert pair(c, code).status_code == 200
        r = pair(c, code)
    assert r.status_code == 401 and r.get_json() == UNIFORM


def test_code_expired(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        code = new_code(c)["code"]
        for row in st.pairing_codes.values():
            row["expires_at"] = datetime.now(timezone.utc) - timedelta(seconds=1)
        r = pair(c, code)
    assert r.status_code == 401 and r.get_json() == UNIFORM
    assert st.credentials == {} and not [e for e in st.log if e[0] == "dynsec"]


def test_unknown_and_malformed_code_same_error(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        used = new_code(c)["code"]
        pair(c, used)
        expired = new_code(c)["code"]
        for row in st.pairing_codes.values():
            if row["used_at"] is None:
                row["expires_at"] = datetime.now(timezone.utc) - timedelta(seconds=1)
        results = [pair(c, x) for x in (used, expired, "NKZ-AAAA-AAAA-AAAA-AAAA", "garbage", "", None, 7)]
        no_body = c.post(PAIR, headers={"X-Internal-Service-Secret": SECRET})
        not_json = c.post(PAIR, headers={"X-Internal-Service-Secret": SECRET},
                          content_type="application/json", data="[1]")
    for r in results + [no_body, not_json]:
        assert (r.status_code, r.get_json()) == (401, UNIFORM)


def test_concurrent_redemption_one_wins(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        code = new_code(c)["code"]
        stale = dict(next(iter(st.pairing_codes.values())))  # both callers saw the code unused
        monkeypatch.setattr(link_auth, "lookup_by_hash", lambda *a: dict(stale))
        first, second = pair(c, code), pair(c, code)
    assert (first.status_code, second.status_code) == (200, 401)
    assert second.get_json() == UNIFORM
    assert len([e for e in st.log if e[:2] == ("dynsec", "set_password")]) == 1  # the loser never rotates
    assert len(st.credentials) == 1


def test_pair_without_internal_secret_is_503(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        code = new_code(c)["code"]
        none = pair(c, code, secret=None)
        wrong = pair(c, code, secret="nope")
        assert none.status_code == 503 and wrong.status_code == 503
        assert none.get_json() == {"error": "gateway_auth"} and wrong.get_json() == {"error": "gateway_auth"}
        assert all(row["used_at"] is None for row in st.pairing_codes.values())
        assert pair(c, code).status_code == 200  # negative control: the secret is what opens the route


def test_pair_ignores_user_session_and_tenant_headers(monkeypatch):
    st = seeded()
    seed_datalogger(st, dl_id="22222222-2222-2222-2222-222222222222", tenant="tenant-b",
                    username="dl_bbbbbbbbbbbbbbbb")
    with linked(st, monkeypatch):
        c = app_client()
        code = new_code(c)["code"]
        r = pair(c, code, headers={"Authorization": "Bearer x", "Cookie": "nkz_token=y",
                                   "X-Tenant-ID": "tenant-b", "Fiware-Service": "tenant-b",
                                   "X-API-Key": "k"})
    body = r.get_json()
    assert r.status_code == 200 and body["dataloggerId"] == DL
    assert [row["tenant_id"] for row in st.credentials.values()] == [TENANT]
    assert st.links[DL]["tenant_id"] == TENANT


def test_repair_replaces_credential(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        first = pair(c, new_code(c)["code"]).get_json()["credential"]
        assert link_auth.resolve_credential(first) == link_auth.LinkIdentity(DL, TENANT)
        second = pair(c, new_code(c)["code"], install="inst-2").get_json()["credential"]
        assert first != second
        assert link_auth.resolve_credential(first) is None
        assert link_auth.resolve_credential(second) == link_auth.LinkIdentity(DL, TENANT)
    assert len(st.credentials) == 1


def test_repair_keeps_routing_state(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        assert pair(c, new_code(c)["code"]).get_json()["routingState"] == "platform"
        seed_device(st, DL, "S1")  # devices appear later: the stored state is not recomputed
        again = pair(c, new_code(c, {"issueMqttPassword": False})["code"], username=USER)
    assert again.get_json()["routingState"] == "platform"


def test_revoke_drops_credential_and_next_pairing_forces_new_password(monkeypatch):
    st = seeded()
    seed_device(st, DL, "S1")
    with linked(st, monkeypatch):
        c = app_client()
        assert pair(c, new_code(c)["code"], username=USER).status_code == 200
        pending = new_code(c)["code"]  # an unused code dies with the revoke
        assert len(st.credentials) == 1
        assert c.post(f"/api/sensors/dataloggers/{DL}/revoke", headers=AUTH).status_code == 200
        assert st.credentials == {}
        assert all(row["used_at"] is not None for row in st.pairing_codes.values())
        assert c.post(f"/api/sensors/dataloggers/{DL}/enable", headers=AUTH).status_code == 200
        assert pair(c, pending, username=USER).get_json() == UNIFORM
        issued = new_code(c, {"issueMqttPassword": False})
        assert issued["defaultIssueMqttPassword"] is False and issued["issueMqttPassword"] is True
        assert pair(c, issued["code"], username=USER).get_json()["mqtt"]["password"]
        # a successful new password clears the mark: the checkbox decides again
        assert new_code(c, {"issueMqttPassword": False})["issueMqttPassword"] is False
    assert issued["defaultIssueMqttPassword"] is False  # devices are bound: the default rule is unchanged


def test_unpaired_credential_loss_without_revoke_does_not_force_a_password(monkeypatch):
    st = seeded()
    seed_device(st, DL, "S1")
    with linked(st, monkeypatch):
        c = app_client()
        assert pair(c, new_code(c)["code"], username=USER).status_code == 200
        st.credentials.clear()  # as a later unpair does: credential gone, link row kept
        assert DL in st.links
        issued = new_code(c, {"issueMqttPassword": False})
    assert issued["issueMqttPassword"] is False


def test_revoking_a_never_paired_logger_creates_no_link(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        assert c.post(f"/api/sensors/dataloggers/{DL}/revoke", headers=AUTH).status_code == 200
    assert st.links == {} and st.dataloggers[DL]["status"] == "revoked"


def test_without_revoke_the_choice_to_keep_the_password_stands(monkeypatch):
    # Negative control of the test above.
    st = seeded()
    seed_device(st, DL, "S1")
    with linked(st, monkeypatch):
        c = app_client()
        assert pair(c, new_code(c)["code"], username=USER).status_code == 200
        issued = new_code(c, {"issueMqttPassword": False})
    assert issued["defaultIssueMqttPassword"] is False and issued["issueMqttPassword"] is False


def test_delete_drops_credential(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        assert pair(c, new_code(c)["code"]).status_code == 200
        assert c.delete(f"/api/sensors/dataloggers/{DL}", headers=AUTH).status_code == 204
    assert st.credentials == {}


def test_new_code_replaces_earlier_unused_codes(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        old = new_code(c)["code"]
        fresh = new_code(c)["code"]
        assert len(st.pairing_codes) == 1
        assert pair(c, old).get_json() == UNIFORM
        assert pair(c, fresh).status_code == 200


def test_response_carries_apikey_and_broker_endpoint(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        body = pair(c, new_code(c)["code"]).get_json()
        assert body["apikey"] == dataloggers.get_apikey(TENANT)
    assert body["mqtt"]["host"] == "mqtt.example.org" and body["mqtt"]["port"] == 8883


def test_pairing_code_body_is_validated(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        r = c.post(CODE_URL, headers=AUTH, content_type="application/json",
                   data=json.dumps({"issueMqttPassword": "yes"}))
        gone = c.post("/api/sensors/dataloggers/33333333-3333-3333-3333-333333333333/pairing-code",
                      headers=AUTH, content_type="application/json", data="{}")
        st.dataloggers[DL]["status"] = "revoked"
        revoked = c.post(CODE_URL, headers=AUTH, content_type="application/json", data="{}")
    assert (r.status_code, gone.status_code, revoked.status_code) == (400, 404, 409)
    assert st.pairing_codes == {}


def test_revoked_logger_cannot_pair(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        code = new_code(c)["code"]
        st.dataloggers[DL]["status"] = "revoked"
        r = pair(c, code)
    assert (r.status_code, r.get_json()) == (401, UNIFORM)
    assert st.credentials == {}


def test_rotation_failure_leaves_the_code_unused(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        code = new_code(c)["code"]
        with patch.object(dataloggers, "rotate_datalogger",
                          side_effect=dataloggers.ApiError(502, "Could not change the MQTT password",
                                                           "mqtt_account")):
            r = pair(c, code)
        assert r.status_code == 502
        assert all(row["used_at"] is None for row in st.pairing_codes.values())
        assert st.credentials == {} and st.links == {}
        assert pair(c, code).status_code == 200  # the same code still works


def test_credential_write_failure_gives_the_code_back(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        code = new_code(c)["code"]
        real = FakeConn.commit
        calls = {"n": 0}

        def flaky_commit(self):
            calls["n"] += 1
            if calls["n"] == 3:  # 1st: the redemption; 2nd: the password rotation; 3rd: credential and link
                raise RuntimeError("commit failed")
            return real(self)

        monkeypatch.setattr(FakeConn, "commit", flaky_commit)
        r = pair(c, code)
        monkeypatch.setattr(FakeConn, "commit", real)
        assert r.status_code >= 500
        assert st.credentials == {}
        assert all(row["used_at"] is None for row in st.pairing_codes.values())
        assert pair(c, code).status_code == 200


def test_database_error_is_a_5xx_not_pairing_failed(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        code = new_code(c)["code"]

        def boom(*a):
            raise RuntimeError("database down")

        monkeypatch.setattr(link_auth, "lookup_by_hash", boom)
        r = pair(c, code)
    assert r.status_code == 500 and r.get_json() != UNIFORM
    assert "database down" not in r.get_data(as_text=True)


def test_logs_never_carry_the_secrets(monkeypatch, caplog):
    st = seeded()
    with linked(st, monkeypatch), caplog.at_level(logging.DEBUG):
        c = app_client()
        issued = new_code(c)
        ok = pair(c, issued["code"]).get_json()
        pair(c, issued["code"])
        pair(c, "NKZ-AAAA-AAAA-AAAA-AAAA")
    for secret in (issued["code"], issued["code"].replace("-", ""), ok["credential"], ok["mqtt"]["password"]):
        assert secret not in caplog.text


# -- a code in flight is never brought back by a later failure -----------------------------

def _redemption_that_fails_midway(c, code, between):
    """Redeem `code`; after its consumption, run `between()` and fail the password step."""
    def interfere(tenant, dl_id, **_bounds):
        between()
        raise dataloggers.ApiError(502, "Could not change the MQTT password", "mqtt_account")
    with patch.object(dataloggers, "rotate_datalogger", side_effect=interfere):
        return pair(c, code)


def test_a_code_in_flight_is_not_given_back_after_a_newer_code_was_issued(monkeypatch, caplog):
    st = seeded()
    with linked(st, monkeypatch), caplog.at_level(logging.WARNING):
        c = app_client()
        old = new_code(c)["code"]
        failed = _redemption_that_fails_midway(c, old, lambda: new_code(c))
        assert failed.status_code == 502
        assert pair(c, old).get_json() == UNIFORM                     # the old code is dead
        assert "NOT given back" not in caplog.text and "not given back" in caplog.text
        assert old not in caplog.text and old.replace("-", "") not in caplog.text
        newest = [r for r in st.pairing_codes.values() if r["used_at"] is None]
        assert len(newest) == 1                                       # only the newer code is open


def test_a_code_in_flight_is_not_given_back_after_unpair(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        old = new_code(c)["code"]
        unpair = lambda: c.delete(f"/api/sensors/dataloggers/{DL}/link", headers=AUTH)  # noqa: E731
        assert _redemption_that_fails_midway(c, old, unpair).status_code == 502
        assert pair(c, old).get_json() == UNIFORM
        assert all(row["used_at"] is not None for row in st.pairing_codes.values())


def test_a_code_in_flight_is_not_given_back_after_revoke_and_enable(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        old = new_code(c)["code"]

        def revoke_then_enable():
            assert c.post(f"/api/sensors/dataloggers/{DL}/revoke", headers=AUTH).status_code == 200
            assert c.post(f"/api/sensors/dataloggers/{DL}/enable", headers=AUTH).status_code == 200
        assert _redemption_that_fails_midway(c, old, revoke_then_enable).status_code == 502
        assert pair(c, old).get_json() == UNIFORM                     # the logger is active again, the code is not
        assert all(row["used_at"] is not None for row in st.pairing_codes.values())


def test_negative_control_a_failed_redemption_with_nothing_else_gives_the_code_back(monkeypatch, caplog):
    st = seeded()
    with linked(st, monkeypatch), caplog.at_level(logging.WARNING):
        c = app_client()
        code = new_code(c)["code"]
        assert _redemption_that_fails_midway(c, code, lambda: None).status_code == 502
        assert "code given back" in caplog.text
        assert pair(c, code).status_code == 200                       # within its lifetime it still redeems


def test_a_code_that_expired_while_in_flight_is_not_given_back(monkeypatch, caplog):
    st = seeded()
    with linked(st, monkeypatch), caplog.at_level(logging.WARNING):
        c = app_client()
        code = new_code(c)["code"]

        def expire():
            for row in st.pairing_codes.values():
                row["expires_at"] = datetime.now(timezone.utc) - timedelta(seconds=1)
        assert _redemption_that_fails_midway(c, code, expire).status_code == 502
        assert all(row["used_at"] is not None for row in st.pairing_codes.values())
        assert "not given back" in caplog.text


def test_issuing_and_unpairing_leave_the_trace_of_a_redemption(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        assert pair(c, new_code(c)["code"]).status_code == 200
        used = list(st.pairing_codes.values())
        assert len(used) == 1 and used[0]["used_at"] is not None
        new_code(c)
        assert any(r["used_at"] is not None for r in st.pairing_codes.values())   # kept, not deleted


# -- a redemption past its consume step stops when its code is expired meanwhile ----------------

def _redemption_that_succeeds_midway(c, code, between, username=None):
    """Redeem `code`; after its consumption, run `between()`, then the password step succeeds."""
    def interfere(tenant, dl_id, **_bounds):
        between()
        return {"password": "rotated-test-password"}
    with patch.object(dataloggers, "rotate_datalogger", side_effect=interfere):
        return pair(c, code, username=username)


def _refused_without_credential(r, st, caplog):
    assert (r.status_code, r.get_json()) == (401, UNIFORM)
    assert st.credentials == {}
    assert "code given back" not in caplog.text
    assert any(rec.levelname == "WARNING" and "refused" in rec.getMessage() and DL in rec.getMessage()
               for rec in caplog.records)


def test_a_newer_code_issued_before_the_last_step_stops_the_redemption(monkeypatch, caplog):
    st = seeded()
    with linked(st, monkeypatch), caplog.at_level(logging.WARNING):
        c = app_client()
        old = new_code(c)["code"]
        holder = {}
        r = _redemption_that_succeeds_midway(c, old, lambda: holder.update(new=new_code(c)))
        _refused_without_credential(r, st, caplog)
        assert pair(c, old).get_json() == UNIFORM
        assert old not in caplog.text and old.replace("-", "") not in caplog.text
        assert pair(c, holder["new"]["code"]).status_code == 200          # the newer code redeems


def test_an_unpair_before_the_last_step_stops_the_redemption(monkeypatch, caplog):
    st = seeded()
    with linked(st, monkeypatch), caplog.at_level(logging.WARNING):
        c = app_client()
        assert pair(c, new_code(c)["code"]).status_code == 200           # paired once
        old = new_code(c)["code"]
        unpair = lambda: c.delete(f"/api/sensors/dataloggers/{DL}/link", headers=AUTH)  # noqa: E731
        caplog.clear()
        r = _redemption_that_succeeds_midway(c, old, unpair)
        _refused_without_credential(r, st, caplog)                       # still unpaired: no credential row
        assert pair(c, old).get_json() == UNIFORM


def test_revoke_and_enable_before_the_last_step_stop_the_redemption(monkeypatch, caplog):
    st = seeded()
    with linked(st, monkeypatch), caplog.at_level(logging.WARNING):
        c = app_client()
        old = new_code(c)["code"]

        def revoke_then_enable():
            assert c.post(f"/api/sensors/dataloggers/{DL}/revoke", headers=AUTH).status_code == 200
            assert c.post(f"/api/sensors/dataloggers/{DL}/enable", headers=AUTH).status_code == 200
        r = _redemption_that_succeeds_midway(c, old, revoke_then_enable)
        _refused_without_credential(r, st, caplog)


def test_a_code_that_expires_by_the_clock_before_the_last_step_stops_the_redemption(monkeypatch, caplog):
    st = seeded()
    with linked(st, monkeypatch), caplog.at_level(logging.WARNING):
        c = app_client()
        old = new_code(c)["code"]

        def expire():
            for row in st.pairing_codes.values():
                row["expires_at"] = datetime.now(timezone.utc) - timedelta(seconds=1)
        r = _redemption_that_succeeds_midway(c, old, expire)
        _refused_without_credential(r, st, caplog)


def test_negative_control_no_interference_completes_the_redemption(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        r = _redemption_that_succeeds_midway(c, new_code(c)["code"], lambda: None)
    assert r.status_code == 200 and len(st.credentials) == 1


# -- giving a code back is serialised with the expiry --------------------------------------

def _consumed_code(st, c):
    new_code(c)
    row = next(iter(st.pairing_codes.values()))
    row["used_at"] = datetime.now(timezone.utc)
    return row


def _stored(st, code_id):
    return next(r for r in st.pairing_codes.values() if r["id"] == code_id)


def test_give_back_takes_the_logger_row_lock_before_it_updates(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        row = _consumed_code(st, app_client())
        mark = len(st.log)
        assert link_store._give_back(TENANT, row["id"], DL, "t") is True
    entries = st.log[mark:]
    assert ("sql", "FOR NO KEY UPDATE") in entries and ("sql", "give_back_update") in entries
    assert entries.index(("sql", "FOR NO KEY UPDATE")) < entries.index(("sql", "give_back_update"))
    assert _stored(st, row["id"])["used_at"] is None


def test_give_back_leaves_an_expired_code_and_a_missing_logger_alone(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        row = _consumed_code(st, app_client())
        _stored(st, row["id"])["expires_at"] = datetime.now(timezone.utc) - timedelta(seconds=1)
        assert link_store._give_back(TENANT, row["id"], DL, "t") is False
        assert _stored(st, row["id"])["used_at"] is not None
        _stored(st, row["id"])["expires_at"] = datetime.now(timezone.utc) + timedelta(seconds=60)
        del st.dataloggers[DL]
        assert link_store._give_back(TENANT, row["id"], DL, "t") is False      # never raises
        assert _stored(st, row["id"])["used_at"] is not None
