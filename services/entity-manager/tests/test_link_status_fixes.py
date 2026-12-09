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
