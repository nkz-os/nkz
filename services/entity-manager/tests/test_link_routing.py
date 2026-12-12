"""The routing document: built from the stored declaration and the placed sensors, versioned, polled, reported on."""
import copy
import json
import logging
from contextlib import contextmanager
from unittest.mock import patch

from tests.telemetry_fakes import AUTH, TENANT, FakeState, seed_datalogger, seed_device  # isort: skip
from tests.test_link_confirm import (  # isort: skip
    SENSOR, body as confirm_body, change, confirm, declare, placed)
from tests.test_link_declaration import CATALOGUE, CRED, GOLDEN, METER, PROBE, decl, give_credential  # isort: skip
from tests.test_link_pairing import DL, SECRET, app_client, linked  # isort: skip

import requests

import blueprints.sensors as sensors
import dataloggers
import link_proposals
import link_routing
import link_store
import link_wire
import observation_catalogue

ROUTING = "/internal/datalogger-link/v1/routing"
APPLIED = "/internal/datalogger-link/v1/applied"
DECLARATION = "/internal/datalogger-link/v1/declaration"
STATUS = f"/api/sensors/dataloggers/{DL}/link"
TEMP, HUM = (o["outputUid"] for o in GOLDEN["declaration"]["sensors"][0]["outputs"])
WATER = GOLDEN["declaration"]["sensors"][1]["outputs"][0]["outputUid"]
STOPPED = GOLDEN["routing"]["removed"][0]
OTHER_DL = "33333333-3333-3333-3333-333333333333"
GATEWAY = {"X-Internal-Service-Secret": SECRET}
NEVER_ROUTED = "aaaaaaaa-0000-4000-8000-000000000001"      # output uids of the stop route have the wire's uuid shape
ANOTHER_OUTPUT = "aaaaaaaa-0000-4000-8000-000000000002"
ONE_OUTPUT = "aaaaaaaa-0000-4000-8000-000000000003"
ANY_OUTPUT = "aaaaaaaa-0000-4000-8000-000000000004"

PROFILE_A = {"tenant_id": TENANT, "mapping": {"windowSeconds": 60, "measurements": [
    {"type": "t", "incomingKey": "t", "sdmAttribute": "airTemperature", "unit": "°C",
     "statistics": ["mean", "max"]},
    {"type": "h", "incomingKey": "h", "sdmAttribute": "relativeHumidity", "unit": "%"}]}}
PROFILE_B = {"tenant_id": TENANT, "mapping": {"measurements": [
    {"type": "waterConsumption", "sdmAttribute": "waterConsumption", "unit": "L"}]}}


def decl_for_legacy():
    """The golden declaration with the legacy keys the routing golden document needs."""
    doc = decl()
    doc["sensors"][0]["outputs"][1]["legacy"]["key"] = "relativeHumidity"
    doc["sensors"][1]["legacy"]["externalId"] = "dev-b"
    doc["sensors"][1]["outputs"][0]["legacy"]["key"] = "waterConsumption"
    return doc


def world(state="platform", devices=("dev-a", "dev-b")):
    st = FakeState()
    seed_datalogger(st, dl_id=DL)
    for ext in devices:
        seed_device(st, DL, ext)
    give_credential(st, DL, TENANT, CRED)
    st.links[DL].update(routing_state=state, routing_version=0, routing_document=None, routing_hash=None)
    st.profiles["p"] = copy.deepcopy(PROFILE_A)
    st.profiles["q"] = copy.deepcopy(PROFILE_B)
    return st


def device_entity(ext, code):
    urn = f"urn:ngsi-ld:Device:{TENANT}:{ext}"
    return urn, {"id": urn, "type": "Device", "name": {"type": "Property", "value": ext},
                 "profileCode": {"type": "Property", "value": code}}


@contextmanager
def env(st, monkeypatch, orion=(("dev-a", "p"), ("dev-b", "q")), roles=("TenantAdmin",)):
    with linked(st, monkeypatch) as w, \
            patch.object(sensors, "_get_user_roles", return_value=list(roles)), \
            patch.object(observation_catalogue, "get_property", lambda t, n: CATALOGUE.get(n)):
        link_proposals.reset_cache()
        for ext, code in orion:
            urn, entity = device_entity(ext, code)
            w.orion.entities[urn] = entity
        yield app_client(roles=roles), w
    link_proposals.reset_cache()


def put(c, doc=None, cred=CRED):
    r = c.put(DECLARATION, headers={**GATEWAY, "X-Datalogger-Credential": cred},
              content_type="application/json", data=json.dumps(decl_for_legacy() if doc is None else doc))
    assert r.status_code == 200, r.get_json()
    return r.get_json()["hash"]


def poll(c, version=None, doc_hash=None, declaration_hash=None, cred=CRED, secret=SECRET):
    query = {k: v for k, v in (("version", version), ("hash", doc_hash),
                               ("declarationHash", declaration_hash)) if v is not None}
    headers = {"X-Internal-Service-Secret": secret} if secret is not None else {}
    if cred is not None:
        headers["X-Datalogger-Credential"] = cred
    return c.get(ROUTING, query_string=query, headers=headers)


def report(c, payload, cred=CRED, raw=None):
    return c.post(APPLIED, headers={**GATEWAY, "X-Datalogger-Credential": cred},
                  content_type="application/json", data=raw if raw is not None else json.dumps(payload))


def activate(c, dl=DL):
    return c.post(f"/api/sensors/dataloggers/{dl}/link/activate", headers=AUTH)


def stop(c, uid, dl=DL):
    return c.post(f"/api/sensors/dataloggers/{dl}/link/outputs/{uid}/stop", headers=AUTH)


def link(st):
    return st.links[DL]


def status(c):
    r = c.get(STATUS, headers=AUTH)
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def stored(st):
    return link(st)["routing_document"]


def declared_hash(st):
    return link(st)["declaration_hash"]


# -- the document ---------------------------------------------------------------

def test_declared_only_logger_gets_no_document(monkeypatch):
    st = world(state="declared_only")
    with env(st, monkeypatch) as (c, w):
        digest = put(c)
        r = poll(c, declaration_hash=digest)
    assert r.status_code == 200 and r.get_json() == {"status": "none"}
    assert link(st)["routing_version"] == 0 and link(st)["routing_document"] is None
    assert st.routing_history == [] and st.routed_outputs == {}


def test_poll_with_other_declaration_hash_asks_resend(monkeypatch):
    for state in ("declared_only", "platform"):
        st = world(state=state)
        with env(st, monkeypatch) as (c, w):
            digest = put(c)
            assert poll(c, declaration_hash="0" * 64).get_json() == {"status": "resend_declaration"}
            assert poll(c).get_json() == {"status": "resend_declaration"}
            assert poll(c, declaration_hash=digest).get_json()["status"] in ("none", "document")


def test_poll_before_any_declaration_asks_resend(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        assert poll(c, declaration_hash="0" * 64).get_json() == {"status": "resend_declaration"}
        assert poll(c).get_json() == {"status": "resend_declaration"}


def test_activate_builds_first_document_from_legacy_profile(monkeypatch):
    st = world(state="declared_only")
    doc = decl()
    with env(st, monkeypatch) as (c, w):
        digest = put(c, doc)
        assert poll(c, declaration_hash=digest).get_json() == {"status": "none"}
        r = activate(c)
        assert r.status_code == 200, r.get_json()
        got = poll(c, declaration_hash=digest).get_json()
    assert got["status"] == "document" and got["hash"] == link_wire.canonical_hash(got["document"])
    assert got["document"] == {
        "schema": "nkz-datalogger-routing/1", "version": 1, "removed": [],
        "devices": [{"externalId": "dev-a", "windowSeconds": 60, "outputs": [
            {"outputUid": TEMP, "sensorUid": PROBE, "key": "t", "statistics": {"mean": "t", "max": "tMax"}}]}]}
    assert link(st)["routing_state"] == "platform" and link(st)["routing_version"] == 1
    assert [h["version"] for h in st.routing_history] == [1]


def test_build_matches_the_golden_document(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        put(c)
        assert stop(c, STOPPED).status_code == 204
        current = stored(st)
    golden = GOLDEN["routing"]
    assert {**current, "version": golden["version"]} == golden
    assert link_wire.canonical_hash({**current, "version": golden["version"]}) == GOLDEN["routingHash"]


def test_measurement_matching_prefers_sdm_attribute_then_key(monkeypatch):
    st = world()
    st.profiles["p"]["mapping"]["measurements"] = [
        {"type": "airTemperature", "incomingKey": "k1", "sdmAttribute": "otherThing", "unit": "°C"},
        {"type": "x", "incomingKey": "k2", "sdmAttribute": "airTemperature", "unit": "°C"}]
    doc = decl()
    doc["sensors"][0]["outputs"][1]["legacy"]["key"] = "k1"   # by key, no measurement has that attribute
    with env(st, monkeypatch) as (c, w):
        put(c, doc)
    entries = {e["outputUid"]: e["key"] for e in stored(st)["devices"][0]["outputs"]}
    assert entries == {TEMP: "k2", HUM: "k1"}   # attribute wins over a key that merely equals the legacy key


def test_one_measurement_is_published_for_one_output_only(monkeypatch):
    st = world()
    doc = decl()
    doc["sensors"][0]["outputs"][1]["legacy"]["key"] = "airTemperature"    # same key as temp
    with env(st, monkeypatch) as (c, w):
        put(c, doc)
    assert [e["outputUid"] for e in stored(st)["devices"][0]["outputs"]] == [TEMP]


def test_poll_unchanged_needs_version_and_hash_to_match(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        digest = put(c)
        doc_hash = link(st)["routing_hash"]
        assert poll(c, 1, doc_hash, digest).get_json() == {"status": "unchanged"}
        again = poll(c, 1, "f" * 64, digest).get_json()
        assert again["status"] == "document" and again["hash"] == doc_hash
        assert poll(c, 2, doc_hash, digest).get_json()["status"] == "document"
        assert poll(c, None, doc_hash, digest).get_json()["status"] == "document"
        assert poll(c, None, None, digest).get_json()["status"] == "document"
    assert link(st)["last_seen_at"] is not None


def test_document_only_names_ids_of_latest_declaration(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        put(c)
        first = stored(st)
        assert {d["externalId"] for d in first["devices"]} == {"dev-a", "dev-b"}
        smaller = decl_for_legacy()
        smaller["sensors"] = [smaller["sensors"][1]]          # probe-a is no longer declared
        put(c, smaller)
    current = stored(st)
    assert [d["externalId"] for d in current["devices"]] == ["dev-b"]
    assert current["removed"] == sorted([TEMP, HUM])
    assert st.declared_sensors[(DL, PROBE)]["state"] == "connected"       # kept, only not declared
    known = {METER: {WATER}}
    assert link_wire.check_routing(current, known, set()) is None


def test_removed_is_cumulative(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        put(c)
        mapping = st.profiles["p"]["mapping"]["measurements"]
        del mapping[0]                                          # temp is no longer mapped
        link_routing.rebuild(TENANT, DL, "u1")
        assert TEMP in stored(st)["removed"]
        for n in range(2):                                      # two more versions
            changed = decl_for_legacy()
            changed["sensors"][1]["name"] = f"meter-{n}"
            changed["sensors"][1]["pollSeconds"] = 5 + n
            put(c, changed)
            st.profiles["q"]["mapping"]["windowSeconds"] = 60 + n
            link_routing.rebuild(TENANT, DL, "u1")
    assert stored(st)["version"] >= 4 and TEMP in stored(st)["removed"]
    assert TEMP not in {e["outputUid"] for d in stored(st)["devices"] for e in d["outputs"]}


def test_stop_output_unknown_to_platform_lands_in_removed(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        put(c)
        before = stored(st)["version"]
        r = stop(c, NEVER_ROUTED)
    assert r.status_code == 204
    assert stored(st)["version"] == before + 1 and stored(st)["removed"] == [NEVER_ROUTED]
    row = st.routed_outputs[(DL, NEVER_ROUTED)]
    assert row["stopped_by"] == "u1" and row["stopped_at"] is not None


def test_rebuild_without_change_keeps_the_version(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        put(c)
        first = (link(st)["routing_version"], link(st)["routing_hash"], len(st.routing_history))
        document = link_routing.rebuild(TENANT, DL, "u1")
        put(c)                                                  # same declaration again
    assert (link(st)["routing_version"], link(st)["routing_hash"], len(st.routing_history)) == first
    assert document["version"] == first[0]


def test_self_check_failure_stores_nothing(monkeypatch):
    def bad(cur, tenant, dl_id, **kw):
        return {"schema": link_wire.ROUTING_SCHEMA, "version": 0, "removed": [], "devices": [
            {"externalId": "dev-a", "windowSeconds": None, "outputs": [
                {"outputUid": "not-declared", "sensorUid": PROBE, "key": "k", "statistics": {}}]}]}

    st = world()
    with env(st, monkeypatch) as (c, w):
        put(c)
        before = (copy.deepcopy(st.links[DL]), len(st.routing_history), copy.deepcopy(st.routed_outputs))
        with patch.object(link_routing, "build", bad):
            r = stop(c, ANOTHER_OUTPUT)
            assert r.status_code == 500 and r.get_json() == {"error": "Routing self-check failed",
                                                             "step": "routing"}
    after = copy.deepcopy(st.links[DL])
    for key in ("routing_version", "routing_document", "routing_hash"):
        assert after[key] == before[0][key]
    assert len(st.routing_history) == before[1]
    assert st.routed_outputs == before[2]        # also after a stop whose build failed
    assert "not-declared" not in json.dumps(st.routing_history, default=str)


def test_failed_activation_leaves_the_logger_declared_only(monkeypatch):
    st = world(state="declared_only")
    with env(st, monkeypatch) as (c, w):
        put(c)
        with patch.object(link_routing, "build", side_effect=RuntimeError("boom")):
            r = activate(c)
        assert r.status_code >= 500 and r.get_json()["step"] == "routing"
    assert link(st)["routing_state"] == "declared_only" and link(st)["routing_version"] == 0
    assert st.routing_history == []


def test_history_row_per_version_with_author(monkeypatch):
    st = world(state="declared_only")
    with env(st, monkeypatch) as (c, w):
        put(c)
        assert activate(c).status_code == 200
        assert activate(c).status_code == 200                   # idempotent: no new version
        assert stop(c, ONE_OUTPUT).status_code == 204
        changed = decl_for_legacy()
        changed["sensors"][0]["outputs"] = changed["sensors"][0]["outputs"][:1]
        put(c, changed)
    assert [(h["version"], h["created_by"]) for h in st.routing_history] == [
        (1, "u1"), (2, "u1"), (3, "datalogger")]
    assert [h["hash"] for h in st.routing_history][-1] == link(st)["routing_hash"]
    assert st.routing_history[-1]["document"] == stored(st)


def test_confirm_and_declaration_together_use_one_snapshot(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        put(c)
        st.log.clear()
        link_routing.rebuild(TENANT, DL, "u1")
        log = list(st.log)
    lock = log.index(("sql", "FOR UPDATE"))
    reads = [i for i, e in enumerate(log) if e[:2] == ("db", "read") and i > lock]
    assert {log[i][2] for i in reads} >= {"declared_sensors", "declared_outputs"}   # read under the lock
    commits = [i for i, e in enumerate(log) if e == ("sql", "commit")]
    assert not any(lock < i < max(reads) for i in commits)       # one transaction from lock to last read
    assert not [e for e in log if e[0] in ("orion", "iota")]


def test_rebuild_reads_the_broker_for_legacy_profiles_outside_the_lock(monkeypatch):
    st = world()
    reads = []
    with env(st, monkeypatch) as (c, w):
        real = dataloggers._orion_devices

        def spy(tenant, urns):
            reads.append(dict(st.held))
            return real(tenant, urns)
        with patch.object(dataloggers, "_orion_devices", spy):
            put(c)
    assert reads and all(not any("row" in kinds for kinds in held.values()) for held in reads)


def test_a_broker_read_that_fails_stores_nothing(monkeypatch):
    st = world(state="declared_only")
    with env(st, monkeypatch) as (c, w):
        put(c)
        with patch.object(dataloggers, "_orion_devices",
                          side_effect=dataloggers.ApiError(502, "x", "orion_read")):
            r = activate(c)
    assert r.status_code == 502 and r.get_json()["step"] == "routing"
    assert link(st)["routing_state"] == "declared_only" and st.routing_history == []


def test_activate_recognises_a_device_linked_after_the_declaration(monkeypatch):
    st = world(state="declared_only", devices=())
    with env(st, monkeypatch) as (c, w):
        digest = put(c)
        assert st.declared_sensors[(DL, PROBE)]["state"] == "pending"
        seed_device(st, DL, "dev-a")
        assert activate(c).status_code == 200
        got = poll(c, declaration_hash=digest).get_json()
    assert st.declared_sensors[(DL, PROBE)]["state"] == "connected"
    assert [d["externalId"] for d in got["document"]["devices"]] == ["dev-a"]


def test_status_shows_assigned_of_a_legacy_sensor(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        put(c)
        shown = status(c)
    outputs = {o["outputUid"]: o["assigned"] for s in shown["sensors"] for o in s["outputs"]}
    assert outputs[TEMP] == {"sdmAttribute": "airTemperature", "statistics": ["mean", "max"]}
    assert outputs[HUM] == {"sdmAttribute": "relativeHumidity", "statistics": []}
    assert outputs[WATER] == {"sdmAttribute": "waterConsumption", "statistics": []}
    assert shown["routing"]["version"] == 1


def test_no_broker_write_and_nothing_deleted_by_the_whole_flow(monkeypatch):
    st = world(state="declared_only")
    with env(st, monkeypatch) as (c, w):
        put(c)
        activate(c)
        stop(c, ONE_OUTPUT)
        poll(c, declaration_hash=declared_hash(st))
        report(c, {"version": 1, "hash": link(st)["routing_hash"], "result": "applied",
                   "reason": None, "details": []})
        c.delete(STATUS, headers=AUTH)
    assert w.orion.posted_urls == [] and w.orion.attr_posts == []
    assert not [e for e in st.log if e[0] in ("orion", "iota")]


# -- poll and applied ------------------------------------------------------------

def test_the_logger_routes_need_both_gates(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        digest = put(c)
        for secret, cred in ((None, CRED), ("wrong", CRED), (SECRET, None), (SECRET, "nkz_dl_unknown"),
                             (SECRET, "no-prefix")):
            gate = 503 if secret in (None, "wrong") else 401     # the secret gate is not a credential verdict
            assert poll(c, declaration_hash=digest, cred=cred, secret=secret).status_code == gate
            headers = {"X-Internal-Service-Secret": secret} if secret is not None else {}
            if cred is not None:
                headers["X-Datalogger-Credential"] = cred
            assert c.post(APPLIED, headers=headers, content_type="application/json",
                          data="{}").status_code == gate
        assert poll(c, declaration_hash=digest).status_code == 200


def test_poll_is_cheap_no_rebuild_and_no_broker_call(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        digest = put(c)
        st.log.clear()
        w.orion.entities.clear()
        with patch.object(link_routing, "build", side_effect=AssertionError("poll must not build")), \
                patch.object(dataloggers, "_orion_devices", side_effect=AssertionError("no broker call")):
            assert poll(c, declaration_hash=digest).get_json()["status"] == "document"
    assert not [e for e in st.log if e[0] in ("orion", "iota")]


def test_poll_database_error_is_5xx(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        digest = put(c)

        def broken(tenant):
            raise RuntimeError("db down")
        with patch.object(link_store, "get_db_connection_with_tenant", broken):
            r = poll(c, declaration_hash=digest)
    assert r.status_code >= 500 and r.get_json() != {"status": "none"}


def test_applied_report_is_stored_and_shown_in_status(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        put(c)
        current = (link(st)["routing_version"], link(st)["routing_hash"])
        details = [{"outputUid": TEMP, "problem": "published now, not listed"}]
        r = report(c, {"version": current[0], "hash": current[1], "result": "rejected",
                       "reason": "omits_published", "details": details})
        assert r.status_code == 204 and r.data == b""
        shown = status(c)["routing"]
    assert shown["appliedVersion"] == current[0] and shown["appliedResult"] == "rejected"
    assert shown["report"] == {"version": current[0], "hash": current[1], "result": "rejected",
                               "reason": "omits_published", "details": details}
    assert shown["appliedAt"]


def test_applied_success_marks_the_current_version(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        put(c)
        assert report(c, {"version": 1, "hash": link(st)["routing_hash"], "result": "applied",
                          "reason": None, "details": []}).status_code == 204
        shown = status(c)["routing"]
    assert (shown["appliedVersion"], shown["appliedResult"]) == (1, "applied")


def test_applied_with_stale_hash_does_not_mark_applied(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        put(c)
        stale = {"version": 1, "hash": "f" * 64, "result": "applied", "reason": None, "details": []}
        assert report(c, stale).status_code == 204
        assert link(st).get("applied_result") is None and link(st).get("applied_version") is None
        assert status(c)["routing"]["report"]["hash"] == "f" * 64          # kept as information
        assert report(c, {**stale, "version": 9, "hash": link(st)["routing_hash"]}).status_code == 204
        assert link(st).get("applied_result") is None
        current = {"version": 1, "hash": link(st)["routing_hash"], "result": "rejected",
                   "reason": "malformed", "details": []}
        assert report(c, current).status_code == 204
        assert report(c, stale).status_code == 204                          # does not hide the current one
    assert link(st)["applied_result"] == "rejected" and link(st)["applied_report"] == current


def test_applied_report_is_bounded_and_whitelisted(monkeypatch, caplog):
    st = world()
    with env(st, monkeypatch) as (c, w), caplog.at_level(logging.DEBUG):
        put(c)
        digest = link(st)["routing_hash"]
        many = [{"outputUid": f"o{i}", "problem": "p", "extra": "leak", "name": "SECRET-LOGGER-TEXT"}
                for i in range(80)]
        r = report(c, {"version": 1, "hash": digest, "result": "rejected", "reason": "unknown_id",
                       "details": many, "surprise": {"x": 1}})
        assert r.status_code == 204
        saved = link(st)["applied_report"]
        assert set(saved) == {"version", "hash", "result", "reason", "details"}
        assert len(saved["details"]) == 50 and all(set(d) <= {"sensorUid", "outputUid", "name", "problem"}
                                                   for d in saved["details"])
        huge = json.dumps({"version": 1, "hash": digest, "result": "applied", "reason": None,
                           "details": [], "pad": "x" * 70000})
        assert report(c, None, raw=huge).status_code == 413
        assert report(c, None, raw=huge.encode()).status_code == 413
        assert link(st)["applied_result"] == "rejected"
    assert "SECRET-LOGGER-TEXT" not in caplog.text and "leak" not in caplog.text


def test_applied_malformed_report_is_refused(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        put(c)
        good = {"version": 1, "hash": link(st)["routing_hash"], "result": "applied", "reason": None,
                "details": []}
        for bad in ([], {**good, "result": "maybe"}, {**good, "reason": "because"}, {**good, "version": "1"},
                    {**good, "version": True}, {**good, "hash": 5}, {**good, "details": "x"},
                    {**good, "details": ["x"]}):
            assert report(c, bad).status_code == 400, bad
        assert report(c, None, raw="not json").status_code == 400
    assert link(st).get("applied_result") is None


# -- unpair, roles, tenants --------------------------------------------------------

def test_unpair_keeps_sensors_and_history(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        put(c)
        stop(c, ONE_OUTPUT)
        sensors, outputs = copy.deepcopy(st.declared_sensors), copy.deepcopy(st.declared_outputs)
        history, routed = copy.deepcopy(st.routing_history), copy.deepcopy(st.routed_outputs)
        st.pairing_codes["h"] = dict(id="c", datalogger_id=DL, tenant_id=TENANT, used_at=None)
        r = c.delete(STATUS, headers=AUTH)
        assert r.status_code == 204 and r.data == b""
        assert poll(c, declaration_hash="x").status_code == 401
    assert st.credentials == {} and st.pairing_codes == {}
    assert st.declared_sensors == sensors and st.declared_outputs == outputs
    assert st.routing_history == history and st.routed_outputs == routed
    assert link(st)["declaration"] and link(st)["routing_document"]
    assert link(st)["mqtt_password_reissue_required"] is False        # only a revoke sets it


def test_user_routes_need_an_installer_role(monkeypatch):
    st = world(state="declared_only")
    with env(st, monkeypatch, roles=("Farmer",)) as (c, w):
        assert activate(c).status_code == 403
        assert stop(c, ANY_OUTPUT).status_code == 403
        assert c.delete(STATUS, headers=AUTH).status_code == 403
        assert c.get(STATUS, headers=AUTH).status_code == 403
    assert link(st)["routing_state"] == "declared_only" and st.credentials and st.routed_outputs == {}


def test_user_routes_are_scoped_to_the_tenant(monkeypatch):
    st = world(state="declared_only")
    seed_datalogger(st, dl_id=OTHER_DL, tenant="tenant-b", username="dl_cccccccccccccccc")
    st.links[OTHER_DL] = dict(datalogger_id=OTHER_DL, tenant_id="tenant-b", routing_state="declared_only",
                              mqtt_password_reissue_required=False, routing_version=0)
    st.credentials["other"] = dict(datalogger_id=OTHER_DL, tenant_id="tenant-b", credential_hash="other")
    with env(st, monkeypatch) as (c, w):
        assert activate(c, OTHER_DL).status_code == 404
        assert stop(c, ANY_OUTPUT, OTHER_DL).status_code == 404
        assert c.delete(f"/api/sensors/dataloggers/{OTHER_DL}/link", headers=AUTH).status_code == 404
        assert activate(c, "not-a-uuid").status_code == 404
    assert st.links[OTHER_DL]["routing_state"] == "declared_only" and "other" in st.credentials
    assert st.routed_outputs == {}


# -- the three earlier call sites ----------------------------------------------------

def stored_declaration(st):
    """What `save_declaration` leaves for the sensor `test_link_confirm.declare` made."""
    st.links[DL].update(
        declaration={"sensors": [{"sensorUid": SENSOR, "legacy": {"externalId": None}, "outputs": [{"outputUid": f"{SENSOR}-speed"},
                                                                     {"outputUid": f"{SENSOR}-direction"}]}]},
        declaration_hash="d" * 64, routing_version=0)


def test_a_declaration_change_produces_a_new_routing_version(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        put(c)
        assert link(st)["routing_version"] == 1
        changed = decl_for_legacy()
        changed["sensors"][0]["outputs"] = changed["sensors"][0]["outputs"][:1]
        put(c, changed)
    assert link(st)["routing_version"] == 2 and stored(st)["removed"] == [HUM]
    assert st.routing_history[-1]["created_by"] == "datalogger"


def test_a_declaration_of_a_declared_only_logger_builds_nothing(monkeypatch):
    st = world(state="declared_only")
    with env(st, monkeypatch) as (c, w):
        put(c)
        put(c, {**decl_for_legacy(), "software": {"name": "x", "version": "2"}})
    assert link(st)["routing_version"] == 0 and st.routing_history == []


def test_a_same_hash_resend_still_retries_a_failed_build(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        with patch.object(link_routing, "build", side_effect=RuntimeError("boom")):
            r = c.put(DECLARATION, headers={**GATEWAY, "X-Datalogger-Credential": CRED},
                      content_type="application/json", data=json.dumps(decl_for_legacy()))
            assert r.status_code >= 500
        assert link(st)["declaration_hash"] and link(st)["routing_version"] == 0
        put(c)                                                    # same declaration, builds now
    assert link(st)["routing_version"] == 1


def test_a_confirmation_produces_a_new_routing_version(monkeypatch):
    st = FakeState()
    declare(st)
    stored_declaration(st)
    with placed(st, monkeypatch) as (c, w):
        r = confirm(c)
        assert r.status_code == 201, r.get_json()
    row = st.declared_sensors[(DL, SENSOR)]
    assert link(st)["routing_version"] == 1
    assert stored(st) == {
        "schema": "nkz-datalogger-routing/1", "version": 1, "removed": [],
        "devices": [{"externalId": row["external_id"], "windowSeconds": 60, "outputs": [
            {"outputUid": f"{SENSOR}-direction", "sensorUid": SENSOR, "key": "windDirection",
             "statistics": {"last": "windDirection"}},
            {"outputUid": f"{SENSOR}-speed", "sensorUid": SENSOR, "key": "windSpeed",
             "statistics": {"mean": "windSpeed", "max": "windSpeedMax"}}]}]}
    assert st.routing_history[0]["created_by"] == "u1"


def test_an_output_change_produces_a_new_routing_version(monkeypatch):
    st = FakeState()
    declare(st)
    stored_declaration(st)
    with placed(st, monkeypatch) as (c, w):
        assert confirm(c).status_code == 201
        r = change(c, {"windowSeconds": None, "outputs": [
            {"outputUid": f"{SENSOR}-speed", "sdmAttribute": "windSpeed", "statistics": ["mean", "max"]}]})
        assert r.status_code == 200, r.get_json()
    assert link(st)["routing_version"] == 2
    device = stored(st)["devices"][0]
    assert device["windowSeconds"] is None
    assert device["outputs"] == [{"outputUid": f"{SENSOR}-speed", "sensorUid": SENSOR, "key": "windSpeed",
                                  "statistics": {"mean": "windSpeed", "max": "windSpeedMax"}}]
    assert stored(st)["removed"] == [f"{SENSOR}-direction"]


def test_a_failed_rebuild_keeps_the_placement_and_the_next_call_runs_it_again(monkeypatch):
    st = FakeState()
    declare(st)
    stored_declaration(st)
    with placed(st, monkeypatch) as (c, w):
        with patch.object(link_routing, "build", side_effect=RuntimeError("boom")):
            r = confirm(c)
        assert r.status_code >= 500 and r.get_json()["step"] == "routing"
        row = st.declared_sensors[(DL, SENSOR)]
        assert row["state"] == "connected" and row["profile_code"] in st.profiles and len(st.devices) == 1
        assert link(st)["routing_version"] == 0
        r2 = change(c, {"windowSeconds": 60, "outputs": confirm_body()["outputs"]})
        assert r2.status_code == 200, r2.get_json()
    assert link(st)["routing_version"] == 1 and len(stored(st)["devices"][0]["outputs"]) == 2


def test_the_resumed_placement_runs_the_rebuild_while_the_placement_lock_is_held(monkeypatch):
    st = FakeState()
    declare(st)
    stored_declaration(st)
    with placed(st, monkeypatch) as (c, w):
        with patch.object(link_confirm_module(), "_connect",
                          side_effect=dataloggers.ApiError(502, "Database error", "db")):
            assert confirm(c).status_code == 502
        assert link(st)["routing_version"] == 0
        held = []
        real = link_routing.build

        def spy(cur, tenant, dl_id, **kw):
            held.append(set(w.locks.held))
            return real(cur, tenant, dl_id, **kw)
        with patch.object(link_routing, "build", spy):
            r = confirm(c)
        assert r.status_code == 200 and r.get_json()["resumed"] is True
        assert held and all(h for h in held)                      # the placement lock was held
        assert w.locks.held == set()                              # and is released afterwards
    assert link(st)["routing_version"] == 1


def test_a_failed_rebuild_answers_before_the_earlier_values_conflict(monkeypatch):
    st = FakeState()
    declare(st)
    stored_declaration(st)
    with placed(st, monkeypatch) as (c, w):
        with patch.object(link_confirm_module(), "_connect",
                          side_effect=dataloggers.ApiError(502, "Database error", "db")):
            assert confirm(c).status_code == 502
        other = confirm_body()
        other["outputs"] = other["outputs"][:1]
        r = confirm(c, payload=other)
        assert r.status_code == 409 and r.get_json()["error"] == "placed_with_earlier_values"
    assert link(st)["routing_version"] == 1                      # the rebuild ran before the 409


def link_confirm_module():
    import link_confirm
    return link_confirm


def test_stop_of_an_assigned_output_is_409_and_writes_nothing(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        put(c)
        routed, version, history = copy.deepcopy(st.routed_outputs), link(st)["routing_version"], len(st.routing_history)
        r = stop(c, TEMP)
        assert r.status_code == 409 and r.get_json() == {"error": "output_is_assigned"}
        assert st.routed_outputs == routed and link(st)["routing_version"] == version
        assert len(st.routing_history) == history
        del st.profiles["p"]["mapping"]["measurements"][0]          # unassigned now: the stop is allowed
        assert stop(c, TEMP).status_code == 204
    assert st.routed_outputs[(DL, TEMP)]["stopped_by"] == "u1" and TEMP in stored(st)["removed"]


def test_activate_twice_changes_nothing_the_second_time(monkeypatch):
    st = world(state="declared_only")
    with env(st, monkeypatch) as (c, w):
        put(c)
        assert activate(c).status_code == 200
        before = (copy.deepcopy(st.links[DL]), len(st.routing_history))
        r = activate(c)
        assert r.status_code == 200 and r.get_json() == {"routingState": "platform", "routingVersion": 1}
    assert link(st)["routing_state"] == "platform" and link(st)["routing_version"] == 1
    assert link(st)["routing_hash"] == before[0]["routing_hash"] and len(st.routing_history) == before[1]


def test_activate_retries_a_rebuild_that_failed_once_after_a_placement(monkeypatch):
    st = FakeState()
    declare(st)
    stored_declaration(st)
    with placed(st, monkeypatch) as (c, w):
        with patch.object(link_routing, "build", side_effect=RuntimeError("boom")):
            assert confirm(c).status_code >= 500
        assert link(st)["routing_version"] == 0
        assert confirm(c).status_code == 409                      # unchanged: the sensor is connected
        r = activate(c)
        assert r.status_code == 200 and r.get_json()["routingVersion"] == 1
    assert [d["externalId"] for d in stored(st)["devices"]] == [st.declared_sensors[(DL, SENSOR)]["external_id"]]


# -- unresolved profiles, the retry, the status fallback -----------------------------

def _nothing_changed(st, snapshot):
    return (link(st)["routing_version"], link(st)["routing_document"], link(st)["routing_hash"],
            len(st.routing_history), st.routed_outputs) == snapshot


def _snapshot(st):
    return (link(st)["routing_version"], copy.deepcopy(link(st)["routing_document"]), link(st)["routing_hash"],
            len(st.routing_history), copy.deepcopy(st.routed_outputs))


def test_an_empty_broker_answer_fails_the_build_and_stores_nothing(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        put(c)
        assert stored(st)["devices"]
        snap = _snapshot(st)
        w.orion.entities.clear()                                # 200 with an empty list
        r = activate(c)
        assert r.status_code == 502 and r.get_json() == {"error": "Device profile unavailable", "step": "routing"}
        assert stop(c, ONE_OUTPUT).status_code == 502
    assert _nothing_changed(st, snap) and stored(st)["removed"] == []


def test_a_broker_answer_missing_one_device_fails_the_build(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        put(c)
        snap = _snapshot(st)
        del w.orion.entities[f"urn:ngsi-ld:Device:{TENANT}:dev-b"]
        r = activate(c)
        assert r.status_code == 502 and r.get_json()["step"] == "routing"
        changed = decl_for_legacy()
        changed["sensors"][0]["name"] = "renamed"
        r2 = c.put(DECLARATION, headers={**GATEWAY, "X-Datalogger-Credential": CRED},
                   content_type="application/json", data=json.dumps(changed))
        assert r2.status_code == 502
    assert _nothing_changed(st, snap)


def test_a_linked_instance_sensor_whose_profile_is_gone_fails_the_build(monkeypatch):
    st = FakeState()
    declare(st)
    stored_declaration(st)
    with placed(st, monkeypatch) as (c, w):
        assert confirm(c).status_code == 201
        snap = _snapshot(st)
        del st.profiles[st.declared_sensors[(DL, SENSOR)]["profile_code"]]
        r = activate(c)
        assert r.status_code == 502 and r.get_json() == {"error": "Device profile unavailable", "step": "routing"}
    assert _nothing_changed(st, snap)


def test_a_sensor_whose_device_link_is_gone_leaves_the_document(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        put(c)
        st.devices[:] = [d for d in st.devices if d["external_id"] != "dev-b"]
        w.orion.entities.clear()
        w.orion.entities[f"urn:ngsi-ld:Device:{TENANT}:dev-a"] = device_entity("dev-a", "p")[1]
        assert activate(c).status_code == 200
    assert [d["externalId"] for d in stored(st)["devices"]] == ["dev-a"]
    assert stored(st)["removed"] == [WATER] and stored(st)["version"] == 2


def test_a_sensor_that_appears_between_the_read_and_the_lock_is_retried(monkeypatch):
    st = world(devices=("dev-a",))
    reads = []
    with env(st, monkeypatch) as (c, w):
        real = dataloggers._orion_devices

        def spy(tenant, urns):
            reads.append(list(urns))
            return real(tenant, urns)
        with patch.object(link_routing, "_unlocked_legacy_urns", lambda t, d: set()), \
                patch.object(dataloggers, "_orion_devices", spy):
            put(c)                                              # the unlocked read saw no legacy Device
    assert reads == [[f"urn:ngsi-ld:Device:{TENANT}:dev-a"]]     # read afresh for the second attempt
    assert [d["externalId"] for d in stored(st)["devices"]] == ["dev-a"]


def test_three_attempts_then_500_and_nothing_stored(monkeypatch):
    st = world()
    calls = []
    with env(st, monkeypatch) as (c, w):
        put(c)
        snap = _snapshot(st)
        with patch.object(link_routing, "device_profile_codes", lambda t, u: calls.append(set(u)) or {}):
            r = activate(c)
    assert r.status_code == 500 and r.get_json() == {"error": "Routing could not be built", "step": "routing"}
    assert len(calls) == 3 and all(calls)                         # fresh codes on every attempt
    assert _nothing_changed(st, snap)


def test_build_never_reads_the_broker_itself(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        put(c)
        with patch.object(dataloggers, "_orion_devices", side_effect=AssertionError("no broker in build")):
            with link_routing.get_db_connection_with_tenant(TENANT) as conn:
                cur = conn.cursor()
                try:
                    link_routing.build(cur, TENANT, DL, device_codes={})
                except link_routing._NeedDeviceCodes as need:
                    assert len(need.urns) == 2
                else:
                    raise AssertionError("expected _NeedDeviceCodes")


def test_status_without_the_broker_answers_200_with_the_flag(monkeypatch, caplog):
    for error in (requests.ConnectionError("http://secret-host:1/x"), requests.Timeout("slow secret-host")):
        st = world()
        with env(st, monkeypatch) as (c, w):
            put(c)
            ok = status(c)
            assert ok["assignedUnavailable"] is False
            with patch.object(dataloggers, "_orion_devices", side_effect=error), \
                    caplog.at_level(logging.WARNING):
                caplog.clear()
                shown = status(c)
        assert shown["assignedUnavailable"] is True
        assert [o["assigned"] for s in shown["sensors"] for o in s["outputs"]] == [None] * 3
        warnings = [r for r in caplog.records if "legacy profiles not read" in r.getMessage()]
        assert len(warnings) == 1 and type(error).__name__ in warnings[0].getMessage()
        assert "secret-host" not in caplog.text


def test_two_outputs_ending_on_one_key_store_nothing(monkeypatch):
    def colliding(cur, tenant, dl_id, **kw):
        outs = GOLDEN["declaration"]["sensors"][0]["outputs"]
        return {"schema": link_wire.ROUTING_SCHEMA, "version": 0, "removed": [], "devices": [
            {"externalId": "dev-a", "windowSeconds": None, "outputs": [
                {"outputUid": outs[0]["outputUid"], "sensorUid": GOLDEN["declaration"]["sensors"][0]["sensorUid"],
                 "key": "same", "statistics": {}},
                {"outputUid": outs[1]["outputUid"], "sensorUid": GOLDEN["declaration"]["sensors"][0]["sensorUid"],
                 "key": "same", "statistics": {}}]}]}

    st = world()
    with env(st, monkeypatch) as (c, w):
        put(c)
        before = (copy.deepcopy(st.links[DL]), len(st.routing_history), copy.deepcopy(st.routed_outputs))
        with patch.object(link_routing, "build", colliding):
            r = stop(c, ANOTHER_OUTPUT)
            assert r.status_code == 500 and r.get_json() == {"error": "Routing self-check failed: dev-a duplicate_key",
                                                             "step": "routing"}
    after = copy.deepcopy(st.links[DL])
    for key in ("routing_version", "routing_document", "routing_hash"):
        assert after[key] == before[0][key]
    assert len(st.routing_history) == before[1]
    assert st.routed_outputs == before[2]


def _stale(st):
    return link(st)["routing_stale"]


def test_a_legacy_window_out_of_range_names_the_device_and_rule(monkeypatch, caplog):
    st = world()
    with env(st, monkeypatch) as (c, w):
        put(c)
        before = (copy.deepcopy(st.links[DL]), len(st.routing_history), copy.deepcopy(st.routed_outputs))
        st.profiles["p"]["mapping"]["windowSeconds"] = 10
        with caplog.at_level(logging.ERROR):
            r = stop(c, ANOTHER_OUTPUT)
    assert r.status_code == 500
    assert r.get_json() == {"error": "Routing self-check failed: dev-a window_out_of_range", "step": "routing"}
    assert "device='dev-a'" in caplog.text and "rule=window_out_of_range" in caplog.text
    after = st.links[DL]
    assert (after["routing_version"], after["routing_hash"]) == (before[0]["routing_version"], before[0]["routing_hash"])
    assert len(st.routing_history) == before[1] and st.routed_outputs == before[2]
    assert after["routing_stale"] is True


def test_two_measurements_sharing_a_key_through_the_real_build_name_the_rule(monkeypatch):
    st = world()
    with env(st, monkeypatch) as (c, w):
        put(c)
        st.profiles["p"]["mapping"]["measurements"][1]["incomingKey"] = "t"   # humidity now also ends on "t"
        r = stop(c, ANOTHER_OUTPUT)
    assert r.status_code == 500
    assert r.get_json() == {"error": "Routing self-check failed: dev-a duplicate_key", "step": "routing"}
    assert link(st)["routing_stale"] is True
