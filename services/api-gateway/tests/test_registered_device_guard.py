"""A registered sensor's Device is removed or replaced only through the sensors API.

Its IoT Agent device, datalogger link and broker ACL entry go with it; a direct DELETE or PUT
of the entity would leave them behind. Attribute edits stay open: the entity editor uses them.
"""

import json

import pytest

from device_guard import is_registered_device_id

IRI = "https://example.org/n"
VALUE = {"type": "Property", "value": 1}
DEVICE = "urn:ngsi-ld:Device:acme:S1"
ENCODED = "urn%3Angsi-ld%3ADevice%3Aacme%3AS1"
DOUBLE = "urn%253Angsi-ld%253ADevice%253Aacme%253AS1"


@pytest.mark.parametrize("entity_id", [
    DEVICE, "urn:ngsi-ld:Device:demo-coop:air-02", "urn:ngsi-ld:Device:t1:a.b_c-9", ENCODED, DOUBLE,
])
def test_registered_shapes(entity_id):
    assert is_registered_device_id(entity_id) is True


@pytest.mark.parametrize("entity_id", [
    "urn:ngsi-ld:Device:S1", "urn:ngsi-ld:Device:acme:sub:S1", "urn:ngsi-ld:Device:Acme:S1",
    "urn:ngsi-ld:Device:acme:", "urn:ngsi-ld:Device:acme:" + "x" * 65, "urn:ngsi-ld:Device:acme:a b",
    "urn:ngsi-ld:ManufacturingMachine:acme:T1", "urn:ngsi-ld:AgriCrop:acme:c1", "urn:ngsi-ld:DeviceX:acme:S1", "",
])
def test_other_ids(entity_id):
    assert is_registered_device_id(entity_id) is False


def test_an_id_that_never_settles_is_treated_as_registered():
    deep = "urn%" + "25" * 6 + "3Angsi-ld:Device:acme:S1"  # seven decodes; the reader stops at five
    assert is_registered_device_id(deep) is True


class _Upstream:
    content = b""
    status_code = 204
    headers = {}
    text = ""


@pytest.fixture
def calls(monkeypatch):
    import fiware_api_gateway as gw

    seen = []
    for method in ("get", "post", "put", "patch", "delete"):
        monkeypatch.setattr(gw.requests, method, lambda url, _m=method, **kw: seen.append((_m, url)) or _Upstream())
    monkeypatch.setattr(gw, "rate_limit", lambda t: True)
    monkeypatch.setattr(
        gw, "validate_jwt_token",
        lambda t, **k: {"tenant_id": "acme", "realm_access": {"roles": ["TenantAdmin"]}} if t == "user" else None,
    )
    monkeypatch.setattr(gw, "extract_tenant_id", lambda p: "acme")
    return seen


def _send(client, method, path, body=None, headers=None):
    kw = {"headers": {"Authorization": "Bearer user", **(headers or {})}}
    if body is not None:
        kw.update(data=json.dumps(body), content_type="application/ld+json")
    return getattr(client, method)(path, **kw)


ENTITY_BODY = {"id": DEVICE, "type": "Device", "n": VALUE, "@context": {"n": IRI}}


@pytest.mark.parametrize("prefix", ["", "/api"])
@pytest.mark.parametrize("entity_id", [DEVICE, ENCODED, DOUBLE])
@pytest.mark.parametrize("method,body", [("delete", None), ("put", ENTITY_BODY)])
def test_removing_or_replacing_a_registered_device_is_refused(client, calls, prefix, entity_id, method, body):
    resp = _send(client, method, f"{prefix}/ngsi-ld/v1/entities/{entity_id}", body)
    assert resp.status_code == 403
    assert "/api/sensors/devices/" in resp.get_json()["hint"]
    assert calls == []


@pytest.mark.parametrize("method,suffix,body", [
    ("patch", "", {"name": VALUE, "@context": {"name": IRI}}),
    ("patch", "/attrs", {"name": VALUE, "@context": {"name": IRI}}),
    ("delete", "/attrs/name", None),
])
def test_attribute_edits_of_a_registered_device_are_forwarded(client, calls, method, suffix, body):
    resp = _send(client, method, f"/ngsi-ld/v1/entities/{DEVICE}{suffix}", body)
    assert resp.status_code == 204
    assert [m for m, _ in calls] == [method]


@pytest.mark.parametrize("entity_id", [
    "urn:ngsi-ld:Device:acme:sub:S1", "urn:ngsi-ld:ManufacturingMachine:acme:T1", "urn:ngsi-ld:AgriCrop:acme:c1",
])
def test_other_entities_are_still_deleted_directly(client, calls, entity_id):
    resp = _send(client, "delete", f"/ngsi-ld/v1/entities/{entity_id}")
    assert resp.status_code == 204
    assert [m for m, _ in calls] == ["delete"]


def test_an_internal_service_may_delete_it(client, calls, monkeypatch):
    monkeypatch.setenv("INTERNAL_SERVICE_SECRET", "svc-secret")
    resp = _send(client, "delete", f"/ngsi-ld/v1/entities/{DEVICE}", headers={"X-Internal-Service-Secret": "svc-secret"})
    assert resp.status_code == 204
    assert [m for m, _ in calls] == ["delete"]


def test_a_gateway_device_is_refused_too(client, calls):
    # A gateway's Device has the registered shape; entity-manager writes it, never a direct delete.
    resp = _send(client, "delete", "/ngsi-ld/v1/entities/urn:ngsi-ld:Device:acme:gw-0a1b2c3d4e5f")
    assert resp.status_code == 403
    assert calls == []


@pytest.mark.parametrize("prefix", ["", "/api"])
@pytest.mark.parametrize("operation", ["delete", "upsert", "update", "create"])
def test_batch_operations_never_reach_the_broker(client, calls, prefix, operation):
    body = [DEVICE] if operation == "delete" else [ENTITY_BODY]
    resp = _send(client, "post", f"{prefix}/ngsi-ld/v1/entityOperations/{operation}", body)
    assert resp.status_code in (403, 404, 405)
    assert calls == []
