"""register_sensor when the IoT Agent's answer is lost (PND-851).

The agent may create the device and the answer never arrive (time out, cut connection). A device
the agent holds under our apikey, naming our entity, with our mappings and no datalogger link is
adopted (the registration succeeds); with other mappings it is removed and created again. Anything
else is a conflict (409) or a retryable error (503), never a removal. The whole agent step stays
within IOTA_STEP_BUDGET_SECONDS: the entity-manager answers one request at a time.
"""
import copy
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import requests

from tests.telemetry_fakes import (AUTH, PARCEL, PROFILE, TENANT, FakeState, _real_iot_agent, client,
                                   seed_datalogger, wired)

import dataloggers  # after telemetry_fakes: it stubs the modules dataloggers imports

SETTINGS = _real_iot_agent().device_settings()  # protocol, transport, lazy, commands, static attributes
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
           "attributes": [], **SETTINGS}  # as the agent reads back a device the entity-manager made
    doc.update(over)
    st.iota_devices["S1"] = doc


def _calls(st, kind):
    return [e for e in st.log if e[:2] == ("iota", kind)]


def _our_attributes():
    """The mappings a clean registration gives the agent device."""
    st = _state()
    with wired(st):
        assert _register(client()).status_code == 201
    return st.iota_devices["S1"]["attributes"]


def _adoptable(st):
    _leftover(st, attributes=_our_attributes())


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(dataloggers, "_monotonic", c)
    return c


def _hang(w, clock, *kinds):
    """The agent holds each of these calls for its whole timeout, then the client gives up."""
    for kind in kinds:
        name = {"provision": "provision_device", "get": "get_device", "delete": "delete_device"}[kind]
        real = getattr(w.iota, name)

        def hung(*a, _real=real, _kind=kind, **kw):
            try:
                _real(*a, **kw)  # logged and recorded as the fake does, then the wait
            except Exception:
                pass
            clock.now += kw["timeout"]
            raise requests.exceptions.ReadTimeout(_kind)
        setattr(w.iota, name, hung)


# --- the answer is lost ---

def test_a_lost_answer_after_the_agent_created_our_device_adopts_it():
    st = _state()
    st.iota_lost_replies = ["after"]
    with wired(st) as w:
        r = _register(client())
    assert r.status_code == 201, r.get_json()
    assert [e[1] for e in st.log if e[0] == "iota"] == ["provision", "get"]
    assert st.iota_devices["S1"]["entity_name"] == URN and URN in w.orion.entities and len(st.devices) == 1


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
    assert r.status_code == 201, r.get_json()


def test_a_lost_answer_before_the_agent_created_anything_is_retryable_and_the_retry_registers():
    st = _state()
    st.iota_lost_replies = ["before"]
    with wired(st) as w:
        r = _register(client())
        assert r.status_code == 503, r.get_json()
        assert r.get_json()["step"] == "iota_device"
        assert st.iota_devices == {} and w.orion.entities == {} and st.devices == []
        r = _register(client())
    assert r.status_code == 201, r.get_json()


def test_the_device_the_agent_makes_after_the_request_gave_up_is_adopted_by_the_retry():
    st = _state()
    st.iota_lost_replies = ["before"]
    late = {}
    with wired(st) as w:
        real = w.iota.provision_device

        def lands_late(*a, **kw):
            late.update(kw)
            return real(*a, **kw)
        w.iota.provision_device = lands_late
        assert _register(client()).status_code == 503
        w.iota.provision_device = real
        real("u", {}, **late)  # the agent processes the first attempt only now
        r = _register(client())
    assert r.status_code == 201, r.get_json()
    assert not _calls(st, "delete") and len(st.devices) == 1


def test_a_lost_answer_whose_read_fails_is_retryable_removes_nothing_and_the_retry_recovers():
    st = _state()
    st.iota_lost_replies = ["after"]
    st.fail["iota_get"] = "timeout"
    with wired(st) as w:
        r = _register(client())
        assert r.status_code == 503
        assert "S1" in st.iota_devices and not _calls(st, "delete")
        assert w.orion.entities == {}
        st.fail.pop("iota_get")
        r = _register(client())
    assert r.status_code == 201, r.get_json()


def test_a_lost_answer_over_a_device_of_another_entity_is_a_conflict_and_leaves_it():
    st = _state()

    def other_took_it(device_id):
        st.iota_devices[device_id]["entity_name"] = "urn:ngsi-ld:Device:other:S1"
    st.iota_lost_replies = ["after"]
    st.before_iota_get = other_took_it
    with wired(st):
        r = _register(client())
    assert r.status_code == 409
    assert st.iota_devices["S1"]["entity_name"] == "urn:ngsi-ld:Device:other:S1"
    assert not _calls(st, "delete")


# --- a retry over a leftover: 409 from the agent ------------------------------------------


def test_a_leftover_of_ours_with_our_mappings_is_adopted():
    st = _state()
    _adoptable(st)
    with wired(st) as w:
        r = _register(client())
    assert r.status_code == 201, r.get_json()
    assert [e[1] for e in st.log if e[0] == "iota"] == ["provision", "get"]
    assert URN in w.orion.entities and len(st.devices) == 1


def test_a_leftover_of_ours_with_other_mappings_is_removed_and_created_again():
    st = _state()
    _leftover(st)
    with wired(st) as w:
        r = _register(client())
    assert r.status_code == 201, r.get_json()
    assert [e[1] for e in st.log if e[0] == "iota"] == ["provision", "get", "delete", "provision"]
    assert st.iota_devices["S1"]["attributes"] == _our_attributes() and URN in w.orion.entities


def test_a_device_of_another_entity_type_under_our_urn_is_never_taken_for_ours():
    st = _state()
    _leftover(st, attributes=_our_attributes(), entity_type="ManufacturingMachine")
    with wired(st):
        r = _register(client())
    assert r.status_code == 409 and not _calls(st, "delete")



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


# --- the whole agent step within its budget --------------------------------------------------


def test_the_calls_name_our_tenant_and_key_and_each_timeout_is_its_cap():
    st = _state()
    _leftover(st)
    with wired(st):
        assert _register(client()).status_code == 201
    d = dataloggers
    assert st.iota_timeouts == [("provision", d.IOTA_CREATE_TIMEOUT_SECONDS), ("get", d.IOTA_RECOVERY_TIMEOUT_SECONDS),
                                ("delete", d.IOTA_RECOVERY_TIMEOUT_SECONDS), ("provision", d.IOTA_CREATE_TIMEOUT_SECONDS)]


@pytest.mark.parametrize("hung", [("provision",), ("provision", "get"), ("get",), ("provision", "get", "delete"),
                                  ("delete", "provision"), ("provision", "delete")])
def test_a_hung_agent_never_holds_the_step_past_its_budget(clock, hung):
    st = _state()
    _leftover(st)  # a 409 first: every recovery call is reached
    with wired(st) as w:
        _hang(w, clock, *hung)
        start = clock.now
        r = _register(client())
    assert r.status_code == 503, r.get_json()
    assert clock.now - start <= dataloggers.IOTA_STEP_BUDGET_SECONDS
    assert w.orion.entities == {} and st.devices == []


def test_no_call_starts_with_too_little_budget_left(clock):
    st = _state()
    _leftover(st)
    with wired(st) as w:
        real_get = w.iota.get_device

        def slow_get(*a, **kw):
            clock.now += dataloggers.IOTA_STEP_BUDGET_SECONDS - dataloggers.IOTA_CREATE_TIMEOUT_SECONDS - 0.2
            return real_get(*a, **kw)
        w.iota.get_device = slow_get
        _hang(w, clock, "provision")
        r = _register(client())
    assert r.status_code == 503
    assert not _calls(st, "delete")  # 0.2 s + create cap would pass the budget: not started



# --- stable codes for the screen ----------------------------------------------------------


@pytest.mark.parametrize("setup, status, code", [
    (lambda st: st.iota_lost_replies.append("before"), 503, "agent_unavailable"),
    (lambda st: _leftover(st, entity_name="urn:ngsi-ld:Device:other:S1"), 409, "external_id_in_use"),
    (lambda st: st.fail.__setitem__("provision", 400), 502, "agent_error"),
    (lambda st: st.fail.__setitem__("provision", 500), 503, "agent_unavailable"),
    (lambda st: st.fail.__setitem__("provision", 503), 503, "agent_unavailable"),
])
def test_each_outcome_of_the_agent_step_has_its_code(setup, status, code):
    st = _state()
    setup(st)
    with wired(st):
        r = _register(client())
    assert r.status_code == status and r.get_json()["code"] == code and r.get_json()["step"] == "iota_device"


def test_a_sensor_that_already_exists_says_so_by_code():
    st = _state()
    with wired(st) as w:
        w.orion.entities[URN] = {"id": URN, "type": "Device", "name": {"type": "Property", "value": "Old"}}
        r = _register(client())
    assert r.status_code == 409 and r.get_json()["code"] == "sensor_exists"


def test_a_sensor_already_on_a_datalogger_says_so_by_code():
    st = _state()
    with wired(st):
        assert _register(client()).status_code == 201
        r = _register(client())
    assert r.status_code == 409 and r.get_json()["code"] == "sensor_linked"


def test_a_call_gets_only_what_is_left_of_the_budget_when_that_is_less_than_its_cap(clock):
    st = _state()
    _leftover(st)
    d = dataloggers
    with wired(st) as w:
        real_get = w.iota.get_device

        def slow_get(*a, **kw):  # 4 s create + 4.5 s read: 1.5 s left for the removal
            clock.now += d.IOTA_STEP_BUDGET_SECONDS - d.IOTA_CREATE_TIMEOUT_SECONDS - 1.5
            return real_get(*a, **kw)
        w.iota.get_device = slow_get
        _hang(w, clock, "provision", "delete")
        assert _register(client()).status_code == 503
    assert st.iota_timeouts[-1] == ("delete", pytest.approx(1.5))


# --- adopt only a device made as this registration would make it now ------------------------

@pytest.mark.parametrize("key, other", [
    ("protocol", "IoTA-UL"), ("transport", "HTTP"),
    ("static_attributes", [{"name": "site", "type": "Text", "value": "x"}]),
    ("lazy", [{"name": "level", "type": "Number"}]), ("commands", [{"name": "reset", "type": "command"}]),
    ("protocol", None),
])
def test_a_leftover_of_ours_made_with_other_settings_is_replaced_never_adopted(key, other):
    st = _state()
    _adoptable(st)
    if other is None:
        del st.iota_devices["S1"][key]  # an agent document without it
    else:
        st.iota_devices["S1"][key] = other
    with wired(st):
        r = _register(client())
    assert r.status_code == 201, r.get_json()
    assert [e[1] for e in st.log if e[0] == "iota"] == ["provision", "get", "delete", "provision"]
    assert {k: st.iota_devices["S1"][k] for k in SETTINGS} == SETTINGS


def _final_state(st, w, r):
    """Everything a registration leaves, minus the agent's call log and the clock (the time of
    installation, the same field in both, is masked)."""
    orion = copy.deepcopy(w.orion.entities)
    for entity in orion.values():
        entity["dateInstalled"]["value"] = "<now>"
    deployments = copy.deepcopy(st.deployments)
    for row in deployments.values():
        row["valid_from"] = "<now>"
    return {"status": r.status_code, "body": r.get_json(), "agent": st.iota_devices,
            "orion": orion, "device_models": w.orion.device_models, "rows": st.devices,
            "acl": st.role_topics, "links": st.links, "deployments": deployments,
            "dataloggers": st.dataloggers,
            "rest": [e for e in st.log if e[0] not in ("iota",)]}


@pytest.mark.parametrize("path", ["lost answer, adopted in the same request", "leftover of an earlier try, adopted"])
def test_an_adopted_registration_ends_exactly_as_a_clean_one(path):
    clean = _state()
    with wired(clean) as w:
        want = _final_state(clean, w, _register(client()))
    st = _state()
    if path.startswith("lost"):
        st.iota_lost_replies = ["after"]
    else:
        _adoptable(st)
    with wired(st) as w:
        got = _final_state(st, w, _register(client()))
    assert got == want


# --- the undo removes only what this request created, picked by our apikey ------------------

def _fail_link(w, before=None):
    def failing(*a, **kw):
        if before:
            before()
        raise dataloggers.ApiError(502, "Database error", "link")
    return patch.object(dataloggers, "link_device", failing)


def test_a_later_failure_removes_the_device_this_request_created_by_our_apikey():
    st = _state()
    with wired(st) as w, _fail_link(w):
        r = _register(client())
    assert r.status_code == 502 and r.get_json()["step"] == "link"
    assert "S1" not in st.iota_devices and w.orion.entities == {}
    assert _calls(st, "delete") and st.iota_calls[-1] == ("delete", TENANT, "KEY123")


def test_a_later_failure_never_removes_a_twin_under_another_apikey():
    st = _state()
    twin = {"device_id": "S1", "entity_name": f"urn:ngsi-ld:Device:{TENANT}:S1", "entity_type": "Device",
            "apikey": "anotherkey", "attributes": [], **SETTINGS}

    def the_agent_would_pick_the_twin():  # a bare DELETE may remove either of the two
        st.iota_devices["S1"] = dict(twin)
    with wired(st) as w, _fail_link(w, the_agent_would_pick_the_twin):
        r = _register(client())
    assert r.status_code == 502
    assert st.iota_devices["S1"] == twin


def test_a_later_failure_removes_an_adopted_device_too_and_the_retry_registers_cleanly():
    """Left in the agent, an adopted device writes its entity back on its next measurement (measured
    with the real agent) and the retry would find the entity taken (409) for good."""
    st = _state()
    _adoptable(st)
    with wired(st) as w:
        with _fail_link(w):
            r = _register(client())
        assert r.status_code == 502
        assert "S1" not in st.iota_devices and w.orion.entities == {}
        assert st.iota_calls[-1] == ("delete", TENANT, "KEY123")
        r = _register(client())
    assert r.status_code == 201, r.get_json()
    assert st.iota_devices["S1"]["entity_name"] == URN and URN in w.orion.entities


@pytest.mark.parametrize("path", ["created", "adopted"])
def test_the_undo_removes_the_agent_device_before_the_entity(path):
    """The other order lets a measurement in between write the entity back (measured)."""
    st = _state()
    if path == "adopted":
        _adoptable(st)
    with wired(st) as w, _fail_link(w):
        assert _register(client()).status_code == 502
    removals = [e[:2] for e in st.log if e[:2] in (("iota", "delete"), ("orion", "delete"))]
    assert removals == [("iota", "delete"), ("orion", "delete")]


@pytest.mark.parametrize("path", ["created", "adopted"])
def test_a_failure_after_the_acl_closes_the_topic_before_removing_the_device_and_then_the_entity(path):
    """The broker stops the sensor's messages first (the ACL rebuilt without its topic), so no new
    message reaches an agent device about to go, nor auto-provisions one once it is gone."""
    st = _state()
    if path == "adopted":
        _adoptable(st)
    st.fail["bridge"] = True  # the last step: the link and the ACL are in place when it fails
    with wired(st):
        r = _register(client())
    assert r.status_code >= 500, r.get_json()
    steps = [e[:2] for e in st.log if e[:2] in (("dynsec", "set_role_topics"), ("iota", "delete"), ("orion", "delete"))]
    assert steps[-3:] == [("dynsec", "set_role_topics"), ("iota", "delete"), ("orion", "delete")]
    assert st.role_topics.get("dl_aaaaaaaaaaaaaaaa", set()) == set()


# --- a link undo that does not finish leaves the device and the entity, and says so -----------------

def _second_call_fails(real):
    calls = []

    def fn(*a, **kw):
        calls.append(1)
        if len(calls) > 1:
            raise dataloggers.ApiError(502, "Broker error", "acl")
        return real(*a, **kw)
    return fn


@pytest.mark.parametrize("path", ["created", "adopted"])
@pytest.mark.parametrize("broken", ["acl rebuild", "unlink"])
def test_a_link_undo_that_fails_stops_the_undo_and_says_so_with_ids(path, broken, caplog):
    """The topic may still be open: removing the agent device would let the next measurement
    auto-provision one (entity without the tenant, the id taken for good); removing the entity would
    let it be written back. Both stay, a working sensor the DELETE route removes, and the log names it."""
    st = _state()
    if path == "adopted":
        _adoptable(st)
    st.fail["bridge"] = True
    target = ("reconcile_datalogger_acl", _second_call_fails(dataloggers.reconcile_datalogger_acl)) \
        if broken == "acl rebuild" else \
        ("unlink_device", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("database down")))
    with wired(st) as w, patch.object(dataloggers, target[0], target[1]):
        r = _register(client())
    assert r.status_code >= 500
    assert not _calls(st, "delete") and "S1" in st.iota_devices and URN in w.orion.entities
    stopped = [rec for rec in caplog.records if "compensation stopped" in rec.getMessage()]
    assert stopped and f"tenant={TENANT}" in stopped[0].getMessage() and "device=S1" in stopped[0].getMessage()
    assert "iota_device" in stopped[0].getMessage() and "orion_entity" in stopped[0].getMessage()
