"""Ids read back from the broker are only followed when they are ids."""

import os
import sys
from unittest.mock import MagicMock, patch
from urllib.parse import unquote

import pytest

os.environ.setdefault("POSTGRES_URL", "postgresql://test:test@localhost:5432/test")
os.environ.setdefault("ORION_URL", "http://orion:1026")
os.environ.setdefault("INTERNAL_SERVICE_SECRET", "test-secret")

_test_dir = os.path.dirname(os.path.abspath(__file__))
_svc_dir = os.path.normpath(os.path.join(_test_dir, ".."))
_services_dir = os.path.normpath(os.path.join(_svc_dir, ".."))
for _p in (_svc_dir, _services_dir, os.path.join(_services_dir, "common")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

_common_mock = MagicMock()
_common_mock.require_auth = lambda f=None, **kw: f if f else (lambda g: g)
_common_mock.inject_fiware_headers = lambda h, *a, **kw: dict(h)
for _mod in ("common", "common.auth_middleware", "common.api_errors", "common.ngsi_headers",
             "common.ngsi_payload_guard"):
    sys.modules.setdefault(_mod, _common_mock)

from flask import Flask, g  # noqa: E402

from blueprints import calibration, entities  # noqa: E402


PARCEL = "urn:ngsi-ld:AgriParcel:0f3c2a1e-5b7d-4c9a-8e21-6d4f0a9b3c55"
GOOD = "urn:ngsi-ld:AgriParcel:zone-1"
STORED = ["urn:ngsi-ld:AgriParcel:x/../../subscriptions/s1", "urn:ngsi-ld:AgriParcel:x/attrs/name", "urn:a?attrs=x", "urn:a#x", "urn:a%2F..", "..", "urn:a\n", 7, None]

app = Flask(__name__)


@app.before_request
def _tenant():
    g.tenant = "tenant-a"
    g.tenant_id = "tenant-a"


app.register_blueprint(entities.entities_bp)
app.register_blueprint(calibration.calibration_bp)


def _resp(status, payload=None):
    r = MagicMock()
    r.status_code = status
    r.text = ""
    r.json.return_value = payload
    return r


AUTH = {"headers": {"Authorization": "Bearer t"}, "environ_base": {"HTTP_COOKIE": "nkz_token=t"}}


def _paths(mock):
    return [unquote(c.args[0].split("/ngsi-ld/v1/entities", 1)[1]) for c in mock.call_args_list]


@pytest.mark.parametrize("stored", STORED)
def test_only_well_formed_zone_ids_are_deleted_with_their_parcel(stored):
    zones = [{"id": GOOD}, {"id": stored}]
    get = MagicMock(side_effect=[_resp(200, {"id": PARCEL, "type": "AgriParcel"}), _resp(200, zones)])
    delete = MagicMock(return_value=_resp(204))
    with patch.object(entities.requests, "get", get), patch.object(entities.requests, "delete", delete), \
            patch.object(entities, "inject_fiware_headers", lambda h, *a, **kw: dict(h)):
        resp = app.test_client().delete(f"/entities/parcels/{PARCEL}", **AUTH)
    assert resp.status_code in (200, 204), resp.get_data(as_text=True)[:200]
    assert _paths(delete) == [f"/{GOOD}", f"/{PARCEL}"]


@pytest.mark.parametrize("stored", [s for s in STORED if s not in ("urn:a\n", 7)])  # these are stripped or cast to an id
def test_a_weather_location_is_followed_only_to_an_entity_id(stored):
    observed = {"id": "urn:ngsi-ld:WeatherObserved:w1", "type": "WeatherObserved",
                "locatedAt": {"type": "Relationship", "object": stored}}
    get = MagicMock(return_value=_resp(200, observed))
    with patch.object(entities.requests, "get", get), \
            patch.object(entities, "inject_fiware_headers", lambda h, *a, **kw: dict(h)):
        assert entities._resolve_urn_to_timeseries_entity_id("tenant-a", observed["id"]) == (None, "no_location")
    assert _paths(get) == [f"/{observed['id']}"]


def test_a_weather_location_that_is_an_id_is_followed():
    observed = {"id": "urn:ngsi-ld:WeatherObserved:w1", "type": "WeatherObserved",
                "locatedAt": {"type": "Relationship", "object": GOOD}}
    get = MagicMock(side_effect=[_resp(200, observed), _resp(404)])
    with patch.object(entities.requests, "get", get), \
            patch.object(entities, "inject_fiware_headers", lambda h, *a, **kw: dict(h)):
        entities._resolve_urn_to_timeseries_entity_id("tenant-a", observed["id"])
    assert _paths(get) == [f"/{observed['id']}", f"/{GOOD}"]


@pytest.mark.parametrize("stored", STORED)
def test_only_well_formed_alert_ids_are_resolved(stored):
    alerts = [{"id": "urn:ngsi-ld:Alert:a1"}, {"id": stored}]
    get = MagicMock(return_value=_resp(200, alerts))
    patch_ = MagicMock(return_value=_resp(204))
    with patch.object(calibration.requests, "get", get), patch.object(calibration.requests, "patch", patch_), \
            patch.object(calibration, "inject_fiware_headers", lambda h, *a, **kw: dict(h)):
        resp = app.test_client().patch(
            "/api/entities/sensors/urn:ngsi-ld:Device:s1/reliability", json={"reliabilityStatus": "optimal"},
            headers={"X-Internal-Service-Secret": "test-secret", "X-Tenant-ID": "tenant-a"})
    assert resp.status_code == 200
    assert _paths(patch_) == ["/urn:ngsi-ld:Device:s1/attrs", "/urn:ngsi-ld:Alert:a1/attrs"]


def test_a_plant_parcel_id_is_one_line():
    assert entities._PARCEL_ID_RE.fullmatch("p-1")
    resp = app.test_client().post("/entities/plants", json={"parcel_id": "p-1\n", "plants": []}, **AUTH)
    assert resp.status_code == 400
