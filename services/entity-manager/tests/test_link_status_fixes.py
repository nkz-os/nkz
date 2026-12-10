"""The link status: its role, `paired` follows the credential, `assignedProblem` checks the assigned parameter."""
from tests.telemetry_fakes import AUTH  # isort: skip
from tests.test_link_pairing import DL, USER, new_code, pair  # isort: skip
from tests.test_link_routing import (  # isort: skip
    HUM, STATUS, TEMP, decl_for_legacy, env, link, put, status, stored, world)


def test_status_needs_an_installer_role(monkeypatch):
    st = world()
    with env(st, monkeypatch, roles=("Farmer",)) as (c, w):
        r = c.get(STATUS, headers=AUTH)
        assert r.status_code == 403
        assert "sensors" not in r.get_json()


def test_paired_follows_the_credential_unpair_repair_and_revoke(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        put(c)
        assert status(c)["paired"] is True
        assert c.delete(STATUS, headers=AUTH).status_code == 204
        after = status(c)
        assert after["paired"] is False
        assert after["routingState"] == "platform" and after["routing"]["version"] == 1   # history still shown
        assert len(after["sensors"]) == 2
        assert pair(c, new_code(c)["code"], username=USER).status_code == 200
        assert status(c)["paired"] is True
        assert c.post(f"/api/sensors/dataloggers/{DL}/revoke", headers=AUTH).status_code == 200
        assert status(c)["paired"] is False


def outputs_of(shown):
    return {o["outputUid"]: o for s in shown["sensors"] for o in s["outputs"]}


def test_assigned_problem_checks_the_current_unit_against_the_assigned_parameter(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        put(c)
        first = outputs_of(status(c))
        assert first[TEMP]["assigned"]["sdmAttribute"] == "airTemperature"
        assert first[TEMP]["assignedProblem"] is None and first[HUM]["assignedProblem"] is None
        document, version = stored(st), link(st)["routing_version"]
        changed = decl_for_legacy()
        changed["sensors"][0]["outputs"][0]["unit"] = "%"        # the temperature register now reports percent
        put(c, changed)
        shown = outputs_of(status(c))
        assert shown[TEMP]["assignedProblem"] == "unit_mismatch"
        assert shown[TEMP]["assigned"]["sdmAttribute"] == "airTemperature"
        assert shown[HUM]["assignedProblem"] is None
        assert (stored(st), link(st)["routing_version"]) == (document, version)   # routing unchanged
        changed["sensors"][0]["outputs"][0]["unit"] = "furlongs"
        put(c, changed)
        assert outputs_of(status(c))[TEMP]["assignedProblem"] == "unit_unknown"


def test_an_unassigned_output_has_no_assigned_problem(monkeypatch):
    st = world(devices=())
    with env(st, monkeypatch, orion=()) as (c, w):
        put(c)
        assert all(o["assigned"] is None and o["assignedProblem"] is None
                   for o in outputs_of(status(c)).values())


# -- round 2: F5 and F7 ------------------------------------------------------------------------------

def test_assigned_problem_for_an_attribute_outside_the_candidates(monkeypatch):
    # F5: the legacy sensor's profile publishes an attribute that is not a candidate; its catalogue row
    # is read on its own.
    import observation_catalogue
    from unittest.mock import patch
    st = world()
    st.profiles["p"]["mapping"]["measurements"][0].update(sdmAttribute="customAttribute", incomingKey="c")
    with env(st, monkeypatch) as (c, w):
        doc = decl_for_legacy()
        doc["sensors"][0]["outputs"][0]["legacy"]["key"] = "customAttribute"
        put(c, doc)
        real = observation_catalogue.get_property
        rows = {"customAttribute": {"unit": "%", "temporal_semantics": "instant"}}
        with patch.object(observation_catalogue, "get_property",
                          lambda t, n: rows.get(n) or real(t, n)):
            shown = outputs_of(status(c))
        assert shown[TEMP]["assigned"]["sdmAttribute"] == "customAttribute"
        assert shown[TEMP]["assignedProblem"] == "unit_mismatch"          # declared in degrees C, recorded in %

        def broken(t, n):
            if n == "customAttribute":
                raise RuntimeError("catalogue down")
            return real(t, n)
        with patch.object(observation_catalogue, "get_property", broken):
            soft = status_response(c)
        assert soft.status_code == 200
        assert outputs_of(soft.get_json())[TEMP]["assignedProblem"] is None


def status_response(c):
    return c.get(STATUS, headers=AUTH)


def test_status_carries_window_and_editability_per_sensor(monkeypatch):
    # F7
    from tests.telemetry_fakes import FakeState
    from tests.test_link_confirm import SENSOR, confirm, declare, placed
    st = FakeState()
    declare(st)
    with placed(st, monkeypatch) as (c, w):
        before = {s["sensorUid"]: s for s in c.get(STATUS, headers=AUTH).get_json()["sensors"]}[SENSOR]
        assert (before["windowSeconds"], before["outputsEditable"]) == (None, False)        # pending
        assert confirm(c).status_code == 201
        code = st.declared_sensors[(DL, SENSOR)]["profile_code"]
        # another tenant's profile with the same code is never read
        st.profiles[code]["tenant_id"] = "tenant-b"
        hidden = c.get(STATUS, headers=AUTH).get_json()["sensors"][0]
        assert hidden["windowSeconds"] is None
        st.profiles[code]["tenant_id"] = "tenant-a"
        got = c.get(STATUS, headers=AUTH).get_json()["sensors"][0]
        assert (got["windowSeconds"], got["outputsEditable"]) == (60, True)
        st.declared_sensors[(DL, SENSOR)].update(state="incomplete")             # device_urn still set
        assert c.get(STATUS, headers=AUTH).get_json()["sensors"][0]["outputsEditable"] is False
        st.declared_sensors[(DL, SENSOR)].update(state="connected", device_urn=None)
        assert c.get(STATUS, headers=AUTH).get_json()["sensors"][0]["outputsEditable"] is False
        st.declared_sensors[(DL, SENSOR)].update(state="incomplete", device_urn=None)
        inc = c.get(STATUS, headers=AUTH).get_json()["sensors"][0]
        assert inc["outputsEditable"] is False


def test_a_legacy_sensor_has_no_window_and_is_not_editable(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        put(c)
        probe = [s for s in status(c)["sensors"] if s["state"] == "connected"][0]
    assert (probe["windowSeconds"], probe["outputsEditable"]) == (None, False)
