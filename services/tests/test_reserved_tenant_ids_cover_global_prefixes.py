"""A tenant id can never equal the storage prefix of the platform-wide assets.

entity-manager keeps each tenant's assets under ``<tenant_id>/`` and the
platform-wide ones under its public prefix, in the same bucket.
"""
import ast
import os

_SERVICES = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))


def _assigned(path, name):
    tree = ast.parse(open(os.path.join(_SERVICES, path), encoding="utf-8").read())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return node.value
    raise AssertionError(f"{name} not found in {path}")


def test_the_public_assets_prefix_is_a_reserved_tenant_id():
    prefix = ast.literal_eval(_assigned("entity-manager/blueprints/assets.py", "PUBLIC_ASSETS_PREFIX"))
    reserved = _assigned("tenant-webhook/enhanced-tenant-webhook.py", "RESERVED_TENANT_IDS")
    assert isinstance(reserved, ast.Call) and reserved.func.id == "frozenset"
    assert prefix.strip("/") in ast.literal_eval(reserved.args[0])
