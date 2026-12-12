"""A placed Device keeps its instance profile: no profile switch (I1), no success without an agent update (I2),
and a placement whose sensor row vanished is refused (M6)."""
import copy
import json
from unittest.mock import patch

from tests.telemetry_fakes import AUTH, PARCEL, TENANT, FakeState  # isort: skip
from tests.test_link_confirm import SENSOR, change, confirm, declare, placed  # isort: skip
from tests.test_link_routing import PROFILE_A, link, stored  # isort: skip
from tests.test_link_routing_hooks import place_one, stored_placed, legacy_env, put  # isort: skip
from tests.test_link_pairing import DL  # isort: skip
from tests.test_link_routing import world  # isort: skip

import blueprints.sensors as sensors
import dataloggers
import link_confirm


def routing_keys(st):
    return {e["outputUid"]: (e["key"], e.get("statistics")) for d in stored(st)["devices"] for e in d["outputs"]}


def switch(c, urn, code):
    return c.put(f"/api/sensors/devices/{urn}/profile", headers=AUTH, content_type="application/json",
                 data=json.dumps({"profile": code}))


def agent_and_broker_writes(st):
    return [e for e in st.log if e[:2] in (("iota", "update"), ("iota", "provision"), ("orion", "patch"))]


# -- I1 ----------------------------------------------------------------------------

def test_a_placed_device_cannot_switch_to_a_shared_profile(monkeypatch):
    st = FakeState()
    with stored_placed(st, monkeypatch) as (c, w):
        urn = place_one(st, c)
        inst = st.declared_sensors[(DL, SENSOR)]["profile_code"]
        st.profiles["shared-x"] = {**copy.deepcopy(PROFILE_A), "code": "shared-x"}
        profiles_before = copy.deepcopy(st.profiles)
        history_before = copy.deepcopy(st.profile_history)
        entity_before = copy.deepcopy(w.orion.entities[urn])
        keys_before, version = routing_keys(st), link(st)["routing_version"]
        st.log.clear()
        r = switch(c, urn, "shared-x")
        assert r.status_code == 409, r.get_json()
        assert r.get_json() == {"error": "Device is declared by its datalogger; change its outputs "
                                         "through the datalogger link", "step": "link"}
        assert agent_and_broker_writes(st) == []
        assert w.orion.entities[urn] == entity_before
    assert st.profiles == profiles_before and st.profile_history == history_before
    assert st.declared_sensors[(DL, SENSOR)]["profile_code"] == inst
    assert (routing_keys(st), link(st)["routing_version"]) == (keys_before, version)


def test_an_undeclared_device_switches_profile_as_before(monkeypatch):
    st = world()
    st.profiles["p2"] = copy.deepcopy(PROFILE_A)
    with legacy_env(st, monkeypatch, orion=(("dev-a", "p"), ("dev-b", "q"), ("dev-c", "p"))) as (c, w):
        from tests.telemetry_fakes import seed_device
        seed_device(st, DL, "dev-c")
        urn = f"urn:ngsi-ld:Device:{TENANT}:dev-c"           # no declared sensor points at it
        with patch.object(dataloggers, "declared_sensors_on_device",
                          wraps=dataloggers.declared_sensors_on_device) as spy:
            r = switch(c, urn, "p2")
        assert r.status_code == 200, r.get_json()
        assert spy.call_count == 1 and spy.call_args.kwargs["placed_only"] is True


def test_a_legacy_sensors_device_still_switches_and_the_routing_follows(monkeypatch):
    # A declared sensor bound to a Device that existed before pairing has no instance profile: it is
    # not "placed" by the link, so its shared profile can still be switched and the rebuild hook runs.
    st = world()
    st.profiles["p2"] = copy.deepcopy(PROFILE_A)
    st.profiles["p2"]["mapping"]["measurements"][0]["incomingKey"] = "t2"
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        row = next(r for r in st.declared_sensors.values() if r["device_urn"])
        assert row["profile_code"] is None
        before = link(st)["routing_version"]
        r = switch(c, row["device_urn"], "p2")
        assert r.status_code == 200, r.get_json()
    assert link(st)["routing_version"] == before + 1


# -- I2 ----------------------------------------------------------------------------

def outputs_body():
    return {"windowSeconds": 60, "outputs": [
        {"outputUid": f"{SENSOR}-speed", "sdmAttribute": "windSpeed", "statistics": ["mean", "max"]}]}


def test_change_outputs_needs_the_device_in_the_reprovisioned_list_and_converges(monkeypatch):
    st = FakeState()
    with stored_placed(st, monkeypatch) as (c, w):
        urn = place_one(st, c)
        version, keys = link(st)["routing_version"], routing_keys(st)
        history = len(st.routing_history)
        st.log.clear()
        with patch.object(dataloggers, "_orion_devices", lambda t, urns: {}):      # 200 without the Device
            r = change(c, outputs_body())
        assert r.status_code == 502, r.get_json()
        assert r.get_json() == {"error": "Device update failed", "step": "device_update"}
        assert [e for e in st.log if e[:2] == ("iota", "update")] == []
        assert link(st)["routing_version"] == version and len(st.routing_history) == history
        assert routing_keys(st) == keys
        code = st.declared_sensors[(DL, SENSOR)]["profile_code"]
        assert [m["sdmAttribute"] for m in st.profiles[code]["mapping"]["measurements"]] == ["windSpeed"]  # saved
        r = change(c, outputs_body())                      # the broker answers normally: same body converges
        assert r.status_code == 200, r.get_json()
        assert [e for e in st.log if e[:2] == ("iota", "update")] != []
        assert link(st)["routing_version"] == version + 1
        assert set(routing_keys(st)) == {f"{SENSOR}-speed"}
        again = change(c, outputs_body())
        assert again.status_code == 200 and link(st)["routing_version"] == version + 1


def test_change_outputs_with_a_listing_failure_is_502_before_the_rebuild(monkeypatch):
    st = FakeState()
    with stored_placed(st, monkeypatch) as (c, w):
        place_one(st, c)
        version = link(st)["routing_version"]
        with patch.object(dataloggers, "reprovision_profile_devices", side_effect=RuntimeError("down")):
            r = change(c, outputs_body())
        assert r.status_code == 502 and r.get_json()["step"] == "device_update"
        assert link(st)["routing_version"] == version
        with patch.object(sensors.device_models, "refresh_profile", return_value={"refresh_failed": True}):
            r = change(c, outputs_body())
        assert r.status_code == 502 and r.get_json()["step"] == "device_update"
        assert link(st)["routing_version"] == version


# -- M6 ----------------------------------------------------------------------------

def test_a_sensor_row_that_vanishes_before_connect_is_409_and_the_profile_is_dropped(monkeypatch):
    st = FakeState()
    with stored_placed(st, monkeypatch) as (c, w):
        real = sensors._register_core

        def register_then_lose_the_logger(tenant, data):
            out = real(tenant, data)
            st.declared_sensors.clear()           # the datalogger was deleted meanwhile; its rows cascade
            st.devices.clear()
            return out
        with patch.object(sensors, "_register_core", register_then_lose_the_logger):
            r = confirm(c)
        assert r.status_code == 409, r.get_json()
        assert r.get_json() == {"error": "Datalogger link changed during placement", "step": "link"}
    assert [p for p in st.profiles.values() if p.get("instance_device_urn")] == []   # compensation ran
    assert len(w.orion.entities) == 1       # the Device itself is left to the Device delete route


# -- I2 follow-up: nothing new reaches the logger until the device update is confirmed -------------

import link_auth  # noqa: E402
import link_wire  # noqa: E402
from tests.test_link_declaration import GOLDEN, URL as DECLARATION_URL  # isort: skip  # noqa: E402
from tests.test_link_pairing import SECRET  # isort: skip  # noqa: E402
from tests.test_link_confirm import STATUS  # isort: skip  # noqa: E402

U1, U2 = "aaaaaaaa-1111-4000-8000-000000000001", "aaaaaaaa-2222-4000-8000-000000000002"
O1S, O1D, O2S = ("bbbbbbbb-0000-4000-8000-00000000000%d" % i for i in (1, 2, 3))
CRED2 = "nkz_dl_pending-test-credential"


def two_sensor_world(st):
    """A platform logger with two declared, never placed sensors (wire-valid uids) and a stored declaration."""
    declare(st, U1, outputs=[(O1S, "windSpeed", "m/s", False), (O1D, "windDirection", "deg", False)])
    declare(st, U2, name="Second", outputs=[(O2S, "windSpeed", "m/s", False)])
    sensors_doc = []
    for uid, name, outs in ((U1, "Wind probe", [(O1S, "windSpeed", "m/s"), (O1D, "windDirection", "deg")]),
                            (U2, "Second", [(O2S, "windSpeed", "m/s")])):
        sensor = copy.deepcopy(GOLDEN["declaration"]["sensors"][0])
        sensor.update(sensorUid=uid, name=name, legacy={"externalId": None})
        template = sensor["outputs"][0]
        sensor["outputs"] = [{**copy.deepcopy(template), "outputUid": o, "name": n, "unit": u,
                              "legacy": {"key": None}} for o, n, u in outs]
        sensors_doc.append(sensor)
    doc = {**copy.deepcopy(GOLDEN["declaration"]), "sensors": sensors_doc}
    st.links[DL].update(declaration=doc, declaration_hash=link_wire.canonical_hash(doc), routing_version=0)
    digest = link_auth.hash_secret(CRED2)
    st.credentials[digest] = dict(datalogger_id=DL, tenant_id=TENANT, credential_hash=digest)
    return doc


def payload(uid, outs, stats=("mean", "max")):
    return {"name": "Wind probe" if uid == U1 else "Second", "location": {"lat": 42.0, "lon": -2.0},
            "controlledAsset": [PARCEL], "windowSeconds": 60, "observationContext": {"medium": "ambientAir"},
            "outputs": [{"outputUid": o, "sdmAttribute": a, "statistics": list(stats)} for o, a in outs]}


def pending_flag(st, uid=U1):
    return st.declared_sensors[(DL, uid)]["device_update_pending"]


def shown(c):
    r = c.get(STATUS, headers=AUTH)
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def test_routing_is_held_until_the_device_update_is_confirmed(monkeypatch):
    st = FakeState()
    doc = two_sensor_world(st)
    other = "33333333-3333-3333-3333-333333333333"
    from tests.telemetry_fakes import seed_datalogger
    seed_datalogger(st, dl_id=other, tenant="tenant-b", username="dl_cccccccccccccccc")
    st.declared_sensors[(other, "s")] = dict(datalogger_id=other, tenant_id="tenant-b", sensor_uid="s",
                                             state="connected", device_update_pending=True, declared=True)
    with placed(st, monkeypatch) as (c, w):
        first = confirm(c, U1, payload(U1, [(O1S, "windSpeed"), (O1D, "windDirection")]))
        assert first.status_code == 201, first.get_json()
        version, document = link(st)["routing_version"], copy.deepcopy(link(st)["routing_document"])
        assert version == 1 and pending_flag(st) is False

        change_body = payload(U1, [(O1S, "windSpeed")])
        with patch.object(dataloggers, "_orion_devices", lambda t, urns: {}):          # 200 without the Device
            r = change(c, change_body, U1)
        assert r.status_code == 502 and r.get_json()["step"] == "device_update"
        assert pending_flag(st) is True
        assert [s for s in shown(c)["sensors"] if s["sensorUid"] == U1][0]["deviceUpdatePending"] is True

        # a declaration resend and an activation meanwhile store nothing and mark the logger behind
        changed = copy.deepcopy(doc)
        changed["software"] = {"name": "datak", "version": "9"}
        headers = {"X-Internal-Service-Secret": SECRET, "X-Datalogger-Credential": CRED2}
        put_r = c.put(DECLARATION_URL, headers=headers, content_type="application/json", data=json.dumps(changed))
        act = c.post(f"/api/sensors/dataloggers/{DL}/link/activate", headers=AUTH)
        for r in (put_r, act):
            assert r.status_code == 502 and r.get_json()["step"] == "routing", r.get_json()
        assert (link(st)["routing_version"], link(st)["routing_document"]) == (version, document)
        assert shown(c)["routingStale"] is True

        # another sensor of the same logger: its placement stands, the document does not move
        second = confirm(c, U2, payload(U2, [(O2S, "windSpeed")]))
        assert second.status_code == 502 and second.get_json()["step"] == "routing"
        assert st.declared_sensors[(DL, U2)]["state"] == "connected"
        assert link(st)["routing_version"] == version

        # the broker answers: the same request converges
        r = change(c, change_body, U1)
        assert r.status_code == 200, r.get_json()
        assert pending_flag(st) is False
        assert link(st)["routing_version"] == version + 1
        assert {e["outputUid"] for d in stored(st)["devices"] for e in d["outputs"]} == {O1S, O2S}
        assert shown(c)["routingStale"] is False

        # a deleted Device releases the sensor and clears the flag
        with patch.object(dataloggers, "_orion_devices", lambda t, urns: {}):
            assert change(c, payload(U1, [(O1S, "windSpeed")], ("mean",)), U1).status_code == 502
        assert pending_flag(st) is True
        urn = st.declared_sensors[(DL, U1)]["device_urn"]
        assert c.delete(f"/api/sensors/devices/{urn}", headers=AUTH).status_code == 204
        assert st.declared_sensors[(DL, U1)]["device_update_pending"] is False
    assert st.declared_sensors[(other, "s")]["device_update_pending"] is True        # another tenant untouched


# -- round 2: F1 (flag read after the profile reads) and F4 (a hold is not a database error) ----------

def test_a_flag_committed_while_the_build_reads_profiles_holds_the_build(monkeypatch, caplog):
    import logging
    st = FakeState()
    with stored_placed(st, monkeypatch) as (c, w):
        place_one(st, c)
        code = st.declared_sensors[(DL, SENSOR)]["profile_code"]
        version, document = link(st)["routing_version"], copy.deepcopy(link(st)["routing_document"])
        real = dataloggers.read_profile

        def racing(tenant, profile_code):
            # `change_outputs` commits the new profile and its flag after `_placed` was read
            st.declared_sensors[(DL, SENSOR)]["device_update_pending"] = True
            mapping = st.profiles[code]["mapping"]
            mapping["measurements"] = mapping["measurements"][:1]
            return real(tenant, profile_code)
        caplog.clear()
        with patch.object(dataloggers, "read_profile", racing):
            r = c.post(f"/api/sensors/dataloggers/{DL}/link/activate", headers=AUTH)
        assert r.status_code == 502 and r.get_json()["step"] == "routing", r.get_json()
        assert (link(st)["routing_version"], link(st)["routing_document"]) == (version, document)
        assert link(st)["routing_stale"] is True
        # F4: one WARNING naming the logger and the sensor, no record at ERROR
        assert [x for x in caplog.records if x.levelno >= logging.ERROR] == []
        held = [x.getMessage() for x in caplog.records if "routing held" in x.getMessage()]
        assert len(held) == 1 and DL in held[0] and SENSOR in held[0]


def test_an_early_flag_also_holds_without_an_error_record(monkeypatch, caplog):
    import logging
    st = FakeState()
    with stored_placed(st, monkeypatch) as (c, w):
        place_one(st, c)
        st.declared_sensors[(DL, SENSOR)]["device_update_pending"] = True
        caplog.clear()
        r = c.post(f"/api/sensors/dataloggers/{DL}/link/activate", headers=AUTH)
        assert r.status_code == 502 and r.get_json() == {"error": "Device update pending", "step": "routing"}
        assert [x for x in caplog.records if x.levelno >= logging.ERROR] == []
        assert len([x for x in caplog.records if "routing held" in x.getMessage()]) == 1


def test_the_device_of_an_incomplete_sensor_cannot_switch_profile(monkeypatch):
    # F3: `_register_core` made the Device, `_connect` did not run: device_urn is still empty
    st = FakeState()
    with stored_placed(st, monkeypatch) as (c, w):
        urn = place_one(st, c)
        st.declared_sensors[(DL, SENSOR)].update(state="incomplete", device_urn=None)
        st.profiles["shared-x"] = {**copy.deepcopy(PROFILE_A), "code": "shared-x"}
        entity_before = copy.deepcopy(w.orion.entities[urn])
        st.log.clear()
        r = switch(c, urn, "shared-x")
        assert r.status_code == 409 and r.get_json()["step"] == "link", r.get_json()
        assert agent_and_broker_writes(st) == []
        assert w.orion.entities[urn] == entity_before
