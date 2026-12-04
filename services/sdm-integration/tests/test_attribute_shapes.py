"""Attribute shapes: the same rule as the gateway's, on the writes this service forwards."""

import importlib.util
import os

import pytest

from test_route_identifiers import _SERVICES_DIR, _Upstream, broker, client, sdm  # noqa: E402,F401

_spec = importlib.util.spec_from_file_location(
    "gateway_attribute_cases", os.path.join(_SERVICES_DIR, "api-gateway", "tests", "test_attribute_shapes.py")
)
_cases = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_cases)

INSTANCES = "/sdm/entities/Building/instances"
INSTANCE = INSTANCES + "/urn:ngsi-ld:Building:1"


@pytest.fixture
def allowed(monkeypatch, sdm):
    monkeypatch.setattr(sdm, "_check_tenant_limits", lambda tenant, entity_type: True)


def _typed(attributes):
    """The create route forwards an object with a `type` as it is and wraps anything else as a value."""
    return all(isinstance(value, dict) and "type" in value for value in attributes.values())


@pytest.mark.parametrize("name, attributes", _cases.OTHER_ATTRIBUTES)
def test_other_attributes_are_not_updated(client, broker, name, attributes):
    resp = client.patch(INSTANCE, json={"name": "x", **attributes})
    assert resp.status_code == 400
    assert resp.get_json() == {"error": "Invalid entity body", "attribute": name}
    assert broker == []


@pytest.mark.parametrize("name, attributes", [case for case in _cases.OTHER_ATTRIBUTES if _typed(case[1]) and case[1][case[0]]])
def test_other_attributes_are_not_created(client, broker, allowed, name, attributes):
    resp = client.post(INSTANCES, json={"name": "x", **attributes})
    assert resp.status_code == 400
    assert resp.get_json() == {"error": "Invalid entity body", "attribute": name}
    assert broker == []


@pytest.mark.parametrize("method, route", [("post", INSTANCES), ("patch", INSTANCE)])
@pytest.mark.parametrize("body", [[1], [{}], "x", 1])
def test_a_body_is_an_object(client, broker, allowed, method, route, body):
    assert getattr(client, method)(route, json=body).status_code == 400
    assert broker == []


@pytest.mark.parametrize("method, route", [("post", INSTANCES), ("patch", INSTANCE)])
@pytest.mark.parametrize("attributes", [a for a in _cases.KNOWN_ATTRIBUTES if a])
def test_known_attributes_still_reach_the_broker(client, broker, allowed, method, route, attributes):
    getattr(client, method)(route, json={"n": {"type": "Property", "value": 1}, **attributes})
    assert broker, attributes


@pytest.mark.parametrize("value", [{}, {"a": {}}, {"value": {"type": 1}}, {"x": {"vocab": "y"}}, [{}], [{"vocab": "y"}]])
def test_a_value_without_a_type_is_wrapped_and_created(client, broker, allowed, value):
    client.post(INSTANCES, json={"name": "x", "config": value})
    (args, kwargs), = [call for call in broker if call[1].get("json")]
    assert kwargs["json"]["config"] == {"type": "Property", "value": value}
