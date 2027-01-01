"""The observation routes never read the whole history and never pass a cancelled read off as empty."""
import os
import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_SVC_DIR = os.path.normpath(os.path.join(_TEST_DIR, ".."))
_SERVICES_DIR = os.path.normpath(os.path.join(_SVC_DIR, ".."))
for _p in [_SVC_DIR, _SERVICES_DIR, os.path.join(_SERVICES_DIR, "common")]:
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

import psycopg2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.deps as deps
import app.responses as responses
import app.routers.observations as obs

NOW = datetime.now(timezone.utc)
ROUTES = ["/api/weather/observations/latest", "/api/weather/observations"]


class Db:
    """Stands for the connection: keeps the statement, answers the rows or raises."""

    def __init__(self, rows=(), error=None):
        self.cur = MagicMock()
        self.cur.fetchall.return_value = list(rows)
        self.cur.execute.side_effect = error
        self.closed = False
        self.asked = None

    def connect(self, *args):
        self.asked = args
        return self

    def cursor(self, **_k):
        return self.cur

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    @property
    def statement(self):
        return self.cur.execute.call_args[0]


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(obs.router)
    app.dependency_overrides[obs.require_auth_optional] = lambda: "tenant-a"
    return TestClient(app)


def _use(monkeypatch, db):
    monkeypatch.setattr(obs, "get_db_connection", db.connect)
    return db


def _start(db):
    """The value bound to ``observed_at >= %s``, found by its place among the placeholders."""
    sql, params = db.statement
    assert "observed_at >= %s" in sql, "no start: the whole history is read"
    before = sql[: sql.index("observed_at >= %s")].count("%s")
    return datetime.fromisoformat(params[before])


@pytest.mark.parametrize("route", ROUTES)
def test_without_dates_only_the_recent_window_is_read(monkeypatch, client, route):
    db = _use(monkeypatch, Db())
    body = client.get(route, params={"municipality_code": "31001", "source": "OPEN-METEO"}).json()
    assert abs(_start(db) - (NOW - timedelta(days=obs.RECENT_DAYS))) < timedelta(minutes=5)
    assert datetime.fromisoformat(body["since"]) == _start(db)
    assert body["observations"] == []


def test_the_start_asked_for_is_kept(monkeypatch, client):
    db = _use(monkeypatch, Db())
    body = client.get(ROUTES[1], params={"start_date": "2026-01-05"}).json()
    assert _start(db) == datetime(2026, 1, 5)
    assert body["since"] == "2026-01-05"


def test_an_end_alone_gets_the_window_before_it(monkeypatch, client):
    db = _use(monkeypatch, Db())
    client.get(ROUTES[1], params={"end_date": "2026-03-10"})
    assert _start(db) == datetime(2026, 3, 10, tzinfo=timezone.utc) - timedelta(days=obs.RECENT_DAYS)


def test_an_end_still_to_come_counts_from_now(monkeypatch, client):
    db = _use(monkeypatch, Db())
    client.get(ROUTES[1], params={"end_date": (NOW + timedelta(days=30)).isoformat()})
    assert abs(_start(db) - (NOW - timedelta(days=obs.RECENT_DAYS))) < timedelta(minutes=5)


@pytest.mark.parametrize("end", ["2026-3-10", "0001-01-01", "soon"])
def test_an_end_that_gives_no_window_is_refused(monkeypatch, client, end):
    db = _use(monkeypatch, Db())
    assert client.get(ROUTES[1], params={"end_date": end}).status_code == 400
    assert db.asked is None


def test_the_forecast_keeps_its_own_window(monkeypatch, client):
    db = _use(monkeypatch, Db())
    client.get(ROUTES[1], params={"data_type": "FORECAST"})
    assert _start(db) > NOW - timedelta(hours=2)


@pytest.mark.parametrize("error", [psycopg2.errors.QueryCanceled("x"), psycopg2.OperationalError("x")])
@pytest.mark.parametrize("route", ROUTES)
def test_a_cancelled_read_is_503_and_not_an_empty_list(monkeypatch, client, route, error):
    db = _use(monkeypatch, Db(error=error))
    answer = client.get(route)
    assert answer.status_code == 503
    assert answer.headers["Retry-After"] == str(responses.RETRY_AFTER_S)
    assert answer.json()["retry_after"] == responses.RETRY_AFTER_S
    assert "observations" not in answer.json()
    assert db.closed


def test_any_other_database_error_stays_500(monkeypatch, client):
    _use(monkeypatch, Db(error=psycopg2.errors.UndefinedColumn("x")))
    assert client.get(ROUTES[0]).status_code == 500


def test_the_freshest_station_comes_first(monkeypatch, client):
    rows = [
        {"entity_id": f"urn:ngsi-ld:WeatherObserved:tenant-a:parcel-{n}", "observed_at": NOW - timedelta(hours=h),
         "measurements_raw": {"temperature": n}, "location_raw": None}
        for n, h in ((1, 140), (2, 1), (3, 30))
    ]
    _use(monkeypatch, Db(rows))
    assert [o["temp_avg"] for o in client.get(ROUTES[0]).json()["observations"]] == [2, 3, 1]


@pytest.mark.parametrize("route", ROUTES)
def test_the_connection_is_bounded_and_closed(monkeypatch, client, route):
    db = _use(monkeypatch, Db())
    client.get(route)
    assert db.asked == ("tenant-a", obs.STATEMENT_TIMEOUT_MS)
    assert db.closed


def test_the_server_gets_the_timeout_in_the_transaction(monkeypatch):
    conn, seen = MagicMock(), {}
    monkeypatch.setattr(deps.psycopg2, "connect", lambda url, **k: seen.update(k) or conn)
    deps.get_db_connection("tenant-a", 8000)
    calls = [c[0] for c in conn.cursor.return_value.__enter__.return_value.execute.call_args_list]
    assert ("SELECT set_config('statement_timeout', %s, true)", ("8000",)) in calls
    assert seen["connect_timeout"] == deps.CONNECT_TIMEOUT_S


def test_a_connection_that_cannot_be_set_up_is_closed_and_refused(monkeypatch):
    conn = MagicMock()
    conn.cursor.return_value.__enter__.return_value.execute.side_effect = psycopg2.OperationalError("lost")
    conn.cursor.return_value.__exit__.return_value = False
    monkeypatch.setattr(deps.psycopg2, "connect", lambda url, **k: conn)
    with pytest.raises(psycopg2.OperationalError):
        deps.get_db_connection("tenant-a", 8000)
    conn.close.assert_called_once()


def test_without_a_limit_the_statement_timeout_is_left_alone(monkeypatch):
    conn = MagicMock()
    monkeypatch.setattr(deps.psycopg2, "connect", lambda url, **k: conn)
    deps.get_db_connection("tenant-a")
    assert conn.cursor.return_value.__enter__.return_value.execute.call_count == 1
