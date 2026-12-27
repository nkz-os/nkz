"""The registered-device guard refuses only ids of the caller's own tenant.

Registration writes `urn:ngsi-ld:<Device|ManufacturingMachine>:<tenant>:<externalId>` with the
caller's tenant, and entity-manager decides there who may remove it. An id whose tenant segment is
another (the fleet wizard's `<Type>:current:<ms>`) is no registration of the caller and goes to the
broker. The tenant compared is the one the route forwards as NGSILD-Tenant, taken from the verified
credential (a validated JWT, or the PAT tenant resolved before), never a header the client sends.
Without one the shape alone is refused, as before.
"""

import json
from urllib.parse import unquote

import pytest

from device_guard import is_registered_device_id

IRI = "https://example.org/n"
VALUE = {"type": "Property", "value": 1}
OWN_MACHINE = "urn:ngsi-ld:ManufacturingMachine:acme:T1"
OWN_DEVICE = "urn:ngsi-ld:Device:acme:S1"
FLEET_MACHINE = "urn:ngsi-ld:ManufacturingMachine:current:1766800000000"
OTHER_DEVICE = "urn:ngsi-ld:Device:tenant-b:S1"


class _Upstream:
    content = b""
    status_code = 204
    headers = {}
    text = ""


@pytest.fixture
def broker(monkeypatch):
    """Records what reaches the broker; the JWT `user` validates with the tenant in `claims`."""
    import fiware_api_gateway as gw

    seen, claims = [], {"tenant_id": "acme"}
    for method in ("get", "post", "put", "patch", "delete"):
        monkeypatch.setattr(gw.requests, method, lambda url, _m=method, **kw: seen.append((_m, url, kw)) or _Upstream())
    monkeypatch.setattr(gw, "rate_limit", lambda t: True)
    monkeypatch.setattr(gw, "validate_jwt_token",
                        lambda t, **k: {**claims, "realm_access": {"roles": ["Farmer"]}} if t == "user" else None)
    monkeypatch.setattr(gw, "extract_tenant_id", lambda p: p.get("tenant_id"))
    return seen, claims


def _send(client, method, entity_id, token="user", headers=None, prefix=""):
    kw = {"headers": {**({"Authorization": f"Bearer {token}"} if token else {}), **(headers or {})}}
    if method == "put":
        plain = unquote(entity_id)
        kw.update(data=json.dumps({"id": plain, "type": plain.split(":")[2], "n": VALUE, "@context": {"n": IRI}}),
                  content_type="application/ld+json")
    return getattr(client, method)(f"{prefix}/ngsi-ld/v1/entities/{entity_id}", **kw)


# ── the rule ───────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("entity_id,tenant,expected", [
    (OWN_MACHINE, None, True), (OWN_MACHINE, "acme", True), (OWN_MACHINE, "tenant-b", False),
    (OWN_DEVICE, "acme", True), (OTHER_DEVICE, "acme", False), (FLEET_MACHINE, "acme", False),
    (FLEET_MACHINE, None, True), ("urn:ngsi-ld:AgriCrop:acme:c1", "acme", False),
    ("urn%" + "25" * 6 + "3Angsi-ld:Device:acme:S1", "tenant-b", True),  # never settles: refused
])
def test_the_rule_with_and_without_a_tenant(entity_id, tenant, expected):
    assert is_registered_device_id(entity_id, tenant) is expected


# ── own tenant: refused; another tenant's segment: forwarded ───────────────────────────

@pytest.mark.parametrize("prefix", ["", "/api"])
@pytest.mark.parametrize("entity_id", [OWN_MACHINE, "urn%3Angsi-ld%3AManufacturingMachine%3Aacme%3AT1", OWN_DEVICE])
@pytest.mark.parametrize("method", ["delete", "put"])
def test_an_id_of_the_caller_s_tenant_is_refused(client, broker, prefix, entity_id, method):
    seen, _ = broker
    resp = _send(client, method, entity_id, prefix=prefix)
    assert resp.status_code == 403
    assert "/api/sensors/devices/" in resp.get_json()["hint"]
    assert seen == []


@pytest.mark.parametrize("entity_id", [FLEET_MACHINE, OTHER_DEVICE])
def test_an_id_of_another_tenant_segment_goes_to_the_broker(client, broker, entity_id):
    seen, _ = broker
    resp = _send(client, "delete", entity_id)
    assert resp.status_code == 204
    assert [m for m, _, _ in seen] == ["delete"]
    assert seen[0][2]["headers"]["NGSILD-Tenant"] == "acme"   # still the caller's own store


def test_the_claim_is_compared_in_the_form_the_broker_receives(client, broker):
    seen, claims = broker
    claims["tenant_id"] = "Acme Farm"                      # normalised to acme-farm on the way out
    assert _send(client, "delete", "urn:ngsi-ld:Device:acme-farm:S1").status_code == 403
    assert seen == []


# ── what never counts as the tenant ────────────────────────────────────────────────────

@pytest.mark.parametrize("header", ["X-Tenant-ID", "NGSILD-Tenant", "Fiware-Service", "X-Delegated-Tenant-ID"])
def test_a_tenant_header_from_the_client_does_not_move_the_rule(client, broker, header):
    seen, _ = broker
    resp = _send(client, "delete", OWN_MACHINE, headers={header: "tenant-b"})
    assert resp.status_code == 403
    assert seen == []


@pytest.mark.parametrize("token", [None, "bogus"])
@pytest.mark.parametrize("entity_id", [OWN_DEVICE, OWN_MACHINE, FLEET_MACHINE])
def test_without_a_verified_tenant_the_shape_is_refused(client, broker, token, entity_id):
    seen, _ = broker
    resp = _send(client, "delete", entity_id, token=token)
    assert resp.status_code == 403
    assert seen == []


def test_a_validation_that_raises_refuses(client, broker, monkeypatch):
    import fiware_api_gateway as gw

    seen, _ = broker

    def broken(token, **kw):
        raise RuntimeError("jwks down")

    monkeypatch.setattr(gw, "validate_jwt_token", broken)
    assert _send(client, "delete", FLEET_MACHINE).status_code == 403
    assert seen == []


# ── a PAT: the tenant enforce_pat_scopes resolved ──────────────────────────────────────

@pytest.mark.parametrize("pat_tenant,entity_id,refused", [
    ("acme", OWN_MACHINE, True), ("tenant-b", OWN_MACHINE, False), (None, FLEET_MACHINE, True),
])
def test_a_pat_is_compared_with_its_resolved_tenant(monkeypatch, pat_tenant, entity_id, refused):
    import fiware_api_gateway as gw
    from flask import g

    monkeypatch.setattr(gw, "is_pat_token", lambda t: t.startswith("nkz_pat_"))
    monkeypatch.setattr(gw, "validate_jwt_token", lambda t, **k: pytest.fail("a PAT is not a JWT"))
    with gw.app.test_request_context(f"/ngsi-ld/v1/entities/{entity_id}", method="DELETE",
                                     headers={"Authorization": "Bearer nkz_pat_abc", "X-Tenant-ID": "tenant-b"}):
        if pat_tenant:
            g.pat_tenant_id = pat_tenant
        result = gw.enforce_registered_device_writer()
    assert (result is not None and result[1] == 403) is refused
