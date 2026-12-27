"""Removing a machine takes an installer role only when registration left a fact for it.

The facts are a datalogger link row, a declared sensor placed on it and an IoT Agent device that
maps to it. The id's shape is not one: robot twins and fleet machines share it, and whoever may
delete them today keeps that. A lookup that fails counts as registered: nothing is removed. A
Device of the registered shape (a sensor or a gateway) stays an installer's, with or without facts.
"""
import logging
from unittest.mock import MagicMock, patch

import pytest

from tests.telemetry_fakes import (AUTH, TENANT, FakeState, client, seed_agent_device, seed_datalogger,
                                   seed_device, wired)

DL = "11111111-1111-1111-1111-111111111111"
TWIN = f"urn:ngsi-ld:ManufacturingMachine:{TENANT}:3f1c2a9e-7b4d-4c1e-9a2b-1d2e3f4a5b6c"
TRACTOR = f"urn:ngsi-ld:ManufacturingMachine:{TENANT}:tractor_1"
LOOSE_DEVICE = f"urn:ngsi-ld:Device:{TENANT}:probe_9"
FARMER = ("Farmer",)


def _state():
    st = FakeState()
    seed_datalogger(st, dl_id=DL)
    return st


def _link(st, urn, external_id):
    st.devices.append(dict(datalogger_id=DL, tenant_id=TENANT, device_urn=urn, external_id=external_id,
                           dm_writer="em", dm_shape=None))


def _as(roles):
    # Which `require_auth` stub decorated the views depends on which test module imported
    # first, so the roles are pinned where the route reads them (as test_datalogger_roles does).
    import blueprints.sensors as sensors
    return patch.object(sensors, "_get_user_roles", return_value=list(roles))


def _delete(st, urn, roles=FARMER):
    with wired(st) as w, _as(roles):
        w.orion.entities[urn] = {"id": urn}
        r = client(roles=roles).delete(f"/api/sensors/devices/{urn}", headers=AUTH)
        return r, w


def _untouched(st, w, urn):
    assert urn in w.orion.entities
    assert not [e for e in st.log if e[:2] == ("iota", "delete")]


# ── no registration fact: whoever may delete it today still may ─────────────────────────

@pytest.mark.parametrize("urn", [TWIN, TRACTOR])
def test_a_farmer_removes_a_machine_registration_never_touched(urn):
    st = _state()
    r, w = _delete(st, urn)
    assert r.status_code == 204, r.get_json()
    assert urn not in w.orion.entities


def test_a_farmer_removing_a_machine_leaves_everything_of_its_registered_namesake():
    # Device:<t>:tractor_1 is a registered sensor: link row, agent device (keyed on the externalId
    # the machine shares), a declared sensor placed on it, its DeviceMeasurement and an open
    # deployment. Removing the bare machine ManufacturingMachine:<t>:tractor_1 touches none of them.
    import deployments
    import link_confirm
    st = _state()
    sensor = seed_device(st, DL, "tractor_1")
    seed_agent_device(st, "tractor_1", sensor)
    st.declared_sensors[(DL, "probe")] = dict(datalogger_id=DL, tenant_id=TENANT, sensor_uid="probe",
                                             device_urn=sensor, external_id="tractor_1", profile_code="p1",
                                             state="connected")
    measurement = f"urn:ngsi-ld:DeviceMeasurement:{TENANT}:tractor_1-temperature"
    closed = MagicMock(return_value=None)
    with wired(st) as w, _as(FARMER), patch.object(deployments, "close_open_deployment", closed), \
            patch.object(link_confirm, "release_device", wraps=link_confirm.release_device) as release:
        w.orion.entities[sensor] = {"id": sensor}
        w.orion.entities[measurement] = {"id": measurement}
        w.orion.entities[TRACTOR] = {"id": TRACTOR}
        r = client(roles=FARMER).delete(f"/api/sensors/devices/{TRACTOR}", headers=AUTH)
    assert r.status_code == 204, r.get_json()
    assert TRACTOR not in w.orion.entities
    assert sensor in w.orion.entities and measurement in w.orion.entities
    assert st.iota_devices["tractor_1"]["entity_name"] == sensor
    assert not [e for e in st.log if e[:2] == ("iota", "delete")]
    assert [d["device_urn"] for d in st.devices] == [sensor]
    assert st.declared_sensors[(DL, "probe")]["device_urn"] == sensor
    assert st.declared_sensors[(DL, "probe")]["state"] == "connected"
    assert [c.args[1] for c in closed.call_args_list] == [TRACTOR]
    assert [c.args[1] for c in release.call_args_list] == [TRACTOR]


# ── a registration fact: installers only, nothing changes for anyone else ───────────────

def test_a_linked_machine_is_refused_to_a_farmer():
    st = _state()
    _link(st, TRACTOR, "tractor_1")
    r, w = _delete(st, TRACTOR)
    assert r.status_code == 403 and "TechnicalConsultant" in r.get_json()["error"]
    _untouched(st, w, TRACTOR)
    assert [d["device_urn"] for d in st.devices] == [TRACTOR]


def test_a_machine_with_its_own_agent_device_is_refused_to_a_farmer():
    st = _state()
    seed_agent_device(st, "tractor_1", TRACTOR)
    r, w = _delete(st, TRACTOR)
    assert r.status_code == 403
    _untouched(st, w, TRACTOR)
    assert "tractor_1" in st.iota_devices


def test_a_machine_a_declared_sensor_is_placed_on_is_refused_to_a_farmer():
    import dataloggers
    st = _state()
    with patch.object(dataloggers, "declared_sensors_on_device", return_value=[(DL, "probe")]):
        r, w = _delete(st, TRACTOR)
    assert r.status_code == 403
    _untouched(st, w, TRACTOR)


@pytest.mark.parametrize("urn", [LOOSE_DEVICE, f"urn:ngsi-ld:Device:{TENANT}:gw-0a1b2c3d4e5f",
                                 "urn:ngsi-ld:ManufacturingMachine:tenant-b:tractor_1"])
def test_a_device_or_another_tenant_s_id_is_refused_to_a_farmer_without_any_fact(urn):
    st = _state()
    r, w = _delete(st, urn)
    assert r.status_code == 403
    _untouched(st, w, urn)


@pytest.mark.parametrize("roles", [("TenantAdmin",), ("TechnicalConsultant",), ("PlatformAdmin",)])
def test_an_installer_still_removes_a_registered_machine(roles):
    st = _state()
    _link(st, TRACTOR, "tractor_1")
    seed_agent_device(st, "tractor_1", TRACTOR)
    r, w = _delete(st, TRACTOR, roles=roles)
    assert r.status_code == 204, r.get_json()
    assert TRACTOR not in w.orion.entities and "tractor_1" not in st.iota_devices and st.devices == []


# ── a lookup that fails counts as registered (fail closed) ──────────────────────────────

def _broken(*_a, **_k):
    import dataloggers
    raise dataloggers.ApiError(502, "Database error", "link")


@pytest.mark.parametrize("lookup", ["device_link", "declared_sensors_on_device"])
def test_a_failed_registration_read_refuses_a_farmer(lookup, caplog):
    import dataloggers
    st = _state()
    with patch.object(dataloggers, lookup, side_effect=_broken), caplog.at_level(logging.WARNING):
        r, w = _delete(st, TWIN)
    assert r.status_code == 403
    _untouched(st, w, TWIN)
    assert any("registration lookup failed" in m for m in caplog.messages)


_ODD_REPLIES = {"a list": ["tractor_1"], "nothing": None, "no entity_name": {"device_id": "tractor_1"}}


@pytest.mark.parametrize("failure", [500, "unreachable", *_ODD_REPLIES])
def test_a_failed_agent_read_refuses_a_farmer(failure, caplog):
    import dataloggers
    st = _state()
    if failure == "unreachable":
        def get_device(url, headers, device_id):
            raise ConnectionError("agent down")
    elif failure in _ODD_REPLIES:
        def get_device(url, headers, device_id, _reply=_ODD_REPLIES[failure]):
            return _reply
    with wired(st) as w, _as(FARMER):
        if failure == "unreachable" or failure in _ODD_REPLIES:
            dataloggers.iot_agent.get_device = get_device
        else:
            st.fail["iota_get"] = failure
        w.orion.entities[TWIN] = {"id": TWIN}
        with caplog.at_level(logging.WARNING):
            r = client(roles=FARMER).delete(f"/api/sensors/devices/{TWIN}", headers=AUTH)
    assert r.status_code == 403
    _untouched(st, w, TWIN)
    assert any("registration lookup failed" in m for m in caplog.messages)


# ── the generic instance delete applies the same rule ───────────────────────────────────

def _generic_delete(st, urn, roles):
    from flask import Flask, g
    import blueprints.entities as entities
    app = Flask(__name__)
    with wired(st) as w:
        w.orion.entities[urn] = {"id": urn}
        view = entities.delete_instance
        while hasattr(view, "__wrapped__"):
            view = view.__wrapped__
        with app.test_request_context(), patch.object(entities, "log_entity_operation"):
            g.tenant, g.farmer_id, g.roles = TENANT, "f1", list(roles)
            resp = view("ManufacturingMachine", urn)
        return resp, w


def test_the_generic_delete_lets_a_farmer_remove_an_unregistered_machine():
    st = _state()
    resp, w = _generic_delete(st, TRACTOR, FARMER)
    status = resp[1] if isinstance(resp, tuple) else resp.status_code
    assert status == 200
    assert TRACTOR not in w.orion.entities


def test_the_generic_delete_refuses_a_farmer_a_machine_with_its_own_agent_device():
    st = _state()
    seed_agent_device(st, "tractor_1", TRACTOR)
    resp, w = _generic_delete(st, TRACTOR, FARMER)
    assert resp[1] == 403
    _untouched(st, w, TRACTOR)
