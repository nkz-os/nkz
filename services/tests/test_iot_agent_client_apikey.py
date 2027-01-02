"""common.iot_agent get_device / delete_device: `?apikey=` only when asked, the call unchanged otherwise."""
from unittest.mock import MagicMock, patch

from common import iot_agent


def _resp(code, body=None):
    r = MagicMock(status_code=code)
    r.json.return_value = body if body is not None else {}
    return r


def test_without_apikey_the_calls_are_the_ones_they_always_were():
    with patch.object(iot_agent.requests, "get", return_value=_resp(200, {"device_id": "S1"})) as g, \
         patch.object(iot_agent.requests, "delete", return_value=_resp(204)) as d:
        iot_agent.get_device("http://a", {"h": "1"}, "S1")
        iot_agent.delete_device("http://a", {"h": "1"}, "S1")
    assert g.call_args.kwargs == {"headers": {"h": "1"}, "timeout": 10}
    assert d.call_args.kwargs == {"headers": {"h": "1"}, "timeout": 10}


def test_with_apikey_both_calls_name_the_key():
    with patch.object(iot_agent.requests, "get", return_value=_resp(200, {"device_id": "S1"})) as g, \
         patch.object(iot_agent.requests, "delete", return_value=_resp(204)) as d:
        iot_agent.get_device("http://a", {}, "S1", timeout=5, apikey="K")
        assert iot_agent.delete_device("http://a", {}, "S1", timeout=5, apikey="K") is True
    assert g.call_args.kwargs == {"headers": {}, "timeout": 5, "params": {"apikey": "K"}}
    assert d.call_args.kwargs == {"headers": {}, "timeout": 5, "params": {"apikey": "K"}}


def test_a_device_is_created_with_exactly_the_settings_a_reader_compares_against():
    with patch.object(iot_agent.requests, "post", return_value=_resp(201)) as post:
        iot_agent.provision_device("http://a", {}, apikey="K", device_id="S1", entity_name="urn:ngsi-ld:Device:acme:S1",
                                   entity_type="Device", attributes=[],
                                   static_attributes=[{"name": "site", "type": "Text", "value": "x"}])
    dev = post.call_args.kwargs["json"]["devices"][0]
    settings = iot_agent.device_settings([{"name": "site", "type": "Text", "value": "x"}])
    assert {k: dev[k] for k in settings} == settings
    assert set(dev) == set(settings) | {"device_id", "entity_name", "entity_type", "apikey", "attributes"}
    assert iot_agent.device_settings() == {"protocol": "IoTA-JSON", "transport": "MQTT", "lazy": [],
                                           "commands": [], "static_attributes": []}
