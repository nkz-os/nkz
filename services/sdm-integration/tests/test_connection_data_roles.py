"""The connection data of a new device goes only to the roles that register sensors."""

import ast
import os
import re
import sys
from unittest.mock import MagicMock, patch
from urllib.parse import quote

import pytest

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_SVC_DIR = os.path.normpath(os.path.join(_TEST_DIR, ".."))
_SERVICES_DIR = os.path.normpath(os.path.join(_SVC_DIR, ".."))
for _p in [_SVC_DIR, _SERVICES_DIR, os.path.join(_SERVICES_DIR, "common")]:
    if _p not in sys.path:
        sys.path.insert(0, _p)

KEY = "tenant-connection-key"
MQTT = {"api_key": KEY, "device_id": "d1", "topics": {"publish_data": f"/{KEY}/d1/attrs"}}
BODY = {
    "name": "a1",
    "hasDeviceProfile": {"type": "Relationship", "object": "urn:ngsi-ld:DeviceProfile:p1"},
    "location": {"type": "GeoProperty", "value": {"type": "Point", "coordinates": [1.0, 2.0]}},
    "controlledAsset": {"type": "Relationship", "object": ["urn:ngsi-ld:AgriParcel:p1"]},
}
INSTALLERS = ["PlatformAdmin", "TenantAdmin", "TechnicalConsultant"]


@pytest.fixture(scope="module")
def sdm():
    """sdm_api with the service's own require_auth; only the token check is replaced."""
    mp = pytest.MonkeyPatch()
    mp.setenv("ORION_URL", "http://orion.invalid:1026")
    mp.setenv("MONGODB_URL", "mongodb://localhost:1/x")
    mp.setenv("CORS_ORIGINS", "https://app.invalid")
    mp.delenv("REQUIRE_HMAC_SIGNATURE", raising=False)
    names = ("sdm_api", "auth_middleware", "device_profiles")
    saved = {n: sys.modules.pop(n, None) for n in names}
    # First, as in the image: services/common has a module with the same name.
    mp.syspath_prepend(_SVC_DIR)
    import auth_middleware

    assert os.path.dirname(os.path.abspath(auth_middleware.__file__)) == _SVC_DIR
    mp.setattr(auth_middleware, "KEYCLOAK_AUTH_AVAILABLE", True)
    # The token is the comma-separated list of roles; "none" has no realm_access at all.
    mp.setattr(auth_middleware, "validate_keycloak_token", lambda t: {
        "sub": "u1", "tenant_id": "test-tenant",
        **({} if t == "none" else {"realm_access": {"roles": t.split(",")}})})
    mp.setattr(auth_middleware, "extract_tenant_id", lambda p: p["tenant_id"])
    import sdm_api

    yield sdm_api

    for n in names:
        sys.modules.pop(n, None)
        if saved[n] is not None:
            sys.modules[n] = saved[n]
    mp.undo()


def _create(sdm, token, entity_type="LivestockAnimal"):
    with patch.object(sdm.requests, "post", return_value=MagicMock(status_code=201, text="")) as post, \
         patch.object(sdm, "provision_iot_device", return_value={
             "provisioned": True, "mqtt": MQTT, "api_key": KEY, "error": None}) as prov, \
         patch.object(sdm, "_check_tenant_limits", return_value=True):
        resp = sdm.app.test_client().post(
            f"/sdm/entities/{entity_type}/instances", headers={"Authorization": f"Bearer {token}"}, json=BODY)
    assert post.called and prov.called
    return resp


@pytest.mark.parametrize("entity_type", ["LivestockAnimal", "Sensor", "ManufacturingMachine"])
@pytest.mark.parametrize("token", ["Farmer", "GestorCUE", "offline_access,Farmer", "tenantadmin", "none"])
def test_other_roles_create_without_the_connection_data(sdm, token, entity_type):
    resp = _create(sdm, token, entity_type)
    body = resp.get_json()
    assert resp.status_code == 201
    assert body["iot_provisioning"] == {"provisioned": True, "status": "ready"}
    assert not {"mqtt_credentials", "api_key", "mqtt_topics"} & set(body)
    assert KEY not in resp.get_data(as_text=True)


@pytest.mark.parametrize("role", INSTALLERS)
def test_an_installer_still_gets_it(sdm, role):
    resp = _create(sdm, f"Farmer,{role}")
    body = resp.get_json()
    assert resp.status_code == 201
    assert (body["mqtt_credentials"], body["api_key"], body["mqtt_topics"]) == (MQTT, KEY, MQTT["topics"])


@pytest.mark.parametrize("entity_type", ["Device", "sdm:Device"])
@pytest.mark.parametrize("token", ["Farmer", "GestorCUE", "offline_access,Farmer", "tenantadmin", "none"])
def test_other_roles_do_not_create_a_device(sdm, token, entity_type):
    with patch.object(sdm, "requests") as requests, patch.object(sdm, "provision_iot_device") as prov, \
         patch.object(sdm, "_check_tenant_limits", return_value=True):
        resp = sdm.app.test_client().post(
            f"/sdm/entities/{entity_type}/instances", headers={"Authorization": f"Bearer {token}"}, json=BODY)
    assert resp.status_code == 403
    assert resp.get_json() == {"error": "Insufficient permissions"}
    assert requests.method_calls == []
    prov.assert_not_called()


IRI = "https://smartdatamodels.org/dataModel.Device/Device"
NAMES_DEVICE = [
    {"type": "Device"},
    {"@type": "Device"},
    {"type": ["Sensor", "Device"]},
    {"type": IRI},
    {"type": "sdm:Device"},
    {"type": "Thing", "@context": {"Thing": IRI}},
]


@pytest.mark.parametrize("entity_type", ["Building", "Sensor"])
@pytest.mark.parametrize("extra", NAMES_DEVICE)
def test_a_device_named_in_the_body_is_refused_too(sdm, entity_type, extra):
    with patch.object(sdm, "requests") as requests, patch.object(sdm, "provision_iot_device") as prov, \
         patch.object(sdm, "_check_tenant_limits", return_value=True):
        resp = sdm.app.test_client().post(
            f"/sdm/entities/{entity_type}/instances", headers={"Authorization": "Bearer Farmer"}, json={**BODY, **extra})
    assert resp.status_code == 403
    assert resp.get_json() == {"error": "Insufficient permissions"}
    assert requests.method_calls == []
    prov.assert_not_called()


@pytest.mark.parametrize("token", ["Farmer", "TenantAdmin"])
def test_a_full_iri_in_the_url_matches_no_route(sdm, token):
    with patch.object(sdm, "requests") as requests:
        resp = sdm.app.test_client().post(
            f"/sdm/entities/{quote(IRI, safe='')}/instances", headers={"Authorization": f"Bearer {token}"}, json=BODY)
    assert resp.status_code == 404
    assert requests.method_calls == []


def _post(sdm, token, entity_type, **extra):
    """Status, broker calls and provisioning of a creation with an agent that accepts it."""
    with patch.object(sdm, "requests") as requests, patch.object(sdm, "provision_iot_device", return_value={
             "provisioned": True, "mqtt": MQTT, "api_key": KEY, "error": None}) as prov, \
         patch.object(sdm, "_check_tenant_limits", return_value=True):
        requests.post.return_value = MagicMock(status_code=201, text="")
        resp = sdm.app.test_client().post(
            f"/sdm/entities/{entity_type}/instances", headers={"Authorization": f"Bearer {token}"}, json={**BODY, **extra})
    return resp.status_code, requests.method_calls, prov


@pytest.mark.parametrize("entity_id", ["d1", "urn:ngsi-ld:ManufacturingMachine:d1",
                                       "urn:ngsi-ld:ManufacturingMachine:test-tenant:d1"])
def test_other_roles_do_not_choose_the_device_id(sdm, entity_id):
    status, calls, prov = _post(sdm, "Farmer", "ManufacturingMachine", id=entity_id)
    assert (status, calls) == (403, [])
    prov.assert_not_called()


@pytest.mark.parametrize("token", ["Farmer", "TenantAdmin"])
@pytest.mark.parametrize("entity_type", ["ManufacturingMachine", "Building"])
@pytest.mark.parametrize("entity_id", ["urn:ngsi-ld:Device:test-tenant:d1", "urn:ngsi-ld:Sensor:d1", "urn:ngsi-ld:d1"])
def test_an_id_of_another_type_is_refused(sdm, token, entity_type, entity_id):
    status, calls, prov = _post(sdm, token, entity_type, id=entity_id)
    assert (status, calls) == (400, [])
    prov.assert_not_called()


@pytest.mark.parametrize("token", ["Farmer", "TenantAdmin"])
@pytest.mark.parametrize("entity_id", ["urn:ngsi-ld:", "urn:ngsi-ld:Building", "urn:ngsi-ld:Building:",
                                       "urn:ngsi-ld:Building::b1", ":", "b1:", 7, ["b1"]])
def test_a_malformed_id_is_refused(sdm, token, entity_id):
    status, calls, prov = _post(sdm, token, "Building", id=entity_id)
    assert (status, calls) == (400, [])
    prov.assert_not_called()


@pytest.mark.parametrize("entity_id, stored", [
    ("b1", "urn:ngsi-ld:Building:b1"), ("urn:x", "urn:ngsi-ld:Building:urn:x")])
def test_a_short_id_gets_the_entity_type(sdm, entity_id, stored):
    status, calls, _ = _post(sdm, "Farmer", "Building", id=entity_id)
    assert status == 201
    assert calls[0].kwargs["json"]["id"] == stored


def test_a_farmer_creates_a_machine_without_sending_an_id(sdm):
    status, calls, prov = _post(sdm, "Farmer", "ManufacturingMachine")
    assert status == 201
    created = calls[0].kwargs["json"]
    assert created["type"] == "ManufacturingMachine"
    assert re.fullmatch(r"urn:ngsi-ld:ManufacturingMachine:[0-9a-f]{16}", created["id"])
    assert prov.call_args.kwargs["entity_id"] == created["id"]


def test_the_generated_id_of_a_prefixed_type_is_accepted(sdm):
    status, calls, _ = _post(sdm, "Farmer", "sdm:Building")
    assert status == 201 and calls


def test_an_installer_chooses_the_device_id(sdm):
    status, _, prov = _post(sdm, "TenantAdmin", "ManufacturingMachine", id="urn:ngsi-ld:ManufacturingMachine:d1")
    assert status == 201
    assert prov.call_args.kwargs["entity_id"] == "urn:ngsi-ld:ManufacturingMachine:d1"


def test_other_types_keep_their_own_id(sdm):
    status, calls, _ = _post(sdm, "Farmer", "Building", id="urn:ngsi-ld:Building:b1")
    assert status == 201 and calls


@pytest.mark.parametrize("extra", [{}, {"type": "Sensor"}, {"type": "PhotovoltaicDevice"}])
def test_a_body_that_names_no_device_is_not_affected(sdm, extra):
    with patch.dict(BODY, extra):
        assert _create(sdm, "Farmer", "Sensor").status_code == 201


@pytest.mark.parametrize("role", INSTALLERS)
def test_an_installer_still_creates_a_device(sdm, role):
    assert _create(sdm, role, "Device").status_code == 201


def test_a_type_without_a_device_is_not_affected(sdm):
    with patch.object(sdm.requests, "post", return_value=MagicMock(status_code=201, text="")) as post, \
         patch.object(sdm, "_check_tenant_limits", return_value=True):
        resp = sdm.app.test_client().post(
            "/sdm/entities/Building/instances", headers={"Authorization": "Bearer Farmer"}, json={"name": "b1"})
    assert resp.status_code == 201
    post.assert_called_once()


def test_the_roles_are_those_that_register_sensors():
    from common.installer_roles import INSTALLER_ROLES

    path = os.path.join(_SERVICES_DIR, "entity-manager", "dataloggers.py")
    with open(path, encoding="utf-8") as f:
        found = re.search(r"^INSTALLER_ROLES = frozenset\((\{[^}]*\})\)", f.read(), re.M)
    assert INSTALLER_ROLES == ast.literal_eval(found.group(1)) == set(INSTALLERS)
