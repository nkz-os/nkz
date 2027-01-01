"""register_sensor when the IoT Agent's answer is lost (PND-851).

The agent may create the device and the answer never arrive (time out, cut connection). The
registration must not leave that device behind, and a retry over such a leftover must succeed.
Only a leftover that is provably ours and orphaned is removed: same tenant service (the request's
headers), same apikey, same entity name, the entity created by this very request (Orion answered
201, so none existed before) and no datalogger link. Anything else is a conflict or a retryable
error, never a removal.
"""
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import requests

from tests.telemetry_fakes import AUTH, PARCEL, PROFILE, TENANT, FakeState, client, seed_datalogger, wired

import dataloggers  # after telemetry_fakes: it stubs the modules dataloggers imports

DL = "11111111-1111-1111-1111-111111111111"
URN = f"urn:ngsi-ld:Device:{TENANT}:S1"
BASE = {"external_id": "S1", "name": "Sensor 1", "profile": "p",
        "location": {"lat": 42.0, "lon": -2.0}, "controlledAsset": [PARCEL],
        "datalogger_id": DL}


@pytest.fixture(autouse=True)
def _tenant_headers(monkeypatch):
    """The FIWARE headers' tenant as the real inject_fiware_headers sets it (the shared fakes drop it)."""
    monkeypatch.setattr(dataloggers, "iota_headers", lambda tenant: {
        "Content-Type": "application/json", "NGSILD-Tenant": tenant, "Fiware-Service": tenant,
        "Fiware-ServicePath": "/"})


def _state():
    st = FakeState()
    seed_datalogger(st, dl_id=DL)
    st.profiles["p"] = dict(PROFILE)
    st.iota_strict = True  # as the real agent: an existing (id, apikey, service) answers 409
    return st


def _register(c):
    return c.post("/api/sensors/register", content_type="application/json",
                  headers=AUTH, data=json.dumps(BASE))


def _leftover(st, **over):
    doc = {"device_id": "S1", "entity_name": URN, "entity_type": "Device", "apikey": "KEY123",
           "attributes": []}
    doc.update(over)
    st.iota_devices["S1"] = doc


def _calls(st, kind):
    return [e for e in st.log if e[:2] == ("iota", kind)]


# --- the answer is lost -------------------------------------------------------------------


def test_a_lost_answer_after_the_agent_created_the_device_removes_it_and_answers_retryable():
    st = _state()
    st.iota_lost_replies = ["after"]
    with wired(st) as w:
        r = _register(client())
    assert r.status_code == 503, r.get_json()
    assert r.get_json()["step"] == "iota_device"
    assert st.iota_devices == {}  # nothing left in the agent
    assert w.orion.entities == {} and st.devices == []


@pytest.mark.parametrize("error", [requests.exceptions.ConnectionError, requests.exceptions.ChunkedEncodingError])
def test_a_cut_connection_is_a_lost_answer_too(error):
    st = _state()
    st.iota_lost_replies = ["after"]
    with wired(st) as w:
        real = w.iota.provision_device

        def created_then_cut(*a, **kw):
            try:
                real(*a, **kw)
            except requests.exceptions.ReadTimeout:
                raise error("cut")
        w.iota.provision_device = created_then_cut
        r = _register(client())
    assert r.status_code == 503
    assert st.iota_devices == {} and w.orion.entities == {}


def test_a_lost_answer_then_a_retry_registers_the_sensor():
    st = _state()
    st.iota_lost_replies = ["after"]
    with wired(st):
        assert _register(client()).status_code == 503
        r = _register(client())
    assert r.status_code == 201, r.get_json()
    assert st.iota_devices["S1"]["entity_name"] == URN and len(st.devices) == 1


def test_a_lost_answer_whose_cleanup_read_fails_still_answers_retryable_and_the_retry_recovers():
    st = _state()
    st.iota_lost_replies = ["after"]
    st.fail["iota_get"] = "timeout"
    with wired(st) as w:
        r = _register(client())
        assert r.status_code == 503
        assert "S1" in st.iota_devices  # could not be read: left in place, never removed blind
        assert w.orion.entities == {}
        st.fail.pop("iota_get")
        r = _register(client())
    assert r.status_code == 201, r.get_json()


def test_the_cleanup_of_a_lost_answer_leaves_a_device_of_another_entity_in_place():
    st = _state()

    def other_took_it(device_id):  # what the agent holds under S1 names another entity
        st.iota_devices[device_id]["entity_name"] = "urn:ngsi-ld:Device:other:S1"
    st.iota_lost_replies = ["after"]
    st.before_iota_get = other_took_it
    with wired(st):
        r = _register(client())
    assert r.status_code == 503
    assert st.iota_devices["S1"]["entity_name"] == "urn:ngsi-ld:Device:other:S1"
    assert not _calls(st, "delete")


# --- a retry over a leftover: 409 from the agent ------------------------------------------


def test_a_leftover_of_ours_is_removed_and_the_device_created_again():
    st = _state()
    _leftover(st)
    with wired(st) as w:
        r = _register(client())
    assert r.status_code == 201, r.get_json()
    assert [e[1] for e in st.log if e[0] == "iota"] == ["provision", "get", "delete", "provision"]
    assert st.iota_devices["S1"]["entity_name"] == URN and URN in w.orion.entities


def test_a_device_of_another_entity_under_the_id_is_a_conflict_and_is_left_in_place():
    st = _state()
    _leftover(st, entity_name=f"urn:ngsi-ld:ManufacturingMachine:{TENANT}:S1")
    with wired(st) as w:
        r = _register(client())
    assert r.status_code == 409, r.get_json()
    assert r.get_json()["step"] == "iota_device"
    assert st.iota_devices["S1"]["entity_name"].startswith("urn:ngsi-ld:ManufacturingMachine")
    assert not _calls(st, "delete") and w.orion.entities == {}


def test_the_reads_and_removals_name_our_tenant_service_and_our_apikey():
    st = _state()
    _leftover(st)
    with wired(st):
        assert _register(client()).status_code == 201
    assert st.iota_calls == [("provision", TENANT, "KEY123"), ("get", TENANT, "KEY123"),
                             ("delete", TENANT, "KEY123"), ("provision", TENANT, "KEY123")]


def test_a_twin_of_the_id_under_another_apikey_is_never_read_nor_removed():
    st = _state()
    _leftover(st, apikey="anotherkey")  # the fake answers 409 on the id alone; the agent reads by key
    with wired(st):
        r = _register(client())
    assert r.status_code == 503
    assert st.iota_devices["S1"]["apikey"] == "anotherkey" and not _calls(st, "delete")


def test_an_agent_that_ignores_the_apikey_filter_still_never_removes_another_key_s_device():
    st = _state()
    st.iota_ignores_apikey = True
    _leftover(st, apikey="anotherkey")
    with wired(st):
        r = _register(client())
    assert r.status_code == 409
    assert st.iota_devices["S1"]["apikey"] == "anotherkey" and not _calls(st, "delete")


def test_an_entity_that_appears_in_orion_before_our_create_leaves_the_agent_untouched():
    import blueprints.sensors as sensors
    st = _state()
    _leftover(st)
    with wired(st), patch.object(sensors, "_orion_create", lambda t, e: SimpleNamespace(status_code=409)):
        r = _register(client())
    assert r.status_code == 409
    assert not any(e[0] == "iota" for e in st.log) and "S1" in st.iota_devices


def test_a_leftover_whose_entity_still_has_a_datalogger_link_is_a_conflict_and_is_left_in_place():
    st = _state()
    _leftover(st)
    real_link = dataloggers.device_link
    with wired(st) as w:
        def linked_at_the_agent_step(t, u):  # a leftover link the earlier checks did not see
            if URN in w.orion.entities:
                return {"datalogger_id": DL, "device_urn": u}
            return real_link(t, u)
        with patch.object(dataloggers, "device_link", linked_at_the_agent_step):
            r = _register(client())
    assert r.status_code == 409, r.get_json()
    assert "S1" in st.iota_devices and not _calls(st, "delete")


def test_a_link_that_cannot_be_read_is_never_taken_for_no_link():
    st = _state()
    _leftover(st)
    real_link = dataloggers.device_link
    with wired(st) as w:
        def broken_at_the_agent_step(t, u):  # earlier checks read it fine
            if URN in w.orion.entities:
                raise dataloggers.ApiError(502, "Database error", "link")
            return real_link(t, u)
        with patch.object(dataloggers, "device_link", broken_at_the_agent_step):
            r = _register(client())
    assert r.status_code == 503, r.get_json()
    assert "S1" in st.iota_devices and not _calls(st, "delete")


def test_a_409_whose_device_cannot_be_read_is_retryable_and_removes_nothing():
    st = _state()
    _leftover(st)
    st.fail["iota_get"] = "timeout"
    with wired(st) as w:
        r = _register(client())
    assert r.status_code == 503
    assert "S1" in st.iota_devices and not _calls(st, "delete") and w.orion.entities == {}


def test_a_409_whose_device_reads_as_absent_is_retryable_and_removes_nothing():
    st = _state()
    _leftover(st)
    st.fail["iota_get"] = 404
    with wired(st):
        r = _register(client())
    assert r.status_code == 503
    assert "S1" in st.iota_devices and not _calls(st, "delete")


def test_a_leftover_that_cannot_be_removed_is_retryable():
    st = _state()
    _leftover(st)
    st.fail["iota_delete"] = True
    with wired(st) as w:
        r = _register(client())
    assert r.status_code == 503
    assert w.orion.entities == {}
    assert len(_calls(st, "provision")) == 1  # no new try over a device that is still there


def test_a_leftover_removal_that_times_out_is_retryable_with_no_new_try():
    st = _state()
    _leftover(st)
    st.fail["iota_delete"] = "timeout"
    with wired(st):
        r = _register(client())
    assert r.status_code == 503
    assert len(_calls(st, "provision")) == 1


def test_a_device_created_again_between_removal_and_creation_is_retryable_not_a_loop():
    st = _state()
    _leftover(st)
    with wired(st) as w:
        real_delete = w.iota.delete_device

        def delete_then_a_late_create(url, headers, device_id, timeout=None, apikey=None):
            ok = real_delete(url, headers, device_id, timeout=timeout, apikey=apikey)
            _leftover(st)  # the first attempt's request lands in the agent only now
            return ok
        w.iota.delete_device = delete_then_a_late_create
        r = _register(client())
    assert r.status_code == 503
    assert len(_calls(st, "provision")) == 2  # one removal and one new try, never more


# --- the calls stay short ------------------------------------------------------------------


def test_the_calls_after_a_lost_answer_use_the_short_timeout():
    st = _state()
    st.iota_lost_replies = ["after"]
    with wired(st):
        assert _register(client()).status_code == 503
    t = dataloggers.IOTA_RECOVERY_TIMEOUT_SECONDS
    assert st.iota_timeouts == [("provision", None), ("get", t), ("delete", t)]
    assert st.iota_calls[1:] == [("get", TENANT, "KEY123"), ("delete", TENANT, "KEY123")]


def test_the_calls_over_a_leftover_use_the_short_timeout():
    st = _state()
    _leftover(st)
    with wired(st):
        assert _register(client()).status_code == 201
    dl = dataloggers
    assert st.iota_timeouts == [("provision", None), ("get", dl.IOTA_RECOVERY_TIMEOUT_SECONDS),
                                ("delete", dl.IOTA_RECOVERY_TIMEOUT_SECONDS),
                                ("provision", dl.IOTA_RECOVERY_TIMEOUT_SECONDS)]
