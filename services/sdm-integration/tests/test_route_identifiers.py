"""Ids that reach the broker are only ids."""

import functools
import logging
import os
import sys
from pathlib import Path

import pytest

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_SVC_DIR = os.path.normpath(os.path.join(_TEST_DIR, ".."))
_SERVICES_DIR = os.path.normpath(os.path.join(_SVC_DIR, ".."))
_COMMON_DIR = os.path.join(_SERVICES_DIR, "common")
_REPO_ROOT = Path(_SERVICES_DIR).parent
for _p in [_SVC_DIR, _SERVICES_DIR, _COMMON_DIR]:
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)


@pytest.fixture(scope="module")
def sdm():
    """Import sdm_api with auth stubbed, then restore every global touched."""
    from flask import g

    mp = pytest.MonkeyPatch()
    mp.setenv("ORION_URL", "http://orion.invalid:1026")
    mp.setenv("MONGODB_URL", "mongodb://localhost:1/x")
    mp.setenv("CORS_ORIGINS", "https://app.invalid")
    mp.delenv("CSRF_GUARD_ENFORCE", raising=False)
    saved = sys.modules.pop("sdm_api", None)

    import auth_middleware

    def fake_auth(f):
        @functools.wraps(f)
        def wrapper(*a, **k):
            g.tenant = "tenant-a"
            g.farmer_id = "user-1"
            g.user_roles = frozenset({"TechnicalConsultant"})
            return f(*a, **k)

        return wrapper

    mp.setattr(auth_middleware, "require_auth", fake_auth)
    import sdm_api

    yield sdm_api

    sys.modules.pop("sdm_api", None)
    if saved is not None:
        sys.modules["sdm_api"] = saved
    mp.undo()


@pytest.fixture
def client(sdm):
    c = sdm.app.test_client()
    c.set_cookie("nkz_token", "t")
    return c


from urllib.parse import quote  # noqa: E402

GOOD = ["urn:ngsi-ld:Device:tenant-a:logger:1", "urn:ngsi-ld:Device:a b", "urn:ngsi-ld:Device:ñ", "urn:ngsi-ld:Device:gw-0123456789ab"]
OTHER = ["urn:a:b?attrs=x", "urn:a:b#x", 'urn:a:b"', "urn:a:b\\", "urn:a:b%00", "urn:a:b%3Fx", "urn:a:b%2F..%2Fc", ".."]


class _Upstream:
    status_code = 404
    text = ""

    def json(self):
        return {}


@pytest.fixture
def broker(monkeypatch, sdm):
    calls = []

    def fake(*a, **k):
        calls.append((a, k))
        return _Upstream()

    for name in ("post", "get", "patch", "put", "delete", "request"):
        monkeypatch.setattr(sdm.requests, name, fake)
    return calls


PATHS = [
    "/sdm/entities/Device/instances/urn:ngsi-ld:Device:tenant-a:d1",
    "/sdm/entities/Device/batch",
    "/sdm/entities/urn:ngsi-ld:Device:tenant-a:d1/iot/regenerate-key",
    "/sdm/entities/urn:ngsi-ld:Device:tenant-a:d1/iot/details",
]


@pytest.mark.parametrize("method", ["get", "post", "put", "patch", "delete"])
@pytest.mark.parametrize("path", PATHS)
def test_one_entity_is_not_served_here(client, broker, method, path):
    resp = getattr(client, method)(path, json={"entities": [{"name": "x"}], "n": {"type": "Property", "value": 1}})
    assert resp.status_code == 404
    assert broker == []


def test_the_entity_routes(sdm):
    """A new route by entity id needs its own role and type checks: add it here with them."""
    served = {(rule.rule, method) for rule in sdm.app.url_map.iter_rules() if rule.rule.startswith("/sdm/entities")
              for method in rule.methods - {"HEAD", "OPTIONS"}}
    assert served == {
        ("/sdm/entities", "GET"),
        ("/sdm/entities/<entity_type>", "GET"),
        ("/sdm/entities/<entity_type>/instances", "GET"),
        ("/sdm/entities/<entity_type>/instances", "POST"),
    }


@pytest.mark.parametrize("entity_id", GOOD)
def test_well_formed_ids_are_created(client, broker, monkeypatch, sdm, entity_id):
    entity_id = entity_id.replace(":Device:", ":Building:")
    monkeypatch.setattr(sdm, "_check_tenant_limits", lambda tenant, entity_type: True)
    client.post("/sdm/entities/Building/instances", json={"id": entity_id, "name": "x"})
    assert broker[0][1]["json"]["id"] == entity_id


@pytest.mark.parametrize("entity_type", ['Device"', "Dev?ice", "Device%23"])
def test_other_types_are_refused(client, broker, entity_type):
    assert client.get(f"/sdm/entities/{quote(entity_type, safe='')}/instances").status_code == 400
    assert broker == []


def test_preflight_is_not_judged(client):
    assert client.options("/sdm/entities/Dev%3Fice/instances").status_code != 400


@pytest.mark.parametrize("entity_id", OTHER + ["urn:ngsi-ld:Device:x/../../subscriptions/s1", "x/y"])
def test_other_body_ids_are_refused_on_create(client, broker, monkeypatch, sdm, entity_id):
    monkeypatch.setattr(sdm, "_check_tenant_limits", lambda tenant, entity_type: True)
    resp = client.post("/sdm/entities/Building/instances", json={"id": entity_id, "name": "x"})
    assert resp.status_code == 400
    assert resp.get_json() == {"error": "Invalid identifier"}
    assert broker == []
