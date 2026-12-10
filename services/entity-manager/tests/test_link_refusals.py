"""A refusal is not a database error (M10), a `declared_only` declaration never reads the broker (M1),
and the datalogger row is locked without blocking foreign-key checks (M13)."""
import json
import logging
from unittest.mock import patch

from tests.telemetry_fakes import AUTH  # isort: skip
from tests.test_link_confirm import confirm, placed  # isort: skip
from tests.test_link_declaration import decl  # isort: skip
from tests.test_link_pairing import (  # isort: skip
    CODE_URL, DL, USER, app_client, linked, new_code, pair, seeded)
from tests.test_link_routing import (  # isort: skip
    ANOTHER_OUTPUT, APPLIED, DECLARATION, GATEWAY, OTHER_DL, ROUTING, TEMP, activate, decl_for_legacy, env,
    link, put, stop, world)
from tests.test_link_routing_hooks import legacy_env, stored_placed  # isort: skip
from tests.test_link_confirm import SENSOR  # isort: skip

import dataloggers
import link_auth

CRED = "nkz_dl_test-credential-a"
UNKNOWN_DL = "33333333-3333-3333-3333-333333333333"
UNIFORM_STATUS = {"pairing_failed": 401}


def database_errors(caplog):
    return [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]


# -- M10 ------------------------------------------------------------------------------

def test_the_fake_helper_logs_a_real_failure_at_error(monkeypatch, caplog):
    # negative control: the same observation point sees a database failure
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        st.fail["commit"] = True
        r = c.post(CODE_URL, headers=AUTH, content_type="application/json", data="{}")
    assert r.status_code >= 500 and database_errors(caplog)


def test_refused_pairings_log_nothing_at_error(monkeypatch, caplog):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        # a valid code, the wrong logger (the consumption is rolled back, the code stays valid)
        keep = new_code(c, {"issueMqttPassword": False})["code"]
        mismatch = pair(c, keep, username="dl_other")
        assert mismatch.status_code == 409 and mismatch.get_json() == {"error": "mqtt_username_mismatch"}
        assert all(row["used_at"] is None for row in st.pairing_codes.values())
        # a code somebody else consumed first
        code = new_code(c)["code"]
        stale = dict(next(iter(st.pairing_codes.values())))
        with patch.object(link_auth, "lookup_by_hash", lambda *a: dict(stale)):
            first, second = pair(c, code, username=USER), pair(c, code, username=USER)
        assert (first.status_code, second.status_code) == (200, 401)
        # a revoked logger, an unknown code, a malformed body
        revived = new_code(c)["code"]
        st.dataloggers[DL]["status"] = "revoked"
        revoked = pair(c, revived, username=USER)
        unknown = pair(c, "NKZ-AAAA-AAAA-AAAA-AAAA", username=USER)
        assert (revoked.status_code, unknown.status_code) == (401, 401)
    assert database_errors(caplog) == []


def test_refused_installer_and_logger_calls_log_nothing_at_error(monkeypatch, caplog):
    st = world()
    with env(st, monkeypatch) as (c, w):
        put(c)
        assert stop(c, TEMP).status_code == 409                                     # output_is_assigned
        assert stop(c, ANOTHER_OUTPUT, OTHER_DL).status_code == 404                 # datalogger not found
        assert c.delete(f"/api/sensors/dataloggers/{OTHER_DL}/link", headers=AUTH).status_code == 404
        assert c.get(f"/api/sensors/dataloggers/{OTHER_DL}/link", headers=AUTH).status_code == 404
        assert c.post(f"/api/sensors/dataloggers/{UNKNOWN_DL}/pairing-code", headers=AUTH,
                      content_type="application/json", data="{}").status_code == 404
        st.dataloggers[DL]["status"] = "revoked"
        assert c.post(f"/api/sensors/dataloggers/{DL}/pairing-code", headers=AUTH,
                      content_type="application/json", data="{}").status_code == 409
        st.dataloggers[DL]["status"] = "active"
        st.links.clear()                                                            # a credential, no link row
        assert activate(c).status_code == 409                                       # not_paired
        headers = {**GATEWAY, "X-Datalogger-Credential": CRED}
        assert c.put(DECLARATION, headers=headers, content_type="application/json",
                     data=json.dumps(decl_for_legacy())).status_code == 409
        assert c.get(ROUTING, headers=headers).status_code == 409
        assert c.post(APPLIED, headers=headers, content_type="application/json",
                      data=json.dumps({"version": 1, "hash": "h", "result": "applied"})).status_code == 409
    assert database_errors(caplog) == []


def test_refused_placements_log_nothing_at_error(monkeypatch, caplog):
    from tests.telemetry_fakes import FakeState
    from tests.test_link_confirm import declare
    st = FakeState()
    declare(st, routing="declared_only")
    with placed(st, monkeypatch) as (c, w):
        assert confirm(c).status_code == 409                                        # link_not_active
    st = FakeState()
    declare(st)
    with placed(st, monkeypatch) as (c, w):
        w.locks.held.add(w.locks.key())
        r = confirm(c)
        assert r.status_code == 409 and r.get_json() == {"error": "placement_in_progress"}
        w.locks.held.clear()
        st.declared_sensors[(DL, SENSOR)]["declared"] = False
        assert confirm(c).status_code == 409                                        # sensor_not_placeable
    assert database_errors(caplog) == []


def test_a_refusal_still_rolls_the_transaction_back(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        keep = new_code(c, {"issueMqttPassword": False})["code"]
        st.log.clear()
        assert pair(c, keep, username="dl_other").status_code == 409
        assert ("sql", "rollback") in st.log and ("sql", "commit") not in st.log
        assert all(row["used_at"] is None for row in st.pairing_codes.values())


# -- M1 -------------------------------------------------------------------------------

def test_a_declared_only_declaration_does_not_read_the_broker(monkeypatch):
    st = world(state="declared_only")
    calls = []

    def boom(tenant, urns):
        calls.append(list(urns))
        raise dataloggers.ApiError(502, "Could not read the devices from the context broker", "orion_read")
    with env(st, monkeypatch) as (c, w):
        put(c)
        with patch.object(dataloggers, "_orion_devices", boom):
            r = c.put(DECLARATION, headers={**GATEWAY, "X-Datalogger-Credential": CRED},
                      content_type="application/json",
                      data=json.dumps({**decl_for_legacy(), "software": {"name": "x", "version": "2"}}))
        assert r.status_code == 200, r.get_json()
        assert calls == []
        assert link(st)["routing_state"] == "declared_only" and not link(st).get("routing_stale")
        # control: a platform logger does read the broker, and its failure is the build's 502
        link(st)["routing_state"] = "platform"
        with patch.object(dataloggers, "_orion_devices", boom):
            r = c.put(DECLARATION, headers={**GATEWAY, "X-Datalogger-Credential": CRED},
                      content_type="application/json",
                      data=json.dumps({**decl_for_legacy(), "software": {"name": "x", "version": "3"}}))
        assert r.status_code == 502 and calls


# -- M13 ------------------------------------------------------------------------------

def test_the_datalogger_row_is_locked_for_no_key_update(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        st.log.clear()
        new_code(c)
        assert ("sql", "FOR NO KEY UPDATE") in st.log and ("sql", "FOR UPDATE") not in st.log
        st.log.clear()
        assert pair(c, new_code(c)["code"], username=USER).status_code == 200
        assert ("sql", "FOR NO KEY UPDATE") in st.log
