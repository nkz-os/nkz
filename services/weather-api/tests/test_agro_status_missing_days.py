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


def _closed_days(*ago, missing=None, zone="UTC"):
    """What the real read returns when the closed days stored are these many days ago."""
    from datetime import datetime, timedelta, timezone
    from unittest.mock import MagicMock
    from zoneinfo import ZoneInfo

    from app.routers.parcels import _read_closed_days

    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    full = {"precipitation": 2.0, "et0": 4.0}
    cur = MagicMock()
    cur.fetchall.return_value = [
        {"observed_at": (today - timedelta(days=n - 1, seconds=1)).astimezone(ZoneInfo(zone)), "measurements": {"et0": 4.0} if n == missing else full}
        for n in sorted(ago)]
    days = _read_closed_days(cur, "tenant-a", "urn:ngsi-ld:AgriParcel:p1")
    out = calculate_agro_status(42.8, -1.6, {}, dict(_OBS), weather_3d=days)["metrics"]
    until = out["balance_until"] and (today.date() - datetime.fromisoformat(out["balance_until"]).date()).days
    return [(today - d["observed_at"]).days + 1 for d in days], out["water_balance"], until


def test_yesterday_stored_uses_the_last_three_days():
    assert _closed_days(1, 2, 3, 4) == ([1, 2, 3], -6.0, 1)


def test_before_yesterday_is_closed_the_three_days_before_it_are_used():
    assert _closed_days(2, 3, 4) == ([2, 3, 4], -6.0, 2)


def test_there_is_no_balance_further_back_nor_with_a_gap():
    assert _closed_days(3, 4)[1:] == (None, None)
    assert _closed_days(2, 4)[1:] == (None, None)
    assert _closed_days(1, 3, 4)[1:] == (None, None)
    assert _closed_days(1, 2, 4)[1:] == (None, None)


def test_yesterday_without_rain_is_not_replaced_by_an_older_day():
    assert _closed_days(1, 2, 3, 4, missing=1) == ([1, 2, 3], None, None)


def test_the_time_zone_of_the_database_session_does_not_move_the_days():
    for zone in ("Europe/Madrid", "America/Bogota"):
        assert _closed_days(1, 2, 3, 4, zone=zone) == ([1, 2, 3], -6.0, 1)
        assert _closed_days(1, 2, 3, zone=zone) == ([1, 2, 3], -6.0, 1)
        assert _closed_days(2, 3, 4, zone=zone) == ([2, 3, 4], -6.0, 2)
