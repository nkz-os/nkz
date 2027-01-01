"""DELETE /api/sensors/devices removes the IoT Agent device only when it maps to that entity.

The agent keys a device on its externalId alone, so `Device:<t>:X` and
`ManufacturingMachine:<t>:X` share one agent id. Deleting the entity that has no agent
device of its own must leave the other entity's device (and its measurements) alone.
"""
import logging

from tests.telemetry_fakes import AUTH, TENANT, FakeState, client, seed_datalogger, seed_device, wired

DL = "11111111-1111-1111-1111-111111111111"
MACHINE = f"urn:ngsi-ld:ManufacturingMachine:{TENANT}:S1"
TWIN = f"urn:ngsi-ld:ManufacturingMachine:{TENANT}:3f1c2a9e-7b4d-4c1e-9a2b-1d2e3f4a5b6c"


def _agent_device(st, device_id, entity_name):
    st.iota_devices[device_id] = {"device_id": device_id, "entity_name": entity_name,
                                  "entity_type": entity_name.split(":")[2], "apikey": "KEY123",
                                  "attributes": []}


def _state():
    st = FakeState()
    seed_datalogger(st, dl_id=DL)
    return st


def _agent_calls(st, kind):
    return [e for e in st.log if e[:2] == ("iota", kind)]


def test_the_registered_entity_keeps_its_agent_device_when_its_namesake_is_deleted(caplog):
    st = _state()
    sensor = seed_device(st, DL, "S1")            # registered: link row + agent device
    _agent_device(st, "S1", sensor)
    st.catalogue["S1"] = {"profile_code": "p"}    # the Device's catalogue row
    with wired(st) as w:
        w.orion.entities[sensor] = {"id": sensor}
        w.orion.entities[MACHINE] = {"id": MACHINE}  # same externalId, created elsewhere
        with caplog.at_level(logging.WARNING):
            r = client().delete(f"/api/sensors/devices/{MACHINE}", headers=AUTH)
    assert r.status_code == 204
    assert st.iota_devices["S1"]["entity_name"] == sensor
    assert _agent_calls(st, "delete") == []
    assert MACHINE not in w.orion.entities and sensor in w.orion.entities
    assert [d["device_urn"] for d in st.devices] == [sensor]
    assert any("belongs to another entity" in m for m in caplog.messages)
    assert st.catalogue == {"S1": {"profile_code": "p"}}


def test_the_entity_s_own_agent_device_is_read_then_deleted():
    st = _state()
    sensor = seed_device(st, DL, "S1")
    _agent_device(st, "S1", sensor)
    st.catalogue["S1"] = {"profile_code": "p"}
    with wired(st) as w:
        w.orion.entities[sensor] = {"id": sensor}
        r = client().delete(f"/api/sensors/devices/{sensor}", headers=AUTH)
    assert r.status_code == 204
    assert "S1" not in st.iota_devices and sensor not in w.orion.entities
    gets = st.log.index(("iota", "get", "S1"))
    assert st.log.index(("iota", "delete", "S1")) > gets
    assert st.catalogue == {} and ("catalogue", "delete", "S1", 1) in st.log   # its catalogue row went with it


def test_a_machine_with_no_agent_device_is_deleted_without_an_agent_delete():
    st = _state()                                  # a robot twin: no link, no agent device
    with wired(st) as w:
        w.orion.entities[TWIN] = {"id": TWIN}
        r = client().delete(f"/api/sensors/devices/{TWIN}", headers=AUTH)
    assert r.status_code == 204
    assert TWIN not in w.orion.entities
    assert _agent_calls(st, "get") and _agent_calls(st, "delete") == []


def test_a_failed_agent_read_leaves_device_and_entity_and_says_so(caplog):
    st = _state()
    sensor = seed_device(st, DL, "S1")
    _agent_device(st, "S1", sensor)
    st.fail["iota_get"] = 500
    with wired(st) as w:
        w.orion.entities[sensor] = {"id": sensor}
        with caplog.at_level(logging.ERROR):
            r = client().delete(f"/api/sensors/devices/{sensor}", headers=AUTH)
    assert r.status_code == 502
    body = r.get_json()
    assert body["step"] == "iota_device" and "left in place" in body["error"]
    assert "S1" in st.iota_devices and _agent_calls(st, "delete") == []
    assert sensor in w.orion.entities          # the entity goes last: a retry finishes the job
    assert any("left in place" in m for m in caplog.messages)


def test_an_unreachable_agent_is_a_failed_read_not_a_skip():
    st = _state()
    sensor = seed_device(st, DL, "S1")
    _agent_device(st, "S1", sensor)

    def unreachable(url, headers, device_id):
        st.log.append(("iota", "get", device_id))
        raise ConnectionError("agent down")

    with wired(st) as w:
        import dataloggers
        dataloggers.iot_agent.get_device = unreachable
        w.orion.entities[sensor] = {"id": sensor}
        r = client().delete(f"/api/sensors/devices/{sensor}", headers=AUTH)
    assert r.status_code == 502 and r.get_json()["step"] == "iota_device"
    assert "S1" in st.iota_devices and _agent_calls(st, "delete") == []
    assert sensor in w.orion.entities
