"""Read-before-write against two real Orion-LD replicas on one MongoDB.

Local bench only, never a shared broker. Skipped unless these are set:
- NKZ_BENCH_ORION_A, NKZ_BENCH_ORION_B: base URLs of two broker replicas on one database;
- NKZ_BENCH_CONTEXT: a platform @context URL both brokers can fetch;
- NKZ_BENCH_FAILING_URL: a notification URL that answers deliveries with an error;
- NKZ_BENCH_REFRESH_SECONDS (default 65): longer than the brokers' -subCacheIval.

The declarations are the ones the platform's services make, so what the brokers
answer is compared in the shapes that occur.

Measured on this bench: a replica loads a tenant's subscriptions at its first cache
refresh after it has served a request for that tenant; until then it answers 404 to
a GET and to a PATCH of a subscription another replica created. Production tenants
are served by every replica, so each test makes replica B serve the tenant first.
"""

import asyncio
import os
import uuid

import httpx
import pytest

from nkz_platform_sdk.orion import OrionClient
from nkz_platform_sdk.subscriptions import SubscriptionRegistrar

A = os.getenv("NKZ_BENCH_ORION_A", "")
B = os.getenv("NKZ_BENCH_ORION_B", "")
CTX = os.getenv("NKZ_BENCH_CONTEXT", "")
FAILING_URL = os.getenv("NKZ_BENCH_FAILING_URL", "")
REFRESH = float(os.getenv("NKZ_BENCH_REFRESH_SECONDS", "65"))

pytestmark = [
    pytest.mark.orion_integration,
    pytest.mark.skipif(not (A and B and CTX and FAILING_URL), reason="no Orion replica bench"),
]

DEVICE_WATCHED = [
    "name", "externalId", "profileCode", "controlledAsset", "parcelId",
    "location", "status", "metadata", "isUnderCanopy", "altitudeMeters",
    "installedAt", "refDeviceModel", "dateInstalled", "deviceState",
]
DECLARATIONS = {
    "entity-manager": [
        {"type": "Device", "name": "device-registration", "throttling": None,
         "watched_attributes": DEVICE_WATCHED},
        {"type": "DeviceCommand", "name": "devicecommand-tracking", "throttling": 1},
    ],
    "entity-manager-measurements": [
        {"type": "Device", "throttling": None},
        {"type": "ManufacturingMachine", "throttling": None},
    ],
    "agrienergy": [
        {"type": "WeatherObserved", "throttling": 60},
        {"type": "SolarTracker", "throttling": 30},
        {"type": "PhotovoltaicDevice", "throttling": 30},
        {"type": "AgriEnergyTracker", "throttling": 30},
        {"type": "PhotovoltaicInstallation", "throttling": 30},
    ],
    "gis-routing": [
        {"type": "AgriParcel", "throttling": 15},
        {"type": "ManufacturingMachine", "throttling": 15},
        {"type": "AgriParcelOperation", "throttling": 15},
    ],
    "field-operations": [
        {"type": "AgriCrop", "throttling": None},
        {"type": "AgriParcelOperation", "throttling": None},
    ],
    "notifications": [{"type": "Alert", "watched_attributes": ["status"], "throttling": None}],
    "risk": [{"type": "AgriParcel", "watched_attributes": ["hasAgriCrop"], "throttling": 30}],
    "crop-health": [{"type": "DeviceMeasurement", "throttling": None}],
    "bioorchestrator": [
        {"type": "AgriCrop"},
        {"type": "CropHealthAssessment", "watched_attributes": ["phenologyStage"]},
    ],
    "cadastral-spain": [{"type": "AgriParcel", "throttling": None, "watched_attributes": ["location"]}],
    # A type the platform context does not define: expanded with the default vocabulary.
    "bench-no-context-term": [{"type": "BenchUndefinedType", "throttling": 30}],
}


def _registrar(base: str, module: str, subs: list[dict], *, url: str | None = None,
               secret: str = "bench-secret") -> SubscriptionRegistrar:
    return SubscriptionRegistrar(
        orion_url=base,
        notification_url=url or f"http://{module}-service:8000/notify",
        subscriptions=subs,
        module_name=module,
        context_url=CTX,
        internal_secret=secret,
        derived_tokens=True,
    )


def _tenant() -> str:
    return f"bench{uuid.uuid4().hex[:12]}"


async def _serve(base: str, tenant: str) -> None:
    """One request for `tenant` through `base`, as production traffic makes to every replica."""
    client = OrionClient(tenant, base_url=base, context_url=CTX)
    try:
        await client.query_all_subscriptions()
    finally:
        await client.close()


# Read back different on every pass, so PATCHed as before 0.29: the platform context
# defines `refAgriCrop` and `hasAgriCrop` for one IRI, and the broker compacts the
# watched attribute to `refAgriCrop`.
ALIASED = {"risk"}


async def _ensure_everything(base: str, tenant: str) -> dict[str, dict]:
    return {m: await _registrar(base, m, s).ensure_all([tenant]) for m, s in DECLARATIONS.items()}


@pytest.mark.asyncio
async def test_every_declaration_reads_back_unchanged_on_both_replicas():
    tenant = _tenant()
    created = await _ensure_everything(A, tenant)
    await _serve(B, tenant)
    assert {m: (r["created"], r["errors"]) for m, r in created.items()} == {
        m: (len(s), []) for m, s in DECLARATIONS.items()}
    await asyncio.sleep(REFRESH)
    for base in (A, B):
        again = await _ensure_everything(base, tenant)
        # (unchanged, converged): a matching one is in place without a write.
        expected = {m: (len(s), len(s)) if m not in ALIASED else (0, len(s))
                    for m, s in DECLARATIONS.items()}
        assert {m: (r["unchanged"], r["converged"]) for m, r in again.items()} == expected, (base, again)
        assert not any(r["errors"] or r["created"] or r["compare_unknown"] or r["lagged"]
                       for r in again.values()), (base, again)


@pytest.mark.asyncio
async def test_a_changed_declaration_is_patched_then_reads_back_unchanged():
    tenant = _tenant()
    old = [{"type": "AgriParcel", "watched_attributes": ["location"], "throttling": 30}]
    await _registrar(A, "cadastral-spain", old).ensure_all([tenant])
    await _serve(B, tenant)
    await asyncio.sleep(REFRESH)
    changes = {
        "throttling": ([{"type": "AgriParcel", "watched_attributes": ["location"], "throttling": 45}], {}),
        "watched": ([{"type": "AgriParcel", "watched_attributes": ["location", "name"],
                      "throttling": 45}], {}),
        "token": ([{"type": "AgriParcel", "watched_attributes": ["location", "name"], "throttling": 45}],
                  {"secret": "rotated-secret"}),
        "endpoint": ([{"type": "AgriParcel", "watched_attributes": ["location", "name"], "throttling": 45}],
                     {"secret": "rotated-secret", "url": "http://cadastral-api-service:8000/notify"}),
    }
    for label, (subs, kwargs) in changes.items():
        changed = await _registrar(B, "cadastral-spain", subs, **kwargs).ensure_all([tenant])
        assert (changed["converged"], changed["unchanged"], changed["errors"]) == (1, 0, []), (label, changed)
        await asyncio.sleep(REFRESH)
        for base in (A, B):
            settled = await _registrar(base, "cadastral-spain", subs, **kwargs).ensure_all([tenant])
            assert (settled["unchanged"], settled["errors"]) == (1, []), (label, base, settled)


async def _pause(tenant: str, entity_type: str) -> None:
    """Three failed deliveries through replica A: Orion pauses the subscription."""
    client = OrionClient(tenant, base_url=A, context_url=CTX)
    try:
        for i in range(4):
            await client.upsert_entities_batch([{
                "id": f"urn:ngsi-ld:{entity_type}:{tenant}:bench", "type": entity_type,
                "name": {"type": "Property", "value": f"n{i}"},
            }])
            await asyncio.sleep(1.5)
    finally:
        await client.close()


async def _state(base: str, tenant: str, sub_id: str) -> tuple:
    headers = {"NGSILD-Tenant": tenant, "Fiware-Service": tenant, "Fiware-ServicePath": "/",
               "Link": f'<{CTX}>; rel="http://www.w3.org/ns/json-ld#context"; type="application/ld+json"'}
    async with httpx.AsyncClient(timeout=10) as http:
        got = (await http.get(f"{base}/ngsi-ld/v1/subscriptions/{sub_id}", headers=headers)).json()
    return got.get("status"), got.get("isActive")


@pytest.mark.asyncio
async def test_a_pause_seen_from_the_other_replica_is_rearmed():
    tenant = _tenant()
    subs = [{"type": "BenchPausable", "throttling": None}]
    reg_a = _registrar(A, "bench-pause", subs, url=FAILING_URL)
    reg_b = _registrar(B, "bench-pause", subs, url=FAILING_URL)
    sub_id = reg_a._subscription_id(reg_a._subs[0])
    await reg_a.ensure_all([tenant])
    await _serve(B, tenant)
    await asyncio.sleep(REFRESH)
    await _pause(tenant, "BenchPausable")
    await asyncio.sleep(REFRESH)
    assert await _state(B, tenant, sub_id) == ("paused", False)
    rearmed = await reg_b.ensure_all([tenant])
    assert (rearmed["converged"], rearmed["errors"]) == (1, [])
    await asyncio.sleep(REFRESH)
    assert await _state(A, tenant, sub_id) == ("active", True)
    assert await _state(B, tenant, sub_id) == ("active", True)


@pytest.mark.asyncio
async def test_deleted_through_one_replica_is_recreated_once_the_other_refreshes():
    """A GET on a replica that has not refreshed still finds a subscription another
    replica just deleted: that pass writes nothing. The next pass after the refresh
    (the lifecycle hint's follow-up comes 90 s later) recreates it."""
    tenant = _tenant()
    subs = [{"type": "AgriCrop", "throttling": None}]
    reg_a, reg_b = _registrar(A, "field-operations", subs), _registrar(B, "field-operations", subs)
    await reg_a.ensure_all([tenant])
    await _serve(B, tenant)
    await asyncio.sleep(REFRESH)
    removed = await reg_a.remove_all([tenant])
    assert removed["removed"] == 1
    stale = await reg_b.ensure_all([tenant])
    assert (stale["unchanged"], stale["created"]) == (1, 0)
    await asyncio.sleep(REFRESH)
    recreated = await reg_b.ensure_all([tenant])
    assert (recreated["created"], recreated["errors"]) == (1, [])
