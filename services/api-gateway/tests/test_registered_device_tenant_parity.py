"""The tenant registration writes into an id and the one the gateway's guard compares agree.

Registration (entity-manager `blueprints/sensors.py`) writes
`urn:ngsi-ld:<Device|ManufacturingMachine>:<tenant>:<externalId>` with the tenant `_tenant()`
returns, from the `g.tenant` its middleware sets with `extract_tenant_id`. The gateway's guard
refuses a direct delete only when that segment equals the tenant `_verified_ngsi_tenant()` gives for
the same token. If the two ever differed for one claim, a registered device of that tenant would
look like another tenant's and its direct delete would pass. Both sides run their real code here;
entity-manager's `_tenant` is taken from its source (its image is not importable in this suite).
"""

import ast
import os
from types import SimpleNamespace

import pytest

_SERVICES = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_SENSORS = os.path.join(_SERVICES, "entity-manager", "blueprints", "sensors.py")

CLAIMS = ["acme", "Acme", "ACME", "Demo Coop", "demo_coop", "tenant_a", "Granja Ñandú", "Cañada-Real",
          "demo-coop", "  Acme  Farm_2 ", "Coop. São João"]


class _ApiError(Exception):
    def __init__(self, status, message, *a):
        super().__init__(message)
        self.status = status


def _em_tenant(claim):
    """entity-manager's `_tenant()` (source of blueprints/sensors.py) for a token with `claim`."""
    from keycloak_auth import extract_tenant_id

    tree = ast.parse(open(_SENSORS, encoding="utf-8").read())
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_tenant")
    namespace = {"g": SimpleNamespace(tenant=extract_tenant_id({"tenant_id": claim})),
                 "dataloggers": SimpleNamespace(ApiError=_ApiError)}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), _SENSORS, "exec"), namespace)
    try:
        return namespace["_tenant"]()
    except _ApiError:
        return None


def _gateway_tenant(claim, monkeypatch):
    import fiware_api_gateway as gw

    monkeypatch.setattr(gw, "validate_jwt_token", lambda t, **k: {"tenant_id": claim} if t == "user" else None)
    with gw.app.test_request_context("/ngsi-ld/v1/entities/x", method="DELETE",
                                     headers={"Authorization": "Bearer user"}):
        return gw._verified_ngsi_tenant()


@pytest.mark.parametrize("claim", CLAIMS)
def test_both_sides_derive_the_same_tenant(claim, monkeypatch):
    em, gateway = _em_tenant(claim), _gateway_tenant(claim, monkeypatch)
    assert em is not None, claim
    assert em == gateway, (claim, em, gateway)


@pytest.mark.parametrize("claim", CLAIMS)
def test_an_id_registration_writes_is_refused_for_its_own_token(claim, monkeypatch):
    import device_guard

    em, gateway = _em_tenant(claim), _gateway_tenant(claim, monkeypatch)
    for entity_type in device_guard.REGISTERED_TYPES:
        assert device_guard.is_registered_device_id(f"urn:ngsi-ld:{entity_type}:{em}:S1", gateway), (claim, entity_type)
