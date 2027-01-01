"""The rain forecast is kept for a while, a failed read too, and agro-status ends in time."""

import os
import sys
from datetime import datetime, timezone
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
from app.services import rain_forecast as rf  # noqa: E402


@pytest.fixture
def point(monkeypatch):
    """ask(tenant, altitude, timeout), the clock and the answers of the provider."""
    clock, asked, answers = [1000.0], [], []
    local_now = ["2026-07-07T12:00"]

    def fetch(lat, lon, altitude, days, http_get, timeout):
        asked.append((lat, lon, altitude, days, timeout))
        rain = answers.pop(0)
        if callable(rain):
            rain = rain()
        if rain is None:
            return {}
        return {"local_today": "2026-07-07", "local_now": local_now[0], "days": {"2026-07-07": {"precip_mm": rain}, "2026-07-08": {"precip_mm": 99.0}}}

    monkeypatch.setattr(rf, "_kept", {})
    monkeypatch.setattr(rf, "_monotonic", lambda: clock[0])
    monkeypatch.setattr(rf, "fetch_open_meteo_forecast", fetch)

    def ask(tenant="tenant-a", altitude=450.0, timeout=(2, 5), at=None):
        local_now[0] = at or local_now[0]
        return rf.rain_forecast_today(tenant, 42.8, -1.6, altitude, None, timeout)

    return ask, clock, asked, answers


@pytest.mark.parametrize("first, kept_s", [(0.0, 600), (None, 60)])
def test_a_read_is_kept_and_a_failed_one_for_less(point, first, kept_s):
    ask, clock, asked, answers = point
    answers += [first, 3.0]
    assert ask() == first
    clock[0] += kept_s - 1
    assert ask() == first and len(asked) == 1
    clock[0] += 2
    assert ask() == 3.0 and len(asked) == 2


def test_each_tenant_and_altitude_has_its_own(point):
    ask, _, asked, answers = point
    answers += [1.0, 2.0, 3.0]
    assert (ask(), ask(tenant="tenant-b"), ask(altitude=0.0)) == (1.0, 2.0, 3.0)
    assert asked[2][2] is None  # 0 is an unknown altitude


def test_without_time_only_a_kept_value_answers_and_nothing_is_kept(point):
    ask, _, asked, answers = point
    assert ask(timeout=None) is None and asked == [] and rf._kept == {}
    answers += [1.5]
    ask()
    assert ask(timeout=None) == 1.5


def test_what_was_read_before_midnight_does_not_reach_the_next_day(point):
    ask, clock, _, answers = point
    answers += [0.0, 20.0]
    assert ask(at="2026-07-07T23:55") == 0.0
    clock[0] += 239  # the forecast gives no seconds: up to one minute less
    assert ask() == 0.0
    clock[0] += 2
    assert ask(at="2026-07-07T12:00") == 20.0


def test_the_time_of_the_answer_counts(point):
    ask, clock, _, answers = point

    def slow():
        clock[0] += 5
        return 1.0

    answers += [slow]
    assert ask() == 1.0
    left = lambda: rf.rain_forecast_seconds_left("tenant-a", 42.8, -1.6, 450.0)  # noqa: E731
    assert left() == 595
    clock[0] += 600
    assert left() == 0
    assert rf.rain_forecast_seconds_left("tenant-b", 42.8, -1.6, 450.0) == 0


def test_a_failure_without_its_whole_time_is_not_kept(point):
    ask, _, asked, answers = point
    answers += [None, 2.0]
    assert ask(timeout=(0.3, 0.3)) is None
    assert ask() == 2.0 and len(asked) == 2


def test_a_late_failure_does_not_erase_what_another_request_read(point):
    ask, _, _, answers = point

    def meanwhile():
        answers.insert(0, 4.0)
        assert ask() == 4.0
        return None

    answers += [meanwhile]
    assert ask() == 4.0
    assert ask(timeout=None) == 4.0


@pytest.mark.parametrize("bad", [-1.0, float("nan"), float("inf")])
def test_an_impossible_amount_was_not_read(point, bad):
    ask, _, _, answers = point
    answers += [bad]
    assert ask() is None


def test_what_has_expired_is_dropped(point):
    ask, clock, _, answers = point
    answers += [1.0, 2.0]
    ask()
    clock[0] += 601
    ask(tenant="tenant-b")
    assert len(rf._kept) == 1


PARCEL = {"id": "urn:ngsi-ld:AgriParcel:p1",
          "location": {"type": "GeoProperty", "value": {"type": "Point", "coordinates": [-1.6, 42.8]}}}


@pytest.mark.parametrize("database", ["answers", "slow", "down"])
def test_agro_status_answers_in_time_when_everything_is_slow(monkeypatch, database):
    """Each service takes its whole limit; the clock only moves with them."""
    clock = [0.0]
    statement_ms = [None]
    observed = {"observed_at": datetime.now(timezone.utc), "temp_avg": 20.0}

    def http(url, timeout=None, **_):
        connect, read = timeout if isinstance(timeout, tuple) else (timeout, timeout)
        clock[0] += connect + read
        if "/entities/" in url:
            return MagicMock(status_code=200, json=lambda: PARCEL)
        raise requests.exceptions.ReadTimeout("slow")

    def execute(sql, args=None):
        if args and "statement_timeout" in sql:
            statement_ms[0] = int(args[0])

    def connection(tenant, limit_ms):
        clock[0] += 2
        statement_ms[0] = limit_ms
        if database == "down":
            raise psycopg2.OperationalError("down")
        conn = MagicMock()
        conn.cursor.return_value.execute.side_effect = execute
        return conn

    def read(value):
        def run(*_):
            clock[0] += statement_ms[0] / 1000
            if database == "slow":
                raise psycopg2.errors.QueryCanceled("slow")
            return value
        return run

    cache = MagicMock()
    cache.get.return_value = None
    monkeypatch.setattr(rf, "_kept", {})
    monkeypatch.setattr(parcels, "_monotonic", lambda: clock[0])
    monkeypatch.setattr(parcels, "get_agro_status_cache", lambda: cache)
    monkeypatch.setattr(parcels.requests, "get", http)
    monkeypatch.setattr(parcels.requests, "patch", http)
    monkeypatch.setattr(parcels, "_orion_headers", lambda t: {})
    monkeypatch.setattr(parcels, "_orion_query_headers", lambda t: {})
    monkeypatch.setattr(parcels, "get_db_connection", connection)
    monkeypatch.setattr(parcels, "_read_nearby_sensors", read(None))
    monkeypatch.setattr(parcels, "_read_latest_weather", read(observed))
    monkeypatch.setattr(parcels, "_read_closed_days", read([]))

    answer = parcels.get_parcel_agro_status("p1", tenant_id="tenant-a")
    body = answer if isinstance(answer, dict) else {"semaphores": None, "code": answer.status_code}
    assert clock[0] <= parcels.AGRO_BUDGET_S
    assert body.get("code", 200) == 200
    cache.set.assert_not_called()
