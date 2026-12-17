"""Tests for the parcel-scoped weather alerts endpoint and geo helpers."""

import os
import sys
from unittest.mock import MagicMock, patch

# ── Path setup (mirror the smoke test) ──────────────────────────────────────
_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_SVC_DIR = os.path.normpath(os.path.join(_TEST_DIR, ".."))
_SERVICES_DIR = os.path.normpath(os.path.join(_SVC_DIR, ".."))
_COMMON_DIR = os.path.join(_SERVICES_DIR, "common")
for _p in [_SVC_DIR, _SERVICES_DIR, _COMMON_DIR]:
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

from app.geo import active_alert_filter, parcel_centroid


# ── Pure helpers ────────────────────────────────────────────────────────────
def test_centroid_of_point():
    e = {"location": {"type": "GeoProperty", "value": {"type": "Point", "coordinates": [-1.64, 42.81]}}}
    assert parcel_centroid(e) == (-1.64, 42.81)


def test_centroid_of_polygon_is_mean_of_ring():
    ring = [[0, 0], [0, 2], [2, 2], [2, 0], [0, 0]]
    e = {"location": {"type": "GeoProperty", "value": {"type": "Polygon", "coordinates": [ring]}}}
    lon, lat = parcel_centroid(e)
    assert round(lon, 3) == 1.0 and round(lat, 3) == 1.0


def test_centroid_keyvalues_shape():
    e = {"location": {"type": "Point", "coordinates": [3.0, 4.0]}}
    assert parcel_centroid(e) == (3.0, 4.0)


def test_centroid_missing_location_returns_none():
    assert parcel_centroid({"id": "x"}) is None


def test_active_alert_filter_shape():
    assert active_alert_filter("2026-07-27T00:00:00Z") == 'validTo>"2026-07-27T00:00:00Z"'


# ── Endpoint ────────────────────────────────────────────────────────────────
def _resp(status, payload):
    m = MagicMock()
    m.status_code = status
    m.json.return_value = payload
    m.text = ""
    m.content = b"x"
    return m


def _client():
    from fastapi.testclient import TestClient
    from app.main import app

    return TestClient(app)


def test_parcel_alerts_returns_covering_alert():
    parcel = {
        "id": "urn:ngsi-ld:AgriParcel:t:1",
        "location": {"type": "GeoProperty", "value": {"type": "Point", "coordinates": [-1.64, 42.81]}},
    }
    alert = {"id": "urn:ngsi-ld:WeatherAlert:meteoalarm:x", "severity": {"value": "severe"}}

    def fake_get(url, **kw):
        if "/entities/" in url:  # parcel fetch from tenant store
            return _resp(200, parcel)
        return _resp(200, [alert])  # geo-query in tenant default

    with patch("app.routers.alerts.requests.get", side_effect=fake_get):
        r = _client().get(
            "/api/weather/parcel/urn:ngsi-ld:AgriParcel:t:1/alerts",
            headers={"X-Tenant-ID": "acmefarm"},
        )
    assert r.status_code == 200
    body = r.json()
    assert body["count"] == 1 and body["alerts"][0]["id"].endswith(":x")


def test_parcel_alerts_no_location_returns_empty():
    parcel = {"id": "urn:ngsi-ld:AgriParcel:t:2"}  # no location
    with patch("app.routers.alerts.requests.get", return_value=_resp(200, parcel)):
        r = _client().get(
            "/api/weather/parcel/urn:ngsi-ld:AgriParcel:t:2/alerts",
            headers={"X-Tenant-ID": "acmefarm"},
        )
    assert r.status_code == 200 and r.json()["count"] == 0


def test_parcel_alerts_requires_tenant():
    r = _client().get("/api/weather/parcel/urn:ngsi-ld:AgriParcel:t:3/alerts")
    assert r.status_code == 401


_PARCEL = {"id": "urn:ngsi-ld:AgriParcel:t:1", "location": {"type": "Point", "coordinates": [-1.64, 42.81]}}


def _status_of(parcel, alerts):
    def fake_get(url, **kw):
        return _resp(*parcel) if "/entities/" in url else _resp(*alerts)

    with patch("app.routers.alerts.requests.get", side_effect=fake_get):
        r = _client().get(
            "/api/weather/parcel/urn:ngsi-ld:AgriParcel:t:1/alerts", headers={"X-Tenant-ID": "acmefarm"}
        )
    return r.status_code, r.json().get("alerts")


def test_parcel_alerts_empty_only_when_the_broker_says_so():
    assert _status_of((200, _PARCEL), (200, [])) == (200, [])


def test_parcel_alerts_broker_error_is_not_an_empty_list():
    assert _status_of((503, {}), (200, [])) == (502, None)
    assert _status_of((200, _PARCEL), (500, {})) == (502, None)


def test_parcel_alerts_unknown_parcel_is_404():
    assert _status_of((404, {}), (200, [])) == (404, None)


# Orion-LD's answer to a query on a tenant that holds nothing yet (captured from a real broker).
_NO_TENANT = {
    "type": "https://uri.etsi.org/ngsi-ld/errors/NonExistingTenant",
    "title": "No such tenant",
    "detail": "shared",
}


def test_no_alert_ever_stored_is_an_empty_list():
    assert _status_of((200, _PARCEL), (404, _NO_TENANT)) == (200, [])
    with patch("app.routers.alerts.requests.get", return_value=_resp(404, _NO_TENANT)):
        r = _client().get("/api/weather/alerts", headers={"X-Tenant-ID": "acmefarm"})
    assert (r.status_code, r.json()["alerts"]) == (200, [])


def test_another_404_on_the_alert_query_is_an_error():
    assert _status_of((200, _PARCEL), (404, {"title": "x"})) == (502, None)
    assert _status_of((200, _PARCEL), (404, ["x"])) == (502, None)


def test_parcel_read_on_an_unknown_tenant_is_404():
    assert _status_of((404, _NO_TENANT), (200, [])) == (404, None)
