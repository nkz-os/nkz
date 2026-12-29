"""Browser -> gateway -> sdm-integration: the roles sdm-integration checks are the caller's own.

Both real apps, joined in process, and a signed token. Replaced: the key server, the
tenant's suspension and rate checks, Mongo, and what sdm-integration sends to the broker.
"""

import importlib
import os
import sys
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import jwt
import pytest
import requests
from cryptography.hazmat.primitives.asymmetric import rsa

SDM_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sdm-integration")
MQTT = {"api_key": "k1", "device_id": "d1", "topics": {"publish_data": "/k1/d1/attrs"}}
BODY = {
    "name": "a1",
    "hasDeviceProfile": {"type": "Relationship", "object": "urn:ngsi-ld:DeviceProfile:p1"},
    "location": {"type": "GeoProperty", "value": {"type": "Point", "coordinates": [1.0, 2.0]}},
    "controlledAsset": {"type": "Relationship", "object": ["urn:ngsi-ld:AgriParcel:p1"]},
}
ORIGIN = "https://app.invalid"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def path(monkeypatch):
    for name, value in {
        "ORION_URL": "http://orion.invalid:1026", "KEYCLOAK_URL": "http://keycloak.invalid:8080",
        "CONTEXT_URL": "http://context.invalid/c.jsonld", "MONGODB_URL": "mongodb://localhost:1/x",
        "POSTGRES_URL": "postgresql://localhost:1/x", "HMAC_SECRET": "test-hmac-secret",
        "KEYCLOAK_REALM": "nekazari", "CORS_ORIGINS": ORIGIN}.items():
        monkeypatch.setenv(name, value)
    for name in ("psycopg2", "psycopg2.extras", "pymongo", "pymongo.collection", "pymongo.errors",
                 "bson", "bson.errors"):
        monkeypatch.setitem(sys.modules, name, MagicMock())
    import keycloak_auth

    importlib.reload(keycloak_auth)
    import fiware_api_gateway as gw

    importlib.reload(gw)
    # services/common has a module with one of these names.
    names = ("sdm_api", "auth_middleware", "device_profiles")
    saved = {n: sys.modules.pop(n, None) for n in names}
    monkeypatch.syspath_prepend(SDM_DIR)
    import sdm_api

    assert os.path.dirname(os.path.abspath(sys.modules["auth_middleware"].__file__)) == SDM_DIR
    signing_key = SimpleNamespace(key=KEY.public_key())
    monkeypatch.setattr(keycloak_auth, "get_jwks_client",
                        lambda: SimpleNamespace(get_signing_key_from_jwt=lambda t: signing_key))
    monkeypatch.setattr(gw, "_is_tenant_suspended", lambda t: False)
    monkeypatch.setattr(gw, "rate_limit", lambda t: True)

    broker = MagicMock(return_value=MagicMock(status_code=201, text=""))
    monkeypatch.setattr(sdm_api, "requests", SimpleNamespace(post=broker, exceptions=requests.exceptions))
    monkeypatch.setattr(sdm_api, "_check_tenant_limits", lambda *a: True)
    monkeypatch.setattr(sdm_api, "provision_iot_device",
                        lambda **kw: {"provisioned": True, "mqtt": MQTT, "api_key": "k1", "error": None})
    hops = []

    def forward(method, url, headers, params, json, timeout):
        hops.append(headers)
        sub = "/sdm/" + url.split("/sdm/", 1)[1]
        r = sdm_api.app.test_client().open(sub, method=method, headers=headers, query_string=params, json=json)
        out = requests.Response()
        out.status_code, out._content = r.status_code, r.data
        out.headers.update(dict(r.headers))
        return out

    monkeypatch.setattr(gw, "requests", SimpleNamespace(request=forward, exceptions=requests.exceptions))

    def token(*roles):
        return jwt.encode({"iss": "http://keycloak.invalid:8080/auth/realms/nekazari", "azp": "nekazari-frontend", "sub": "u1", "preferred_username": "u1",
                           "exp": int(time.time()) + 300, "tenant_id": "test-tenant",
                           "realm_access": {"roles": ["offline_access", *roles]}}, KEY, algorithm="RS256")

    yield SimpleNamespace(client=gw.app.test_client(), token=token, hops=hops, broker=broker)

    for n in names:
        sys.modules.pop(n, None)
        if saved[n] is not None:
            sys.modules[n] = saved[n]


def _create(path, token, *, cookie=False, entity_type="Device"):
    headers = {"Origin": ORIGIN}
    if cookie:
        path.client.set_cookie("nkz_token", token)
    else:
        headers["Authorization"] = f"Bearer {token}"
    return path.client.post(f"/api/sdm/entities/{entity_type}/instances", headers=headers, json=BODY)


@pytest.mark.parametrize("signed", ["false", "true"])
@pytest.mark.parametrize("cookie", [True, False], ids=["cookie", "header"])
@pytest.mark.parametrize("role", ["PlatformAdmin", "TenantAdmin", "TechnicalConsultant"])
def test_an_installer_creates_a_device_through_the_gateway(path, monkeypatch, role, cookie, signed):
    monkeypatch.setenv("REQUIRE_HMAC_SIGNATURE", signed)
    token = path.token(role)
    resp = _create(path, token, cookie=cookie)
    assert resp.status_code == 201, resp.get_data(as_text=True)
    assert resp.get_json()["mqtt_credentials"] == MQTT
    (hop,) = path.hops
    assert hop["Authorization"] == f"Bearer {token}"
    assert "X-Delegated-Tenant-ID" not in hop
    assert path.broker.called


@pytest.mark.parametrize("cookie", [True, False], ids=["cookie", "header"])
@pytest.mark.parametrize("role", ["Farmer", "DeviceManager"])
def test_another_role_does_not(path, role, cookie):
    resp = _create(path, path.token(role), cookie=cookie)
    assert resp.status_code == 403
    assert len(path.hops) == 1
    assert not path.broker.called


def test_another_role_creates_other_types_without_the_connection_data(path):
    resp = _create(path, path.token("Farmer"), entity_type="LivestockAnimal")
    assert resp.status_code == 201
    assert not {"mqtt_credentials", "api_key", "mqtt_topics"} & set(resp.get_json())


def test_an_access_key_does_not_reach_the_service(path):
    assert _create(path, "nkz_pat_x").status_code == 401
    assert path.hops == []
