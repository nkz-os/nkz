"""Satellite scenes (EOSatelliteImagery) are stored whole as history rows (scenes.py).

The row lands at the arrival instant, never at an attribute observedAt, so a scene
rewritten weeks after its acquisition never touches a compressed chunk; it carries
no measurements, skips profiles, calibration and health checks, and a scene without
sensingDate is dropped. Tombstones are stored with their marker.
"""

import asyncio
import copy
import json
import logging
import os
import sys
from datetime import datetime, timedelta, timezone

import asyncpg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_SVC_DIR = os.path.normpath(os.path.join(_TEST_DIR, ".."))
_SERVICES_DIR = os.path.normpath(os.path.join(_SVC_DIR, ".."))
for _p in [_TEST_DIR, _SVC_DIR, _SERVICES_DIR, os.path.join(_SERVICES_DIR, "common")]:
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

from telemetry_worker import notification_handler as nh
from telemetry_worker import scenes
from telemetry_worker.config import Settings
from telemetry_worker.event_sink import PostgreSQLSink
from telemetry_worker.inbox import observed_at_for
from test_event_sink_compressed import COMPRESSED_MSG, _Pool
from test_process_entities import RecordingProfileService, Sink, _dedup, _dm

TENANT = "tenant-a"
NOW = datetime(2026, 11, 30, 2, 10, tzinfo=timezone.utc)
OLD = NOW - timedelta(days=20)

with open(os.path.join(_TEST_DIR, "fixtures", "eo_satellite_imagery_notification.json")) as f:
    NOTIFICATION = json.load(f)
SCENE = NOTIFICATION["data"][0]


def _scene(**over):
    entity = copy.deepcopy(SCENE)
    entity.update(over)
    return entity


def _with_old_observed_at(entity):
    """An attribute carrying the acquisition instant, as older writers did."""
    entity = copy.deepcopy(entity)
    entity["analytics"]["observedAt"] = OLD.isoformat().replace("+00:00", "Z")
    return entity


class NoBrokerHealth:
    """Fails the test on any broker read or write."""

    def __init__(self):
        self.calls = []

    async def get_health_config(self, target, tenant_id):
        self.calls.append(("get", target))
        return None

    def evaluate_measurement(self, *a, **k):
        return "valid"

    async def update_reliability_status(self, *a, **k):
        self.calls.append(("patch",) + a)


def _wire(sink, dedup=None, health=None):
    profiles = RecordingProfileService()
    nh.init_handler(
        settings=Settings(postgres_url="postgresql://test:test@localhost/test"),
        profile_service=profiles,
        event_sink=sink,
        dedup=dedup,
        health_checker=health,
    )
    return profiles


# --- C1: arrival instant, never a compressed chunk (test 1 of the review) ---------------


class CompressedPastConn:
    """Chunks older than 7 days are compressed; looking them up is a failure here."""

    def __init__(self):
        self.inserted = []
        self.chunk_lookups = 0

    async def fetchval(self, sql, *args):
        assert "telemetry_tenant_cutoffs" in sql, sql
        return None  # no tenant of these tests has a telemetry cutoff

    async def execute(self, sql, *args):
        if "telemetry_events_dlq" in sql:
            return
        observed_at = args[1]
        if observed_at < NOW - timedelta(days=7):
            raise asyncpg.exceptions.FeatureNotSupportedError(COMPRESSED_MSG)
        self.inserted.append(args)

    async def fetch(self, sql, *args):
        if "telemetry_tenant_cutoffs" in sql:
            return []
        self.chunk_lookups += 1
        return []


def _pg_sink(conn):
    sink = PostgreSQLSink(dsn="postgresql://unused")
    sink._pool = _Pool(conn)
    return sink


def test_inbox_orders_a_scene_by_its_arrival_not_its_attribute_instant():
    entity = _with_old_observed_at(_scene())
    assert observed_at_for(entity, NOW, NOW + timedelta(seconds=1)) == NOW
    assert observed_at_for(entity, None, NOW + timedelta(seconds=1)) == NOW + timedelta(seconds=1)
    # Negative control: any other type keeps the attribute instant.
    other = {**entity, "type": "AgriPlantSample"}
    assert observed_at_for(other, NOW, NOW) == OLD


def test_a_rewritten_old_scene_never_reaches_a_compressed_chunk():
    conn = CompressedPastConn()
    _wire(_pg_sink(conn))
    entity = _with_old_observed_at(_scene())
    asyncio.run(nh.process_entities([entity], TENANT, fallback_observed_at=NOW))
    assert len(conn.inserted) == 1 and conn.inserted[0][1] == NOW
    assert conn.chunk_lookups == 0


def test_control_a_sensor_row_with_the_same_instant_does_hit_the_compressed_chunk():
    conn = CompressedPastConn()
    _wire(_pg_sink(conn))
    sample = {
        "id": "urn:ngsi-ld:AgriPlantSample:tenant-a:s1",
        "type": "AgriPlantSample",
        "nitrogen": {"type": "Property", "value": 0.018,
                     "observedAt": OLD.isoformat().replace("+00:00", "Z")},
    }
    asyncio.run(nh.process_entities([sample], TENANT, fallback_observed_at=NOW))
    assert conn.chunk_lookups == 1


# --- C5: the row is the raw entity, without measurements (test 2, unit half) -----------


def test_scene_row_is_raw_entity_without_measurements_keyed_by_target():
    sink = Sink()
    profiles = _wire(sink)
    asyncio.run(nh.process_entities([_scene()], TENANT, fallback_observed_at=NOW))
    (event,) = sink.inserted
    assert event.payload == {"raw": SCENE}
    assert "measurements" not in event.payload
    assert event.entity_type == "EOSatelliteImagery"
    assert event.device_id == "parcel:tenant-a:11111111-2222-3333-4444-555555555555"
    assert event.quality_flag == "valid"
    assert profiles.updates == []  # no delta-filter state for scenes


def test_expanded_type_and_sensing_date_iri_are_scenes_too():
    sdm = "https://smartdatamodels.org/dataModel.SatelliteImagery/"
    entity = _scene(type=sdm + "EOSatelliteImagery")
    entity[sdm + "sensingDate"] = entity.pop("sensingDate")
    sink = Sink()
    _wire(sink)
    asyncio.run(nh.process_entities([entity], TENANT, fallback_observed_at=NOW))
    assert sink.inserted[0].payload == {"raw": entity}


# --- C5: dropped only without sensingDate (test 3) -------------------------------------


def test_scene_without_sensing_date_is_dropped_with_a_log(caplog):
    entity = _scene()
    del entity["sensingDate"]
    sink = Sink()
    _wire(sink)
    with caplog.at_level(logging.WARNING):
        asyncio.run(nh.process_entities([entity], TENANT, fallback_observed_at=NOW))
    assert sink.inserted == []
    assert "scene_without_sensing_date" in caplog.text


def test_control_a_scene_with_sensing_date_and_no_numeric_attribute_is_kept():
    entity = {k: v for k, v in SCENE.items() if k in ("id", "type", "sensingDate")}
    sink = Sink()
    _wire(sink)
    asyncio.run(nh.process_entities([entity], TENANT, fallback_observed_at=NOW))
    assert len(sink.inserted) == 1


# --- C3: a mixed round stores the DM as before and reads nothing for the scene (test 4) --


def test_mixed_round_keeps_the_dm_and_reads_no_broker_for_the_scene():
    sink = Sink()
    health = NoBrokerHealth()
    _wire(sink, health=health)
    asyncio.run(nh.process_entities([_dm(), _scene()], TENANT, fallback_observed_at=NOW))
    by_type = {e.entity_type: e for e in sink.inserted}
    assert set(by_type) == {"DeviceMeasurement", "EOSatelliteImagery"}
    assert by_type["DeviceMeasurement"].payload["measurements"] == {"airTemperature": 21.5}
    # The DM is checked against its Device as before; the scene never reaches the broker.
    assert [c for c in health.calls if c[1] == SCENE["id"]] == []
    assert any(c[0] == "get" for c in health.calls)


# --- C2: dedup over the entity without write timestamps --------------------------------


def test_the_same_scene_rewritten_with_new_timestamps_is_a_duplicate():
    sink = Sink()
    dedup = _dedup()
    _wire(sink, dedup=dedup)
    first = _scene(modifiedAt="2026-11-30T02:10:00Z")
    again = _scene(modifiedAt="2026-11-30T02:11:00Z")
    asyncio.run(nh.process_entities([first], TENANT, fallback_observed_at=NOW))
    asyncio.run(nh.process_entities([again], TENANT, fallback_observed_at=NOW))
    assert len(sink.inserted) == 1


def test_control_a_changed_value_is_not_a_duplicate():
    sink = Sink()
    dedup = _dedup()
    _wire(sink, dedup=dedup)
    changed = _scene()
    changed["analytics"] = copy.deepcopy(SCENE["analytics"])
    changed["analytics"]["value"][1]["value"] = "0.999999"
    asyncio.run(nh.process_entities([_scene()], TENANT, fallback_observed_at=NOW))
    asyncio.run(nh.process_entities([changed], TENANT, fallback_observed_at=NOW))
    assert len(sink.inserted) == 2


# --- Tombstones (test 5, storage half; the reader is tested where it lives) ------------


def _tombstone():
    return {"id": SCENE["id"], "type": "EOSatelliteImagery", "retiredAt": "2026-11-30T09:00:00Z"}


def _queued_tombstone():
    """A tombstone as the internal route queues it (origin mark set)."""
    return {**_tombstone(), scenes.TOMBSTONE_ORIGIN_KEY: True}


def test_a_tombstone_is_stored_with_its_marker_despite_no_sensing_date():
    sink = Sink()
    _wire(sink)
    asyncio.run(nh.process_entities([_queued_tombstone()], TENANT, fallback_observed_at=NOW))
    (event,) = sink.inserted
    assert event.payload == {"raw": _tombstone(), "tombstone": True}


def test_a_notified_scene_with_retired_at_is_a_plain_scene(caplog):
    entity = _scene(retiredAt={"type": "Property", "value": "2026-11-30T09:00:00Z"})
    sink = Sink()
    _wire(sink)
    with caplog.at_level(logging.WARNING):
        asyncio.run(nh.process_entities([entity], TENANT, fallback_observed_at=NOW))
    (event,) = sink.inserted
    assert event.payload == {"raw": entity}
    assert "scene_retired_at_not_a_tombstone" in caplog.text


def test_control_without_the_origin_mark_a_bare_tombstone_is_not_stored():
    sink = Sink()
    _wire(sink)
    asyncio.run(nh.process_entities([_tombstone()], TENANT, fallback_observed_at=NOW))
    assert sink.inserted == []  # no sensingDate, and not a tombstone without the mark


def test_notify_strips_the_origin_mark(monkeypatch):
    monkeypatch.delenv("NOTIFY_REQUIRE_INTERNAL_SECRET", raising=False)
    monkeypatch.setattr(nh, "_inbox", FakeInbox())
    app = FastAPI()
    app.include_router(nh.router)
    r = TestClient(app).post(
        "/notify", json={"data": [_queued_tombstone()]}, headers={"NGSILD-Tenant": TENANT})
    assert r.status_code == 204
    assert nh._inbox.calls[0][1] == [_tombstone()]


class FakeInbox:
    def __init__(self):
        self.calls = []

    async def enqueue(self, tenant_id, entities, notified_at):
        self.calls.append((tenant_id, list(entities), notified_at))
        return len(entities)


@pytest.fixture
def internal_client(monkeypatch):
    monkeypatch.setenv("INTERNAL_SERVICE_SECRET", "s3cret-for-tests")
    monkeypatch.setattr(nh, "_inbox", FakeInbox())
    app = FastAPI()
    app.include_router(nh.router)
    return TestClient(app)


def test_tombstones_enter_the_inbox_through_the_internal_route(internal_client):
    r = internal_client.post(
        "/internal/scene-tombstones",
        json={"tenant_id": TENANT, "entities": [_tombstone()]},
        headers={"X-Internal-Service-Secret": "s3cret-for-tests"},
    )
    assert r.status_code == 204 and r.content == b""
    tenant, entities, notified_at = nh._inbox.calls[0]
    assert tenant == TENANT and entities == [_queued_tombstone()] and notified_at is not None


def test_the_internal_route_refuses_an_id_of_another_tenant(internal_client):
    foreign = {**_tombstone(), "id": SCENE["id"].replace(":tenant-a:", ":tenant-b:", 1)}
    r = internal_client.post(
        "/internal/scene-tombstones",
        json={"tenant_id": TENANT, "entities": [_tombstone(), foreign]},
        headers={"X-Internal-Service-Secret": "s3cret-for-tests"},
    )
    assert r.status_code == 400
    assert nh._inbox.calls == []


def test_the_internal_route_caps_the_entities_per_call(internal_client):
    over = [_tombstone()] * (scenes.MAX_TOMBSTONES_PER_CALL + 1)
    r = internal_client.post(
        "/internal/scene-tombstones", json={"tenant_id": TENANT, "entities": over},
        headers={"X-Internal-Service-Secret": "s3cret-for-tests"},
    )
    assert r.status_code == 413
    assert nh._inbox.calls == []
    at_cap = [_tombstone()] * scenes.MAX_TOMBSTONES_PER_CALL  # control: the cap itself passes
    r = internal_client.post(
        "/internal/scene-tombstones", json={"tenant_id": TENANT, "entities": at_cap},
        headers={"X-Internal-Service-Secret": "s3cret-for-tests"},
    )
    assert r.status_code == 204


@pytest.mark.parametrize("headers", [{}, {"X-Internal-Service-Secret": "wrong"}])
def test_tombstones_without_the_secret_are_refused(internal_client, headers):
    r = internal_client.post(
        "/internal/scene-tombstones",
        json={"tenant_id": TENANT, "entities": [_tombstone()]}, headers=headers,
    )
    assert r.status_code == 401
    assert nh._inbox.calls == []


def test_tombstone_route_refuses_without_a_configured_secret(internal_client, monkeypatch):
    monkeypatch.setenv("INTERNAL_SERVICE_SECRET", "")
    r = internal_client.post(
        "/internal/scene-tombstones",
        json={"tenant_id": TENANT, "entities": [_tombstone()]},
        headers={"X-Internal-Service-Secret": ""},
    )
    assert r.status_code == 503
    assert nh._inbox.calls == []


@pytest.mark.parametrize("entity", [
    {"id": "urn:ngsi-ld:DeviceMeasurement:tenant-a:x", "type": "DeviceMeasurement",
     "retiredAt": "2026-11-30T09:00:00Z"},
    {"id": "urn:ngsi-ld:EOSatelliteImagery:tenant-a:x", "type": "EOSatelliteImagery"},
])
def test_the_internal_route_takes_only_scene_tombstones(internal_client, entity):
    r = internal_client.post(
        "/internal/scene-tombstones",
        json={"tenant_id": TENANT, "entities": [entity]},
        headers={"X-Internal-Service-Secret": "s3cret-for-tests"},
    )
    assert r.status_code == 400
    assert nh._inbox.calls == []


# --- The stored row parses like the broker entity -------------------------------------


def test_a_notified_scene_parses_from_its_row_like_from_the_broker():
    sdk = pytest.importorskip("nkz_platform_sdk")
    if not hasattr(sdk, "parse_eo_entities"):
        pytest.skip("needs nkz-platform-sdk with parse_eo_entities (0.21+)")
    parse_eo_entities = sdk.parse_eo_entities

    stored_text = json.dumps(NOTIFICATION["data"][0])  # as the inbox stores it
    sink = Sink()
    _wire(sink)
    asyncio.run(nh.process_entities([json.loads(stored_text)], TENANT, fallback_observed_at=NOW))
    from_row = parse_eo_entities([sink.inserted[0].payload["raw"]])
    from_broker = parse_eo_entities([SCENE])
    assert from_row and from_row == from_broker


def test_target_of_keeps_zone_paths_and_falls_back_to_the_id():
    zone = "urn:ngsi-ld:EOSatelliteImagery:tenant-a:zone:p-1:run-1:L1:s2-indices:2026-11-12"
    assert scenes.target_of(zone) == "zone:p-1:run-1:L1"
    assert scenes.target_of("urn:ngsi-ld:EOSatelliteImagery:x") == "urn:ngsi-ld:EOSatelliteImagery:x"
