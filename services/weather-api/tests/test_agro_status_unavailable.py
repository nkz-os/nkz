"""agro-status tells weather that could not be read from weather that does not exist, and never calls either 0 mm."""

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import psycopg2
import pytest
import requests

_SVC_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
_SERVICES_DIR = os.path.normpath(os.path.join(_SVC_DIR, ".."))
for _p in (_SVC_DIR, _SERVICES_DIR, os.path.join(_SERVICES_DIR, "common")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from app.routers import parcels  # noqa: E402

NOW = datetime.now(timezone.utc)
PARCEL = {"id": "urn:ngsi-ld:AgriParcel:p1",
          "location": {"type": "GeoProperty", "value": {"type": "Point", "coordinates": [-1.6, 42.8]}}}
OBSERVED = {"id": "urn:ngsi-ld:WeatherObserved:w1", "airTemperature": {"type": "Property", "value": 15.0}}
FAIL = psycopg2.errors.QueryCanceled("slow")


@pytest.fixture
def ask(monkeypatch):
    """Answer of the route for what each read gives; an exception is raised instead of returned."""
    def give(value):
        if isinstance(value, Exception):
            raise value
        return value

    def run(latest=None, days=None, connect=None, broker=(200, []), raster=None, sensors=None, soil=(200, [])):
        seen = {"saved": [], "cached": []}

        def get(url, params=None, **_):
            if "/entities/" in url:
                return MagicMock(status_code=200, json=lambda: PARCEL)
            if "type" in (params or {}):
                status, body = give(soil)
            else:
                status, body = give(broker)
            return MagicMock(status_code=status, json=lambda: body)

        def connection(tenant, limit_ms):
            seen["limit_ms"] = limit_ms
            give(connect)
            return MagicMock()

        cache = MagicMock()
        cache.get.return_value = None
        cache.set.side_effect = lambda *a: seen["cached"].append(a)
        monkeypatch.setattr(parcels, "get_agro_status_cache", lambda: cache)
        monkeypatch.setattr(parcels.requests, "get", get)
        monkeypatch.setattr(parcels, "_orion_headers", lambda t: {})
        monkeypatch.setattr(parcels, "_orion_query_headers", lambda t: {})
        monkeypatch.setattr(parcels, "_fetch_weather_map_stats", lambda p, t: raster or {})
        monkeypatch.setattr(parcels, "_persist_agro_status_to_orion", lambda *a: seen["saved"].append(a))
        monkeypatch.setattr(parcels, "get_db_connection", connection)
        monkeypatch.setattr(parcels, "_read_nearby_sensors", lambda *a: give(sensors))
        monkeypatch.setattr(parcels, "_read_latest_weather", lambda *a: dict(give(latest) or {}))
        monkeypatch.setattr(parcels, "_read_closed_days", lambda *a: give(days) or [])
        answer = parcels.get_parcel_agro_status("p1", tenant_id="tenant-a")
        return (answer if isinstance(answer, dict) else json.loads(answer.body)), seen

    return run


LATEST = {"observed_at": NOW, "temp_avg": 18.5, "precip_mm": 0.0}
DAYS = [{"observed_at": NOW, "precip_mm": 0.0, "eto_mm": 2.0}] * 3


def _status(body):
    return body["weather_status"], body["closed_days_status"]


def test_everything_read_is_ok_saved_and_cached(ask):
    body, seen = ask(LATEST, DAYS)
    assert _status(body) == ("ok", "ok")
    assert body["weather"]["precipitation"] == 0.0  # measured: a real zero stays
    assert body["weather"]["water_balance"] == -6.0
    assert len(seen["saved"]) == len(seen["cached"]) == 1
    assert seen["limit_ms"] == parcels.AGRO_STATEMENT_TIMEOUT_MS == 3000


@pytest.mark.parametrize("reads", [
    {"latest": FAIL}, {"connect": psycopg2.OperationalError("down")},
    {"broker": (500, {})}, {"broker": requests.exceptions.ReadTimeout("x")}])
def test_weather_that_could_not_be_read_is_unavailable(ask, reads):
    body, seen = ask(**reads)
    assert body["weather_status"] == "unavailable"
    assert body["weather"]["precipitation"] is None and body["weather"]["precipitation_3d"] is None
    assert set(body["semaphores"].values()) == {"unknown"}
    assert "could not be read" in body["no_data_reason"]
    assert seen["saved"] == seen["cached"] == []


def test_weather_that_does_not_exist_is_no_data_and_not_zero(ask):
    body, _ = ask()
    assert _status(body) == ("no_data", "no_data")
    assert body["weather"]["precipitation"] is None and body["weather"]["precipitation_3d"] is None
    assert "not been ingested" in body["no_data_reason"]


def test_closed_days_that_could_not_be_read_keep_the_reading_but_not_the_result(ask):
    body, seen = ask(LATEST, FAIL)
    assert _status(body) == ("ok", "unavailable")
    assert body["weather"]["temperature"] == 18.5
    assert body["weather"]["water_balance"] is None and body["semaphores"]["irrigation"] == "unknown"
    assert body["metrics"]["irrigation_reason"] is None  # the status says it, not the reason
    assert seen["saved"] == seen["cached"] == []


def test_the_reading_of_the_broker_replaces_the_one_of_the_database(ask):
    body, seen = ask(FAIL, broker=(200, [OBSERVED]))
    assert _status(body) == ("ok", "unavailable")
    assert body["weather"]["temperature"] == 15.0
    assert body["weather"]["precipitation"] is None
    assert seen["saved"] == seen["cached"] == []


def test_the_raster_does_not_hide_a_failed_read(ask):
    body, seen = ask(FAIL, raster={"temp_avg": 12.0})
    assert body["weather_status"] == "unavailable"
    assert body["weather"]["temperature"] == 12.0 and body["weather"]["precipitation"] is None
    assert (body["semaphores"]["spraying"], body["metrics"]["spraying_reason"]) == ("unknown", None)
    assert seen["saved"] == seen["cached"] == []


def test_a_reading_without_rain_is_not_zero(ask):
    body, seen = ask({**LATEST, "precip_mm": None}, DAYS)
    assert body["weather"]["precipitation"] is None
    assert len(seen["cached"]) == 1


@pytest.mark.parametrize("reads", [
    {"sensors": FAIL}, {"soil": (503, {})}, {"soil": requests.exceptions.ReadTimeout("x")}])
def test_sensors_or_soil_that_could_not_be_read_are_answered_but_not_kept(ask, reads):
    body, seen = ask(LATEST, DAYS, **reads)
    assert _status(body) == ("ok", "ok") and body["weather"]["temperature"] == 18.5
    assert seen["saved"] == seen["cached"] == []


def test_an_old_reading_of_the_broker_does_not_allow_spraying(ask):
    def observed(hours):
        at = (NOW - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
        values = {"airTemperature": 20.0, "relativeHumidity": 60.0, "windSpeed": 2.0, "precipitation": 0.0}
        return {"id": "urn:ngsi-ld:WeatherObserved:w1", "dateObserved": {"value": {"@type": "DateTime", "@value": at}},
                **{k: {"type": "Property", "value": v} for k, v in values.items()}}

    fresh, _ = ask(broker=(200, [observed(1)]))
    old, _ = ask(broker=(200, [observed(5)]))
    assert fresh["semaphores"]["spraying"] == "optimal"
    assert (old["semaphores"]["spraying"], old["metrics"]["spraying_reason"]) == ("unknown", "old_reading")
