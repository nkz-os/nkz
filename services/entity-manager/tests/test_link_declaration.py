"""Datalogger declaration: stored as admin metadata, nothing sent to the broker, nothing deleted."""
import copy
import io
import json
import logging
from pathlib import Path
from unittest.mock import patch

from tests import telemetry_fakes  # isort: skip
from tests.telemetry_fakes import AUTH, TENANT, FakeState, seed_datalogger, seed_device  # isort: skip

import link_auth
import link_proposals
import link_wire
import observation_catalogue
from tests.test_link_pairing import DL, SECRET, app_client, linked

GOLDEN = json.loads((Path(__file__).parent / "data" / "datalogger_link_golden.json").read_text("utf-8"))
URL = "/internal/datalogger-link/v1/declaration"
STATUS = f"/api/sensors/dataloggers/{DL}/link"
CRED = "nkz_dl_test-credential-a"
PROBE, METER = (s["sensorUid"] for s in GOLDEN["declaration"]["sensors"])
CATALOGUE = {
    "airTemperature": {"unit": "°C", "temporal_semantics": "instant"},
    "relativeHumidity": {"unit": "%", "temporal_semantics": "instant"},
}


def decl():
    return copy.deepcopy(GOLDEN["declaration"])


def seeded(devices=("dev-a",)):
    st = FakeState()
    seed_datalogger(st, dl_id=DL)
    for ext in devices:
        seed_device(st, DL, ext)
    give_credential(st, DL, TENANT, CRED)
    return st


def give_credential(st, dl, tenant, raw):
    digest = link_auth.hash_secret(raw)
    st.credentials[digest] = dict(datalogger_id=dl, tenant_id=tenant, credential_hash=digest)
    st.links[dl] = dict(datalogger_id=dl, tenant_id=tenant, routing_state="platform",
                        mqtt_password_reissue_required=False, install_id="inst-1",
                        software={"name": "datak", "version": "1.0"})


def put(c, doc=None, cred=CRED, secret=SECRET, raw=None, headers=None):
    h = {"X-Internal-Service-Secret": secret} if secret is not None else {}
    if cred is not None:
        h[link_auth.CREDENTIAL_HEADER] = cred
    h.update(headers or {})
    data = raw if raw is not None else json.dumps(decl() if doc is None else doc)
    return c.put(URL, headers=h, content_type="application/json", data=data)


def get_status(c):
    r = c.get(STATUS, headers=AUTH)
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def run(st, monkeypatch, fn):
    with linked(st, monkeypatch) as ctx, \
            patch.object(observation_catalogue, "get_property", lambda t, n: CATALOGUE.get(n)):
        link_proposals.reset_cache()
        # A linked Device must resolve to a profile for the routing build: the broker knows each one.
        st.profiles.setdefault("p", {"tenant_id": TENANT, "mapping": {"measurements": []}})
        for device in st.devices:
            ctx.orion.entities[device["device_urn"]] = {
                "id": device["device_urn"], "type": "Device",
                "profileCode": {"type": "Property", "value": "p"}}
        return fn(app_client())


def test_declaration_requires_credential_and_internal_secret(monkeypatch):
    st = seeded()

    def go(c):
        assert put(c, cred=None).status_code == 401
        assert put(c, cred="nkz_dl_unknown").status_code == 401
        assert put(c, cred="no-prefix").status_code == 401
        assert put(c, secret=None).status_code == 503       # the gate: not a verdict on the credential
        assert put(c, secret="wrong").status_code == 503
    run(st, monkeypatch, go)
    assert st.declared_sensors == {} and st.declared_outputs == {}
    assert "declaration_hash" not in st.links[DL] and "declaration_error" not in st.links[DL]


def test_declaration_stores_pending_rows_and_writes_nothing_to_orion(monkeypatch):
    st = seeded(devices=())
    brokers = []

    class RecordingOrion(telemetry_fakes.FakeOrion):
        def __init__(self, state):
            super().__init__(state)
            brokers.append(self)

    with patch.object(telemetry_fakes, "FakeOrion", RecordingOrion):
        r = run(st, monkeypatch, lambda c: put(c))
    assert r.status_code == 200 and r.get_json() == {"hash": GOLDEN["declarationHash"]}
    assert len(brokers) == 1  # the broker double was in place
    orion = brokers[0]
    assert orion.entities == {} and orion.device_models == {}
    assert orion.posted_urls == [] and orion.attr_posts == []
    assert not [e for e in st.log if e[0] in ("orion", "iota", "bridge")]
    sensors = {r["name"]: r for r in st.declared_sensors.values()}
    assert set(sensors) == {"probe-a", "meter-b"}
    assert all(r["state"] == "pending" and r["declared"] for r in sensors.values())
    assert sensors["meter-b"]["read_only"] is True and sensors["probe-a"]["legacy_external_id"] == "dev-a"
    assert len(st.declared_outputs) == 3
    link = st.links[DL]
    assert link["declaration_hash"] == GOLDEN["declarationHash"] and link["declaration_error"] is None
    assert ("sql", "FOR UPDATE") in st.log


def test_legacy_sensor_is_recognised_only_on_its_own_logger(monkeypatch):
    st = seeded()
    run(st, monkeypatch, lambda c: put(c))
    probe = st.declared_sensors[(DL, PROBE)]
    assert probe["state"] == "connected" and probe["device_urn"] == f"urn:ngsi-ld:Device:{TENANT}:dev-a"
    assert probe["external_id"] == "dev-a"
    assert st.declared_sensors[(DL, METER)]["state"] == "pending"

    other = seeded(devices=())
    other2 = "22222222-2222-2222-2222-222222222222"
    seed_datalogger(other, dl_id=other2, username="dl_bbbbbbbbbbbbbbbb")
    seed_device(other, other2, "dev-a")
    run(other, monkeypatch, lambda c: put(c))
    assert other.declared_sensors[(DL, PROBE)]["state"] == "pending"
    assert other.declared_sensors[(DL, PROBE)]["device_urn"] is None


def test_same_declaration_twice_changes_nothing(monkeypatch):
    st = seeded()
    run(st, monkeypatch, lambda c: put(c))
    sensors, outputs = copy.deepcopy(st.declared_sensors), copy.deepcopy(st.declared_outputs)
    link = copy.deepcopy(st.links[DL])
    r = run(st, monkeypatch, lambda c: put(c))
    assert r.get_json() == {"hash": GOLDEN["declarationHash"]}
    assert st.declared_sensors == sensors and st.declared_outputs == outputs
    after = st.links[DL]
    assert after["last_seen_at"] != link["last_seen_at"]
    for key in link:
        if key != "last_seen_at":
            assert after[key] == link[key], key


def test_missing_placed_sensor_is_marked_not_deleted_and_resumes(monkeypatch):
    # The probe is bound to a Device of the logger (placed): it is kept when it leaves the declaration.
    st = seeded()
    without = decl()
    without["sensors"] = [s for s in without["sensors"] if s["name"] != "probe-a"]
    run(st, monkeypatch, lambda c: put(c))
    run(st, monkeypatch, lambda c: put(c, without))
    probe = st.declared_sensors[(DL, PROBE)]
    assert probe["declared"] is False and probe["resumed_at"] is None
    assert [o for o in st.declared_outputs.values() if o["sensor_uid"] == PROBE][0]["declared"] is False
    assert (DL, METER) in st.declared_sensors
    assert len(st.devices) == 1  # the Device row is kept
    run(st, monkeypatch, lambda c: put(c))
    probe = st.declared_sensors[(DL, PROBE)]
    assert probe["declared"] is True and probe["resumed_at"] is not None
    assert all(o["declared"] for o in st.declared_outputs.values())


def test_inactive_sensor_stays_declared(monkeypatch):
    st = seeded()
    doc = decl()
    doc["sensors"][0]["active"] = False
    run(st, monkeypatch, lambda c: put(c, doc))
    probe = st.declared_sensors[(DL, PROBE)]
    assert probe["declared"] is True and probe["active"] is False


def test_duplicate_output_names_are_flagged(monkeypatch):
    st = seeded()
    doc = decl()
    doc["sensors"][0]["outputs"][1]["name"] = "temp"
    st2 = seeded()
    status = run(st2, monkeypatch, lambda c: (put(c, doc), get_status(c))[1])
    assert [o["duplicate_name"] for o in st2.declared_outputs.values() if o["sensor_uid"] == PROBE] == [True, True]
    probe = [s for s in status["sensors"] if s["name"] == "probe-a"][0]
    assert [o["problem"] for o in probe["outputs"]] == ["duplicate_name", "duplicate_name"]
    assert all(o["duplicateName"] and o["proposal"] is None for o in probe["outputs"])
    # fixing the names clears the flag
    run(st2, monkeypatch, lambda c: put(c))
    assert not any(o["duplicate_name"] for o in st2.declared_outputs.values())


def test_limits(monkeypatch):
    st = seeded()
    many = decl()
    many["sensors"] = [{} for _ in range(link_wire.MAX_SENSORS + 1)]
    huge = decl()
    huge["software"] = {"pad": "x" * link_wire.MAX_DECLARATION_BYTES}

    def go(c):
        r = put(c, many)
        assert r.status_code == 422
        assert r.get_json() == {"error": "declaration_rejected", "reason": "too_many_sensors"}
        assert get_status(c)["declaration"]["error"] == "too_many_sensors"
        r = put(c, huge)
        assert r.status_code == 413
        assert r.get_json() == {"error": "declaration_rejected", "reason": "too_large"}
        assert get_status(c)["declaration"]["error"] == "too_large"
        bad = decl()
        bad["sensors"][0]["outputs"][0]["valueType"] = "Blob"
        r = put(c, bad)
        assert r.status_code == 422 and r.get_json()["reason"] == "invalid"
        assert put(c, raw="not json").status_code == 422
        # a good declaration clears the error
        assert put(c).status_code == 200
        assert get_status(c)["declaration"]["error"] is None
    run(st, monkeypatch, go)


def test_size_limit_counts_the_body_actually_read(monkeypatch):
    st = seeded()
    body = json.dumps({**decl(), "software": {"pad": "x" * link_wire.MAX_DECLARATION_BYTES}}).encode()

    def go(c):  # no Content-Length at all: the stream is read, never trusted
        r = c.put(URL, headers={"X-Internal-Service-Secret": SECRET, link_auth.CREDENTIAL_HEADER: CRED},
                  content_type="application/json", input_stream=io.BytesIO(body))
        assert r.status_code == 413 and r.get_json()["reason"] == "too_large"
    run(st, monkeypatch, go)
    assert st.declared_sensors == {}
    assert st.links[DL]["declaration_error"] == "too_large"


def test_tenant_comes_from_credential_not_headers(monkeypatch):
    st = seeded()
    give_credential(st, "33333333-3333-3333-3333-333333333333", "tenant-b", "nkz_dl_tenant-b-credential")
    seed_datalogger(st, dl_id="33333333-3333-3333-3333-333333333333", tenant="tenant-b",
                    username="dl_cccccccccccccccc")
    run(st, monkeypatch, lambda c: put(c, headers={"X-Tenant-ID": "tenant-b", "Fiware-Service": "tenant-b",
                                                   "Authorization": "Bearer x"}))
    assert {r["tenant_id"] for r in st.declared_sensors.values()} == {TENANT}
    assert {r["datalogger_id"] for r in st.declared_sensors.values()} == {DL}


def test_status_lists_pending_and_connected_with_proposals(monkeypatch):
    st = seeded()
    doc = decl()
    doc["sensors"][1]["outputs"][0].update(name="windSpeed", unit="m/s")
    doc["sensors"][0]["outputs"][1].update(name="xq_17", unit="furlongs")
    status = run(st, monkeypatch, lambda c: (put(c, doc), get_status(c))[1])
    assert status["paired"] is True and status["routingState"] == "platform"
    assert status["declaration"]["error"] is None and status["declaration"]["receivedAt"]
    sensors = {s["name"]: s for s in status["sensors"]}
    assert sensors["probe-a"]["state"] == "connected" and sensors["probe-a"]["externalId"] == "dev-a"
    assert sensors["meter-b"]["state"] == "pending" and sensors["meter-b"]["readOnly"] is True
    wind = sensors["meter-b"]["outputs"][0]
    assert wind["proposal"]["sdmAttribute"] == "windSpeed" and wind["problem"] is None
    assert wind["assigned"] is None
    by_name = {o["name"]: o for o in sensors["probe-a"]["outputs"]}
    assert by_name["xq_17"]["proposal"] is None and by_name["xq_17"]["problem"] == "unit_unknown"
    temp = by_name["temp"]  # no name match: nothing is proposed, and a person can still assign it
    assert temp["problem"] is None and temp["proposal"] is None
    assert wind["unitStatistic"] is None and by_name["xq_17"]["unitStatistic"] is None


def test_status_marks_an_angle_output_last_without_a_proposal(monkeypatch):
    """An output named nothing the platform knows, declared in degrees, still starts at `last` once assigned."""
    st = seeded()
    doc = decl()
    doc["sensors"][1]["outputs"][0].update(name="Channel 3", unit="deg")
    status = run(st, monkeypatch, lambda c: (put(c, doc), get_status(c))[1])
    out = {s["name"]: s for s in status["sensors"]}["meter-b"]["outputs"][0]
    assert out["proposal"] is None and out["problem"] is None
    assert out["unitStatistic"] == "last"


def test_status_problem_precedence(monkeypatch):
    st = seeded()
    doc = decl()
    doc["sensors"][0]["outputs"][0].update(name="airTemperature", unit="m/s")   # proposal + mismatch
    doc["sensors"][0]["outputs"][1].update(name="xq_17", unit="L")              # no name match, unit known
    status = run(st, monkeypatch, lambda c: (put(c, doc), get_status(c))[1])
    probe = [s for s in status["sensors"] if s["name"] == "probe-a"][0]
    outs = {o["name"]: o for o in probe["outputs"]}
    assert outs["airTemperature"]["problem"] == "unit_mismatch"
    assert outs["airTemperature"]["proposal"]["sdmAttribute"] == "airTemperature"
    assert outs["xq_17"]["problem"] is None and outs["xq_17"]["proposal"] is None


def test_status_offers_only_context_parameters(monkeypatch):
    import dataloggers
    st = seeded()
    status = run(st, monkeypatch, lambda c: (put(c), get_status(c))[1])
    assert status["parameters"]
    for p in status["parameters"]:
        dataloggers.validate_profile_mappings(
            [{"type": p["sdmAttribute"], "incomingKey": p["sdmAttribute"], "sdmAttribute": p["sdmAttribute"]}])
    assert {p["sdmAttribute"] for p in status["parameters"]} == set(link_proposals.candidates())
    assert all(set(p) == {"sdmAttribute", "unitCode", "unit", "defaultMedium",
                                                       "defaultStatistic"} for p in status["parameters"])


def test_status_without_context_file_has_no_parameter_problem(monkeypatch):
    st = seeded()

    def go(c):
        put(c)
        with patch.object(link_proposals, "_locate", lambda: None):
            link_proposals.reset_cache()
            return get_status(c)
    status = run(st, monkeypatch, go)
    assert status["parameters"] == []
    probe = [s for s in status["sensors"] if s["name"] == "probe-a"][0]
    assert {o["problem"] for o in probe["outputs"]} == {"no_parameter"}


def test_status_of_another_tenants_or_unknown_logger_is_404(monkeypatch):
    st = seeded()
    seed_datalogger(st, dl_id="44444444-4444-4444-4444-444444444444", tenant="tenant-b",
                    username="dl_dddddddddddddddd")

    def go(c):
        assert c.get("/api/sensors/dataloggers/44444444-4444-4444-4444-444444444444/link",
                     headers=AUTH).status_code == 404
        assert c.get("/api/sensors/dataloggers/not-a-uuid/link", headers=AUTH).status_code == 404
    run(st, monkeypatch, go)


def test_status_of_unpaired_logger(monkeypatch):
    st = seeded()
    st.links.clear()
    st.credentials.clear()      # `paired` is the credential: a logger that never paired has neither row
    status = run(st, monkeypatch, get_status)
    assert status["paired"] is False and status["routingState"] is None and status["sensors"] == []


def test_status_and_logs_carry_no_secret(monkeypatch, caplog):
    st = seeded()
    with caplog.at_level(logging.DEBUG):
        status = run(st, monkeypatch, lambda c: (put(c), get_status(c))[1])
    text = json.dumps(status)
    assert CRED not in text and CRED not in caplog.text and SECRET not in caplog.text
    assert GOLDEN["declarationHash"] not in text
    for key in ("credential", "hash", "secret", "password"):
        assert key not in text.lower().replace("declarationhash", "")


def test_database_error_is_a_5xx_and_stores_nothing(monkeypatch):
    st = seeded()
    st.fail["commit"] = True
    r = run(st, monkeypatch, lambda c: put(c))
    assert r.status_code >= 500
    assert st.declared_sensors == {}
