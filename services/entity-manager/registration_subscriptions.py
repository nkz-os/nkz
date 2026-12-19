"""entity-manager's own subscriptions, kept by the SDK registrar.

Two per tenant, delivered to `/notify`: Device registration (it fills the `sensors` table) and
DeviceCommand tracking. Their ids are the ones the hand-rolled manager this replaces created
(`urn:ngsi-ld:Subscription:entity-manager:device-registration` and `…:devicecommand-tracking`),
so the first pass converges them in place (409 -> PATCH): no duplicate and no time without one.

A background thread of the serving worker keeps them (`start_heal_thread`): a pass at start, then
the SDK's periodic heal, a full pass every hour and in between a check for missing or paused ones,
which also covers a tenant the broker has not seen yet. Tenants are read strictly: when the
database cannot be read nothing is written (never a guessed tenant). A registration ensures its
own tenant at once (`ensure_for_tenant`), before it writes anything.
"""

import asyncio
import logging
import os
import threading
import time

import httpx

from common.active_tenants import read_active_tenant_ids
from nkz_platform_sdk import SubscriptionRegistrar
from nkz_platform_sdk.notify_auth import derived_tokens_from_env
from nkz_platform_sdk.orion import OrionClient

logger = logging.getLogger(__name__)

ORION_URL = os.getenv("ORION_URL", "http://orion-ld-service:1026")
SERVICE_HOST = os.getenv("SERVICE_HOST", "entity-manager-service")
SERVICE_PORT = os.getenv("SERVICE_PORT", "5000")
NOTIFICATION_URL = f"http://{SERVICE_HOST}:{SERVICE_PORT}/notify"
POSTGRES_URL = os.getenv("POSTGRES_URL", "")
INTERNAL_SERVICE_SECRET = os.getenv("INTERNAL_SERVICE_SECRET", "")
MODULE_NAME = "entity-manager"
HEAL_INTERVAL_MINUTES = 60

# Registration creates Device entities. Readings are written onto the Device too; watching only the
# fields the sensors table stores keeps them from notifying here, and without a throttle a new
# device's creation cannot be swallowed by another's.
DEVICE_WATCHED_ATTRIBUTES = [
    "name", "externalId", "profileCode", "controlledAsset", "parcelId",
    "location", "status", "metadata", "isUnderCanopy", "altitudeMeters",
    "installedAt", "refDeviceModel", "dateInstalled", "deviceState",
]
SUBSCRIPTIONS = [
    {"type": "Device", "name": "device-registration", "throttling": None,
     "watched_attributes": DEVICE_WATCHED_ATTRIBUTES},
    {"type": "DeviceCommand", "name": "devicecommand-tracking", "throttling": 1},
]

# The ids the registrar gives them (and the hand-rolled manager gave them): a test ties the two.
DECLARED_IDS = frozenset({
    "urn:ngsi-ld:Subscription:entity-manager:device-registration",
    "urn:ngsi-ld:Subscription:entity-manager:devicecommand-tracking",
})

# Subscriptions this service used to declare. Dropping an entry above only stops it being kept;
# the one already registered stays in the broker, per tenant, until it is deleted here.
# TODO(evidence): "Entity Manager - AgriSensor registration" is no longer declared but is not
# retired here yet. The SDM reviewer requires production evidence first (the subscription's
# lastNotification); add the exact description once it is in.
RETIRED_DESCRIPTIONS = frozenset({
    "Entity Manager - RiskAssessment evaluations",
    # The hand-rolled manager's descriptions of the two kept now by the registrar. Their own ids
    # converge in place (new description); a copy under any other id would notify twice.
    "Entity Manager - Device registration",
    "Entity Manager - DeviceCommand tracking",
})


def registrar() -> SubscriptionRegistrar:
    """The registrar of the two subscriptions; the receiver auth header follows the env."""
    auth = {}
    if INTERNAL_SERVICE_SECRET:
        auth = {"internal_secret": INTERNAL_SERVICE_SECRET, "derived_tokens": derived_tokens_from_env()}
    return SubscriptionRegistrar(
        orion_url=ORION_URL,
        notification_url=NOTIFICATION_URL,
        subscriptions=SUBSCRIPTIONS,
        module_name=MODULE_NAME,
        **auth,
    )


async def active_tenants() -> list:
    """The active tenants, read strictly off the event loop; raises when they cannot be read."""
    try:
        return await asyncio.to_thread(read_active_tenant_ids, POSTGRES_URL)
    except Exception as e:
        logger.error("subscription_tenants_unreadable: nothing is written this cycle: %s", type(e).__name__)
        raise


async def remove_retired(tenant_ids: list) -> int:
    """Delete the subscriptions with a retired description in each tenant. Never raises."""
    removed = 0
    for tenant_id in tenant_ids:
        client = OrionClient(tenant_id, base_url=ORION_URL)
        try:
            try:
                listed = await client.query_all_subscriptions()
            except httpx.HTTPStatusError as e:
                if e.response.status_code != 404:
                    raise
                # NonExistingTenant: a tenant the broker has not seen has nothing to retire.
                logger.debug("No subscriptions to retire (tenant=%s): broker has not seen it", tenant_id)
                continue
            for sub in listed:
                if sub.get("description") not in RETIRED_DESCRIPTIONS or not sub.get("id"):
                    continue
                if sub["id"] in DECLARED_IDS:
                    # Ours, under an old description because its convergence failed: the next pass
                    # converges it. Never deleted.
                    continue
                try:
                    await client.delete_subscription(sub["id"])
                    removed += 1
                    logger.info("Removed retired subscription %s for %s", sub["id"], tenant_id)
                except httpx.HTTPError as e:
                    logger.error("Retired subscription %s not removed for %s: %s", sub["id"], tenant_id, e)
        except Exception as e:
            logger.error("Retired subscriptions not checked for %s: %s", tenant_id, type(e).__name__)
        finally:
            await client.close()
    return removed


async def heal_forever(reg: SubscriptionRegistrar | None = None) -> None:
    """A pass at start (and the retired ones out), then the SDK's periodic heal. Never returns."""
    reg = reg or registrar()
    try:
        tenants = await active_tenants()
    except Exception:
        tenants = None  # logged by active_tenants; nothing is written, the periodic heal retries
    if tenants is not None:
        try:
            result = await reg.ensure_all(tenants)
            log = logger.error if result["errors"] else logger.info
            log("Subscription start pass: tenants=%d created=%d skipped=%d converged=%d errors=%d",
                len(tenants), result["created"], result["skipped"], result["converged"], len(result["errors"]))
        except Exception as e:
            logger.error("Subscription start pass failed, the periodic heal retries: %s", e)
        await remove_retired(tenants)
    await reg.periodic_heal(active_tenants, HEAL_INTERVAL_MINUTES)


RESTART_FIRST_SECONDS = 30
RESTART_MAX_SECONDS = 600


def keep_healing(sleep=time.sleep) -> None:
    """Run `heal_forever` again whenever it ends, loudly and with a growing wait. Never returns."""
    wait = RESTART_FIRST_SECONDS
    while True:
        try:
            asyncio.run(heal_forever())
            logger.error("subscription_heal_stopped without an error; restarting in %ds", wait)
        except Exception as e:
            logger.error("subscription_heal_stopped: %s; restarting in %ds", e, wait, exc_info=True)
        sleep(wait)
        wait = min(wait * 2, RESTART_MAX_SECONDS)


def start_heal_thread() -> threading.Thread:
    """Run `keep_healing` in a daemon thread; called in the serving worker."""
    thread = threading.Thread(target=lambda: keep_healing(), daemon=True, name="subscription-heal")
    thread.start()
    return thread


def ensure_for_tenant(tenant_id: str) -> dict:
    """Both subscriptions in one tenant, now (registration path); the registrar's result."""
    return asyncio.run(registrar().ensure_all([tenant_id]))
