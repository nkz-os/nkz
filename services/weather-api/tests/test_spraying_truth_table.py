"""Spraying: what is known can forbid, what is missing never allows."""

import os
import sys
from datetime import datetime, timedelta, timezone
from itertools import product

import pytest

_SVC_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
_SERVICES_DIR = os.path.normpath(os.path.join(_SVC_DIR, ".."))
for _p in (_SVC_DIR, _SERVICES_DIR, os.path.join(_SERVICES_DIR, "common")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from app.routers.parcels import _cross_validate_sensors  # noqa: E402
from app.services.agro_status import calculate_agro_status, classify_spraying  # noqa: E402

NOW = datetime.now(timezone.utc)
GOOD = {"observed_at": NOW, "temp_avg": 20.0, "humidity_avg": 60, "wind_speed_ms": 2.0, "wind_gusts_ms": 4.0, "precip_mm": 0.0,
        "rain_forecast_mm": 0.0}


def _run(sensor=None, parcel=None, **changes):
    return calculate_agro_status(42.8, -1.6, parcel or {}, {**GOOD, **changes}, sensor_data=sensor)


def _spraying(**kw):
    out = _run(**kw)
    return out["semaphores"]["spraying"], out["metrics"]["spraying_reason"], out["metrics"]["spraying_missing"]


WIND, GUSTS, RAIN = {"wind_speed_ms": None}, {"wind_gusts_ms": None}, {"precip_mm": None}
FORECAST = {"rain_forecast_mm": None}
TEMP, HUM = {"temp_avg": None}, {"humidity_avg": None}


@pytest.mark.parametrize("changes, state, reason, missing", [
    ({}, "optimal", None, []),
    # One thing missing.
    (WIND, "unknown", "no_wind", ["wind_speed"]),
    (TEMP, "unknown", "no_temperature_humidity", ["temperature_humidity"]),
    (HUM, "unknown", "no_temperature_humidity", ["temperature_humidity"]),
    (RAIN, "unknown", "no_rain", ["precipitation"]),
    (FORECAST, "unknown", "no_rain_forecast", ["rain_forecast"]),
    (GUSTS, "optimal", None, ["wind_gusts"]),
    # Several: the first one is the reason, all are listed.
    ({**WIND, **TEMP, **RAIN, **GUSTS}, "unknown", "no_wind",
     ["wind_speed", "temperature_humidity", "precipitation", "wind_gusts"]),
    ({**TEMP, **RAIN}, "unknown", "no_temperature_humidity", ["temperature_humidity", "precipitation"]),
    # What is known still forbids.
    ({**WIND, "wind_gusts_ms": 8.0}, "not_suitable", "wind_gusts", ["wind_speed"]),
    ({**WIND, "precip_mm": 2.0}, "not_suitable", "precipitation", ["wind_speed"]),
    ({**WIND, "temp_avg": 35.0, "humidity_avg": 10}, "not_suitable", "delta_t", ["wind_speed"]),
    ({**TEMP, "wind_speed_ms": 6.0}, "not_suitable", "wind_speed", ["temperature_humidity"]),
    ({**RAIN, "wind_speed_ms": 6.0}, "not_suitable", "wind_speed", ["precipitation"]),
    # With everything known.
    ({"precip_mm": 10.0}, "not_suitable", "precipitation", []),
    ({"precip_mm": 0.5}, "optimal", None, []),
    # Dry so far, rain still to come today.
    ({"rain_forecast_mm": 0.6}, "not_suitable", "rain_forecast", []),
    ({"rain_forecast_mm": 0.5}, "optimal", None, []),
    ({**RAIN, "rain_forecast_mm": 3.0}, "not_suitable", "rain_forecast", ["precipitation"]),
    ({**FORECAST, "precip_mm": 3.0}, "not_suitable", "precipitation", ["rain_forecast"]),
    ({"wind_speed_ms": 3.0}, "optimal", None, []),
    ({"wind_speed_ms": 3.01}, "not_suitable", "wind_speed", []),  # 10.8 km/h once rounded
    ({"wind_speed_ms": 4.5}, "not_suitable", "wind_speed", []),
    ({"wind_speed_ms": 4.5, "rain_forecast_mm": 3.0}, "not_suitable", "wind_speed", []),
    ({"wind_speed_ms": 4.5, **FORECAST}, "not_suitable", "wind_speed", ["rain_forecast"]),
    ({**WIND, "rain_forecast_mm": 3.0}, "not_suitable", "rain_forecast", ["wind_speed"]),
    ({**WIND, **FORECAST}, "unknown", "no_wind", ["wind_speed", "rain_forecast"]),
    ({"wind_speed_ms": 0.0}, "optimal", None, []),  # a measured calm is not a missing wind
    ({"humidity_avg": 100}, "caution", None, []),  # saturated air is a real Delta T of 0
    ({"precip_probability": 60}, "caution", "rain_risk", []),
])
def test_truth_table(changes, state, reason, missing):
    assert _spraying(**changes) == (state, reason, missing)


def test_every_combination_of_wind_and_the_rest():
    """Above the wind limit nothing allows; without wind nothing allows either."""
    seen = set()
    for wind, gusts, dt, rain, forecast, chance, inversion, sensitivity, recent, known in product(
        (None, 0.0, 3.0, 3.0001, 5.0, 9.0), (None, 10.0, 30.0), (None, 1.0, 5.0, 9.0, 12.0),
        (None, 0.0, 2.0), (None, 0.0, 2.0), (None, 10.0, 90.0), (False, True), ("high", "medium"),
        (True, False), (True, False),
    ):
        state, reason = classify_spraying(
            wind, gusts, dt, rain, forecast, chance, inversion, sensitivity, recent, known)
        seen.add(state)
        if wind is not None and wind > 3.0:
            assert state == "not_suitable"
        if wind is None:
            assert state in ("unknown", "not_suitable") and reason != "wind_speed"
        if state in ("optimal", "caution"):
            assert None not in (wind, dt, rain, forecast) and recent and known
    assert seen == {"optimal", "caution", "unknown", "not_suitable"}


def test_the_wind_limit_is_given_to_the_screens():
    assert _run()["metrics"]["spraying_wind_limit_ms"] == 3.0


@pytest.mark.parametrize("bad", [-999, float("nan"), float("inf"), "n/a"])
@pytest.mark.parametrize("field, reason", [
    ("wind_speed_ms", "no_wind"), ("temp_avg", "no_temperature_humidity"),
    ("humidity_avg", "no_temperature_humidity"), ("precip_mm", "no_rain"),
    ("rain_forecast_mm", "no_rain_forecast")])
def test_an_impossible_value_is_a_missing_one(field, reason, bad):
    assert _spraying(**{field: bad})[:2] == ("unknown", reason)


@pytest.mark.parametrize("at, allowed", [
    (NOW - timedelta(hours=2, minutes=50), True),
    (NOW - timedelta(hours=3, minutes=1), False),
    (NOW - timedelta(days=60), False),
    (NOW + timedelta(minutes=3), True),
    (NOW + timedelta(minutes=10), False),
    (NOW.isoformat(), True),
    (NOW.strftime("%Y-%m-%dT%H:%M:%SZ"), True),  # as the broker gives it
    (NOW.replace(tzinfo=None), True),
    ((NOW - timedelta(hours=5)).isoformat(), False),
    (None, False), ("", False), ("yesterday", False),
])
def test_an_old_reading_never_allows(at, allowed):
    expected = ("optimal", None) if allowed else ("unknown", "old_reading")
    assert _spraying(observed_at=at)[:2] == expected


def test_an_old_reading_still_forbids_and_what_is_missing_comes_first():
    old = NOW - timedelta(days=1)
    assert _spraying(observed_at=old, wind_speed_ms=6.0)[:2] == ("not_suitable", "wind_speed")
    assert _spraying(observed_at=old, wind_speed_ms=None)[:2] == ("unknown", "no_wind")


def test_a_number_written_as_text_is_read():
    assert _spraying(precip_mm="0", wind_speed_ms="2.0")[:2] == ("optimal", None)


def test_a_sensitive_crop_lowers_an_optimal():
    assert _spraying(parcel={"cropStatus": {"value": "flowering"}})[:2] == ("caution", "crop_sensitive")


def test_an_unknown_wind_is_not_a_calm_for_the_inversion():
    still = {"temp_min": 2.0, "temp_avg": 20.0}
    assert _run(**still, wind_speed_ms=1.0)["inversion_risk"] is True
    out = _run(**still, wind_speed_ms=None)
    assert out["inversion_risk"] is False and out["semaphores"]["spraying"] == "unknown"


def _sensor(name, payload, at=NOW.isoformat()):
    return {"external_id": name, "name": name, "distance_m": 9.0, "observed_at": at, "payload": payload}


@pytest.mark.parametrize("count", [1, 2])
def test_sensors_without_a_value_do_not_erase_the_known_one(count):
    empty = {"temperature": None, "humidity": None, "wind_speed": None, "measurements": {"value": 9.0}}
    found = [_sensor(f"s{i}", dict(empty)) for i in range(count)]
    out = _run(sensor=_cross_validate_sensors(found))
    w = out["weather"]
    assert (w["temperature"], w["humidity"], w["wind_speed"]) == (20.0, 60, 2.0)
    assert w["sources"]["temperature"] == "WEATHER-OBS"
    assert out["semaphores"]["spraying"] == "optimal"
    assert out["metrics"]["soil_moisture"] is None  # it does not measure it: not bone-dry soil
    assert out["semaphores"]["workability"] == "unknown"


def test_a_sensor_at_zero_degrees_is_read():
    out = _run(sensor=_sensor("s", {"temperature": 0.0}))
    assert out["weather"]["temperature"] == 0.0 and out["weather"]["sources"]["temperature"] == "SENSOR_REAL"


def test_soil_moisture_under_any_of_its_names():
    out = _run(sensor=_sensor("s", {"measurements": {"soilMoistureVwc": 0.2}}))
    assert out["metrics"]["soil_moisture"] == 0.2


def test_an_old_or_impossible_sensor_value_does_not_replace_the_known_wind():
    old = (NOW - timedelta(days=60)).isoformat()
    for sensor in (_sensor("s", {"wind_speed": 0.5}, at=old), _sensor("s", {"wind_speed": -1})):
        out = _run(sensor=sensor, wind_speed_ms=8.0)
        assert out["weather"]["wind_speed"] == 8.0
        assert out["semaphores"]["spraying"] == "not_suitable"
