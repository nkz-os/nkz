"""agro-status reads the database through one connection: opening and planning on a new one is what it costs."""

import json
import os
import sys
from datetime import datetime, timezone
from unittest.mock import MagicMock

import psycopg2
import pytest

_SVC_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
_SERVICES_DIR = os.path.normpath(os.path.join(_SVC_DIR, ".."))
for _p in (_SVC_DIR, _SERVICES_DIR, os.path.join(_SERVICES_DIR, "common")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from app.routers import parcels  # noqa: E402

NOW = datetime.now(timezone.utc)
READING = {"observed_at": NOW, "measurements": {"airTemperature": 18.5}}
SENSOR = {"external_id": "dev-1", "name": "Probe", "distance_m": 12.0, "observed_at": NOW,
          "payload": {"measurements": {"airTemperature": 17.0}}}


class Database:
    """One PostgreSQL session: an error aborts the transaction until it goes back to the savepoint."""

    def __init__(self, fail_on=None, connect_error=False):
        self.fail_on, self.connect_error = fail_on, connect_error
        self.opened = self.closed = 0
        self.log, self.aborted, self.last = [], False, ""

    def connect(self, tenant, limit_ms):
        if self.connect_error:
            raise psycopg2.OperationalError("down")
        self.opened += 1
        conn = MagicMock()
        conn.close.side_effect = self._close
        cur = conn.cursor.return_value
        cur.execute.side_effect = self._execute
        cur.fetchall.side_effect = lambda: [dict(SENSOR)] if "FROM sensors" in self.last else []
        cur.fetchone.side_effect = lambda: dict(READING)
        return conn

    def _close(self):
        self.closed += 1
        self.log.append("close")

    def _execute(self, sql, params=None):
        if sql.startswith("ROLLBACK TO SAVEPOINT"):
            assert sql.removeprefix("ROLLBACK TO ") in self.log, "no such savepoint"
            self.aborted = False
        elif self.aborted:
            raise psycopg2.errors.InFailedSqlTransaction("aborted")
        self.last = sql
        kind = "sensors" if "FROM sensors" in sql else "weather" if "entity_type IN" in sql else sql
        self.log.append(kind)
        if self.fail_on in (kind, f"{kind} {self.log.count(kind)}"):
            self.aborted = True
            raise psycopg2.errors.QueryCanceled("slow")


@pytest.fixture
def call(monkeypatch):
    def run(db):
        def get(url, **_):
            db.log.append("http")
            body = {"location": {"type": "GeoProperty", "value": {"type": "Point", "coordinates": [-1.6, 42.8]}}}
            return MagicMock(status_code=200, json=lambda: body if "/entities/" in url else [])

        def stats(parcel, tenant, limit):
            db.log.append("http")
            return {}

        monkeypatch.setattr(parcels.requests, "get", get)
        monkeypatch.setattr(parcels.requests, "patch", lambda *a, **k: MagicMock(status_code=204))
        monkeypatch.setattr(parcels, "_orion_headers", lambda t: {})
        monkeypatch.setattr(parcels, "_orion_query_headers", lambda t: {})
        monkeypatch.setattr(parcels, "_fetch_weather_map_stats", stats)
        monkeypatch.setattr(parcels, "rain_forecast_today", lambda *_: db.log.append("http"))
        monkeypatch.setattr(parcels, "get_db_connection", db.connect)
        seen = {}
        real = parcels.calculate_agro_status

        def status(**k):
            seen.update(k)
            return real(**k)

        monkeypatch.setattr(parcels, "calculate_agro_status", status)
        return parcels.get_parcel_agro_status("urn:ngsi-ld:AgriParcel:p1", tenant_id="tenant-a"), seen

    return run


def test_one_connection_serves_the_whole_request(call):
    db = Database()
    _, read = call(db)
    assert (db.opened, db.closed) == (1, 1)
    assert db.log.count("sensors") == 1 and db.log.count("weather") == 2
    assert read["sensor_data"]["external_id"] == "dev-1"
    assert read["weather_observation"]["temp_avg"] == 18.5


def test_the_connection_is_not_held_while_other_services_answer(call):
    db = Database()
    call(db)
    held = db.log[db.log.index("sensors"):db.log.index("close")]
    assert "http" not in held


def test_unreadable_sensors_do_not_take_the_weather_with_them(call):
    db = Database(fail_on="sensors")
    _, read = call(db)
    assert read["sensor_data"] is None
    assert read["weather_observation"]["temp_avg"] == 18.5
    assert (db.opened, db.closed) == (1, 1)


def test_unreadable_weather_closes_the_connection(call):
    db = Database(fail_on="weather")
    _, read = call(db)
    assert not read  # no weather at all: answered without semaphores
    assert (db.opened, db.closed) == (1, 1)


def test_unreadable_closed_days_keep_the_current_reading(call):
    db = Database(fail_on="weather 2")
    _, read = call(db)
    assert read["weather_observation"]["temp_avg"] == 18.5
    assert read["weather_3d"] == []
    assert read["sensor_data"]["external_id"] == "dev-1"


@pytest.mark.parametrize("fail_on, closed_days", [("weather 1", "no_data"), ("weather", "unavailable")])
def test_an_unreadable_reading_leaves_the_rest_to_be_read(call, fail_on, closed_days):
    answer, _ = call(Database(fail_on=fail_on))
    body = json.loads(answer.body)
    assert (body["sensors_status"], body["closed_days_status"]) == ("ok", closed_days)


def test_a_database_that_is_down_still_gets_an_answer(call):
    db = Database(connect_error=True)
    answer, _ = call(db)
    assert answer is not None and db.log.count("http") >= 3
