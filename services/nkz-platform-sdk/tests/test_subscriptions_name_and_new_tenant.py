# tests/test_subscriptions_name_and_new_tenant.py
"""SubscriptionDef.name (an id segment other than the type) and tenants the broker has not seen yet."""

import httpx
import pytest
import respx
from httpx import Response

from nkz_platform_sdk.subscriptions import SubscriptionDef, SubscriptionRegistrar

ORION = "http://orion-ld-service:1026"
NOTIFY = "http://entity-manager-service:5000/notify"
NON_EXISTING_TENANT = "https://uri.etsi.org/ngsi-ld/errors/NonExistingTenant"


def _registrar(subscriptions) -> SubscriptionRegistrar:
    return SubscriptionRegistrar(
        orion_url=ORION,
        notification_url=NOTIFY,
        subscriptions=subscriptions,
        module_name="entity-manager",
    )


# ── name ────────────────────────────────────────────────────────────────


def test_name_replaces_the_type_in_the_id():
    reg = _registrar([])
    sub = SubscriptionDef(type="Device", name="device-registration")
    assert reg._subscription_id(sub) == "urn:ngsi-ld:Subscription:entity-manager:device-registration"


def test_without_name_the_id_is_the_one_of_today():
    reg = _registrar([])
    assert reg._subscription_id(SubscriptionDef(type="Device")) == "urn:ngsi-ld:Subscription:entity-manager:Device"


def test_name_is_sanitised_like_the_type():
    reg = _registrar([])
    sub = SubscriptionDef(type="Device", name="device registration/v2")
    assert reg._subscription_id(sub) == "urn:ngsi-ld:Subscription:entity-manager:device-registration-v2"


@pytest.mark.parametrize("name", ["", "   "])
def test_an_empty_name_is_rejected(name):
    with pytest.raises(ValueError):
        SubscriptionDef(type="Device", name=name)


def test_name_changes_the_id_and_the_description_and_nothing_else():
    named = _registrar([{"type": "Device", "name": "device-registration", "throttling": None,
                         "watched_attributes": ["name", "externalId"]}])
    plain = _registrar([{"type": "Device", "throttling": None, "watched_attributes": ["name", "externalId"]}])
    a, b = named._body(named._subs[0]), plain._body(plain._subs[0])
    assert a["id"] == "urn:ngsi-ld:Subscription:entity-manager:device-registration"
    assert a["description"] == "nkz-module: Device -> entity-manager (device-registration)"
    assert b["description"] == "nkz-module: Device -> entity-manager"
    assert a["entities"] == [{"type": "Device"}]
    assert {k: v for k, v in a.items() if k not in ("id", "description")} == \
        {k: v for k, v in b.items() if k not in ("id", "description")}


@pytest.mark.asyncio
@respx.mock
async def test_legacy_purge_after_a_create_leaves_a_sibling_of_the_same_type_alone():
    """Two named declarations of one type: creating one must not purge the other as its legacy copy."""
    respx.get(url__regex=rf"{ORION}/ngsi-ld/v1/subscriptions/.+").mock(return_value=Response(404))
    reg = _registrar([{"type": "Device", "name": "a"}, {"type": "Device", "name": "b"}])
    sibling = reg._body(reg._subs[1])
    respx.post(f"{ORION}/ngsi-ld/v1/subscriptions").mock(
        side_effect=[Response(201), Response(409)])
    respx.patch(url__regex=rf"{ORION}/ngsi-ld/v1/subscriptions/.*").mock(return_value=Response(204))
    respx.get(f"{ORION}/ngsi-ld/v1/subscriptions").mock(return_value=Response(200, json=[sibling]))
    delete = respx.delete(url__regex=rf"{ORION}/ngsi-ld/v1/subscriptions/.*").mock(return_value=Response(204))
    result = await reg.ensure_all(["tenant-a"])
    assert result["errors"] == []
    assert delete.call_count == 0


# ── a tenant the broker has not seen yet ───────────────────────────────


def _status_error(status: int, problem_type: str | None) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", f"{ORION}/ngsi-ld/v1/subscriptions")
    body = {"type": problem_type, "title": "x"} if problem_type else None
    response = Response(status, json=body, request=request) if body else Response(status, request=request)
    return httpx.HTTPStatusError(f"{status}", request=request, response=response)


async def _repair(monkeypatch, readings):
    """One repair_not_firing check over `readings` (listings or exceptions). Returns the tenants ensured."""
    reg = _registrar([{"type": "Device", "name": "device-registration", "throttling": None},
                      {"type": "DeviceCommand", "name": "devicecommand-tracking", "throttling": 1}])
    readings, ensured = list(readings), []

    async def listing(self):
        reading = readings.pop(0)
        if isinstance(reading, Exception):
            raise reading
        return reading

    async def ensure(tenant_ids, *, force=False):
        assert force, "a confirmed repair writes without reading again"
        ensured.extend(tenant_ids)
        return {"created": 2, "skipped": 0, "converged": 0, "errors": []}

    async def no_wait(_):
        return None

    async def get_tenants():
        return ["tenant-new"]

    monkeypatch.setattr("nkz_platform_sdk.subscriptions.OrionClient.query_all_subscriptions", listing)
    monkeypatch.setattr("nkz_platform_sdk.subscriptions.asyncio.sleep", no_wait)
    monkeypatch.setattr(reg, "ensure_all", ensure)
    await reg.repair_not_firing(get_tenants)
    assert readings == []
    return ensured


@pytest.mark.asyncio
async def test_a_tenant_the_broker_does_not_know_gets_its_subscriptions_at_the_check(monkeypatch):
    """404 NonExistingTenant on the listing = no subscription yet: all missing, confirmed twice, then ensured."""
    found = [_status_error(404, NON_EXISTING_TENANT), _status_error(404, NON_EXISTING_TENANT)]
    assert await _repair(monkeypatch, found) == ["tenant-new"]


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [
    _status_error(404, "https://uri.etsi.org/ngsi-ld/errors/ResourceNotFound"),
    _status_error(404, None),
    _status_error(500, NON_EXISTING_TENANT),
])
async def test_any_other_listing_error_still_skips_the_tenant(monkeypatch, error):
    assert await _repair(monkeypatch, [error]) == []


@pytest.mark.asyncio
async def test_a_tenant_that_appears_between_the_two_readings_is_not_repaired(monkeypatch):
    """The first reading says unknown tenant, the second finds both subscriptions: nothing to write."""
    reg = _registrar([{"type": "Device", "name": "device-registration", "throttling": None},
                      {"type": "DeviceCommand", "name": "devicecommand-tracking", "throttling": 1}])
    listed = [{"id": reg._subscription_id(s), "isActive": True, "status": "active"} for s in reg._subs]
    assert await _repair(monkeypatch, [_status_error(404, NON_EXISTING_TENANT), listed]) == []
