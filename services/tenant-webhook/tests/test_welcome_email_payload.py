"""No sender of the welcome email puts a key in its payload."""
import ast
import os

_SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "enhanced-tenant-webhook.py")


def _welcome_payloads():
    tree = ast.parse(open(_SRC, encoding="utf-8").read())
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and node.args
                and isinstance(node.args[0], ast.Constant) and node.args[0].value == "/send/welcome"):
            yield node


def test_every_welcome_payload_omits_the_key():
    calls = list(_welcome_payloads())
    assert len(calls) == 2
    for call in calls:
        payload = call.args[1]
        assert isinstance(payload, ast.Dict)
        keys = {k.value for k in payload.keys if isinstance(k, ast.Constant)}
        assert "email" in keys and "tenant_id" in keys
        assert not {k for k in keys if "key" in k.lower()}, keys
