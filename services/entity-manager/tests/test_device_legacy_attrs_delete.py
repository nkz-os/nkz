"""The deletion of the five legacy Device attributes: what it plans, what it refuses, when it stops.

Orion is a fake at HTTP level (`tests/fake_broker.py`) that stores attributes under their full
IRI: the real requests and headers run against it, so a delete only passes when the name it sends
expands to the IRI the attribute is stored under.
"""
import importlib.util
import json
import os
import pathlib
import sys
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from tests.fake_broker import DEFAULT, DEVICE_IRI, FakeBroker, prop, rel, without
from tests.telemetry_fakes import FakeState, fake_db

import dataloggers  # noqa: E402
import device_models  # noqa: E402

_SCRIPTS = pathlib.Path(__file__).resolve().parents[1] / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import device_legacy_attrs_delete as tool  # noqa: E402

TENANT = "acmefarm"
CONTEXT = "http://context.test/ngsi-ld-context.json"
SAREF_SENSOR_TYPE = "https://saref.etsi.org/core/SensorType"
NGSI_STATUS = "https://uri.etsi.org/ngsi-ld/status"
STORED = {
    "profileCode": DEFAULT + "profileCode",
    "installedAt": DEFAULT + "installedAt",
    "externalId": DEFAULT + "externalId",
    "sensorType": SAREF_SENSOR_TYPE,
    "status": NGSI_STATUS,
}
AIR = {"measurements": [{"type": "t", "incomingKey": "r1", "sdmAttribute": "airTemperature", "unit": "°C"}]}
INVERTER = {"measurements": [{"type": "st", "incomingKey": "s", "sdmAttribute": "status"},
                             {"type": "p", "incomingKey": "p", "sdmAttribute": "activePower", "unit": "W"}]}
GATEWAY = "urn:ngsi-ld:Device:acmefarm:gw-0123456789ab"


def urn(external_id, tenant=TENANT, type_="Device"):
    return f"urn:ngsi-ld:{type_}:{tenant}:{external_id}"


def device(external_id="S1", code="p", **attrs):
    """A Device registered before Part B: official attributes and the five legacy ones."""
    out = {"id": urn(external_id), "type": "Device", "name": prop("Sensor"),
           "refDeviceModel": rel(f"urn:ngsi-ld:DeviceModel:{TENANT}:{code}"),
           "deviceState": prop("active"), "dateInstalled": prop("2026-01-01T00:00:00Z"),
           "externalId": prop(external_id), "profileCode": prop(code), "sensorType": prop(code),
           "installedAt": prop("2026-01-01T00:00:00Z"), "status": prop("active"),
           "airTemperature": prop(21.5, observedAt="2026-03-01T08:00:00Z")}
    out.update(attrs)
    return {name: attr for name, attr in out.items() if attr is not None}


def profile(mapping=None):
    return {"id": 1, "name": "Profile", "sdm_entity_type": "Device", "sdm_device_category": None,
            "mapping": AIR if mapping is None else mapping, "manufacturer_name": None,
            "brand_name": None, "model_name": None}


def _real(name):
    """The real `common` module: the suite may have replaced it with a MagicMock."""
    path = os.path.join(os.path.dirname(__file__), "..", "..", "common", f"{name}.py")
    spec = importlib.util.spec_from_file_location(f"_real_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def state(monkeypatch):
    st = FakeState()
    st.profiles["p"] = profile()
    st.profiles["inv"] = profile(INVERTER)
    monkeypatch.setattr(dataloggers, "get_db_connection_with_tenant", fake_db(st))
    return st


@pytest.fixture
def broker(monkeypatch, state):
    monkeypatch.setenv("CONTEXT_URL", CONTEXT)
    monkeypatch.setattr(device_models, "CONTEXT_URL", CONTEXT)
    monkeypatch.setattr(device_models, "ORION_URL", "http://orion.test:1026")
    monkeypatch.setattr(device_models, "inject_fiware_headers",
                        _real("ngsi_headers").inject_fiware_headers)
    monkeypatch.setattr(tool, "validate_tenant_id", _real("tenant_utils").validate_tenant_id)
    monkeypatch.setattr(tool, "_sleep", Sleeps())
    return FakeBroker(TENANT).install(monkeypatch)


class Sleeps(list):
    def __call__(self, seconds):
        self.append(seconds)


def deletes(broker):
    return [(subject, link) for method, subject, link in broker.log if method == "DELETE"]


def stored_legacy(broker, device_urn):
    return sorted(iri for iri in broker.entities[device_urn]["attrs"] if iri in STORED.values())


# ---- plan ----------------------------------------------------------------------------


def test_plan_lists_only_device_legacy_attrs(broker):
    broker.seed(device("S1"))
    machine = device("M1", type="ManufacturingMachine")
    machine["id"] = urn("M1", type_="ManufacturingMachine")
    broker.seed(machine)

    planned = tool.plan(TENANT)

    assert {p.urn for p in planned} == {urn("S1")}
    assert sorted(p.short_name for p in planned) == sorted(STORED)
    assert not [m for m, _, _ in broker.log if m != "GET"]  # reads only


def test_plan_uses_stored_iris(broker):
    broker.seed(device("S1"))

    planned = tool.plan(TENANT)

    assert {p.short_name: p.attr_iri for p in planned} == STORED
    assert SAREF_SENSOR_TYPE in {p.attr_iri for p in planned}
    # every Device is read without Link: the keys are the stored names
    assert (("GET", urn("S1"), False)) in broker.log


def test_c4_reading_attr_not_planned(broker):
    broker.seed(device("INV1", code="inv", status=prop(3, observedAt="2026-03-01T08:00:00Z")))

    scan = tool.scan(TENANT)

    assert "status" not in {p.short_name for p in scan.planned}
    assert {p.short_name for p in scan.planned} == set(STORED) - {"status"}
    assert scan.kept == [tool.KeptReading(urn("INV1"), "status")]
    assert "status" not in {p.short_name for p in tool.plan(TENANT)}


@pytest.mark.parametrize("seeded", [
    pytest.param(lambda: device("S1"), id="sensorType-under-default-vocabulary"),
    pytest.param(lambda: {**device("S1"), "https://example.org/ns/externalId": prop("x")},
                 id="externalId-under-another-namespace"),
    pytest.param(lambda: {**device("S1"), "https://example.org/ns/Status": prop("x")},
                 id="Status-other-case"),
])
def test_unexpected_iri_stops(broker, seeded):
    entity = seeded()
    if "https://example.org/ns/externalId" in entity or "https://example.org/ns/Status" in entity:
        broker.seed(entity)
    else:
        broker.seed(entity, context=without("sensorType"))  # stored under the default vocabulary

    with pytest.raises(tool.UnexpectedIri):
        tool.plan(TENANT)


def test_gateway_devices_excluded(broker):
    broker.seed(device("S1"))
    broker.seed({"id": GATEWAY, "type": "Device", "name": prop("Box"),
                 "deviceCategory": prop(["network"]), "deviceState": prop("active"),
                 "status": prop("active")})

    scan = tool.scan(TENANT)

    assert GATEWAY not in {p.urn for p in scan.planned}
    assert scan.excluded == [GATEWAY]
    assert ("GET", GATEWAY, False) not in broker.log


def test_plan_refuses_a_device_without_a_usable_model(broker):
    broker.seed(device("S1", refDeviceModel=None))
    with pytest.raises(tool.LegacyDeleteError) as err:
        tool.plan(TENANT)
    assert err.value.code == "no_device_model"


def test_plan_refuses_an_unknown_profile(broker):
    broker.seed(device("S1", code="gone", profileCode=prop("gone")))
    with pytest.raises(tool.LegacyDeleteError) as err:
        tool.plan(TENANT)
    assert err.value.code == "profile_unknown"


def test_stale_profile_code_follows_the_model(broker):
    # A re-profiled Device keeps the old `profileCode` until this deletion: the model wins.
    broker.seed(device("INV1", code="inv", profileCode=prop("p"),
                       status=prop(3, observedAt="2026-03-01T08:00:00Z")))

    scan = tool.scan(TENANT)

    planned = {(p.urn, p.short_name) for p in scan.planned}
    assert scan.kept == [tool.KeptReading(urn("INV1"), "status", "reading")]
    assert (urn("INV1"), "profileCode") in planned


def test_reading_of_stale_profile_is_kept(broker):
    # Model `p` declares no `status`; the stale `profileCode` names `inv`, which does: fail-safe.
    broker.seed(device("S1", code="p", profileCode=prop("inv")))

    scan = tool.scan(TENANT)

    assert scan.kept == [tool.KeptReading(urn("S1"), "status", "kept_ambiguous")]
    assert {p.short_name for p in scan.planned} == set(STORED) - {"status"}


def test_stale_profile_unknown_stops(broker):
    broker.seed(device("S1", code="p", profileCode=prop("gone")))
    with pytest.raises(tool.LegacyDeleteError) as err:
        tool.plan(TENANT)
    assert err.value.code == "profile_unknown"


def test_plan_records_stored_values(broker, tmp_path):
    broker.seed(device("S1"))

    planned = {p.short_name: p.stored for p in tool.plan(TENANT)}

    assert planned["installedAt"] == prop("2026-01-01T00:00:00Z")
    assert planned["sensorType"] == prop("p")
    assert planned["externalId"] == prop("S1")
    plan_file = tmp_path / "plan.json"
    assert tool.main(["plan", "--tenant", TENANT, "--out", str(plan_file)]) == 0
    written = {e["short_name"]: e["stored"] for e in json.loads(plan_file.read_text())["planned"]}
    assert written == planned


def test_plan_skips_devices_without_legacy_attrs(broker):
    broker.seed({"id": urn("N1"), "type": "Device", "name": prop("New")})  # no profile, nothing old
    assert tool.plan(TENANT) == []


def test_no_q_filter_sent(broker, monkeypatch):
    urls = []
    answer = broker._answer

    def recording(request):
        urls.append(request.url)
        return answer(request)

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", lambda adapter, request, **kw: recording(request))
    for n in range(3):
        broker.seed(device(f"S{n}"))
    planned = tool.plan(TENANT)
    tool.apply(TENANT, planned, confirm=TENANT)
    tool.verify(TENANT, sorted({p.urn for p in planned}))

    listings = [u for u in urls if urlsplit(u).path == "/ngsi-ld/v1/entities"]
    assert listings
    for url in urls:
        query = parse_qs(urlsplit(url).query)
        assert "q" not in query, url
    for url in listings:
        query = parse_qs(urlsplit(url).query)
        assert 1 <= int(query["limit"][0]) <= 1000
        assert "offset" in query


# ---- apply ---------------------------------------------------------------------------


def test_apply_requires_confirm(broker):
    broker.seed(device("S1"))
    planned = tool.plan(TENANT)
    before = len(broker.log)

    for wrong in ("", "otherfarm", TENANT.upper(), None):
        with pytest.raises(tool.ConfirmationRequired):
            tool.apply(TENANT, planned, confirm=wrong)

    assert len(broker.log) == before
    assert stored_legacy(broker, urn("S1")) == sorted(STORED.values())


@pytest.mark.parametrize("bad", [
    pytest.param(lambda p: p._replace(urn=urn("S1", tenant="otherfarm")), id="other-tenant"),
    pytest.param(lambda p: p._replace(urn=GATEWAY), id="gateway"),
    pytest.param(lambda p: p._replace(urn=urn("S1", type_="ManufacturingMachine")), id="machine"),
    pytest.param(lambda p: p._replace(attr_iri=DEFAULT + "sensorType"), id="unexpected-iri"),
    pytest.param(lambda p: p._replace(short_name="deviceState"), id="not-legacy"),
    pytest.param(lambda p: p._replace(stored=None), id="no-stored-value"),
    pytest.param(lambda p: p._replace(model=None), id="no-model"),
    pytest.param(lambda p: p._replace(model="inv"), id="inconsistent-model"),
])
def test_apply_refuses_a_plan_it_did_not_make(broker, bad):
    broker.seed(device("S1"))
    planned = tool.plan(TENANT)
    before = len(broker.log)

    with pytest.raises(tool.InvalidPlan):
        tool.apply(TENANT, [*planned[:-1], bad(planned[-1])], confirm=TENANT)

    assert len(broker.log) == before


def test_apply_deletes_exactly_the_stored_attributes(broker):
    # Live (Orion-LD, 2026-10-11): DELETE by the URL-encoded full default-vocabulary IRI is a 404
    # and deletes nothing; the fake would accept it, so it answers like the real broker here.
    broker.hooks.append(lambda method, subject, link: (404, {"title": "Attribute Not Found"})
                        if method == "DELETE" and "://" in subject.split("/attrs/")[1] else None)
    broker.seed(device("S1"))
    others_before = {i: a for i, a in broker.entities[urn("S1")]["attrs"].items()
                     if i not in STORED.values()}

    report = tool.apply(TENANT, tool.plan(TENANT), confirm=TENANT)

    assert report.stopped is None
    assert report.changes == 5
    assert stored_legacy(broker, urn("S1")) == []
    assert broker.entities[urn("S1")]["attrs"] == others_before
    sent = {subject.split("/attrs/")[1]: link for subject, link in deletes(broker)}
    assert sent == {"profileCode": False, "installedAt": False, "externalId": False,
                    "status": False, "sensorType": True}


def test_first_apply_404_stops(broker):
    broker.seed(device("S1"))
    broker.seed(device("S2"))
    planned = tool.plan(TENANT)
    # present on the read just before, gone at the DELETE
    broker.hooks.append(lambda method, subject, link: (404, {"title": "Attribute Not Found"})
                        if method == "DELETE" and subject == f"{urn('S1')}/attrs/installedAt" else None)

    report = tool.apply(TENANT, planned, confirm=TENANT)

    assert report.stopped["code"] == "not_found_on_first_apply"
    assert report.stopped["urn"] == urn("S1")
    assert report.stopped["attr_iri"] == STORED["installedAt"]
    assert not [s for s, _ in deletes(broker) if s.startswith(urn("S2"))]
    assert report.not_attempted
    assert report.exit_code == 1


def test_apply_stops_if_attribute_gone_before_delete(broker):
    broker.seed(device("S1"))
    planned = tool.plan(TENANT)
    broker.entities[urn("S1")]["attrs"].pop(STORED["installedAt"])  # gone since the plan saw it

    report = tool.apply(TENANT, planned, confirm=TENANT)

    assert report.stopped["code"] == "not_found_on_first_apply"
    assert report.stopped["attr_iri"] == STORED["installedAt"]
    assert deletes(broker) == []
    assert len(report.not_attempted) == len(planned)


def test_apply_stops_if_value_changed(broker):
    broker.seed(device("S1"))
    broker.seed(device("S2"))
    planned = tool.plan(TENANT)
    broker.entities[urn("S2")]["attrs"][STORED["status"]] = prop("inactive")  # written meanwhile

    report = tool.apply(TENANT, planned, confirm=TENANT)

    assert report.stopped["code"] == "value_changed"
    assert report.stopped["urn"] == urn("S2")
    assert report.stopped["attr_iri"] == STORED["status"]
    assert report.changes == 5  # S1 only
    assert not [s for s, _ in deletes(broker) if s.startswith(urn("S2"))]
    assert stored_legacy(broker, urn("S2")) == sorted(STORED.values())
    assert ("GET", urn("S2"), False) in broker.log


def test_apply_pauses_between_devices(broker):
    for n in range(3):
        broker.seed(device(f"S{n}"))
    planned = tool.plan(TENANT)

    tool.apply(TENANT, planned, confirm=TENANT)
    assert tool._sleep == [tool.PAUSE_S, tool.PAUSE_S]
    assert tool.PAUSE_S == 0.5

    tool._sleep.clear()
    tool.apply(TENANT, planned, confirm=TENANT, rerun=True, pause_s=2.0)
    assert tool._sleep == [2.0, 2.0]


def test_apply_is_idempotent(broker):
    broker.seed(device("S1"))
    broker.seed(device("S2"))
    planned = tool.plan(TENANT)

    first = tool.apply(TENANT, planned, confirm=TENANT)
    assert first.changes == 10 and first.stopped is None

    second = tool.apply(TENANT, planned, confirm=TENANT, rerun=True)
    assert second.changes == 0
    assert second.stopped is None
    assert len(second.already_gone) == 10
    assert second.exit_code == 0

    without_rerun = tool.apply(TENANT, planned, confirm=TENANT)
    assert without_rerun.stopped["code"] == "not_found_on_first_apply"


def test_apply_stops_on_5xx(broker):
    broker.seed(device("S1"))
    broker.seed(device("S2"))
    planned = tool.plan(TENANT)
    calls = []

    def sick(method, subject, link):
        if method == "DELETE":
            calls.append(subject)
            if len(calls) == 2:
                return (503, {"title": "Service Unavailable"})
        return None

    broker.hooks.append(sick)
    report = tool.apply(TENANT, planned, confirm=TENANT)

    assert report.stopped["code"] == "broker_error"
    assert report.stopped["status"] == 503
    assert len(calls) == 2
    assert report.changes == 1
    assert len(report.not_attempted) == len(planned) - 2
    assert report.exit_code == 1


def test_apply_stops_on_a_lost_request(broker):
    broker.seed(device("S1"))
    planned = tool.plan(TENANT)
    broker.hooks.append(lambda method, subject, link:
                        requests.ConnectionError("reset") if method == "DELETE" else None)

    report = tool.apply(TENANT, planned, confirm=TENANT)

    assert report.stopped["code"] == "request_failed"
    assert len(deletes(broker)) == 1


# ---- verify --------------------------------------------------------------------------


def test_verify_reads_without_link(broker):
    broker.seed(device("S1"))
    planned = tool.plan(TENANT)

    before = tool.verify(TENANT, [urn("S1")])
    assert f"{urn('S1')} {SAREF_SENSOR_TYPE}" in before  # local name `SensorType`
    assert len(before) == 5

    tool.apply(TENANT, planned, confirm=TENANT)
    broker.log.clear()
    assert tool.verify(TENANT, [urn("S1")]) == []
    assert broker.log == [("GET", urn("S1"), False)]


def test_verify_reports_a_device_that_is_gone(broker):
    assert tool.verify(TENANT, [urn("S9")]) == [f"{urn('S9')} <not found>"]


# ---- command line --------------------------------------------------------------------


def test_cli_plan_apply_verify(broker, tmp_path, capsys):
    broker.seed(device("S1"))
    broker.seed(device("INV1", code="inv", status=prop(3, observedAt="2026-03-01T08:00:00Z")))
    plan_file = tmp_path / "plan.json"

    assert tool.main(["plan", "--tenant", TENANT, "--out", str(plan_file)]) == 0
    written = json.loads(plan_file.read_text())
    assert written["tenant"] == TENANT
    assert len(written["planned"]) == 9
    assert written["kept_readings"] == [{"urn": urn("INV1"), "short_name": "status", "reason": "reading"}]
    assert tool.main(["plan", "--tenant", TENANT, "--out", str(plan_file)]) == 1  # never overwrites

    assert tool.main(["verify", "--plan", str(plan_file)]) == 1  # not deleted yet
    assert tool.main(["apply", "--plan", str(plan_file), "--confirm", "otherfarm"]) == 2
    assert stored_legacy(broker, urn("S1")) == sorted(STORED.values())
    assert tool.main(["apply", "--plan", str(plan_file), "--confirm", TENANT, "--pause-s", "1.5"]) == 0
    assert tool._sleep == [1.5]
    capsys.readouterr()
    assert tool.main(["verify", "--plan", str(plan_file)]) == 0  # only the kept reading is left
    out = json.loads(capsys.readouterr().out)
    assert out["unexpected"] == [] and out["missing_kept"] == []
    assert out["kept"] == [{"urn": urn("INV1"), "short_name": "status", "reason": "reading"}]
    assert tool.main(["apply", "--plan", str(plan_file), "--confirm", TENANT]) == 1
    assert tool.main(["apply", "--plan", str(plan_file), "--confirm", TENANT, "--rerun"]) == 0


# ---- undated readings: any write on a Device fires the measurement bridge --------------


def test_plan_stops_on_undated_readings(broker):
    broker.seed(device("S1", airTemperature=prop(21.5)))  # a reading without observedAt

    with pytest.raises(tool.LegacyDeleteError) as err:
        tool.plan(TENANT)

    assert err.value.code == "undated_readings"
    assert err.value.context == {"urn": urn("S1"), "profile": "p", "readings": ["airTemperature"]}


def test_apply_stops_on_undated_readings(broker):
    broker.seed(device("S1"))
    broker.seed(device("S2"))
    planned = tool.plan(TENANT)
    # written since the plan, without a time of its own
    broker.entities[urn("S2")]["attrs"]["https://saref.etsi.org/core/Temperature"] = prop(22.0)

    report = tool.apply(TENANT, planned, confirm=TENANT)

    assert report.stopped == {"code": "undated_readings", "urn": urn("S2"), "profile": "p",
                              "readings": ["airTemperature"]}
    assert report.changes == 5  # S1 only
    assert not [s for s, _ in deletes(broker) if s.startswith(urn("S2"))]
    assert len(report.not_attempted) == 5


# ---- verify: one key per local name ----------------------------------------------------


def test_verify_flags_two_keys_same_local_name(broker, tmp_path, capsys):
    broker.seed(device("INV1", code="inv", status=prop(3, observedAt="2026-03-01T08:00:00Z")))
    plan_file = tmp_path / "plan.json"
    assert tool.main(["plan", "--tenant", TENANT, "--out", str(plan_file)]) == 0
    assert tool.main(["apply", "--plan", str(plan_file), "--confirm", TENANT]) == 0
    # an unexpected key with the local name of the kept reading
    broker.entities[urn("INV1")]["attrs"]["https://example.org/ns/status"] = prop("x")
    capsys.readouterr()

    assert tool.main(["verify", "--plan", str(plan_file)]) == 1

    out = json.loads(capsys.readouterr().out)
    assert f"{urn('INV1')} https://example.org/ns/status" in out["unexpected"]


# ---- the plan's checks again at apply: model, C4, repeated keys -------------------------


def _reprofile(broker, device_urn, code, *, model=True, legacy=True):
    """What a profile change writes: the model, and/or `profileCode` + `sensorType`."""
    attrs = broker.entities[device_urn]["attrs"]
    if model:
        attrs[DEVICE_IRI + "refDeviceModel"] = rel(f"urn:ngsi-ld:DeviceModel:{TENANT}:{code}")
    if legacy:
        attrs[STORED["profileCode"]] = prop(code)
        attrs[STORED["sensorType"]] = prop(code)


def test_plan_records_the_model_of_each_device(broker, tmp_path):
    broker.seed(device("S1"))
    broker.seed(device("INV1", code="inv", status=prop(3, observedAt="2026-03-01T08:00:00Z")))

    assert {(p.urn, p.model) for p in tool.plan(TENANT)} == {(urn("S1"), "p"), (urn("INV1"), "inv")}
    plan_file = tmp_path / "plan.json"
    assert tool.main(["plan", "--tenant", TENANT, "--out", str(plan_file)]) == 0
    assert {e["model"] for e in json.loads(plan_file.read_text())["planned"]} == {"p", "inv"}


def test_apply_refuses_a_plan_without_models(broker):
    """A plan file of the version before the model was recorded cannot be applied."""
    broker.seed(device("S1"))
    planned = [p._replace(model=None) for p in tool.plan(TENANT)]
    before = len(broker.log)

    with pytest.raises(tool.InvalidPlan) as err:
        tool.apply(TENANT, planned, confirm=TENANT)

    assert err.value.code == "missing_model"
    assert len(broker.log) == before


def test_apply_stops_when_the_device_was_reprofiled_since_the_plan(broker):
    broker.seed(device("S1"))
    broker.seed(device("S2"))
    planned = tool.plan(TENANT)
    _reprofile(broker, urn("S2"), "inv")  # `status` is a reading of `inv`; its value is unchanged

    report = tool.apply(TENANT, planned, confirm=TENANT)

    assert report.stopped == {"code": "model_changed", "urn": urn("S2"), "planned": "p",
                              "current": "inv"}
    assert report.changes == 5  # S1 only
    assert not [s for s, _ in deletes(broker) if s.startswith(urn("S2"))]
    assert STORED["status"] in stored_legacy(broker, urn("S2"))
    assert len(report.not_attempted) == 5


def test_apply_stops_when_only_the_model_was_reprofiled_since_the_plan(broker):
    """The writer of this branch on a Device without `profileCode`: only the model moves."""
    # `status` dated: once it is a reading of `inv`, only the model check can stop its delete.
    broker.seed(device("S1", profileCode=None, sensorType=None,
                       status=prop("active", observedAt="2026-03-01T08:00:00Z")))
    planned = tool.plan(TENANT)
    assert "status" in {p.short_name for p in planned}
    _reprofile(broker, urn("S1"), "inv", legacy=False)

    report = tool.apply(TENANT, planned, confirm=TENANT)

    assert report.stopped["code"] == "model_changed"
    assert deletes(broker) == []
    assert STORED["status"] in stored_legacy(broker, urn("S1"))


def test_apply_reads_the_profiles_again_for_every_device(broker, state, monkeypatch):
    """A profile edited during the run, after an earlier Device, still stops a later one (C4)."""
    broker.seed(device("S1"))
    broker.seed(device("S2"))
    planned = tool.plan(TENANT)

    def edit(seconds):
        state.profiles["p"] = profile({"measurements": [
            *AIR["measurements"], {"type": "st", "incomingKey": "s", "sdmAttribute": "status"}]})

    monkeypatch.setattr(tool, "_sleep", edit)
    report = tool.apply(TENANT, planned, confirm=TENANT)

    assert report.changes == 5  # S1, before the edit
    assert report.stopped == {"code": "became_reading", "urn": urn("S2"),
                              "attr_iri": STORED["status"], "short_name": "status"}
    assert STORED["status"] in stored_legacy(broker, urn("S2"))


def test_apply_stops_when_a_stale_profile_code_now_names_a_profile_with_the_reading(broker):
    """A writer of `profileCode` only (an older image) moved it: `status` may be a reading now."""
    broker.seed(device("S1"))
    planned = tool.plan(TENANT)
    _reprofile(broker, urn("S1"), "inv", model=False)

    report = tool.apply(TENANT, planned, confirm=TENANT)

    assert report.stopped == {"code": "became_reading", "urn": urn("S1"),
                              "attr_iri": STORED["status"], "short_name": "status"}
    assert deletes(broker) == []
    assert stored_legacy(broker, urn("S1")) == sorted(STORED.values())


def test_apply_stops_when_the_profile_of_the_model_now_declares_the_reading(broker, state):
    broker.seed(device("S1"))
    planned = tool.plan(TENANT)
    state.profiles["p"] = profile({"measurements": [
        *AIR["measurements"], {"type": "st", "incomingKey": "s", "sdmAttribute": "status"}]})

    report = tool.apply(TENANT, planned, confirm=TENANT)

    assert report.stopped["code"] == "became_reading"
    assert report.stopped["short_name"] == "status"
    assert deletes(broker) == []


def test_apply_stops_on_a_repeated_key(broker, monkeypatch):
    broker.seed(device("S1"))
    planned = tool.plan(TENANT)
    read = device_models.read_entity

    def twice(tenant, device_urn, link=True):
        out = read(tenant, device_urn, link=link)
        if not link and out is not None:
            out[STORED["profileCode"]] = out["profileCode"]  # bare and full IRI side by side
        return out

    monkeypatch.setattr(device_models, "read_entity", twice)
    report = tool.apply(TENANT, planned, confirm=TENANT)

    assert report.stopped["code"] == "repeated_attribute"
    assert report.stopped["short_name"] == "profileCode"
    assert deletes(broker) == []


# ---- the official counterpart must exist before the legacy attribute goes -----------------


@pytest.mark.parametrize("missing", [
    pytest.param({"dateInstalled": None}, id="no-dateInstalled"),
    pytest.param({"dateInstalled": prop(" ")}, id="blank-dateInstalled"),
    pytest.param({"deviceState": None}, id="no-deviceState"),
])
def test_plan_stops_without_an_official_counterpart(broker, missing):
    broker.seed(device("S1", **missing))
    official = next(iter(missing))
    with pytest.raises(tool.LegacyDeleteError) as err:
        tool.plan(TENANT)
    assert err.value.code == "no_official_counterpart"
    assert err.value.context == {"urn": urn("S1"), "official": official,
                                 "short_name": {"dateInstalled": "installedAt",
                                                "deviceState": "status"}[official]}


def test_an_empty_device_state_is_a_counterpart(broker):
    """Readers take the state from a present `deviceState`, whatever its value, never from `status`."""
    broker.seed(device("S1", deviceState=prop("")))
    assert "status" in {p.short_name for p in tool.plan(TENANT)}


def test_a_kept_status_reading_needs_no_device_state(broker):
    broker.seed(device("INV1", code="inv", deviceState=None,
                       status=prop(3, observedAt="2026-03-01T08:00:00Z")))
    scan = tool.scan(TENANT)
    assert scan.kept == [tool.KeptReading(urn("INV1"), "status")]
    assert "status" not in {p.short_name for p in scan.planned}


def test_plan_stops_when_the_stored_external_id_is_not_the_urn_segment(broker):
    broker.seed(device("S1", externalId=prop("S9")))
    with pytest.raises(tool.LegacyDeleteError) as err:
        tool.plan(TENANT)
    assert err.value.code == "external_id_mismatch"
    assert err.value.context == {"urn": urn("S1"), "stored": "S9", "expected": "S1"}


def test_apply_stops_when_the_official_counterpart_is_gone_since_the_plan(broker):
    broker.seed(device("S1"))
    planned = tool.plan(TENANT)
    broker.entities[urn("S1")]["attrs"].pop(DEVICE_IRI + "deviceState")

    report = tool.apply(TENANT, planned, confirm=TENANT)

    assert report.stopped == {"code": "no_official_counterpart", "urn": urn("S1"),
                              "short_name": "status", "official": "deviceState"}
    assert deletes(broker) == []
    assert stored_legacy(broker, urn("S1")) == sorted(STORED.values())
