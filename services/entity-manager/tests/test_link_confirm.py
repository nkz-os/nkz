"""Placing a declared sensor: its Device through the wizard's registration path, with an instance profile."""
import copy
import inspect
import json
import re
from contextlib import contextmanager
from unittest.mock import patch

import psycopg2
import pytest

from tests.telemetry_fakes import PARCEL, TENANT, FakeState, fake_db, seed_datalogger  # isort: skip
from tests.test_link_pairing import DL, app_client, linked  # isort: skip

import blueprints.sensors as sensors
import dataloggers
import link_confirm
import link_proposals
import observation_catalogue
import writer_move_lock

AUTH = {"Authorization": "Bearer test-token"}
BASE = f"/api/sensors/dataloggers/{DL}/link/sensors"
STATUS = f"/api/sensors/dataloggers/{DL}/link"
CATALOGUE = {
    "airTemperature": {"unit": "°C", "temporal_semantics": "instant"},
    "relativeHumidity": {"unit": "%", "temporal_semantics": "instant"},
}
SPEED, DIRECTION, TEMP = "out-speed", "out-direction", "out-temp"
SENSOR = "sensor-uid-1"
SENSOR_2 = "sensor-uid-2"


def declare(st, sensor_uid=SENSOR, name="Wind probe", outputs=None, state="pending", routing="platform",
            maker=None):
    """A paired logger with one declared sensor (rows as `save_declaration` leaves them)."""
    if DL not in st.dataloggers:
        seed_datalogger(st, dl_id=DL)
    st.links[DL] = dict(datalogger_id=DL, tenant_id=TENANT, routing_state=routing,
                        mqtt_password_reissue_required=False)
    st.declared_sensors[(DL, sensor_uid)] = dict(
        datalogger_id=DL, tenant_id=TENANT, sensor_uid=sensor_uid, name=name, description=None,
        active=True, read_only=False, poll_seconds=60, maker=maker, legacy_external_id=None,
        declared=True, first_seen_at=None, last_seen_at=None, resumed_at=None, state=state,
        external_id=None, device_urn=None, profile_code=None, device_update_pending=False)
    for uid, out_name, unit, dup in outputs if outputs is not None else (
            (f"{sensor_uid}-speed", "windSpeed", "m/s", False),
            (f"{sensor_uid}-direction", "windDirection", "deg", False)):
        st.declared_outputs[(DL, sensor_uid, uid)] = dict(
            datalogger_id=DL, tenant_id=TENANT, sensor_uid=sensor_uid, output_uid=uid, name=out_name,
            unit=unit, value_type="Number", legacy_key=None, declared=True, duplicate_name=dup,
            first_seen_at=None, last_seen_at=None)


def body(sensor_uid=SENSOR, **over):
    out = {"name": "Wind probe", "location": {"lat": 42.0, "lon": -2.0}, "controlledAsset": [PARCEL],
           "windowSeconds": 60, "observationContext": {"medium": "ambientAir"},
           "outputs": [{"outputUid": f"{sensor_uid}-speed", "sdmAttribute": "windSpeed",
                        "statistics": ["mean", "max"]},
                       {"outputUid": f"{sensor_uid}-direction", "sdmAttribute": "windDirection",
                        "statistics": ["last"]}]}
    out.update(over)
    return out


class LockBoard:
    """The placement advisory locks of the fake database: a held key refuses every other session."""

    def __init__(self):
        self.held = set()
        self.fail_connect = False
        self.fail_query = False
        self.queries = []

    def key(self, sensor_uid=SENSOR):
        return (link_confirm.LOCK_CLASS, f"{TENANT}:{DL}:{sensor_uid}")

    def connect(self):
        if self.fail_connect:
            raise writer_move_lock.LockUnavailable("cannot connect (OperationalError)")
        return _LockConn(self)


class _LockConn:
    closed = False

    def __init__(self, board):
        self.board, self.keys, self._row = board, [], None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def cursor(self):
        return self

    def execute(self, sql, params):
        assert "pg_try_advisory_lock(" in sql  # non-blocking, exclusive
        self.board.queries.append((sql, params))
        if self.board.fail_query:
            raise psycopg2.OperationalError("boom")
        got = tuple(params) not in self.board.held
        if got:
            self.board.held.add(tuple(params))
            self.keys.append(tuple(params))
        self._row = (got,)

    def fetchone(self):
        return self._row

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        self.board.held.difference_update(self.keys)
        self.closed = True


@contextmanager
def placed(st, monkeypatch, roles=("TenantAdmin",)):
    """`linked` plus the confirm module on the same fake database; yields a client and the wired doubles."""
    board = LockBoard()
    with linked(st, monkeypatch) as doubles, \
            patch.object(link_confirm, "get_db_connection_with_tenant", fake_db(st)), \
            patch.object(link_confirm, "_connect_lock", board.connect), \
            patch.object(observation_catalogue, "get_property", lambda t, n: CATALOGUE.get(n)), \
            patch.object(sensors, "_get_user_roles", return_value=list(roles)):
        link_proposals.reset_cache()
        doubles.locks = board
        yield app_client(roles=roles), doubles
    link_proposals.reset_cache()


def confirm(c, sensor_uid=SENSOR, payload=None):
    return c.post(f"{BASE}/{sensor_uid}/confirm", headers=AUTH, content_type="application/json",
                  data=json.dumps(body(sensor_uid) if payload is None else payload))


def change(c, payload, sensor_uid=SENSOR):
    return c.put(f"{BASE}/{sensor_uid}/outputs", headers=AUTH, content_type="application/json",
                 data=json.dumps(payload))


def instance_profiles(st):
    return {c: p for c, p in st.profiles.items() if p.get("instance_device_urn")}


def test_register_core_extraction_keeps_behaviour():
    # The wizard's own suites (test_register_sensor_reconnect, test_dataloggers) run unchanged against
    # the route; here only the shared entry point the placement uses.
    assert list(inspect.signature(sensors._register_core).parameters) == ["tenant", "data"]


def test_confirm_creates_profile_device_and_history(monkeypatch):
    st = FakeState()
    declare(st, maker={"manufacturer": "Acme", "brand": None, "model": "W-1"})
    with placed(st, monkeypatch) as (c, w):
        r = confirm(c)
        assert r.status_code == 201, r.get_json()
        got = r.get_json()
        status = c.get(STATUS, headers=AUTH).get_json()
    urn = got["entity_id"]
    assert urn == f"urn:ngsi-ld:Device:{TENANT}:{got['externalId']}"
    (code, profile), = instance_profiles(st).items()
    assert code == f"inst-{got['externalId']}" and profile["instance_device_urn"] == urn
    assert profile["tenant_id"] == TENANT and profile["sdm_entity_type"] == "Device"
    mapping = profile["mapping"]
    assert [m["sdmAttribute"] for m in mapping["measurements"]] == ["windSpeed", "windDirection"]
    assert mapping["measurements"][0]["statistics"] == ["mean", "max"]
    assert mapping["measurements"][0]["unit"] == "m/s" and mapping["windowSeconds"] == 60
    assert profile["metadata"] == {"linkOutputs": {f"{SENSOR}-speed": "windSpeed",
                                                   f"{SENSOR}-direction": "windDirection"}}
    assert (profile["manufacturer_name"], profile["brand_name"], profile["model_name"]) == ("Acme", None, "W-1")
    assert urn in w.orion.entities and w.orion.entities[urn]["refDeviceModel"]["object"].endswith(f":{code}")
    assert len(w.orion.device_models) == 1
    assert [e for e in st.log if e[:2] == ("iota", "provision")] == [("iota", "provision", got["externalId"])]
    assert [d["device_urn"] for d in st.devices] == [urn]
    assert st.profile_history == [dict(tenant_id=TENANT, code=code, mapping=mapping, changed_by="u1")]
    row = st.declared_sensors[(DL, SENSOR)]
    assert (row["state"], row["external_id"], row["device_urn"], row["profile_code"]) == (
        "connected", got["externalId"], urn, code)
    outputs = {o["outputUid"]: o["assigned"] for o in status["sensors"][0]["outputs"]}
    assert outputs[f"{SENSOR}-speed"] == {"sdmAttribute": "windSpeed", "statistics": ["mean", "max"]}
    assert outputs[f"{SENSOR}-direction"] == {"sdmAttribute": "windDirection", "statistics": ["last"]}


def test_confirm_says_when_the_sensors_row_is_pending(monkeypatch):
    """The placement goes through `_register_core`; its pending sensors row is said here too."""
    st = FakeState()
    declare(st)
    st.fail["sensor_row_zero"] = True
    with placed(st, monkeypatch) as (c, w):
        r = confirm(c)
    assert r.status_code == 201, r.get_json()
    assert r.get_json()["sensor_row_pending"] is True


def test_with_the_gate_open_a_placed_sensor_is_born_on_iota_with_its_instance_profile(monkeypatch):
    # The datalogger link places sensors through `_register_core`: born on iota in the shape in force,
    # the agent holding the DeviceMeasurement mappings of the instance profile (window statistics).
    monkeypatch.setattr(dataloggers, "IOTA_WRITER_ENABLED", True)
    monkeypatch.setenv("DEVICE_MEASUREMENT_SDM_SHAPE_ENABLED", "true")
    st = FakeState()
    declare(st)
    with placed(st, monkeypatch) as (c, w):
        r = confirm(c)
        assert r.status_code == 201, r.get_json()
        got = r.get_json()
        urn, ext = got["entity_id"], got["externalId"]
        (code, profile), = instance_profiles(st).items()
        expected = dataloggers.iota_attributes_for(TENANT, urn, ext, code,
                                                   profile["mapping"]["measurements"])
    (row,) = st.devices
    assert (row["dm_writer"], row["dm_shape"]) == ("iota", "sdm")
    ((device_id, attrs),) = [(d, a) for d, a in st.iota_attrs if d == ext]
    assert attrs == expected
    dm_entities = {a["entity_name"] for a in attrs if a.get("entity_type") == "DeviceMeasurement"}
    assert len(dm_entities) >= 3  # windSpeed mean and max, windDirection last


@pytest.mark.parametrize("name", ["Wind probe", "", "   ", "ñandú — caseta", "gw-station", "GW", "x" * 200,
                                  "A/B+C#D", "---"])
def test_confirm_generates_external_id_within_rule(name):
    made = link_confirm.new_external_id(name)
    assert re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", made) and not made.startswith("gw-")
    assert re.fullmatch(r"[a-z0-9-]+", made) and len(made) <= 55
    assert len(f"inst-{made}") <= 64
    assert link_confirm.new_external_id(name) != made  # the random part differs


def test_confirm_external_id_of_the_route_follows_the_rule(monkeypatch):
    st = FakeState()
    declare(st, name="Caseta nº 3 (norte)")
    with placed(st, monkeypatch) as (c, w):
        r = confirm(c, payload=body(name="Caseta nº 3 (norte)"))
    assert r.status_code == 201, r.get_json()
    ext = r.get_json()["externalId"]
    assert re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", ext) and not ext.startswith("gw-")
    assert ext.startswith("caseta-no-3-norte-")


def test_confirm_needs_installer_and_platform_state(monkeypatch):
    st = FakeState()
    declare(st)
    with placed(st, monkeypatch, roles=("Farmer",)) as (c, w):
        assert confirm(c).status_code == 403
        assert change(c, body()).status_code == 403
    assert st.profiles == {} and w.orion.entities == {} and st.declared_sensors[(DL, SENSOR)]["state"] == "pending"

    st = FakeState()
    declare(st, routing="declared_only")
    with placed(st, monkeypatch) as (c, w):
        r = confirm(c)
        assert r.status_code == 409 and r.get_json() == {"error": "link_not_active"}
        assert change(c, body()).status_code == 409
    assert st.profiles == {} and w.orion.entities == {}
    row = st.declared_sensors[(DL, SENSOR)]
    assert row["state"] == "pending" and row["external_id"] is None


def test_confirm_of_another_tenants_logger_or_unknown_sensor_is_404(monkeypatch):
    st = FakeState()
    declare(st)
    st.dataloggers[DL]["tenant_id"] = "tenant-b"
    with placed(st, monkeypatch) as (c, w):
        assert confirm(c).status_code == 404
    st = FakeState()
    declare(st)
    with placed(st, monkeypatch) as (c, w):
        assert confirm(c, "nope").status_code == 404
        assert c.post(f"/api/sensors/dataloggers/not-a-uuid/link/sensors/{SENSOR}/confirm", headers=AUTH,
                      content_type="application/json", data=json.dumps(body())).status_code == 404
    assert st.profiles == {}


def _first_output(**over):
    out = body()["outputs"]
    out[0].update(over)
    return out


@pytest.mark.parametrize("case,declared,outputs,problem,uid", [
    ("unit_mismatch", [("o1", "temp", "m/s", False)],
     [{"outputUid": "o1", "sdmAttribute": "airTemperature", "statistics": ["mean"]}], "unit_mismatch", "o1"),
    ("duplicate_name", [("o1", "windSpeed", "m/s", True)],
     [{"outputUid": "o1", "sdmAttribute": "windSpeed", "statistics": ["mean"]}], "duplicate_name", "o1"),
    ("undeclared", [("o1", "windSpeed", "m/s", False)],
     [{"outputUid": "ghost", "sdmAttribute": "windSpeed", "statistics": ["mean"]}], "undeclared", "ghost"),
    ("unit_unknown", [("o1", "windSpeed", "furlongs", False)],
     [{"outputUid": "o1", "sdmAttribute": "windSpeed", "statistics": ["mean"]}], "unit_unknown", "o1"),
    ("no_parameter", [("o1", "windSpeed", "m/s", False)],
     [{"outputUid": "o1", "sdmAttribute": "notAPlatformTerm", "statistics": ["mean"]}], "no_parameter", "o1"),
    ("duplicate_parameter", [("o1", "a", "m/s", False), ("o2", "b", "m/s", False)],
     [{"outputUid": "o1", "sdmAttribute": "windSpeed", "statistics": ["mean"]},
      {"outputUid": "o2", "sdmAttribute": "windSpeed", "statistics": ["mean"]}], "duplicate_parameter", "o2"),
    ("statistics", [("o1", "windSpeed", "m/s", False)],
     [{"outputUid": "o1", "sdmAttribute": "windSpeed", "statistics": ["median"]}], "statistics_invalid", "o1"),
    # min/max/stddev alone would publish neither the parameter itself nor anything the context knows
    ("extras_without_base", [("o1", "windSpeed", "m/s", False)],
     [{"outputUid": "o1", "sdmAttribute": "windSpeed", "statistics": ["min", "max", "stddev"]}],
     "statistics_invalid", "o1"),
    ("no_statistics", [("o1", "windSpeed", "m/s", False)],
     [{"outputUid": "o1", "sdmAttribute": "windSpeed", "statistics": []}], "statistics_invalid", "o1"),
    ("repeated_output", [("o1", "windSpeed", "m/s", False)],
     [{"outputUid": "o1", "sdmAttribute": "windSpeed", "statistics": ["mean"]},
      {"outputUid": "o1", "sdmAttribute": "windDirection", "statistics": ["last"]}], "duplicate_output", "o1"),
])
def test_confirm_refuses_unit_mismatch_duplicate_name_and_undeclared(monkeypatch, case, declared, outputs,
                                                                      problem, uid):
    st = FakeState()
    declare(st, outputs=declared)
    with placed(st, monkeypatch) as (c, w):
        r = confirm(c, payload=body(outputs=outputs))
    assert r.status_code == 422, r.get_json()
    assert r.get_json() == {"error": "output_invalid", "outputUid": uid, "problem": problem}
    assert st.profiles == {} and st.profile_history == [] and st.devices == []
    assert w.orion.entities == {} and w.orion.device_models == {}
    row = st.declared_sensors[(DL, SENSOR)]
    assert (row["state"], row["external_id"], row["profile_code"]) == ("pending", None, None)


def test_confirm_refuses_an_undeclared_output_of_a_sensor_that_left(monkeypatch):
    st = FakeState()
    declare(st)
    st.declared_outputs[(DL, SENSOR, f"{SENSOR}-speed")]["declared"] = False
    with placed(st, monkeypatch) as (c, w):
        r = confirm(c)
    assert r.status_code == 422 and r.get_json()["problem"] == "undeclared"


@pytest.mark.parametrize("payload", [
    body(name=""), body(location={"lat": 99, "lon": 0}), body(location=None), body(controlledAsset=[]),
    body(controlledAsset=["urn:ngsi-ld:Device:x"]), body(outputs=[]), body(outputs="x"),
    body(windowSeconds=7), body(windowSeconds="60"),
    body(outputs=[{"outputUid": f"{SENSOR}-speed", "sdmAttribute": "windSpeed",
                   "statistics": ["mean", "last"]}]),
], ids=["name", "lat", "no-location", "no-parcel", "not-parcel", "no-outputs", "outputs-type", "window",
        "window-type", "two-base-statistics"])
def test_confirm_with_a_bad_body_is_400_and_writes_nothing(monkeypatch, payload):
    st = FakeState()
    declare(st)
    with placed(st, monkeypatch) as (c, w):
        r = confirm(c, payload=payload)
    assert r.status_code == 400, r.get_json()
    assert st.profiles == {} and w.orion.entities == {}
    row = st.declared_sensors[(DL, SENSOR)]
    assert (row["state"], row["external_id"]) == ("pending", None)


def test_a_sensor_that_is_connected_or_gone_is_not_placed_again(monkeypatch):
    for state, declared in (("connected", True), ("pending", False)):
        st = FakeState()
        declare(st, state=state)
        st.declared_sensors[(DL, SENSOR)]["declared"] = declared
        with placed(st, monkeypatch) as (c, w):
            r = confirm(c)
        assert r.status_code == 409 and r.get_json() == {"error": "sensor_not_placeable"}
        assert st.profiles == {} and w.orion.entities == {}


@pytest.mark.parametrize("agent, status", [(True, 502), (500, 503)])  # refused / the agent's own 5xx
def test_confirm_failure_undoes_and_retry_reuses_ids(monkeypatch, agent, status):
    st = FakeState()
    declare(st)
    st.fail["provision"] = agent
    with placed(st, monkeypatch) as (c, w):
        r = confirm(c)
        assert r.status_code == status and r.get_json()["step"] == "iota_device"
        row = st.declared_sensors[(DL, SENSOR)]
        assert row["state"] == "incomplete" and row["device_urn"] is None
        reserved = (row["external_id"], row["profile_code"])
        assert all(reserved)
        assert instance_profiles(st) == {} and st.devices == []
        assert not [k for k in w.orion.entities if k.startswith("urn:ngsi-ld:Device:")]
        st.fail.clear()
        r2 = confirm(c)
        assert r2.status_code == 201, r2.get_json()
    assert r2.get_json()["externalId"] == reserved[0]
    assert list(instance_profiles(st)) == [reserved[1]]
    assert len(w.orion.device_models) == 1 and len(st.devices) == 1
    row = st.declared_sensors[(DL, SENSOR)]
    assert (row["state"], row["external_id"], row["profile_code"]) == ("connected", *reserved)


def test_confirm_resumes_after_the_last_step_failed(monkeypatch):
    st = FakeState()
    declare(st)
    with placed(st, monkeypatch) as (c, w):
        with patch.object(link_confirm, "_connect",
                          side_effect=dataloggers.ApiError(502, "Database error", "db")):
            r = confirm(c)
        assert r.status_code == 502
        row = st.declared_sensors[(DL, SENSOR)]
        assert row["state"] == "incomplete" and len(st.devices) == 1 and len(instance_profiles(st)) == 1
        before = dict(st.profiles)
        history = list(st.profile_history)
        r2 = confirm(c)
    assert r2.status_code == 200, r2.get_json()
    assert r2.get_json() == {"entity_id": f"urn:ngsi-ld:Device:{TENANT}:{row['external_id']}",
                             "externalId": row["external_id"], "resumed": True}
    assert [e for e in st.log if e[:2] == ("iota", "provision")] == [("iota", "provision", row["external_id"])]
    assert st.profiles == before and st.profile_history == history and len(st.devices) == 1
    assert st.declared_sensors[(DL, SENSOR)]["state"] == "connected"


def test_drop_profile_keeps_the_profile_of_a_linked_device_and_removes_an_orphan(monkeypatch):
    st = FakeState()
    declare(st)
    urn = f"urn:ngsi-ld:Device:{TENANT}:ext-a"
    st.profiles["inst-ext-a"] = {"tenant_id": TENANT, "instance_device_urn": urn, "mapping": {}}
    st.profiles["shared"] = {"tenant_id": TENANT, "instance_device_urn": None, "mapping": {}}
    with placed(st, monkeypatch):
        from tests.telemetry_fakes import seed_device
        seed_device(st, DL, "ext-a")
        link_confirm._drop_profile(TENANT, "inst-ext-a", urn)
        assert "inst-ext-a" in st.profiles  # linked: not ours to remove
        st.devices.clear()
        link_confirm._drop_profile(TENANT, "shared", urn)
        assert "shared" in st.profiles  # only an instance profile of that Device is ever deleted
        link_confirm._drop_profile(TENANT, "inst-ext-a", urn)
        assert "inst-ext-a" not in st.profiles


def test_database_failure_while_confirming_is_5xx_and_places_nothing(monkeypatch):
    st = FakeState()
    declare(st)
    with placed(st, monkeypatch) as (c, w):
        with patch.object(link_confirm, "_reserve", side_effect=dataloggers.ApiError(502, "Database error", "db")):
            r = confirm(c)
    assert r.status_code == 502 and st.profiles == {} and w.orion.entities == {}


def _placed_two(st, c):
    assert confirm(c).status_code == 201
    assert confirm(c, SENSOR_2, body(SENSOR_2, name="Second probe")).status_code == 201


def test_change_outputs_updates_only_that_device_and_writes_history(monkeypatch):
    st = FakeState()
    declare(st)
    declare(st, sensor_uid=SENSOR_2, name="Second probe")
    with placed(st, monkeypatch) as (c, w):
        _placed_two(st, c)
        one, two = (st.declared_sensors[(DL, s)] for s in (SENSOR, SENSOR_2))
        for row in (one, two):  # a device is on its profile only once Orion says so
            assert row["state"] == "connected"
        second_before = json.dumps(st.profiles[two["profile_code"]], sort_keys=True, default=str)
        st.log.clear()
        st.iota_attrs.clear()
        r = change(c, {"windowSeconds": None, "outputs": [
            {"outputUid": f"{SENSOR}-speed", "sdmAttribute": "windSpeed", "statistics": ["mean", "max"]}]})
        assert r.status_code == 200, r.get_json()
        status = c.get(STATUS, headers=AUTH).get_json()
    profile = st.profiles[one["profile_code"]]
    assert [m["sdmAttribute"] for m in profile["mapping"]["measurements"]] == ["windSpeed"]
    assert profile["mapping"]["measurements"][0]["statistics"] == ["mean", "max"]
    assert "windowSeconds" not in profile["mapping"]
    assert profile["metadata"] == {"linkOutputs": {f"{SENSOR}-speed": "windSpeed"}}
    assert profile["instance_device_urn"] == one["device_urn"]
    assert json.dumps(st.profiles[two["profile_code"]], sort_keys=True, default=str) == second_before
    updated = {e[2] for e in st.log if e[:2] == ("iota", "update")}
    assert updated == {one["external_id"]}
    assert {d for d, _ in st.iota_attrs} == {one["external_id"]}
    history = [h for h in st.profile_history if h["code"] == one["profile_code"]]
    assert len(history) == 2 and history[-1]["changed_by"] == "u1"
    assert history[-1]["mapping"] == profile["mapping"]
    assert len([h for h in st.profile_history if h["code"] == two["profile_code"]]) == 1
    first = next(s for s in status["sensors"] if s["sensorUid"] == SENSOR)
    by_uid = {o["outputUid"]: o["assigned"] for o in first["outputs"]}
    assert by_uid == {f"{SENSOR}-speed": {"sdmAttribute": "windSpeed", "statistics": ["mean", "max"]},
                      f"{SENSOR}-direction": None}


def test_change_outputs_needs_a_placed_sensor_and_valid_outputs(monkeypatch):
    st = FakeState()
    declare(st)
    with placed(st, monkeypatch) as (c, w):
        r = change(c, body())
        assert r.status_code == 409 and r.get_json() == {"error": "sensor_not_connected"}
        assert confirm(c).status_code == 201
        before = json.dumps(st.profiles, sort_keys=True, default=str)
        history = list(st.profile_history)
        bad = change(c, {"outputs": [{"outputUid": f"{SENSOR}-speed", "sdmAttribute": "nope",
                                      "statistics": ["mean"]}]})
        assert bad.status_code == 422 and bad.get_json()["problem"] == "no_parameter"
    assert json.dumps(st.profiles, sort_keys=True, default=str) == before and st.profile_history == history


def test_change_outputs_reports_a_device_that_could_not_be_updated(monkeypatch):
    st = FakeState()
    declare(st)
    with placed(st, monkeypatch) as (c, w):
        assert confirm(c).status_code == 201
        st.fail["iota_update"] = True
        r = change(c, {"outputs": [{"outputUid": f"{SENSOR}-speed", "sdmAttribute": "windSpeed",
                                    "statistics": ["mean", "max"]}]})
    assert r.status_code == 502 and r.get_json()["step"] == "device_update"


# -- exclusive placement and resumed placements -------------------------------------------

def untouched(st, w, row_before):
    assert st.profiles == {} and st.profile_history == [] and st.devices == []
    assert w.orion.entities == {} and w.orion.device_models == {} and w.orion.attr_posts == []
    assert not [e for e in st.log if e[0] in ("orion", "iota", "dynsec", "bridge")]
    assert st.declared_sensors[(DL, SENSOR)] == row_before


def test_confirm_while_another_holder_places_the_sensor_is_409_and_writes_nothing(monkeypatch):
    st = FakeState()
    declare(st)
    before = dict(st.declared_sensors[(DL, SENSOR)])
    with placed(st, monkeypatch) as (c, w):
        w.locks.held.add(w.locks.key())
        r = confirm(c)
    assert r.status_code == 409 and r.get_json() == {"error": "placement_in_progress"}
    untouched(st, w, before)
    assert w.locks.held == {w.locks.key()}  # the other holder's lock was not touched


def test_the_lock_is_per_sensor(monkeypatch):
    st = FakeState()
    declare(st)
    declare(st, sensor_uid=SENSOR_2, name="Second probe")
    with placed(st, monkeypatch) as (c, w):
        w.locks.held.add(w.locks.key(SENSOR_2))
        assert confirm(c).status_code == 201
        assert confirm(c, SENSOR_2, body(SENSOR_2)).status_code == 409


def test_change_outputs_while_another_holder_places_the_sensor_is_409_and_writes_nothing(monkeypatch):
    st = FakeState()
    declare(st)
    with placed(st, monkeypatch) as (c, w):
        assert confirm(c).status_code == 201
        profiles = json.dumps(st.profiles, sort_keys=True, default=str)
        history, log = list(st.profile_history), list(st.log)
        w.locks.held.add(w.locks.key())
        r = change(c, {"outputs": [{"outputUid": f"{SENSOR}-speed", "sdmAttribute": "windSpeed",
                                    "statistics": ["mean", "max"]}]})
    assert r.status_code == 409 and r.get_json() == {"error": "placement_in_progress"}
    assert json.dumps(st.profiles, sort_keys=True, default=str) == profiles
    assert st.profile_history == history and st.log == log


@pytest.mark.parametrize("agent, status", [(True, 502), (500, 503)])  # refused / the agent's own 5xx
def test_the_lock_is_released_after_success_registration_failure_and_validation_error(monkeypatch, agent, status):
    st = FakeState()
    declare(st)
    with placed(st, monkeypatch) as (c, w):
        bad = confirm(c, payload=body(name=""))
        assert bad.status_code == 400 and w.locks.held == set()
        st.fail["provision"] = agent
        assert confirm(c).status_code == status and w.locks.held == set()
        st.fail.clear()
        assert confirm(c).status_code == 201 and w.locks.held == set()
        assert change(c, {"outputs": [{"outputUid": f"{SENSOR}-speed", "sdmAttribute": "windSpeed",
                                       "statistics": ["mean", "max"]}]}).status_code == 200
        assert w.locks.held == set()
        assert change(c, {"outputs": []}).status_code == 400 and w.locks.held == set()
    assert len(w.locks.queries) == 5  # one per call


def test_a_lock_query_that_fails_is_502_and_writes_nothing(monkeypatch):
    for mode in ("fail_query", "fail_connect"):
        st = FakeState()
        declare(st)
        before = dict(st.declared_sensors[(DL, SENSOR)])
        with placed(st, monkeypatch) as (c, w):
            setattr(w.locks, mode, True)
            r = confirm(c)
            assert r.status_code == 502 and r.get_json() == {"error": "Database error", "step": "db"}
            assert change(c, body()).status_code == 502
        untouched(st, w, before)


def test_confirm_resumed_with_the_same_body_finishes_and_says_so(monkeypatch):
    st = FakeState()
    declare(st)
    with placed(st, monkeypatch) as (c, w):
        with patch.object(link_confirm, "_connect",
                          side_effect=dataloggers.ApiError(502, "Database error", "db")):
            assert confirm(c).status_code == 502
        profiles = json.dumps(st.profiles, sort_keys=True, default=str)
        history = list(st.profile_history)
        r = confirm(c, payload=body(name="Another name", location={"lat": 10.0, "lon": 10.0}))
    row = st.declared_sensors[(DL, SENSOR)]
    assert r.status_code == 200 and r.get_json() == {
        "entity_id": f"urn:ngsi-ld:Device:{TENANT}:{row['external_id']}",
        "externalId": row["external_id"], "resumed": True}
    assert row["state"] == "connected" and len(instance_profiles(st)) == 1
    assert json.dumps(st.profiles, sort_keys=True, default=str) == profiles
    assert st.profile_history == history
    assert len([e for e in st.log if e[:2] == ("iota", "provision")]) == 1


def test_confirm_resumed_with_other_outputs_finishes_and_answers_409(monkeypatch):
    st = FakeState()
    declare(st)
    with placed(st, monkeypatch) as (c, w):
        with patch.object(link_confirm, "_connect",
                          side_effect=dataloggers.ApiError(502, "Database error", "db")):
            assert confirm(c).status_code == 502
        profiles = json.dumps(st.profiles, sort_keys=True, default=str)
        history = list(st.profile_history)
        other = body()
        other["outputs"] = [{"outputUid": f"{SENSOR}-speed", "sdmAttribute": "windSpeed",
                             "statistics": ["mean", "max"]}]
        r = confirm(c, payload=other)
    row = st.declared_sensors[(DL, SENSOR)]
    assert r.status_code == 409 and r.get_json() == {
        "error": "placed_with_earlier_values",
        "entity_id": f"urn:ngsi-ld:Device:{TENANT}:{row['external_id']}",
        "externalId": row["external_id"]}
    assert row["state"] == "connected"
    assert json.dumps(st.profiles, sort_keys=True, default=str) == profiles
    assert st.profile_history == history
    assert len([e for e in st.log if e[:2] == ("iota", "provision")]) == 1


# -- the medium a sensor measures -----------------------------------------------------------

def _device(w):
    (urn,) = [k for k in w.orion.entities if k.startswith("urn:ngsi-ld:Device:")]
    return w.orion.entities[urn]


def test_confirm_saves_the_medium_on_the_device_and_the_status_shows_it(monkeypatch):
    st = FakeState()
    declare(st)
    overrides = {"windDirection": {"observationContext": {"medium": "equipment"}}}
    with placed(st, monkeypatch) as (c, w):
        r = confirm(c, payload=body(observationContext={"medium": "plant", "organ": "stem"},
                                    channelOverrides=overrides))
        assert r.status_code == 201, r.get_json()
        status = c.get(STATUS, headers=AUTH).get_json()
    device = _device(w)
    assert device["observationContext"]["value"] == {"medium": "plant", "organ": "stem"}
    assert device["channelOverrides"]["value"] == overrides
    assert status["sensors"][0]["observation"] == {
        "observationContext": {"medium": "plant", "organ": "stem"}, "channelOverrides": overrides}


@pytest.mark.parametrize("context", [None, {}], ids=["absent", "empty"])
def test_confirm_without_a_medium_is_refused_and_writes_nothing(monkeypatch, context):
    st = FakeState()
    declare(st)
    payload = body()
    del payload["observationContext"]
    if context is not None:
        payload["observationContext"] = context
    with placed(st, monkeypatch) as (c, w):
        row_before = copy.deepcopy(st.declared_sensors[(DL, SENSOR)])
        r = confirm(c, payload=payload)
    assert r.status_code == 422 and r.get_json() == {"error": "medium_required"}
    untouched(st, w, row_before)


@pytest.mark.parametrize("over", [
    {"observationContext": {"medium": "somewhere"}},
    {"observationContext": {"medium": "soil"}},
    {"observationContext": "soil"},
    {"channelOverrides": {"soilMoisture": {"observationContext": {"medium": "water"}}}},
], ids=["unknown", "incomplete", "type", "override-of-an-output-not-published"])
def test_confirm_with_a_bad_medium_is_400_and_writes_nothing(monkeypatch, over):
    st = FakeState()
    declare(st)
    with placed(st, monkeypatch) as (c, w):
        row_before = copy.deepcopy(st.declared_sensors[(DL, SENSOR)])
        r = confirm(c, payload=body(**over))
    assert r.status_code == 400, r.get_json()
    untouched(st, w, row_before)


def test_confirm_ignores_the_other_observation_fields(monkeypatch):
    st = FakeState()
    declare(st)
    with placed(st, monkeypatch) as (c, w):
        r = confirm(c, payload=body(mobility="mobile", observesFeature=PARCEL))
    assert r.status_code == 201, r.get_json()
    assert _device(w)["mobility"]["value"] == "fixed" and "observesFeature" not in _device(w)


def test_confirm_resumed_with_another_medium_answers_409(monkeypatch):
    st = FakeState()
    declare(st)
    with placed(st, monkeypatch) as (c, w):
        with patch.object(link_confirm, "_connect",
                          side_effect=dataloggers.ApiError(502, "Database error", "db")):
            assert confirm(c).status_code == 502
        r = confirm(c, payload=body(observationContext={"medium": "enclosedAir", "enclosure": PARCEL}))
    assert r.status_code == 409 and r.get_json()["error"] == "placed_with_earlier_values"
    assert _device(w)["observationContext"]["value"] == {"medium": "ambientAir"}


def test_status_of_a_sensor_placed_without_a_medium_says_so(monkeypatch):
    st = FakeState()
    declare(st)
    with placed(st, monkeypatch) as (c, w):
        assert c.get(STATUS, headers=AUTH).get_json()["sensors"][0]["observation"] is None
        assert confirm(c).status_code == 201
        for dep in st.deployments.values():
            dep["observationContext"] = {}
        status = c.get(STATUS, headers=AUTH).get_json()
    assert status["sensors"][0]["observation"] == {"observationContext": {}, "channelOverrides": {}}


BAD_WINDOWS = [10, 0, -60, 86401, 70, True]
BAD_WINDOW_IDS = ["ten", "zero", "negative", "over-a-day", "not-a-divisor", "bool"]


@pytest.mark.parametrize("window", BAD_WINDOWS, ids=BAD_WINDOW_IDS)
def test_confirm_applies_the_profile_save_window_rule(monkeypatch, window):
    st = FakeState()
    declare(st)
    with placed(st, monkeypatch) as (c, w):
        row_before = copy.deepcopy(st.declared_sensors[(DL, SENSOR)])
        r = confirm(c, payload=body(windowSeconds=window))
    assert r.status_code == 400, r.get_json()
    assert r.get_json()["error"] == ("windowSeconds must be a whole number of seconds between 60 and 86400 "
                                     "that divides a day")
    untouched(st, w, row_before)


@pytest.mark.parametrize("window", [120, None], ids=["valid", "null"])
def test_confirm_accepts_a_valid_or_null_window(monkeypatch, window):
    st = FakeState()
    declare(st)
    with placed(st, monkeypatch) as (c, w):
        r = confirm(c, payload=body(windowSeconds=window))
    assert r.status_code == 201, r.get_json()
    profile = next(iter(instance_profiles(st).values()))
    assert profile["mapping"].get("windowSeconds") == window


@pytest.mark.parametrize("window", BAD_WINDOWS, ids=BAD_WINDOW_IDS)
def test_change_outputs_applies_the_profile_save_window_rule(monkeypatch, window):
    st = FakeState()
    declare(st)
    outputs = [{"outputUid": f"{SENSOR}-speed", "sdmAttribute": "windSpeed", "statistics": ["mean", "max"]}]
    with placed(st, monkeypatch) as (c, w):
        assert confirm(c).status_code == 201
        before = json.dumps(st.profiles, sort_keys=True, default=str)
        history = list(st.profile_history)
        r = change(c, {"windowSeconds": window, "outputs": outputs})
    assert r.status_code == 400, r.get_json()
    assert json.dumps(st.profiles, sort_keys=True, default=str) == before and st.profile_history == history


@pytest.mark.parametrize("window", [120, None], ids=["valid", "null"])
def test_change_outputs_accepts_a_valid_or_null_window(monkeypatch, window):
    st = FakeState()
    declare(st)
    outputs = [{"outputUid": f"{SENSOR}-speed", "sdmAttribute": "windSpeed", "statistics": ["mean", "max"]}]
    with placed(st, monkeypatch) as (c, w):
        assert confirm(c).status_code == 201
        r = change(c, {"windowSeconds": window, "outputs": outputs})
    assert r.status_code == 200, r.get_json()


def _placement_end(st, w, r):
    """Everything a placement leaves, minus the agent's call log and the clock."""
    orion = copy.deepcopy(w.orion.entities)
    for entity in orion.values():
        if "dateInstalled" in entity:
            entity["dateInstalled"]["value"] = "<now>"
    return {"status": r.status_code, "body": r.get_json(), "agent": st.iota_devices, "orion": orion,
            "device_models": w.orion.device_models, "rows": st.devices, "acl": st.role_topics,
            "links": st.links, "declared": st.declared_sensors, "profiles": st.profiles,
            "rest": [e for e in st.log if e[0] != "iota"]}


def test_a_placement_whose_agent_answer_was_lost_ends_exactly_as_a_clean_one(monkeypatch):
    """PND-851 on the pairing path: the device the agent made is adopted and nothing differs."""
    monkeypatch.setattr(link_confirm.secrets, "token_hex", lambda n: "a1b2c3")  # the same ids in both
    ends, calls = [], []
    for lost in ([], ["after"]):
        st = FakeState()
        declare(st)
        st.iota_strict = True
        st.iota_lost_replies = list(lost)
        with placed(st, monkeypatch) as (c, w):
            r = confirm(c)
            assert r.status_code == 201, r.get_json()
            ends.append(_placement_end(st, w, r))
            calls.append([e[1] for e in st.log if e[0] == "iota" and e[1] in ("provision", "get", "delete")])
    assert calls == [["provision"], ["provision", "get"]]  # clean; lost and adopted (not recreated)
    assert ends[0] == ends[1]
