"""Plants are created only by entity-manager."""

import os
import sys

import pytest

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_SVC_DIR = os.path.normpath(os.path.join(_TEST_DIR, ".."))
_SERVICES_DIR = os.path.normpath(os.path.join(_SVC_DIR, ".."))
for _p in [_SVC_DIR, _SERVICES_DIR, os.path.join(_SERVICES_DIR, "common")]:
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

from test_route_identifiers import _Upstream, broker, client, sdm  # noqa: E402,F401

REFUSED = {"error": "AgriPlant entities must be created through entity-manager API", "hint": "Use POST /api/entities/plants"}
PLANT = "urn:ngsi-ld:AgriPlant:tenant-a:p1"


@pytest.fixture
def allowed(monkeypatch, sdm):
    monkeypatch.setattr(sdm, "_check_tenant_limits", lambda tenant, entity_type: True)


@pytest.mark.parametrize("entity_type", ["AgriPlant", "nkz:AgriPlant"])
def test_plant_creation_is_refused(client, broker, allowed, entity_type):
    resp = client.post(f"/sdm/entities/{entity_type}/instances", json={"name": "x"})
    assert resp.status_code == 403
    assert resp.get_json() == REFUSED
    assert broker == []


@pytest.mark.parametrize("body", [{"type": "AgriPlant"}, {"id": PLANT}])
def test_a_plant_is_not_created_under_another_type(client, broker, allowed, body):
    assert client.post("/sdm/entities/Building/instances", json={"name": "x", **body}).status_code == 403
    assert broker == []
