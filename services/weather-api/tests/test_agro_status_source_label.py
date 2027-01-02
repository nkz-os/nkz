"""The source of an agronomic status is a sensor only when a value of it was used."""

import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

_SVC_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
_SERVICES_DIR = os.path.normpath(os.path.join(_SVC_DIR, ".."))
for _p in (_SVC_DIR, _SERVICES_DIR, os.path.join(_SERVICES_DIR, "common")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from app.routers.parcels import _cross_validate_sensors  # noqa: E402
from app.services.agro_status import calculate_agro_status  # noqa: E402


def _sensor(name, payload, age=timedelta(0)):
    return {
        "external_id": name, "name": name, "distance_m": 10.0, "payload": payload,
        "observed_at": (datetime.now(timezone.utc) - age).isoformat(),
    }


def _status(sensor):
    weather = {
        "observed_at": datetime.now(timezone.utc), "temp_avg": 20.0, "humidity_avg": 60.0,
        "wind_speed_ms": 2.0, "precip_mm": 0.0, "rain_forecast_mm": 0.0, "pressure_hpa": 1013.0,
    }
    return calculate_agro_status(42.8, -1.6, {}, weather, sensor_data=sensor)


NESTED = {"measurements": {"windSpeed": 7.0}, "raw": {}}


@pytest.mark.parametrize("sensor", [
    _sensor("a", NESTED),
    _cross_validate_sensors([_sensor("a", NESTED), _sensor("b", {"measurements": {"airTemperature": 9.0}})]),
    _sensor("a", {"wind_speed": 7.0}, age=timedelta(days=30)),
    _sensor("a", {"temperature": 900.0}),
], ids=["names it does not read", "two without a value it reads", "old reading", "impossible value"])
def test_a_sensor_that_gave_nothing_is_not_the_source(sensor):
    out = _status(sensor)
    assert set(out["weather"]["sources"].values()) == {"WEATHER-OBS"}
    assert out["source_confidence"] == out["weather"]["source_confidence"] == "WEATHER-OBS"
    assert "sensor" not in out["weather"]


@pytest.mark.parametrize("sensor", [
    _sensor("a", {"wind_speed": 7.0}),
    _cross_validate_sensors([_sensor("a", {"wind_speed": 7.0}), _sensor("b", {"wind_speed": 7.0})]),
], ids=["one", "two"])
def test_a_sensor_that_gave_one_value_is_the_source(sensor):
    out = _status(sensor)
    assert out["weather"]["wind_speed"] == 7.0
    assert out["weather"]["sources"]["wind_speed"] == "SENSOR_REAL"
    assert out["source_confidence"] == out["weather"]["source_confidence"] == "SENSOR_REAL"
    assert out["weather"]["sensor"]["external_id"] == "a"


def test_soil_moisture_keeps_its_own_source():
    out = _status(_sensor("a", {"measurements": {"soilMoistureVwc": 0.2}}))
    assert out["metrics"]["soil_moisture"] == 0.2
    assert out["metrics"]["soil_moisture_provenance"] == "iot_sensor"
    assert out["source_confidence"] == "WEATHER-OBS"
