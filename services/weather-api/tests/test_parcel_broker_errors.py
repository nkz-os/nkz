"""A broker that fails is not a parcel that does not exist."""
import os
import sys
from unittest.mock import MagicMock

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_SVC_DIR = os.path.normpath(os.path.join(_TEST_DIR, ".."))
_SERVICES_DIR = os.path.normpath(os.path.join(_SVC_DIR, ".."))
for _p in [_SVC_DIR, _SERVICES_DIR, os.path.join(_SERVICES_DIR, "common")]:
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

import pytest
import requests
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.routers.parcel_history as history
import app.routers.parcel_zones_daily as zones
import app.routers.parcels as parcels

ROUTES = [
    "/api/weather/parcel/p1",
    "/api/weather/parcel/p1/forecast",
    "/api/weather/parcel/p1/agro-status",
    "/api/weather/parcel/p1/history?start=2020-03-01&end=2020-03-05",
    "/api/weather/parcel/p1/zones/daily?start=2020-03-01&end=2020-03-05",
]
PARCEL = {
    "id": "urn:ngsi-ld:AgriParcel:p1",
    "type": "AgriParcel",
    "location": {"type": "GeoProperty", "value": {"type": "Point", "coordinates": [-1.6, 42.8]}},
}


@pytest.fixture
def client():
    app = FastAPI()
    for module in (parcels, history, zones):
        app.include_router(module.router)
    app.dependency_overrides[parcels.require_auth] = lambda: "tenant-a"
    app.dependency_overrides[parcels.require_auth_optional] = lambda: "tenant-a"
    return TestClient(app)


def _answer(status, body=None):
    resp = MagicMock(status_code=status)
    if status >= 400:
        resp.raise_for_status.side_effect = requests.exceptions.HTTPError(str(status))
    resp.json.return_value = body if body is not None else {}
    return resp


def _broker(monkeypatch, *answers):
    """The calls get these answers in order; an exception is raised. One too many fails the test."""
    get = MagicMock(side_effect=list(answers))
    monkeypatch.setattr(parcels.requests, "get", get)
    return get


def _is_unavailable(answer):
    assert answer.status_code == 503
    assert answer.json()["retry_after"] == 30
    assert answer.headers["Retry-After"] == "30"


@pytest.mark.parametrize("route", ROUTES)
def test_404_only_when_the_broker_says_so(monkeypatch, client, route):
    _broker(monkeypatch, _answer(404))
    answer = client.get(route)
    assert answer.status_code == 404
    assert answer.json()["error"].lower() == "parcel not found"


@pytest.mark.parametrize("status", [400, 429, 500, 502, 503])
@pytest.mark.parametrize("route", ROUTES)
def test_any_other_refusal_is_503(monkeypatch, client, route, status):
    _broker(monkeypatch, _answer(status))
    _is_unavailable(client.get(route))


@pytest.mark.parametrize("error", [requests.exceptions.ReadTimeout("x"), requests.exceptions.ConnectionError("x")])
@pytest.mark.parametrize("route", ROUTES)
def test_a_broker_that_does_not_answer_is_503(monkeypatch, client, route, error):
    _broker(monkeypatch, error)
    _is_unavailable(client.get(route))


@pytest.mark.parametrize("route", ROUTES)
def test_an_unreadable_answer_is_503(monkeypatch, client, route):
    broken = _answer(200)
    broken.json.side_effect = ValueError("not json")
    _broker(monkeypatch, broken)
    _is_unavailable(client.get(route))


@pytest.mark.parametrize("body", [[], "x", 0])
@pytest.mark.parametrize("route", ROUTES)
def test_a_body_that_is_not_an_entity_is_503(monkeypatch, client, route, body):
    _broker(monkeypatch, _answer(200, body))
    _is_unavailable(client.get(route))


def _not_json():
    broken = _answer(200)
    broken.json.side_effect = ValueError("not json")
    return broken


@pytest.mark.parametrize("second", [
    requests.exceptions.ReadTimeout("x"), requests.exceptions.ConnectionError("x"), _answer(500), _not_json(),
    _answer(200, {}), _answer(200, "x"), _answer(200, 0)])
def test_the_weather_read_of_the_broker_is_503_too(monkeypatch, client, second):
    _broker(monkeypatch, _answer(200, PARCEL), second)
    _is_unavailable(client.get(ROUTES[0]))


def test_a_forecast_does_not_read_current_weather(monkeypatch, client):
    get = _broker(monkeypatch, _answer(200, PARCEL), _answer(500))
    assert client.get(ROUTES[0], params={"data_type": "FORECAST"}).status_code == 502
    assert get.call_args.args[0].endswith("/forecast")


@pytest.mark.parametrize("route, timeout", [
    *[(r, parcels.BROKER_TIMEOUT_S) for r in ROUTES[:3]], *[(r, parcels.MODULE_BROKER_TIMEOUT_S) for r in ROUTES[3:]]])
def test_only_the_portal_routes_have_the_short_wait(monkeypatch, client, route, timeout):
    get = _broker(monkeypatch, _answer(404))
    client.get(route)
    assert get.call_args.kwargs["timeout"] == timeout


def test_a_slow_forecast_provider_is_not_blamed_on_the_broker(monkeypatch, client):
    _broker(monkeypatch, _answer(200, PARCEL), _answer(200, []), requests.exceptions.ReadTimeout("x"))
    answer = client.get(ROUTES[0])
    assert answer.status_code == 504
    assert answer.json() == {"error": "Open-Meteo request timed out"}


@pytest.mark.parametrize("route, reads", [(ROUTES[0], 2), (ROUTES[1], 1)])
@pytest.mark.parametrize("slow", [False, True])
def test_the_slowest_answer_comes_before_the_portal_gives_up(monkeypatch, client, route, reads, slow):
    """Every wait used up, connect and read, still ends under 15 s; a quick broker leaves the provider its 10 s."""
    clock, waits = [0.0], []

    def get(_url, timeout, **_k):
        waits.append(timeout)
        clock[0] += sum(timeout) if slow else 0
        return [_answer(200, PARCEL), *[_answer(200, [])] * (reads - 1), _answer(500)][len(waits) - 1]

    monkeypatch.setattr(parcels, "_monotonic", lambda: clock[0])
    monkeypatch.setattr(parcels.requests, "get", get)
    assert client.get(route).status_code == 502
    assert waits[:reads] == [parcels.BROKER_TIMEOUT_S] * reads
    assert sum(map(sum, waits)) < 15 or not slow
    assert slow or waits[-1] == (2, 10)
