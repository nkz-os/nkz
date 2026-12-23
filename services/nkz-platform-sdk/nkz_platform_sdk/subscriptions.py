"""SubscriptionRegistrar — declarative Orion-LD subscription management.

One subscription per entity type per tenant (not per parcel — filtering
happens in the module's notification handler). Idempotent via a
deterministic subscription id (`urn:ngsi-ld:Subscription:{module}:{type}`,
see `_subscription_id`): every process that wants this subscription POSTs
the same id, so Orion's own duplicate-id rejection (409) arbitrates
concurrent heal cycles instead of a check-then-create read that two
processes can both pass at once. A pass first reads the subscription by
id: one that matches its declaration and is firing gets no write. One that
differs (endpoint, receiverInfo, watched attributes, throttling, context) or
that Orion has paused is PATCHed onto the declaration. When the read cannot
settle it (not readable yet, read failed, unknown shape) the pass writes as
it always did: POST, and PATCH on 409. Removal deletes only what the
tenant's listing shows.
All Orion-LD I/O goes through OrionClient (NGSI-LD compliance at SDK level).
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import httpx

from nkz_platform_sdk.notify_auth import (
    MASTER_HEADER,
    TOKEN_HEADER,
    notification_token,
    receiver_host_from_url,
)
from nkz_platform_sdk.installations import InstalledTenantsUnavailable, installed_tenants
from nkz_platform_sdk.orion import CONTEXT_URL, OrionClient

logger = logging.getLogger(__name__)

DESCRIPTION_PREFIX = "nkz-module"

# NGSI-LD URNs are free-form after the type segment, but we keep the id
# segments to the RFC 3986 "unreserved" character set so the id is safe to
# embed literally and never needs escaping.
_URN_UNSAFE_CHARS = re.compile(r"[^A-Za-z0-9_.~-]")


def _sanitize_urn_segment(value: str) -> str:
    """Make `value` safe to embed as an NGSI-LD URN segment.

    Deterministic: every character outside [A-Za-z0-9_.~-] is replaced with
    '-'. Same input always sanitises to the same output, which is what
    makes the derived subscription id stable across runs and processes.
    """
    return _URN_UNSAFE_CHARS.sub("-", value)


# The problem type Orion-LD answers for a tenant it has no database for yet.
NON_EXISTING_TENANT = "https://uri.etsi.org/ngsi-ld/errors/NonExistingTenant"


def _is_non_existing_tenant(response: httpx.Response | None) -> bool:
    """404 NonExistingTenant, and nothing else: any other 404 is still an error."""
    if response is None or response.status_code != 404:
        return False
    try:
        body = response.json()
    except ValueError:
        return False
    return isinstance(body, dict) and body.get("type") == NON_EXISTING_TENANT


def _short_type(value: object) -> str:
    """Entity type as declared: Orion may echo it expanded to a URI."""
    text = value if isinstance(value, str) else ""
    return text.rsplit("#", 1)[-1].rsplit("/", 1)[-1]


# Members Orion keeps on `notification` by itself: delivery counters and the delivery
# state of the replica that answers (`status` differs between replicas). Any other
# undeclared member is a difference: a PATCH replaces the whole notification member.
_ORION_NOTIFICATION_MEMBERS = frozenset({
    "status", "timesSent", "timesFailed", "lastNotification", "lastFailure",
    "lastSuccess", "lastErrorReason", "consecutiveErrors",
})
# NGSI-LD defaults a broker may leave out of what it returns.
_DEFAULT_FORMAT = "normalized"
_DEFAULT_ACCEPT = "application/json"


class _UnknownShape(Exception):
    """A read the comparison cannot interpret. Messages name members, never values."""


def _one_or_many(value: object) -> list:
    """Orion returns a one-element array as the element itself."""
    return value if isinstance(value, list) else [value]


def _strings(value: object, member: str) -> set[str]:
    items = _one_or_many(value)
    if not all(isinstance(i, str) for i in items):
        raise _UnknownShape(f"{member} is not a list of strings")
    return set(items)


def _entity_selectors(value: object) -> list[tuple]:
    items = _one_or_many(value)
    if not all(isinstance(e, dict) and all(isinstance(v, str) for v in e.values()) for e in items):
        raise _UnknownShape("entities is not a list of selectors")
    return sorted(tuple(sorted(e.items())) for e in items)


def _key_values(value: object, member: str) -> set[tuple[str, str]]:
    if value is None:
        return set()
    items = _one_or_many(value)
    if not all(isinstance(i, dict) and isinstance(i.get("key"), str)
               and isinstance(i.get("value"), str) for i in items):
        raise _UnknownShape(f"{member} is not a list of key/value pairs")
    return {(i["key"], i["value"]) for i in items}


def _is_firing(existing: dict) -> bool:
    """Same rule as the platform watchdog: not deactivated, and active or no status."""
    return existing.get("isActive") is not False and existing.get("status") in (None, "active")


def _endpoint_differences(declared: dict, got: object) -> list[str]:
    if not isinstance(got, dict):
        raise _UnknownShape("notification.endpoint is not an object")
    diffs = []
    if set(got) - set(declared):
        diffs.append("notification.endpoint (undeclared member)")
    for key, want in declared.items():
        if key == "uri":
            same = got.get("uri") == want
        elif key == "accept":
            same = got.get("accept", _DEFAULT_ACCEPT) == want
        elif key == "receiverInfo":
            same = _key_values(got.get("receiverInfo"), "receiverInfo") == _key_values(want, "receiverInfo")
        else:
            raise _UnknownShape(f"declared member notification.endpoint.{key}")
        if not same:
            diffs.append(f"notification.endpoint.{key}")
    return diffs


def _notification_differences(declared: dict, got: object) -> list[str]:
    if not isinstance(got, dict):
        raise _UnknownShape("notification is not an object")
    diffs = []
    if set(got) - set(declared) - _ORION_NOTIFICATION_MEMBERS:
        diffs.append("notification (undeclared member)")
    for key, want in declared.items():
        if key == "endpoint":
            diffs += _endpoint_differences(want, got.get("endpoint"))
        elif key == "format":
            if got.get("format", _DEFAULT_FORMAT) != want:
                diffs.append("notification.format")
        else:
            raise _UnknownShape(f"declared member notification.{key}")
    return diffs


def _differences(declared: dict, existing: object) -> list[str]:
    """Members of `declared` that `existing` does not carry, by name; [] when it matches
    and fires. `existing` is the broker's answer to a GET by id compacted with the same
    context the declaration is written with, so terms compare as returned: a term the
    broker gives back as another IRI than the context's (a context change) differs.

    Only declared members are compared, as a PATCH changes only those; what Orion adds
    (status, counters, timestamps) is ignored. Raises `_UnknownShape` on a declared
    member it does not know how to compare, or a read it cannot interpret.
    """
    if not isinstance(existing, dict):
        raise _UnknownShape("subscription is not an object")
    diffs = []
    for key, want in declared.items():
        if key == "isActive":
            if want is not True:
                raise _UnknownShape("declared isActive is not true")
            if not _is_firing(existing):
                diffs.append("isActive/status")
        elif key in ("type", "description", "jsonldContext", "throttling", "condition"):
            if existing.get(key) != want:
                diffs.append(key)
        elif key == "entities":
            if _entity_selectors(existing.get("entities")) != _entity_selectors(want):
                diffs.append("entities")
        elif key == "watchedAttributes":
            got = existing.get("watchedAttributes")
            if got is None or _strings(got, key) != _strings(want, key):
                diffs.append("watchedAttributes")
        elif key == "notification":
            diffs += _notification_differences(want, existing.get("notification"))
        else:
            raise _UnknownShape(f"declared member {key}")
    return diffs


@dataclass
class SubscriptionDef:
    type: str
    # Seconds between notifications; None sends no throttling, so none is applied.
    # Orion-LD rejects 0 (400 on create and on update), hence None for "no throttling".
    throttling: int | None = 30
    watched_attributes: list[str] | None = None
    condition: dict | None = None
    # Id segment in place of the type, for a service that already holds a subscription
    # under another id (it is converged in place, not duplicated) or that declares two
    # subscriptions on one type. None keeps the id `{module}:{type}`.
    name: str | None = None

    def __post_init__(self) -> None:
        if self.throttling is not None and self.throttling <= 0:
            raise ValueError(
                f"{self.type}: throttling must be positive, or None for no throttling "
                f"(got {self.throttling})"
            )
        if self.name is not None and not self.name.strip():
            raise ValueError(f"{self.type}: name must not be empty (None keeps the type)")


# First full pass after a start; the following ones use the caller's interval.
FIRST_CYCLE_SECONDS = 240
# Between full passes, how often to look for paused or missing subscriptions: one
# listing per tenant, and no write unless something is wrong.
CHECK_SECONDS = 600
# A finding is read again after this long: subscription reads lag writes by 5-10 s.
CONFIRM_SECONDS = 20
# Each interval between full passes is spread by up to this fraction either way, so
# services started together drift apart instead of hitting the broker in the same minute.
FULL_PASS_SPREAD = 0.1


class SubscriptionRegistrar:
    """Idempotent Orion-LD subscription manager.

    Usage at service startup::

        registrar = SubscriptionRegistrar(
            orion_url=settings.orion_ld_url,
            notification_url="http://crop-health-api-service:8000/api/crop-health/webhooks/orion",
            subscriptions=[{"type": "EOProduct", "throttling": 30}],
            module_name="crop-health",
            internal_secret=os.environ["INTERNAL_SERVICE_SECRET"],
            derived_tokens=derived_tokens_from_env(),
        )
        await registrar.ensure_all(["tenant-a", "tenant-b"])
        asyncio.create_task(registrar.periodic_heal(get_tenants, interval_minutes=60))

    Receiver auth (``notification.endpoint.receiverInfo``): with ``internal_secret``
    the registrar owns the auth header. ``derived_tokens=False`` sends the master
    secret as ``X-Internal-Service-Secret`` (legacy); ``True`` sends
    ``X-Notification-Token``, a token bound to the tenant and the receiver host
    (see ``notify_auth``), so the broker never stores the master secret and the
    subscription body becomes tenant-dependent. Any master entry in
    ``notification_headers`` is dropped in both modes; other headers pass through.
    """

    def __init__(
        self,
        orion_url: str,
        notification_url: str,
        subscriptions: list[dict],
        module_name: str,
        context_url: str | None = None,
        notification_headers: dict[str, str] | None = None,
        internal_secret: str | None = None,
        derived_tokens: bool = False,
    ):
        self.orion_url = orion_url.rstrip("/")
        self.notification_url = notification_url
        self.context_url = context_url
        self.module_name = module_name
        self.notification_headers = notification_headers or {}
        self.internal_secret = internal_secret or ""
        self.derived_tokens = bool(derived_tokens)
        if self.derived_tokens and not self.internal_secret:
            raise ValueError(
                f"{module_name}: derived_tokens=True requires internal_secret "
                "(the master secret the token is derived from)"
            )
        # Resolved once: a notification URL without a host is a declaration bug,
        # and in derived mode it would make every token unverifiable.
        self.receiver_host = (
            receiver_host_from_url(notification_url) if self.derived_tokens else None
        )
        self._subs: list[SubscriptionDef] = [
            SubscriptionDef(**s) if isinstance(s, dict) else s for s in subscriptions
        ]
        self._reconcile_lock = asyncio.Lock()

    def _description(self, sub: SubscriptionDef) -> str:
        """Names type and module, and the name when declared: the legacy sweeps match on it,
        so two named subscriptions on one type must not share it."""
        name = f" ({sub.name})" if sub.name is not None else ""
        return f"{DESCRIPTION_PREFIX}: {sub.type} -> {self.module_name}{name}"

    def _subscription_id(self, sub: SubscriptionDef) -> str:
        """Deterministic id for this logical subscription.

        `urn:ngsi-ld:Subscription:{module_name}:{name or type}`, each
        segment run through `_sanitize_urn_segment`. Stable across
        runs and processes — tenant is deliberately not part of it, since
        each tenant has its own subscription store and module+type is
        already unique within one.
        """
        module = _sanitize_urn_segment(self.module_name)
        segment = _sanitize_urn_segment(sub.name if sub.name is not None else sub.type)
        return f"urn:ngsi-ld:Subscription:{module}:{segment}"

    def _receiver_info(self, tenant_id: str | None) -> list[dict]:
        """Headers Orion injects into every delivery of this subscription.

        With ``internal_secret`` the auth header is the registrar's to emit, so a
        master entry in ``notification_headers`` is dropped rather than sent twice
        or next to the derived token.
        """
        headers = dict(self.notification_headers)
        if self.internal_secret:
            headers = {k: v for k, v in headers.items() if k.lower() != MASTER_HEADER.lower()}
            if self.derived_tokens:
                if not tenant_id:
                    raise ValueError(
                        f"{self.module_name}: derived tokens need the tenant to bind to"
                    )
                headers[TOKEN_HEADER] = notification_token(
                    self.internal_secret, tenant_id, self.receiver_host
                )
            else:
                headers[MASTER_HEADER] = self.internal_secret
        return [{"key": key, "value": value} for key, value in headers.items()]

    def _body(self, sub: SubscriptionDef, tenant_id: str | None = None) -> dict:
        """The declared subscription for ``tenant_id`` (needed only in derived-token mode)."""
        endpoint = {"uri": self.notification_url, "accept": "application/json"}
        receiver_info = self._receiver_info(tenant_id)
        if receiver_info:
            endpoint["receiverInfo"] = receiver_info
        body = {
            "id": self._subscription_id(sub),
            "type": "Subscription",
            "description": self._description(sub),
            "entities": [{"type": sub.type}],
            "notification": {
                "endpoint": endpoint,
                "format": "normalized",
            },
            "isActive": True,
        }
        # The context notifications are compacted with. Brokers differ on
        # whether a Link header on the create request sets it, so it is
        # declared explicitly; the PATCH in _converge_existing carries it
        # too, which corrects subscriptions created without it.
        context = self.context_url or CONTEXT_URL
        if context:
            body["jsonldContext"] = context
        if sub.throttling is not None:
            body["throttling"] = sub.throttling
        if sub.watched_attributes:
            body["watchedAttributes"] = sub.watched_attributes
        if sub.condition:
            body["condition"] = sub.condition
        return body

    def _fragment(self, sub: SubscriptionDef, tenant_id: str | None = None) -> dict:
        """The declared subscription as an update fragment: the body minus its id.

        Orion-LD rejects the id inside a PATCH. Carrying `isActive: True` is
        what re-arms a subscription Orion paused after 3 consecutive
        notification failures (verified live: 204, `paused` -> `active`).
        The whole `notification` member travels, so a receiverInfo that still
        carries the master secret is replaced by the declared one.
        """
        return {k: v for k, v in self._body(sub, tenant_id).items() if k != "id"}

    async def _converge_existing(
        self,
        client: OrionClient,
        sub: SubscriptionDef,
        sub_id: str,
        tenant_id: str,
        errors: list[str],
    ) -> str:
        """PATCH the existing subscription onto the declared one.

        Returns "converged", "not_found" (404) or "error" (recorded in `errors`).

        Called when a read shows the subscription differs from its declaration
        or is not firing, and on every 409 of the write path (`_create_or_converge`):
        a 409 only proves the id exists, not that it matches, and a subscription
        created before a declaration change (new auth header, new watched
        attribute) or paused by Orion would otherwise stay wrong forever.
        The PATCH is idempotent.

        404 is not an error: the 409 came from a create still settling in
        Orion's subscription cache, and that create carried this same body.
        Attributes the declaration no longer has (e.g. a dropped
        watchedAttributes) are not removed by a PATCH.
        """
        try:
            await client.update_subscription(sub_id, self._fragment(sub, tenant_id))
        except httpx.HTTPStatusError as e:
            status = e.response.status_code if e.response is not None else None
            if status == 404:
                logger.debug(
                    "Subscription not yet readable for update: %s (tenant=%s, id=%s)",
                    self._description(sub), tenant_id, sub_id,
                )
                return "not_found"
            errors.append(f"{tenant_id}/{sub.type} update {sub_id}: {e}")
            logger.warning("Subscription update failed: %s", errors[-1])
            return "error"
        except Exception as e:
            errors.append(f"{tenant_id}/{sub.type} update {sub_id}: {e}")
            logger.warning("Subscription update failed: %s", errors[-1])
            return "error"
        logger.debug(
            "Subscription converged: %s (tenant=%s, id=%s)",
            self._description(sub), tenant_id, sub_id,
        )
        return "converged"

    async def _purge_legacy_duplicates(
        self,
        client: OrionClient,
        sub: SubscriptionDef,
        created_id: str,
        tenant_id: str,
        errors: list[str],
    ) -> None:
        """Delete pre-deterministic-id duplicates of the subscription just created.

        Only called after a 201 (never after a 409 — see `ensure_all`): a
        201 means this process's create is the one that just succeeded, so
        it is the right point to sweep for older subscriptions carrying the
        same description under a random legacy id. Self-disables once no
        legacy duplicates remain, since then every create for this
        subscription hits 409 and this method is never invoked.

        This listing is subject to the same eventually-consistent read
        cache as any other Orion subscription GET (measured ~10s+ lag on
        this platform's 60s subscription-cache interval), so it can miss a
        duplicate created only seconds ago. That is fine and deliberately
        left as-is: legacy duplicates are old and long since settled in the
        cache, and a genuinely fresh duplicate — one created moments before
        this sweep runs — simply gets caught on a later heal cycle instead.
        Do not "fix" this by reading the id back to confirm freshness; see
        `_reconcile_ambiguous_create_failure` for why an immediate read
        cannot be trusted here.
        """
        description = self._description(sub)
        try:
            existing = await client.query_all_subscriptions()
        except Exception as e:
            errors.append(f"{tenant_id}/{sub.type} legacy-purge list: {e}")
            logger.warning(
                "Legacy subscription listing failed for %s/%s: %s", tenant_id, sub.type, e
            )
            return

        legacy_ids = [
            s.get("id")
            for s in existing
            if s.get("description") == description and s.get("id") != created_id
        ]
        for legacy_id in legacy_ids:
            try:
                await client.delete_subscription(legacy_id)
                logger.info(
                    "Legacy subscription purged: %s (tenant=%s, id=%s)",
                    description, tenant_id, legacy_id,
                )
            except httpx.HTTPStatusError as e:
                if e.response is not None and e.response.status_code == 404:
                    continue  # already removed by someone else
                errors.append(f"{tenant_id}/{sub.type} legacy-purge delete {legacy_id}: {e}")
                logger.warning(
                    "Legacy subscription delete failed: %s", errors[-1]
                )
            except Exception as e:
                errors.append(f"{tenant_id}/{sub.type} legacy-purge delete {legacy_id}: {e}")
                logger.warning(
                    "Legacy subscription delete failed: %s", errors[-1]
                )

    async def _reconcile_ambiguous_create_failure(
        self,
        client: OrionClient,
        sub: SubscriptionDef,
        sub_id: str,
        tenant_id: str,
        status: int | None,
        error: Exception,
        errors: list[str],
    ) -> str:
        """Disambiguate a non-409 create failure by retrying the create, never by reading.

        Orion's subscription reads are eventually consistent on this
        platform (the broker runs with a 60s subscription-cache interval,
        set deliberately) -- measured against the live broker, a `GET` for
        a just-created subscription answered 404 at ~0s and ~2s after the
        create, and only turned 200 at ~10s and ~30s. A read taken right
        after an ambiguous failure can therefore say "does not exist" for a
        subscription that in fact exists, which makes a read useless for
        resolving a race inside that window. **No code should verify a
        subscription by reading it back immediately after creating one —
        the cache has not caught up yet.**

        The create path, unlike reads, is strongly consistent: across every
        concurrent round observed against the live broker, exactly one
        caller received 201 and every other caller was rejected. So the
        create itself is the oracle here: retry the POST once, immediately,
        no sleep (the create path doesn't touch the read cache, so waiting
        buys nothing).

        - retry -> 409: someone else holds the id -> skipped, like a plain 409
          (the caller then converges it, same as a plain 409).
        - retry -> 201: we hold it -> created (caller runs the legacy purge,
          same as the primary 201 path).
        - retry -> anything else: a real error. The message names both the
          original and the retry status.

        Returns "skipped", "created", or "error" (in the "error" case the
        message is already appended to `errors` and logged).
        """
        try:
            await client.create_subscription(self._body(sub, tenant_id))
        except httpx.HTTPStatusError as e:
            retry_status = e.response.status_code if e.response is not None else None
            if retry_status == 409:
                logger.debug(
                    "Subscription create retry collided (concurrent create won): "
                    "%s (tenant=%s, id=%s, first_status=%s)",
                    self._description(sub), tenant_id, sub_id, status,
                )
                return "skipped"
            errors.append(
                f"{tenant_id}/{sub.type}: create failed twice "
                f"(status={status}, retry_status={retry_status}): {e}"
            )
            logger.error("Subscription create failed: %s", errors[-1])
            return "error"
        except Exception as e:
            errors.append(
                f"{tenant_id}/{sub.type}: create failed twice "
                f"(status={status}, retry_status=None): {e}"
            )
            logger.error("Subscription create failed: %s", errors[-1])
            return "error"
        else:
            logger.info(
                "Subscription created on retry: %s (tenant=%s, id=%s, first_status=%s)",
                self._description(sub), tenant_id, sub_id, status,
            )
            return "created"

    async def _record_created(
        self,
        client: OrionClient,
        sub: SubscriptionDef,
        sub_id: str,
        tenant_id: str,
        errors: list[str],
    ) -> None:
        """Log a successful create and run the legacy-duplicate sweep.

        Shared by the primary 201 path and the ambiguous-failure retry's
        201 outcome — both mean this call is the one that made the
        subscription exist.
        """
        logger.info(
            "Subscription created: %s (tenant=%s, id=%s)",
            self._description(sub), tenant_id, sub_id,
        )
        await self._purge_legacy_duplicates(client, sub, sub_id, tenant_id, errors)

    async def _create_or_converge(
        self,
        client: OrionClient,
        sub: SubscriptionDef,
        sub_id: str,
        tenant_id: str,
        errors: list[str],
        counts: dict[str, int],
    ) -> str:
        """The write path: POST under the deterministic id, PATCH it when it exists.

        Returns "created", "exists" or "error". The create either succeeds (201,
        this process made it exist) or collides (409, it already existed — the
        expected outcome when a concurrent heal cycle won the race, not an error);
        a 409 is followed by `_converge_existing`. A non-409 failure is not trusted
        at face value — the broker can answer 500 for the same race loss it would
        normally answer 409 for — so it is reconciled via
        `_reconcile_ambiguous_create_failure`, which retries the create rather than
        reading (reads are eventually consistent on this platform; see that
        method's docstring). Legacy subscriptions from before this scheme are
        converged away after a 201 (first-try or on retry) via
        `_purge_legacy_duplicates`.
        """
        try:
            await client.create_subscription(self._body(sub, tenant_id))
        except httpx.HTTPStatusError as e:
            status = e.response.status_code if e.response is not None else None
            if status == 409:
                outcome = "skipped"
                logger.debug(
                    "Subscription already exists (concurrent create won): "
                    "%s (tenant=%s, id=%s)",
                    self._description(sub), tenant_id, sub_id,
                )
            else:
                outcome = await self._reconcile_ambiguous_create_failure(
                    client, sub, sub_id, tenant_id, status, e, errors
                )
        except Exception as e:
            outcome = await self._reconcile_ambiguous_create_failure(
                client, sub, sub_id, tenant_id, None, e, errors
            )
        else:
            outcome = "created"
        if outcome == "skipped":
            counts["skipped"] += 1
            if await self._converge_existing(client, sub, sub_id, tenant_id, errors) == "converged":
                counts["converged"] += 1
            return "exists"
        if outcome == "created":
            counts["created"] += 1
            await self._record_created(client, sub, sub_id, tenant_id, errors)
            return "created"
        return "error"

    async def _ensure_one(
        self,
        client: OrionClient,
        sub: SubscriptionDef,
        tenant_id: str,
        errors: list[str],
        counts: dict[str, int],
        force: bool,
    ) -> None:
        """Read, then write only what differs; the write path when the read cannot tell."""
        sub_id = self._subscription_id(sub)
        if force:
            await self._create_or_converge(client, sub, sub_id, tenant_id, errors, counts)
            return
        try:
            existing = await client.get_subscription(sub_id)
        except Exception as e:  # any read that fails gets the write it always got
            response = e.response if isinstance(e, httpx.HTTPStatusError) else None
            if response is not None and response.status_code == 404:
                # Missing, or created moments ago and not readable yet on the replica
                # that answered: the 409 of the write path tells the two apart.
                outcome = await self._create_or_converge(
                    client, sub, sub_id, tenant_id, errors, counts
                )
                if outcome == "exists":
                    counts["lagged"] += 1
                return
            counts["read_failed"] += 1
            log = logger.debug if isinstance(e, (httpx.HTTPError, ValueError)) else logger.warning
            log("Subscription read failed, writing it: %s (tenant=%s, id=%s): %s: %s",
                self._description(sub), tenant_id, sub_id, type(e).__name__, e)
            await self._create_or_converge(client, sub, sub_id, tenant_id, errors, counts)
            return
        try:
            diffs = _differences(self._fragment(sub, tenant_id), existing)
        except Exception as e:  # a comparison that cannot tell never stops a repair
            counts["compare_unknown"] += 1
            reason = str(e) if isinstance(e, _UnknownShape) else type(e).__name__
            logger.warning(
                "Subscription read not comparable with its declaration (%s), converging it: "
                "%s (tenant=%s, id=%s)", reason, self._description(sub), tenant_id, sub_id,
            )
            diffs = ["unknown"]
        if not diffs:
            counts["skipped"] += 1
            counts["converged"] += 1
            counts["unchanged"] += 1
            return
        log = logger.info if "isActive/status" not in diffs else logger.warning
        log(
            "Subscription differs from its declaration in %s, converging it: %s (tenant=%s, id=%s)",
            ", ".join(diffs), self._description(sub), tenant_id, sub_id,
        )
        outcome = await self._converge_existing(client, sub, sub_id, tenant_id, errors)
        if outcome == "not_found":
            # The read came from a replica that has not seen a delete made through another.
            await self._create_or_converge(client, sub, sub_id, tenant_id, errors, counts)
            return
        counts["skipped"] += 1
        if outcome == "converged":
            counts["converged"] += 1

    async def ensure_all(self, tenant_ids: list[str], *, force: bool = False) -> dict:
        """Ensure subscriptions exist, match the declaration and fire. Idempotent, never raises.

        Each subscription is read by its deterministic id (`_subscription_id`) first:
        - matches its declaration and is firing: no write (`unchanged`);
        - differs, or Orion paused it: PATCH onto the declaration; a PATCH that finds
          it gone (a replica that had not seen a delete answered the read) takes the
          write path;
        - 404: the write path (`_create_or_converge`). A 409 there means it existed
          but the replica that answered could not see it yet (`lagged`); it is
          PATCHed as before, so a read that keeps missing it never stops a repair;
        - read failed (any error), or an answer the comparison cannot interpret: the
          write path, or the PATCH (`read_failed`, `compare_unknown`), as before this
          read existed.
        ``force=True`` skips the read and always writes: for a repair already confirmed
        by two listings, which a GET on a replica that has not refreshed yet could deny.

        Counts keep the meaning callers rely on: `created` = made by this pass;
        `skipped` = it already existed (a 409, or found by the read); `converged` = an
        existing one now matches its declaration, patched or found matching
        (`unchanged` counts those that needed no write). So `created + skipped` is
        "it exists" and `created + converged` is "it is in place".
        """
        counts = dict.fromkeys(
            ("created", "skipped", "converged", "unchanged", "lagged", "read_failed",
             "compare_unknown"), 0,
        )
        errors: list[str] = []
        for tenant_id in tenant_ids:
            client = OrionClient(
                tenant_id, base_url=self.orion_url, context_url=self.context_url
            )
            try:
                for sub in self._subs:
                    try:
                        await self._ensure_one(client, sub, tenant_id, errors, counts, force)
                    except Exception as e:
                        errors.append(f"{tenant_id}/{sub.type}: {type(e).__name__}: {e}")
                        logger.error("Subscription ensure failed: %s", errors[-1])
            finally:
                await client.close()
        return {**counts, "errors": errors}

    async def _not_firing(self, tenant_id: str) -> set[str]:
        """Ids of this registrar's subscriptions that are paused or missing in a tenant.

        A tenant the broker has not seen yet answers the listing with 404
        NonExistingTenant: none of its subscriptions exists, so all are missing
        (creating one creates the tenant). Any other error is raised.
        """
        client = OrionClient(tenant_id, base_url=self.orion_url, context_url=self.context_url)
        try:
            try:
                listed = {s.get("id"): s for s in await client.query_all_subscriptions()}
            except httpx.HTTPStatusError as e:
                if not _is_non_existing_tenant(e.response):
                    raise
                listed = {}
        finally:
            await client.close()
        wanted = {self._subscription_id(sub) for sub in self._subs}
        return {
            sub_id for sub_id in wanted
            if sub_id not in listed
            or listed[sub_id].get("isActive") is False
            or listed[sub_id].get("status") == "paused"
        }

    async def repair_not_firing(self, get_tenants: Callable[[], Awaitable[list[str]]]) -> list[str]:
        """Repair the tenants where a subscription is paused or missing; returns them.

        Orion pauses a subscription after three failed deliveries and never resumes
        it. One listing per tenant; a finding must show in a second reading, and the
        tenant must still be wanted by then, before anything is written. Repairing
        goes through `ensure_all`, whose deterministic ids rule out duplicates.
        """
        async def findings(tenants: list[str]) -> dict[str, set[str]]:
            found = {}
            for tenant_id in tenants:
                try:
                    not_firing = await self._not_firing(tenant_id)
                except Exception as e:
                    logger.debug("Subscription check skipped (tenant=%s): %s", tenant_id, e)
                    continue
                if not_firing:
                    found[tenant_id] = not_firing
            return found

        first = await findings(await get_tenants())
        if not first:
            return []
        await asyncio.sleep(CONFIRM_SECONDS)
        still_wanted = set(await get_tenants())
        second = await findings([t for t in first if t in still_wanted])
        repaired = [t for t in second if first[t] & second[t]]
        if repaired:
            # Confirmed by two listings: write without reading again.
            result = await self.ensure_all(repaired, force=True)
            logger.warning(
                "Subscriptions of %s were not firing in %d tenant(s): created=%d converged=%d errors=%d",
                self.module_name, len(repaired),
                result["created"], result["converged"], len(result["errors"]),
            )
        return repaired

    async def _periodic(
        self,
        interval_minutes: int,
        full_pass: Callable[[], Awaitable[object]],
        check: Callable[[], Awaitable[object]],
    ) -> None:
        """Run `full_pass` every interval and `check` in between. Never exits, never raises.

        The first full pass comes early: the one a service makes at startup can run
        before the broker or the platform is up. Waits are spread at random, the
        interval between full passes too (`FULL_PASS_SPREAD`), so that modules started
        together do not keep calling the broker in the same minute.
        """
        until_full = min(FIRST_CYCLE_SECONDS * random.uniform(1, 1.25), interval_minutes * 60)
        while True:
            wait = min(CHECK_SECONDS * random.uniform(0.8, 1.2), until_full)
            await asyncio.sleep(wait)
            until_full -= wait
            run = check
            if until_full <= 0:
                spread = random.uniform(1 - FULL_PASS_SPREAD, 1 + FULL_PASS_SPREAD)
                run, until_full = full_pass, interval_minutes * 60 * spread
            try:
                await run()
            except Exception as e:
                logger.warning("Subscription cycle failed for %s: %s", self.module_name, e)

    async def periodic_heal(
        self,
        tenant_provider: Callable[[], Awaitable[list[str]]] | list[str],
        interval_minutes: int = 60,
    ) -> None:
        """Reconcile subscriptions periodically. Never exits, never raises.

        `tenant_provider` may be a static list or an async callable returning
        the current tenant list (so tenants activated after startup are healed).
        """
        async def tenants() -> list[str]:
            return await tenant_provider() if callable(tenant_provider) else tenant_provider

        async def full_pass() -> None:
            result = await self.ensure_all(await tenants())
            logger.info(
                "Subscription heal: created=%d skipped=%d converged=%d unchanged=%d errors=%d",
                result["created"], result["skipped"], result["converged"],
                result["unchanged"], len(result["errors"]),
            )

        await self._periodic(interval_minutes, full_pass, lambda: self.repair_not_firing(tenants))

    def _is_own_legacy(self, existing: dict, sub: SubscriptionDef) -> bool:
        """A copy of `sub` under a non-deterministic id, made by this module.

        Exact description (it already names type and module) AND the same
        entity type. Another registrar of the same module with other types,
        or another module watching the same type, never matches.
        """
        if existing.get("description") != self._description(sub):
            return False
        entities = existing.get("entities") or []
        if isinstance(entities, dict):  # Orion unwraps one-element arrays
            entities = [entities]
        types = {_short_type(e.get("type")) for e in entities if isinstance(e, dict)}
        return types == {sub.type}

    async def remove_all(self, tenant_ids: list[str]) -> dict:
        """Delete this registrar's subscriptions that each tenant's listing shows. Never raises.

        Per declared subscription: its deterministic id and legacy copies
        (`_is_own_legacy`), when listed; nothing else is touched. A tenant the
        broker does not know has none. A listing that cannot be read deletes
        nothing in that tenant and is reported in `errors`: a failed read is never
        taken for "nothing there", nor answered with blind deletes; the next pass
        tries again. The listing trails writes by up to the broker's subscription
        cache interval, so one created moments ago can survive a pass;
        ``lifecycle_hint_router``'s follow-up pass, or the next full pass, removes it.
        404 on delete counts as already absent.
        """
        removed, absent, errors = 0, 0, []
        for tenant_id in tenant_ids:
            client = OrionClient(
                tenant_id, base_url=self.orion_url, context_url=self.context_url
            )
            try:
                try:
                    existing = await client.query_all_subscriptions()
                except httpx.HTTPStatusError as e:
                    if _is_non_existing_tenant(e.response):
                        continue
                    errors.append(f"{tenant_id} remove list: {e}")
                    logger.warning("Subscription listing failed, nothing removed: %s", errors[-1])
                    continue
                except Exception as e:
                    errors.append(f"{tenant_id} remove list: {type(e).__name__}: {e}")
                    logger.warning("Subscription listing failed, nothing removed: %s", errors[-1])
                    continue
                listed = {s.get("id"): s for s in existing if isinstance(s, dict) and s.get("id")}
                for sub in self._subs:
                    own_id = self._subscription_id(sub)
                    targets = [own_id] if own_id in listed else []
                    targets += [
                        sid for sid, s in listed.items()
                        if sid != own_id and self._is_own_legacy(s, sub)
                    ]
                    for sid in targets:
                        try:
                            await client.delete_subscription(sid)
                            removed += 1
                            logger.info(
                                "Subscription removed: %s (tenant=%s, id=%s)",
                                self._description(sub), tenant_id, sid,
                            )
                        except httpx.HTTPStatusError as e:
                            if e.response is not None and e.response.status_code == 404:
                                absent += 1
                            else:
                                errors.append(f"{tenant_id}/{sub.type} remove {sid}: {e}")
                        except Exception as e:
                            errors.append(f"{tenant_id}/{sub.type} remove {sid}: {e}")
            finally:
                await client.close()
        return {"removed": removed, "absent": absent, "errors": errors}

    async def reconcile_installations(self, module_id: str, **installed_kwargs) -> dict:
        """Converge on where `module_id` is installed; an outage never deletes.

        Asks entity-manager (`installed_tenants`). When it cannot answer,
        nothing is touched. Otherwise ensure_all(enabled) and
        remove_all(disabled + not_installed). Serialized per registrar, and
        the snapshot is taken inside the lock, so within one process a stale
        heal cannot undo a fresher lifecycle hint. Across replicas it can;
        ``lifecycle_hint_router``'s delayed follow-up pass repairs that.
        """
        async with self._reconcile_lock:
            try:
                inst = await installed_tenants(module_id, **installed_kwargs)
            except InstalledTenantsUnavailable as e:
                logger.warning("Subscription reconcile skipped for %s: %s", module_id, e)
                return {"skipped": "unavailable", "reason": str(e)}
            ensured = await self.ensure_all(list(inst.enabled))
            removed = await self.remove_all(list(inst.disabled + inst.not_installed))
            return {"ensured": ensured, "removed": removed}

    async def periodic_reconcile(
        self, module_id: str, interval_minutes: int = 60, **installed_kwargs
    ) -> None:
        """`reconcile_installations` every `interval_minutes`. Never exits, never raises.

        In between, `repair_not_firing` in the tenants where the module is enabled.
        """
        async def full_pass() -> None:
            result = await self.reconcile_installations(module_id, **installed_kwargs)
            logger.info("Subscription reconcile for %s: %s", module_id, result)

        async def enabled() -> list[str]:
            return list((await installed_tenants(module_id, **installed_kwargs)).enabled)

        async def check() -> None:
            # Same lock as the full pass: a check must not undo an uninstall.
            async with self._reconcile_lock:
                await self.repair_not_firing(enabled)

        await self._periodic(interval_minutes, full_pass, check)
