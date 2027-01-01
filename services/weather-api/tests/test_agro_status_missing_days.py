"""A 3-day window without records must read as unknown, never as 0 mm."""
import os
import sys

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_SVC_DIR = os.path.normpath(os.path.join(_TEST_DIR, ".."))
_SERVICES_DIR = os.path.normpath(os.path.join(_SVC_DIR, ".."))
for _p in [_SVC_DIR, _SERVICES_DIR, os.path.join(_SERVICES_DIR, "common")]:
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

from app.services.agro_status import calculate_agro_status

_OBS = {"temp_avg": 12.0, "humidity_avg": 30, "wind_speed_ms": 2.0}


def test_no_daily_rows_gives_unknown_precip():
    out = calculate_agro_status(42.8, -1.6, {}, dict(_OBS), weather_3d=[])
    w = out["weather"]
    assert w["precipitation_3d"] is None
    assert w["eto_3d"] is None
    assert w["water_balance"] is None
    # Dry air alone must not be read as "no rain in 3 days".
    assert out["semaphores"]["workability"] != "too_dry"


DAY = {"precip_mm": 2.0, "eto_mm": 4.0}


def _balance(days):
    out = calculate_agro_status(42.8, -1.6, {}, dict(_OBS), weather_3d=days)
    w = out["weather"]
    return (w["precipitation_3d"], w["eto_3d"], w["water_balance"],
            out["semaphores"]["irrigation"], out["metrics"]["irrigation_reason"])


def test_three_complete_days_give_a_balance():
    assert _balance([DAY] * 3) == (6.0, 12.0, -6.0, "deficit", None)


def test_a_missing_day_is_not_added_as_zero():
    assert _balance([DAY] * 2) == (None, None, None, "unknown", "incomplete_days")


def test_a_day_without_one_value_leaves_no_balance():
    assert _balance([DAY, DAY, {**DAY, "eto_mm": None}]) == (6.0, None, None, "unknown", "incomplete_days")
    assert _balance([DAY, DAY, {**DAY, "precip_mm": None}]) == (None, 12.0, None, "unknown", "incomplete_days")


def test_an_impossible_closed_day_is_a_missing_one():
    assert _balance([DAY, DAY, {**DAY, "precip_mm": -999}])[2:] == (None, "unknown", "incomplete_days")


def test_weather_block_carries_the_reading_time():
    from datetime import datetime, timezone

    at = datetime(2026, 10, 9, 5, 37, tzinfo=timezone.utc)
    w = calculate_agro_status(42.8, -1.6, {}, {**_OBS, "observed_at": at})["weather"]
    assert w["observed_at"] == at
    w = calculate_agro_status(42.8, -1.6, {}, dict(_OBS))["weather"]
    assert w["observed_at"] is None
