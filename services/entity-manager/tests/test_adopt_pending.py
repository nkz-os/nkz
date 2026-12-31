"""A conversion to its own profile left half done (PND-1023): visible, guarded, and resumable.

A conversion stops after its sensor row and instance profile are stored (step 2) when the switch of
the Device fails and the broker cannot tell where the Device is. The outputs change of a sensor the
link placed must not run over it: it would rewrite the instance profile and drop `adoptedFrom`, and
neither route could finish afterwards.
"""
import copy
import json
from unittest.mock import patch

import requests

from tests.telemetry_fakes import AUTH  # isort: skip
from tests.test_link_adopt import DEV_A, INST_A, S_A, adopt, adopt_all, legacy_env, results, row  # isort: skip
from tests.test_link_pairing import DL  # isort: skip
from tests.test_link_routing import PROFILE_A, put, world  # isort: skip

import link_routing  # noqa: E402

MARK = "adoptInProgress"


def half_done(st, monkeypatch, c):
    """Step 2 stored, the switch failed and the broker could not be read: the sensor stays pending."""
    st.iota_update_fail_for.add("dev-a")
    real = link_routing.device_profile_codes
    calls = []

    def second_read_fails(tenant, urns):
        calls.append(urns)
        if len(calls) > 1 and DEV_A in urns:
            raise requests.ConnectionError("down")
        return real(tenant, urns)

    with patch.object(link_routing, "device_profile_codes", second_read_fails):
        r = adopt(c, S_A)
    assert r.status_code == 502
    st.iota_update_fail_for.discard("dev-a")
    assert row(st, S_A)["profile_code"] == INST_A and row(st, S_A)["device_update_pending"] is True


def a_world():
    st = world()
    st.profiles["p"]["name"] = "Shared"
    return st


def outputs_body(st):
    links = st.profiles[INST_A]["metadata"]["linkOutputs"]
    return {"name": "Probe", "windowSeconds": 60,
            "outputs": [{"outputUid": u, "sdmAttribute": a, "statistics": ["last"]} for u, a in links.items()]}


def change_outputs(c, body):
    return c.put(f"/api/sensors/dataloggers/{DL}/link/sensors/{S_A}/outputs", headers=AUTH,
                 content_type="application/json", data=json.dumps(body))


def status_of(c, uid=S_A):
    sensors = c.get(f"/api/sensors/dataloggers/{DL}/link", headers=AUTH).get_json()["sensors"]
    return next(s for s in sensors if s["sensorUid"] == uid)


def test_a_half_done_conversion_is_shown_refuses_an_outputs_change_and_resumes(monkeypatch):
    st = a_world()
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        half_done(st, monkeypatch, c)
        shown = status_of(c)
        assert (shown["adoptPending"], shown["deviceUpdatePending"], shown["outputsEditable"]) == (True, True, True)
        profile = copy.deepcopy(st.profiles[INST_A])
        written = (len(st.profile_history), st.iota_updates)
        r = change_outputs(c, outputs_body(st))
        assert (r.status_code, r.get_json()) == (409, {"error": "adopt_pending", "step": "adopt"})
        assert st.profiles[INST_A] == profile                       # nothing written
        assert (len(st.profile_history), st.iota_updates) == written
        again = adopt(c, S_A)
        assert again.status_code == 200, again.get_json()
        assert (again.get_json()["result"], again.get_json()["routingUnchanged"]) == ("adopted", True)
        done = status_of(c)
    assert (done["adoptPending"], done["deviceUpdatePending"]) == (False, False)
    assert MARK not in st.profiles[INST_A]["metadata"]
    assert st.profiles[INST_A]["metadata"]["adoptedFrom"] == "p"


def test_a_finished_conversion_leaves_no_mark_and_shows_nothing_pending(monkeypatch):
    st = a_world()
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        assert adopt(c, S_A).status_code == 200
        shown = status_of(c)
    assert shown["adoptPending"] is False
    assert st.profiles[INST_A]["metadata"] == {"linkOutputs": st.profiles[INST_A]["metadata"]["linkOutputs"],
                                               "adoptedFrom": "p"}


def test_the_mark_is_stored_with_the_profile_and_only_until_the_switch_is_done(monkeypatch):
    st = a_world()
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        half_done(st, monkeypatch, c)
    assert st.profiles[INST_A]["metadata"][MARK] is True


def test_an_outputs_change_of_a_converted_sensor_keeps_where_it_came_from(monkeypatch):
    st = a_world()
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        assert adopt(c, S_A).status_code == 200
        r = change_outputs(c, outputs_body(st))
        assert r.status_code == 200, r.get_json()
        again = adopt(c, S_A)
    assert st.profiles[INST_A]["metadata"]["adoptedFrom"] == "p"
    assert (again.get_json()["result"], again.get_json()["profileFrom"]) == ("already_adopted", "p")


def test_a_failed_outputs_change_of_a_converted_sensor_is_retried_by_the_outputs_route(monkeypatch):
    """Pending again, but because of an outputs change: not a conversion, so the guard lets it through."""
    st = a_world()
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        assert adopt(c, S_A).status_code == 200
        st.iota_update_fail_for.add("dev-a")
        assert change_outputs(c, outputs_body(st)).status_code == 502
        st.iota_update_fail_for.discard("dev-a")
        shown = status_of(c)
        assert (shown["adoptPending"], shown["deviceUpdatePending"]) == (False, True)
        updates = st.iota_updates
        taken = adopt(c, S_A)                       # not the conversion route's to finish
        assert (taken.status_code, taken.get_json()["error"]) == (409, "device_update_pending")
        assert st.iota_updates == updates
        r = change_outputs(c, outputs_body(st))
    assert r.status_code == 200, r.get_json()
    assert row(st, S_A)["device_update_pending"] is False


def test_converting_all_names_an_outputs_change_in_progress_as_pending(monkeypatch):
    st = a_world()
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        st.profiles[INST_A] = {**copy.deepcopy(PROFILE_A), "code": INST_A, "instance_device_urn": DEV_A,
                               "tenant_id": st.profiles["p"]["tenant_id"], "metadata": {"linkOutputs": {}}}
        row(st, S_A).update(profile_code=INST_A, device_update_pending=True)
        r = adopt_all(c)
        one = adopt(c, S_A)
    assert r.status_code == 200
    assert results(r)[S_A] == {"sensorUid": S_A, "result": "pending", "error": "device_update_pending"}
    assert (one.status_code, one.get_json()["error"]) == (409, "device_update_pending")
