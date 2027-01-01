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
