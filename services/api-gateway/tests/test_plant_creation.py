"""Plants are created only by entity-manager; editing and deleting them stays open."""

import json

import pytest
from parcel_guard import creates_plant_id, declares_plant

from tests.test_parcel_guard import PREFIXES, _Upstream, writes  # noqa: F401

PLANT_IRI = "https://nkz-os.org/ns/AgriPlant"
PLANT_BODIES = [
    {"type": "AgriPlant"},
    {"@type": "AgriPlant"},
    {"type": PLANT_IRI},
    {"type": "nkz:AgriPlant"},
    {"type": "Foo", "@context": {"Foo": PLANT_IRI}},
    {"type": "Foo", "@context": {"x": "https://nkz-os.org/ns/", "Foo": "x:AgriPlant"}},
]
OTHER_BODIES = [{"type": "AgriPlantSample"}, {"type": "Device"}, {"type": "AgriTree"}]
REFUSED = {"error": "AgriPlant entities must be created through entity-manager API", "hint": "Use POST /api/entities/plants"}


@pytest.mark.parametrize("body", PLANT_BODIES)
def test_declares_plant(body):
    assert declares_plant(body) is True


@pytest.mark.parametrize("body", OTHER_BODIES)
def test_does_not_declare_plant(body):
    assert declares_plant(body) is False


def test_creates_plant_id():
    assert creates_plant_id({"id": "urn:ngsi-ld:AgriPlant:1", "type": "Device"}) is True
    assert creates_plant_id({"id": "urn:ngsi-ld:AgriPlantSample:1"}) is False


@pytest.mark.parametrize("prefix", PREFIXES)
@pytest.mark.parametrize("body", PLANT_BODIES + [{"type": "Device", "id": "urn:ngsi-ld:AgriPlant:1"}])
def test_plant_creation_is_refused(writes, prefix, body):
    client, calls = writes
    entity = {"id": "urn:ngsi-ld:Probe:1", **body}
    resp = client.post(prefix, data=json.dumps(entity), content_type="application/json")
    assert resp.status_code == 403
    assert resp.get_json() == REFUSED
    assert calls == []


@pytest.mark.parametrize("prefix", PREFIXES)
def test_plants_are_still_edited_directly(writes, prefix):
    client, calls = writes
    plant = "urn:ngsi-ld:AgriPlant:tenant-a:p1"
    fragment = {"name": {"type": "Property", "value": "Olivo 3"}}
    assert client.patch(f"{prefix}/{plant}/attrs", json=fragment).status_code == 201
    assert client.patch(f"{prefix}/{plant}", json={"type": "AgriPlant", **fragment}).status_code == 201
    assert len(calls) == 2


def test_entity_manager_still_creates_plants(writes, monkeypatch):
    client, calls = writes
    monkeypatch.setenv("INTERNAL_SERVICE_SECRET", "s3cret-for-tests")
    resp = client.post(PREFIXES[0], json={"id": "urn:ngsi-ld:AgriPlant:1", "type": "AgriPlant"},
                       headers={"X-Internal-Service-Secret": "s3cret-for-tests"})
    assert resp.status_code == 201
    assert len(calls) == 1
