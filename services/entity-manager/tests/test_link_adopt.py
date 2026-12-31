"""Converting a sensor recognised from before pairing to a profile of its own (`link_adopt`).

The world of the routing tests: a paired logger in `platform` state, two Devices registered before
pairing on the shared profiles `p` (dev-a) and `q` (dev-b), recognised by the declaration.
"""
import copy
import logging
from contextlib import contextmanager
from unittest.mock import patch

from tests.telemetry_fakes import AUTH, TENANT, fake_db  # isort: skip
from tests.test_link_declaration import GOLDEN  # isort: skip
from tests.test_link_pairing import DL  # isort: skip
from tests.test_link_routing import OTHER_DL, PROFILE_A, decl_for_legacy, link, put, stored, world  # isort: skip
from tests.test_link_routing_hooks import DEV_A, edit_profile, renamed_key  # isort: skip
from tests.test_link_routing_hooks import legacy_env as _legacy_env  # isort: skip

import pytest  # noqa: E402
import requests  # noqa: E402

import dataloggers  # noqa: E402
import device_models  # noqa: E402
import link_adopt  # noqa: E402
import link_confirm  # noqa: E402
import link_routing  # noqa: E402
from dataloggers import ApiError  # noqa: E402

S_A, S_B = (s["sensorUid"] for s in GOLDEN["declaration"]["sensors"][:2])
DEV_B = f"urn:ngsi-ld:Device:{TENANT}:dev-b"
INST_A = "inst-dev-a"


@contextmanager
def legacy_env(st, monkeypatch, **kw):
    with _legacy_env(st, monkeypatch, **kw) as (c, w), \
            patch.object(link_adopt, "get_db_connection_with_tenant", fake_db(st)):
        yield c, w


def adopt(c, sensor_uid):
    return c.post(f"/api/sensors/dataloggers/{DL}/link/sensors/{sensor_uid}/adopt", headers=AUTH)


def adopt_all(c):
    return c.post(f"/api/sensors/dataloggers/{DL}/link/adopt", headers=AUTH)


def entries(st, ext):
    return [e for d in (stored(st) or {}).get("devices", []) if d["externalId"] == ext for e in d["outputs"]]


def row(st, uid):
    return st.declared_sensors[(DL, uid)]


def untouched(st, uid=S_A, code=INST_A):
    """Nothing of a conversion is left: no instance profile, the sensor row as recognised."""
    return code not in st.profiles and row(st, uid)["profile_code"] is None \
        and not row(st, uid)["device_update_pending"]


def results(r):
    return {s["sensorUid"]: s for s in r.get_json()["sensors"]}


# -- the conversion ---------------------------------------------------------

def test_a_legacy_sensor_gets_its_own_profile_and_the_logger_publishes_the_same(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="link_adopt")
    st = world()
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        before = copy.deepcopy(stored(st)["devices"])
        version = link(st)["routing_version"]
        shared_iota = dataloggers.iota_attributes_for(TENANT, DEV_A, "dev-a", "p", PROFILE_A["mapping"]["measurements"])
        shared_attrs = device_models.profile_attrs(TENANT, {**st.profiles["p"], "code": "p"})
        r = adopt(c, S_A)
        assert r.status_code == 200, r.get_json()
        entity = copy.deepcopy(w.orion.entities[DEV_A])
        model = w.orion.device_models.get(f"urn:ngsi-ld:DeviceModel:{TENANT}:{INST_A}")
    assert r.get_json() == {"sensorUid": S_A, "result": "adopted", "entityId": DEV_A, "profileFrom": "p",
                            "profileTo": INST_A, "routingUnchanged": True}
    own = st.profiles[INST_A]
    assert own["instance_device_urn"] == DEV_A and own["tenant_id"] == TENANT
    assert own["mapping"] == PROFILE_A["mapping"]                       # a copy
    assert own["metadata"]["adoptedFrom"] == "p" and own["metadata"]["linkOutputs"]
    assert row(st, S_A)["profile_code"] == INST_A and row(st, S_A)["device_update_pending"] is False
    assert stored(st)["devices"] == before                              # what the logger is told
    assert link(st)["routing_version"] == version                       # nothing new to send
    # The Device: on the instance profile, the same IoT Agent mappings, the same profile attributes.
    assert entity["profileCode"]["value"] == INST_A
    assert [a for d, a in st.iota_attrs if d == "dev-a"][-1] == shared_iota
    for attr, value in shared_attrs.items():
        if attr != "refDeviceModel":
            assert entity[attr] == value, attr
    assert entity["refDeviceModel"]["object"] == f"urn:ngsi-ld:DeviceModel:{TENANT}:{INST_A}"
    assert model["modelName"]["value"] == "p"                           # the shared model, not its own code
    assert st.profiles["p"]["mapping"] == PROFILE_A["mapping"]          # the shared profile is kept
    assert any("tenant=" in m and f"datalogger={DL}" in m and f"sensor={S_A}" in m and "from=p" in m
               and f"to={INST_A}" in m and "result=adopted" in m for m in caplog.messages)


def test_a_global_shared_profile_is_copied_into_the_tenant(monkeypatch):
    st = world()
    st.profiles["p"]["tenant_id"] = None
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        r = adopt(c, S_A)
    assert r.status_code == 200, r.get_json()
    assert st.profiles[INST_A]["tenant_id"] == TENANT and st.profiles["p"]["tenant_id"] is None


def test_converting_again_writes_nothing(monkeypatch):
    st = world()
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        assert adopt(c, S_A).status_code == 200
        counts = (len(st.profile_history), st.iota_updates, link(st)["routing_version"])
        r = adopt(c, S_A)
    assert (r.status_code, r.get_json()["result"], r.get_json()["profileFrom"]) == (200, "already_adopted", "p")
    assert (len(st.profile_history), st.iota_updates, link(st)["routing_version"]) == counts


def test_all_sensors_of_the_logger_and_the_same_answer_again(monkeypatch):
    st = world()
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        first = adopt_all(c)
        again = adopt_all(c)
    assert first.status_code == 200, first.get_json()
    assert [(s["sensorUid"], s["result"]) for s in first.get_json()["sensors"]] == \
        sorted([(S_A, "adopted"), (S_B, "adopted")])
    assert [(s["sensorUid"], s["result"]) for s in again.get_json()["sensors"]] == \
        sorted([(S_A, "already_adopted"), (S_B, "already_adopted")])


# -- the loop over the logger -----------------------------------------------------

def test_a_failed_sensor_is_put_back_and_the_others_are_converted(monkeypatch):
    st = world()
    st.iota_update_fail_for.add("dev-a")
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        before = copy.deepcopy(stored(st)["devices"])
        r = adopt_all(c)
    got = results(r)
    assert r.status_code == 200
    assert (got[S_A]["result"], got[S_A]["status"], got[S_A]["step"]) == ("failed", 502, "iota_device")
    assert untouched(st)                                     # back to the shared profile: routing not held
    assert (got[S_B]["result"], got[S_B]["routingUnchanged"]) == ("adopted", True)
    assert "routingError" not in got[S_B]
    assert stored(st)["devices"] == before


def test_an_unexpected_error_of_one_sensor_neither_stops_the_loop_nor_escapes(monkeypatch):
    st = world()
    real = dataloggers.adopt_device_profile

    def boom(tenant, urn, code, lock):
        if urn == DEV_A:
            raise RuntimeError("unexpected")
        return real(tenant, urn, code, lock)

    with legacy_env(st, monkeypatch) as (c, w), patch.object(dataloggers, "adopt_device_profile", boom):
        put(c)
        r = adopt_all(c)
    got = results(r)
    assert (got[S_A]["result"], got[S_A]["status"]) == ("failed", 500)
    assert untouched(st)
    assert got[S_B]["result"] == "adopted"


def test_a_rebuild_that_fails_after_the_switch_still_answers_adopted(monkeypatch):
    st = world()
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        with patch.object(link_routing, "rebuild", side_effect=RuntimeError("down")):
            r = adopt(c, S_A)
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["result"] == "adopted" and r.get_json()["routingError"]["status"] == 500
    assert row(st, S_A)["profile_code"] == INST_A and row(st, S_A)["device_update_pending"] is False


# -- a failed switch -------------------------------------------------------------

def test_a_switch_that_fails_before_the_broker_write_is_undone(monkeypatch):
    st = world()
    st.fail["orion_attrs"] = 500                             # the last write; the agent attributes go back
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        before = copy.deepcopy(stored(st))
        r = adopt(c, S_A)
        assert r.status_code == 502, r.get_json()
        assert w.orion.entities[DEV_A]["profileCode"]["value"] == "p"
        assert untouched(st) and ("db", "adopt_undo") in st.log
        assert stored(st) == before
        del st.fail["orion_attrs"]
        again = adopt(c, S_A)                                # starts afresh
    assert again.get_json()["result"] == "adopted"
    assert stored(st)["devices"] == before["devices"]


def test_a_failure_after_the_switch_keeps_the_sensor_pending_and_the_same_call_resumes(monkeypatch):
    st = world()
    real = link_confirm._clear_device_update_pending
    calls = []

    def clear_once_fails(*a):
        calls.append(a)
        if len(calls) == 1:
            raise ApiError(502, "Database error", "db")
        return real(*a)

    with legacy_env(st, monkeypatch) as (c, w), \
            patch.object(link_confirm, "_clear_device_update_pending", clear_once_fails):
        put(c)
        before = copy.deepcopy(stored(st))
        r = adopt(c, S_A)
        assert r.status_code == 502
        assert row(st, S_A)["device_update_pending"] is True     # the logger is told nothing new
        assert w.orion.entities[DEV_A]["profileCode"]["value"] == INST_A
        assert stored(st) == before
        again = adopt(c, S_A)                                  # the Device is already on its profile
    assert again.status_code == 200, again.get_json()
    assert (again.get_json()["result"], again.get_json()["routingUnchanged"]) == ("adopted", True)
    assert row(st, S_A)["device_update_pending"] is False
    assert ("db", "adopt_undo") not in st.log


def test_a_broker_that_cannot_be_read_after_a_failed_switch_keeps_the_sensor_pending(monkeypatch):
    st = world()
    st.iota_update_fail_for.add("dev-a")
    real = link_routing.device_profile_codes
    calls = []

    def second_read_fails(tenant, urns):
        calls.append(urns)
        if len(calls) > 1 and DEV_A in urns:
            raise requests.ConnectionError("down")
        return real(tenant, urns)

    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        with patch.object(link_routing, "device_profile_codes", second_read_fails):
            r = adopt(c, S_A)
    assert r.status_code == 502
    assert row(st, S_A)["profile_code"] == INST_A and row(st, S_A)["device_update_pending"] is True


# -- refusals that write nothing ----------------------------------------------

def test_negative_control_a_conversion_that_would_change_a_key_is_refused_and_writes_nothing(monkeypatch):
    """Two measurements with one parameter: the legacy rule picks one by key, an instance profile
    would pick the first by parameter, so the logger would publish another key."""
    st = world()
    st.profiles["p"]["mapping"]["measurements"] = [
        {"type": "a", "incomingKey": "k1", "sdmAttribute": "airTemperature", "unit": "°C"},
        {"type": "b", "incomingKey": "k2", "sdmAttribute": "airTemperature", "unit": "°C"}]
    doc = decl_for_legacy()
    doc["sensors"][0]["outputs"][0]["legacy"]["key"] = "k2"
    with legacy_env(st, monkeypatch) as (c, w):
        put(c, doc)
        before = (copy.deepcopy(stored(st)), st.iota_updates, len(st.profile_history))
        r = adopt(c, S_A)
    assert (r.status_code, r.get_json()) == (409, {"error": "adopt_would_change_routing"})
    assert untouched(st)
    assert (stored(st), st.iota_updates, len(st.profile_history)) == before


def test_a_measurement_matched_by_key_without_a_parameter_cannot_be_converted(monkeypatch):
    st = world()
    st.profiles["p"]["mapping"]["measurements"][1].pop("sdmAttribute")
    doc = decl_for_legacy()
    doc["sensors"][0]["outputs"][1]["legacy"]["key"] = "h"
    with legacy_env(st, monkeypatch) as (c, w):
        put(c, doc)
        assert entries(st, "dev-a")
        r = adopt(c, S_A)
    assert (r.status_code, r.get_json()) == (409, {"error": "adopt_would_change_routing"})
    assert untouched(st)


@pytest.mark.parametrize("change, status, error", [
    (lambda st: st.links[DL].update(routing_state="declared_only"), 409, "link_not_active"),
    (lambda st: row(st, S_A).update(state="incomplete"), 409, "sensor_not_connected"),
    (lambda st: next(d for d in st.devices if d["device_urn"] == DEV_A).update(datalogger_id=OTHER_DL),
     409, "device_not_on_datalogger"),
    (lambda st: row(st, S_A).update(profile_code="inst-gone"), 409, "instance_profile_missing"),
])
def test_refusals(monkeypatch, change, status, error):
    st = world()
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        change(st)
        r = adopt(c, S_A)
    assert (r.status_code, r.get_json()["error"]) == (status, error)
    assert INST_A not in st.profiles and st.iota_updates == 0


def test_another_operation_pending_on_a_placed_sensor_is_not_taken_over(monkeypatch):
    st = world()
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        st.profiles[INST_A] = {**copy.deepcopy(PROFILE_A), "instance_device_urn": DEV_A,
                               "metadata": {"linkOutputs": {}}}
        row(st, S_A).update(profile_code=INST_A, device_update_pending=True)
        r = adopt(c, S_A)
    assert (r.status_code, r.get_json()["error"]) == (409, "device_update_pending")
    assert st.iota_updates == 0 and row(st, S_A)["device_update_pending"] is True


def test_a_device_on_another_devices_instance_profile_is_refused(monkeypatch):
    st = world()
    st.profiles["p"]["instance_device_urn"] = DEV_B
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        r = adopt(c, S_A)
    assert r.status_code == 409 and r.get_json()["error"] == "Profile belongs to another device"
    assert untouched(st)


def test_an_instance_code_already_in_use_is_refused(monkeypatch):
    st = world()
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        st.profiles[INST_A] = {**copy.deepcopy(PROFILE_A), "instance_device_urn": DEV_B}
        r = adopt(c, S_A)
    assert (r.status_code, r.get_json()["error"]) == (409, "Profile code is in use")
    assert row(st, S_A)["profile_code"] is None and st.iota_updates == 0


def test_a_sensor_changed_meanwhile_is_refused(monkeypatch):
    st = world()
    real = link_adopt._plan

    def plan_then_change(*a):
        out = real(*a)
        row(st, S_A)["profile_code"] = "someone-else"
        return out

    with legacy_env(st, monkeypatch) as (c, w), patch.object(link_adopt, "_plan", plan_then_change):
        put(c)
        r = adopt(c, S_A)
    assert (r.status_code, r.get_json()["error"]) == (409, "sensor_changed")
    assert st.iota_updates == 0


def test_a_broker_that_cannot_be_read_refuses_before_any_write(monkeypatch):
    st = world()
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        with patch.object(dataloggers, "_orion_devices", side_effect=requests.ConnectionError("down")):
            r = adopt(c, S_A)
    assert (r.status_code, r.get_json()["step"]) == (502, "routing")
    assert untouched(st) and st.iota_updates == 0


def test_only_an_installer_converts(monkeypatch):
    st = world()
    with legacy_env(st, monkeypatch, roles=("Farmer",)) as (c, w):
        put(c)
        r = adopt(c, S_A)
    assert r.status_code == 403
    assert INST_A not in st.profiles


def test_the_internal_switch_takes_only_the_devices_own_instance_profile(monkeypatch):
    st = world()
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        with dataloggers.profile_change_lock(TENANT) as lock, pytest.raises(ApiError) as exc:
            dataloggers.adopt_device_profile(TENANT, DEV_A, "q", lock)
    assert (exc.value.status, exc.value.step) == (409, "profile")
    assert st.iota_updates == 0


# -- what it is for -------------------------------------------------------------

def test_once_converted_the_shared_profile_can_be_edited_again(monkeypatch):
    st = world()
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        assert edit_profile(c, "p", renamed_key()).status_code == 409   # the guard, while dev-a uses it
        assert adopt(c, S_A).status_code == 200
        before = entries(st, "dev-a")
        r = edit_profile(c, "p", renamed_key())
    assert r.status_code == 200, r.get_json()
    assert entries(st, "dev-a") == before                               # the converted sensor is untouched


def test_a_sensor_being_placed_is_not_converted(monkeypatch):
    st = world()

    @contextmanager
    def busy(*a):
        raise ApiError(409, "placement_in_progress")
        yield

    with legacy_env(st, monkeypatch) as (c, w), patch.object(link_confirm, "_placement_lock", busy):
        put(c)
        r = adopt(c, S_A)
    assert (r.status_code, r.get_json()["error"]) == (409, "placement_in_progress")
    assert untouched(st) and st.iota_updates == 0


def test_a_routing_that_changed_after_all_is_reported(monkeypatch, caplog):
    st = world()
    real = link_routing.rebuild

    def rebuilt_differently(*a, **kw):
        doc = copy.deepcopy(real(*a, **kw))
        for d in doc["devices"]:
            if d["externalId"] == "dev-a":
                d["outputs"][0]["key"] = "other"
        return doc

    with legacy_env(st, monkeypatch) as (c, w), patch.object(link_routing, "rebuild", rebuilt_differently):
        put(c)
        r = adopt(c, S_A)
    assert r.status_code == 200 and r.get_json()["routingUnchanged"] is False
    assert any("INCONSISTENCY" in m and f"sensor={S_A}" in m for m in caplog.messages)


def test_an_output_that_left_the_declaration_is_routed_as_before_when_it_comes_back(monkeypatch):
    st = world()
    full = decl_for_legacy()
    smaller = copy.deepcopy(full)
    smaller["sensors"][0]["outputs"] = smaller["sensors"][0]["outputs"][:1]
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        legacy_entries = entries(st, "dev-a")
        put(c, smaller)
        r = adopt(c, S_A)
        assert r.status_code == 200, r.get_json()
        put(c, full)                                          # the output comes back
    assert r.get_json()["routingUnchanged"] is True
    assert len(st.profiles[INST_A]["metadata"]["linkOutputs"]) == 2
    assert entries(st, "dev-a") == legacy_entries             # what the legacy rule would publish


def test_a_sensor_that_left_the_declaration_is_converted_and_routed_as_before_when_it_comes_back(monkeypatch):
    """The shared-profile guard counts it, so it must be convertible (else the edit has no way out)."""
    st = world()
    full = decl_for_legacy()
    smaller = copy.deepcopy(full)
    smaller["sensors"] = [s for s in smaller["sensors"] if s["sensorUid"] != S_A]
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        legacy_entries = entries(st, "dev-a")
        put(c, smaller)
        assert row(st, S_A)["state"] == "connected" and not row(st, S_A)["declared"]
        assert edit_profile(c, "p", renamed_key()).status_code == 409   # the guard counts it
        listed = [s["sensorUid"] for s in adopt_all(c).get_json()["sensors"]]
        assert S_A in listed
        assert edit_profile(c, "p", renamed_key()).status_code == 200   # lifted once converted
        put(c, full)                                                     # it comes back
    assert len(st.profiles[INST_A]["metadata"]["linkOutputs"]) == 2
    assert entries(st, "dev-a") == legacy_entries


def test_a_declaration_stored_between_the_plan_and_the_store_is_not_overwritten(monkeypatch):
    st = world()
    real = link_adopt._plan

    def plan_then_declaration(*a):
        out = real(*a)
        # what a declaration PUT committing now would leave: another legacy key on one output
        changed = next(o for (dl, uid, _), o in sorted(st.declared_outputs.items()) if uid == S_A)
        changed["legacy_key"] = "changed"
        return out

    with legacy_env(st, monkeypatch) as (c, w), patch.object(link_adopt, "_plan", plan_then_declaration):
        put(c)
        r = adopt(c, S_A)
    assert (r.status_code, r.get_json()["error"]) == (409, "sensor_changed")
    assert untouched(st) and st.iota_updates == 0


def test_a_device_whose_profile_is_being_changed_is_not_converted(monkeypatch, device_lock):
    st = world()
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        device_lock.plan = ["busy"]
        r = adopt(c, S_A)
    assert (r.status_code, r.get_json()["step"]) == (409, "device_profile")
    assert untouched(st) and st.iota_updates == 0
    assert device_lock.lock_queries() == [("exclusive", "device-profile", f"{TENANT}:{DEV_A}")]


def test_a_profile_change_of_a_device_takes_its_own_lock(monkeypatch, device_lock):
    st = world()
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        device_lock.plan = ["busy"]
        r = c.put(f"/api/sensors/devices/{DEV_A}/profile", headers=AUTH,
                  content_type="application/json", data='{"profile": "q"}')
    assert (r.status_code, r.get_json()["step"]) == (409, "device_profile")
    assert st.iota_updates == 0
    assert device_lock.lock_queries() == [("exclusive", "device-profile", f"{TENANT}:{DEV_A}")]


def test_already_adopted_checks_the_device_in_the_broker(monkeypatch, caplog):
    st = world()
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        assert adopt(c, S_A).status_code == 200
        w.orion.entities[DEV_A]["refDeviceModel"]["object"] = f"urn:ngsi-ld:DeviceModel:{TENANT}:p"
        r = adopt(c, S_A)
    assert (r.status_code, r.get_json()["error"]) == (409, "device_profile_mismatch")
    assert any("INCONSISTENCY" in m and f"sensor={S_A}" in m for m in caplog.messages)


def test_a_device_on_a_leftover_instance_profile_of_its_own_is_named(monkeypatch):
    st = world()
    st.profiles["p"]["instance_device_urn"] = DEV_A
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        r = adopt(c, S_A)
    assert (r.status_code, r.get_json()["error"]) == (409, "Device is on an instance profile of its own")
    assert untouched(st)


def test_a_switch_whose_answer_is_lost_keeps_the_sensor_pending_and_the_same_call_resumes(monkeypatch):
    """The broker took the write, the answer did not arrive: no undo, the Device is on its own profile."""
    st = world()
    real = dataloggers.adopt_device_profile
    calls = []

    def written_then_lost(*a):
        calls.append(a)
        real(*a)
        if len(calls) == 1:
            raise ApiError(502, "Entity update failed", "orion_profile")

    with legacy_env(st, monkeypatch) as (c, w), patch.object(dataloggers, "adopt_device_profile", written_then_lost):
        put(c)
        r = adopt(c, S_A)
        assert r.status_code == 502
        assert row(st, S_A)["profile_code"] == INST_A and row(st, S_A)["device_update_pending"] is True
        assert INST_A in st.profiles and ("db", "adopt_undo") not in st.log
        again = adopt(c, S_A)
    assert (again.status_code, again.get_json()["result"]) == (200, "adopted")
    assert row(st, S_A)["device_update_pending"] is False


def test_a_refusal_is_logged_with_its_ids(monkeypatch, caplog):
    st = world(state="declared_only")
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        assert adopt(c, S_A).status_code == 409
    assert any(f"datalogger={DL}" in m and f"sensor={S_A}" in m and "result=failed" in m
               and "step=link_not_active" in m for m in caplog.messages)


def test_the_sensor_is_read_under_the_shared_lock(monkeypatch):
    st = world()
    order = []
    real_lock, real_read = dataloggers.profile_change_lock, link_confirm._sensor_of_active_link

    @contextmanager
    def lock(tenant):
        order.append("lock")
        with real_lock(tenant) as held:
            yield held

    def read(*a):
        order.append("read")
        return real_read(*a)

    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        with patch.object(dataloggers, "profile_change_lock", lock), \
                patch.object(link_confirm, "_sensor_of_active_link", read):
            assert adopt(c, S_A).status_code == 200
    assert order[:2] == ["lock", "read"]


def test_a_resumed_conversion_compares_the_declared_outputs_only(monkeypatch):
    st = world()
    smaller = decl_for_legacy()
    smaller["sensors"][0]["outputs"] = smaller["sensors"][0]["outputs"][:1]
    real = link_confirm._clear_device_update_pending
    calls = []

    def clear_once_fails(*a):
        calls.append(a)
        if len(calls) == 1:
            raise ApiError(502, "Database error", "db")
        return real(*a)

    with legacy_env(st, monkeypatch) as (c, w), \
            patch.object(link_confirm, "_clear_device_update_pending", clear_once_fails):
        put(c)
        put(c, smaller)
        assert adopt(c, S_A).status_code == 502
        again = adopt(c, S_A)
    assert (again.get_json()["result"], again.get_json()["routingUnchanged"]) == ("adopted", True)


def test_an_output_that_would_route_differently_when_it_comes_back_refuses_the_conversion(monkeypatch):
    """Undeclared now, so today's document is the same either way; back in the declaration the legacy
    rule would pick the measurement by its key, the instance profile the first by parameter."""
    st = world()
    st.profiles["p"]["mapping"]["measurements"] = [
        {"type": "a", "incomingKey": "k1", "sdmAttribute": "airTemperature", "unit": "°C"},
        {"type": "b", "incomingKey": "k2", "sdmAttribute": "airTemperature", "unit": "°C"},
        {"type": "h", "incomingKey": "h", "sdmAttribute": "relativeHumidity", "unit": "%"}]
    full = decl_for_legacy()
    full["sensors"][0]["outputs"][0]["legacy"]["key"] = "k2"
    smaller = copy.deepcopy(full)
    smaller["sensors"][0]["outputs"] = smaller["sensors"][0]["outputs"][1:]
    with legacy_env(st, monkeypatch) as (c, w):
        put(c, full)
        put(c, smaller)
        r = adopt(c, S_A)
    assert (r.status_code, r.get_json()) == (409, {"error": "adopt_would_change_routing"})
    assert untouched(st)
