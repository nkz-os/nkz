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

import app.routers.parcels as parcels

ROUTES = ["/api/weather/parcel/p1", "/api/weather/parcel/p1/forecast", "/api/weather/parcel/p1/agro-status"]
PARCEL = {
    "id": "urn:ngsi-ld:AgriParcel:p1",
    "type": "AgriParcel",
    "location": {"type": "GeoProperty", "value": {"type": "Point", "coordinates": [-1.6, 42.8]}},
}


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(parcels.router)
    app.dependency_overrides[parcels.require_auth] = lambda: "tenant-a"
    app.dependency_overrides[parcels.require_auth_optional] = lambda: "tenant-a"
    return TestClient(app)


def _answer(status, body=None):
    resp = MagicMock(status_code=status)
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
    assert answer.json() == {"error": "Parcel not found"}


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


@pytest.mark.parametrize("error", [requests.exceptions.ReadTimeout("x"), requests.exceptions.ConnectionError("x")])
def test_the_weather_read_of_the_broker_is_503_too(monkeypatch, client, error):
    _broker(monkeypatch, _answer(200, PARCEL), error)
    _is_unavailable(client.get(ROUTES[0]))


def test_a_slow_forecast_provider_is_not_blamed_on_the_broker(monkeypatch, client):
    _broker(monkeypatch, _answer(200, PARCEL), _answer(200, []), requests.exceptions.ReadTimeout("x"))
    answer = client.get(ROUTES[0])
    assert answer.status_code == 504
    assert answer.json() == {"error": "Open-Meteo request timed out"}


def test_broker_reads_and_provider_fit_in_the_gateway_wait(monkeypatch, client):
    get = _broker(monkeypatch, _answer(200, PARCEL), _answer(200, []), _answer(500))
    client.get(ROUTES[0])
    waits = [c.kwargs["timeout"] for c in get.call_args_list]
    assert waits[:2] == [parcels.BROKER_TIMEOUT_S] * 2
    assert sum(sum(w) if isinstance(w, tuple) else w for w in waits) < 30
