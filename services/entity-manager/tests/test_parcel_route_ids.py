"""PATCH and DELETE /entities/parcels/<id> work on entities stored as AgriParcel."""

import inspect
import os
import sys
from unittest.mock import MagicMock, patch
from urllib.parse import quote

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

from blueprints import entities  # noqa: E402
from helpers.route_identifiers import install_identifier_check  # noqa: E402

UUID = "0f3c2a1e-5b7d-4c9a-8e21-6d4f0a9b3c55"
PARCEL = f"urn:ngsi-ld:AgriParcel:{UUID}"
PARCELS = [UUID, PARCEL, "urn:ngsi-ld:AgriParcel:tenant-a:p1", "urn:ngsi-ld:Parcel:p1"]
OTHERS = [("urn:ngsi-ld:Device:tenant-a:s1", "Device"), ("urn:ngsi-ld:AgriParcelOperation:tenant-a:op1", "AgriParcelOperation"),
          ("urn:ngsi-ld:AgriParcel:tenant-a:z1", "AgriParcelZone"), ("urn%3Angsi-ld%3ADevice%3Atenant-a%3As1", "Device"),
          (PARCEL, "https://example.org/AgriParcelZone"), (PARCEL, ["AgriParcel", "Device"])]

app = Flask(__name__)
install_identifier_check(app)


@app.before_request
def _user():
    g.tenant = "tenant-a"


# The views without the auth decorator: which one is loaded depends on the files run before.
app.add_url_rule("/entities/parcels/<parcel_id>", "update", inspect.unwrap(entities.update_parcel), methods=["PATCH"])
app.add_url_rule("/entities/parcels/<parcel_id>", "delete", inspect.unwrap(entities.delete_parcel), methods=["DELETE"])


def _resp(status, body=None):
    r = MagicMock()
    r.status_code = status
    r.text = ""
    r.json.return_value = body
    return r


@pytest.fixture
def orion():
    stored = {"read": _resp(200, {"type": "AgriParcel"})}

    def _get(url, **_):
        return _resp(200, []) if url.endswith("/entities") else stored["read"]

    calls = {"stored": stored, "get": MagicMock(side_effect=_get), "patch": MagicMock(return_value=_resp(204)),
             "delete": MagicMock(return_value=_resp(204))}
    with patch.object(entities.requests, "get", calls["get"]), \
            patch.object(entities.requests, "patch", calls["patch"]), \
            patch.object(entities.requests, "delete", calls["delete"]), \
            patch.object(entities, "inject_fiware_headers", lambda h, *a, **kw: dict(h)):
        yield calls


def _url(entity_id):
    return f"/entities/parcels/{quote(entity_id, safe='')}"


def _unwritten(calls):
    return calls["patch"].call_args_list == [] and calls["delete"].call_args_list == []


def _both(entity_id):
    client = app.test_client()
    return client.patch(_url(entity_id), json={"name": "n"}), client.delete(_url(entity_id))


@pytest.mark.parametrize("entity_id", PARCELS)
def test_a_parcel_is_updated_and_deleted(orion, entity_id):
    client = app.test_client()
    assert client.patch(_url(entity_id), json={"name": "n"}).status_code == 200
    assert client.delete(_url(entity_id)).status_code == 200
    urn = PARCEL if entity_id == UUID else entity_id
    assert orion["patch"].call_args.args[0].endswith(f"/entities/{urn}")
    assert orion["delete"].call_args.args[0].endswith(f"/entities/{urn}")


@pytest.mark.parametrize("entity_id,stored_type", OTHERS)
def test_an_entity_stored_with_another_type_is_not_written(orion, entity_id, stored_type):
    orion["stored"]["read"] = _resp(200, {"id": entity_id, "type": stored_type})
    for resp in _both(entity_id):
        assert resp.status_code == 400
        assert resp.get_json() == {"error": "Not an AgriParcel"}
    assert _unwritten(orion)


def test_an_unknown_parcel_is_not_found(orion):
    orion["stored"]["read"] = _resp(404)
    assert [r.status_code for r in _both(PARCEL)] == [404, 404]
    assert _unwritten(orion)


@pytest.mark.parametrize("read", [_resp(500), _resp(200, []), _resp(200, {}), None])
@pytest.mark.parametrize("entity_id", [PARCEL, UUID])
def test_nothing_is_written_when_the_type_cannot_be_read(orion, read, entity_id):
    if read is None:
        orion["get"].side_effect = entities.requests.ConnectionError("down")
    orion["stored"]["read"] = read
    assert [r.status_code for r in _both(entity_id)] == [502, 502]
    assert _unwritten(orion)


def test_an_id_the_broker_refuses_is_a_bad_request(orion):
    orion["stored"]["read"] = _resp(400, {"title": "Invalid URI - no colon found"})
    assert [r.status_code for r in _both("p1")] == [400, 400]
    assert _unwritten(orion)


def test_a_type_that_is_not_compacted_is_a_failed_read(orion):
    """Without the platform @context the child zones would not be found and would stay behind."""
    orion["stored"]["read"] = _resp(200, {"id": PARCEL, "type": "https://saref.etsi.org/saref4agri/AgriParcel"})
    assert [r.status_code for r in _both(PARCEL)] == [502, 502]
    assert _unwritten(orion)


@pytest.mark.parametrize("value", ["a?b", "a#b", "a%3Fb", "..", 'a"b'])
def test_the_service_refuses_other_ids_before_asking_the_broker(orion, value):
    for resp in _both(value):
        assert resp.status_code == 400
        assert resp.get_json() == {"error": "Invalid identifier"}
    assert orion["get"].call_args_list == [] and _unwritten(orion)


@pytest.mark.parametrize("method", ["patch", "delete"])
def test_the_type_is_asked_first_and_for_the_tenant_of_the_session(orion, method):
    order = []
    for name in ("get", "patch", "delete"):
        orion[name].side_effect = lambda url, _n=name, _f=orion[name].side_effect, **kw: (
            order.append((_n, url.rsplit("/", 1)[1], kw["headers"].get("NGSILD-Tenant"))), _f(url, **kw) if _f else _resp(204))[1]
    with patch.object(entities, "inject_fiware_headers", lambda h, tenant=None, **kw: {**h, "NGSILD-Tenant": tenant}):
        getattr(app.test_client(), method)(_url(PARCEL), **({"json": {"name": "n"}} if method == "patch" else {}))
    assert order[0] == ("get", PARCEL, "tenant-a")
    assert order[-1] == (method, PARCEL, "tenant-a")
