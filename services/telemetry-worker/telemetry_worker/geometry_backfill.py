"""Startup backfill of observation_geometry_cache (contract 1.4, 8.12).

The geometry subscription fires only on a create or a `location` change, so a
feature that existed before it never reaches the cache, and tier 2 silently
falls back to the logger location for it. At worker start this lists, per
managed tenant, every entity of the subscribed types and upserts its location.
It lists once the subscriptions are re-armed, and a (tenant, type) that failed
because Orion or the database did not answer is tried again until it is done;
any other failure would come back the same, so it is logged once.

Deletion is the dangerous half, so it is guarded:
- a type's cached rows are pruned only after a listing that is complete: every
  page answered 200 with a list, and the distinct ids equal Orion's
  NGSILD-Results-Count (offset paging is not a snapshot; a shifted page would
  otherwise make a live entity look deleted);
- any Orion error discards that listing entirely: nothing upserted, nothing deleted;
- only rows last written before the listing started are candidates, so a row a
  live notification wrote meanwhile is never removed;
- each candidate is asked for by id before its row goes: a delete plus a create
  between two pages keeps the count and hides a live entity from the listing, so
  only a 404 removes the row, and a broker that cannot answer keeps it.

Re-running converges: upserts are idempotent and deletes only remove rows of
entities Orion no longer has. Nothing here raises to the caller.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Sequence

import requests

from common.ngsi_headers import inject_fiware_headers

from . import subscription_manager as sm
from .event_sink import is_connection_error
from .geometry_cache import cached_urns, delete_geometry, upsert_geometry

logger = logging.getLogger(__name__)

GEOMETRY_ENTITY_TYPES = sm.GEOMETRY_ENTITY_TYPES

# Polygons make parcel pages heavy; Orion-LD caps a page at 1000.
PAGE_SIZE = 200
# 200 x 2500 = 500k entities of one type: far beyond any tenant, so hitting it
# means the broker is not paging (the same page again), not a big tenant.
MAX_PAGES = 2500
ORION_TIMEOUT_S = 30
# The start pass completes once every tenant's subscriptions are reconciled: one tenant
# that keeps failing must not hold every other tenant's backfill, so the wait is bounded.
SUBSCRIPTIONS_WAIT_LIMIT_S = 600


class ListingFailed(Exception):
    """Orion did not return a usable listing; nothing from it may be used.

    ``retryable``: Orion did not answer, or answered 5xx, so a later attempt can succeed.
    Any other answer (4xx, a body that is not a list, a listing that never ends) would
    come back the same: it is logged once and not retried.
    """

    def __init__(self, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


@dataclass(frozen=True)
class Listing:
    entities: List[Dict[str, Any]]
    complete: bool


@dataclass
class BackfillSummary:
    tenant_id: str
    upserted: int = 0
    deleted: int = 0
    skipped: int = 0
    failed: int = 0
    # Every type not fully done; split below by what happens next.
    incomplete_types: List[str] = field(default_factory=list)
    # Orion or the database did not answer: tried again.
    retry_types: List[str] = field(default_factory=list)
    # A failure a retry cannot change (Orion's answer, the data, a bug): logged once.
    gave_up_types: List[str] = field(default_factory=list)
    # Listed and upserted, but not verifiably complete: nothing pruned, not retried.
    unverified_types: List[str] = field(default_factory=list)

    def owe(self, kind: List[str], entity_type: str) -> None:
        if entity_type not in self.incomplete_types:
            self.incomplete_types.append(entity_type)
        if entity_type not in kind:
            kind.append(entity_type)


def list_entities(
    tenant_id: str,
    entity_type: str,
    *,
    http_get: Callable[..., Any] = requests.get,
    page_size: int = PAGE_SIZE,
    max_pages: int = MAX_PAGES,
) -> Listing:
    """Every entity of one type for one tenant (normalized), following Orion's paging.

    Raises ListingFailed on any non-200 page, a body that is not a list, a
    transport error, or a listing that never ends. `complete` is True only when
    the distinct ids match NGSILD-Results-Count on every page.

    ASSUMPTION: no `attrs=location` filter. In NGSI-LD `attrs` also drops entities
    that lack the attribute, which would make an entity without a location look
    deleted; the cache prune is defined on entity existence.
    """
    # Same headers as the subscriptions (subscription_manager._make_headers).
    headers = inject_fiware_headers({}, tenant=tenant_id, has_context_in_body=False)
    url = f"{sm.ORION_URL}/ngsi-ld/v1/entities"
    entities: List[Dict[str, Any]] = []
    counts = set()
    offset = 0
    for _ in range(max_pages):
        params = {"type": entity_type, "limit": page_size, "offset": offset, "count": "true"}
        try:
            resp = http_get(url, headers=headers, params=params, timeout=ORION_TIMEOUT_S)
        except requests.RequestException as e:
            raise ListingFailed(f"transport error at offset={offset}: {e}", retryable=True) from e
        if resp.status_code != 200:
            raise ListingFailed(
                f"HTTP {resp.status_code} at offset={offset}", retryable=resp.status_code >= 500,
            )
        try:
            page = resp.json()
        except ValueError as e:
            raise ListingFailed(f"invalid JSON at offset={offset}") from e
        if not isinstance(page, list):
            raise ListingFailed(f"page at offset={offset} is not a list")
        raw_count = resp.headers.get("NGSILD-Results-Count")
        try:
            counts.add(int(raw_count) if raw_count is not None else None)
        except ValueError:
            counts.add(None)
        entities.extend(page)
        if len(page) < page_size:
            ids = [e.get("id") for e in entities if isinstance(e, dict)]
            distinct = set(i for i in ids if isinstance(i, str) and i)
            complete = (
                len(counts) == 1
                and None not in counts
                and len(distinct) == len(entities) == next(iter(counts))
            )
            return Listing(entities=entities, complete=complete)
        offset += page_size
    raise ListingFailed(f"no short page after {max_pages} pages (broker not paging?)")


def entity_exists(
    tenant_id: str, urn: str, *, http_get: Callable[..., Any] = requests.get,
) -> bool:
    """Whether the broker still has this entity: True on 200, False on 404.

    Raises ListingFailed on any other answer (retryable on a transport error or a
    5xx), so a row is never removed on an answer that does not say the entity is gone.
    """
    headers = inject_fiware_headers({}, tenant=tenant_id, has_context_in_body=False)
    try:
        resp = http_get(f"{sm.ORION_URL}/ngsi-ld/v1/entities/{urn}", headers=headers,
                        timeout=ORION_TIMEOUT_S)
    except requests.RequestException as e:
        raise ListingFailed(f"transport error reading {urn}: {e}", retryable=True) from e
    if resp.status_code == 200:
        return True
    if resp.status_code == 404:
        return False
    raise ListingFailed(f"HTTP {resp.status_code} reading {urn}", retryable=resp.status_code >= 500)


def orion_tenant(tenant_id: str) -> str:
    """The tenant id Orion holds (and echoes in NGSILD-Tenant on every notification).

    Live notifications key the cache by that header, so the backfill keys rows by
    the same normalized id rather than by the raw tenants row.
    """
    headers = inject_fiware_headers({}, tenant=tenant_id, has_context_in_body=False)
    return headers.get("NGSILD-Tenant") or tenant_id


async def db_now(pool) -> datetime:
    """The database clock: updated_at is written with it, so candidates compare against it."""
    async with pool.acquire() as conn:
        return await conn.fetchval("SELECT clock_timestamp()")


async def _backfill_type(
    pool, tenant_id: str, entity_type: str, lister: Callable[[str, str], Listing],
    summary: BackfillSummary,
) -> None:
    started = await db_now(pool)
    try:
        listing = await asyncio.to_thread(lister, tenant_id, entity_type)
    except ListingFailed as e:
        summary.owe(summary.retry_types if e.retryable else summary.gave_up_types, entity_type)
        logger.error(
            "geometry backfill listing failed, cache left untouched: tenant_id=%s "
            "entity_type=%s will_retry=%s error=%s",
            tenant_id, entity_type, "yes" if e.retryable else "no", e,
        )
        return

    listed = set()
    for entity in listing.entities:
        urn = entity.get("id") if isinstance(entity, dict) else None
        if isinstance(urn, str) and urn:
            listed.add(urn)
    for entity in listing.entities:
        if not isinstance(entity, dict):
            summary.skipped += 1
            continue
        urn = entity.get("id")
        try:
            if await upsert_geometry(pool, tenant_id, entity, listed_before=started):
                summary.upserted += 1
            else:
                summary.skipped += 1
        except Exception as e:
            summary.failed += 1
            retry = is_connection_error(e)
            summary.owe(summary.retry_types if retry else summary.gave_up_types, entity_type)
            logger.error(
                "geometry backfill upsert failed: tenant_id=%s entity_type=%s entity_urn=%s "
                "will_retry=%s error=%s", tenant_id, entity_type, urn, "yes" if retry else "no", e,
            )
            if retry:
                # The database is gone: the rest would each wait out its own timeout.
                # The whole type is listed and written again on the next attempt.
                return

    if not listing.complete:
        if entity_type not in summary.retry_types + summary.gave_up_types:
            summary.owe(summary.unverified_types, entity_type)
        logger.warning(
            "geometry backfill listing not verifiably complete, nothing deleted: "
            "tenant_id=%s entity_type=%s listed=%d", tenant_id, entity_type, len(listing.entities),
        )
        return

    for urn in sorted(await cached_urns(pool, tenant_id, entity_type, started) - listed):
        try:
            still_there = await asyncio.to_thread(entity_exists, tenant_id, urn)
        except ListingFailed as e:
            summary.owe(summary.retry_types if e.retryable else summary.gave_up_types, entity_type)
            logger.error(
                "geometry backfill could not confirm a deletion, rows kept: tenant_id=%s "
                "entity_type=%s entity_urn=%s will_retry=%s error=%s",
                tenant_id, entity_type, urn, "yes" if e.retryable else "no", e,
            )
            return
        if still_there:
            logger.warning(
                "geometry backfill kept the row of an entity the listing missed (it still "
                "exists): tenant_id=%s entity_type=%s entity_urn=%s", tenant_id, entity_type, urn,
            )
            continue
        if await delete_geometry(pool, tenant_id, urn):
            summary.deleted += 1
            logger.info(
                "geometry backfill removed cached row of a deleted entity: tenant_id=%s "
                "entity_type=%s entity_urn=%s", tenant_id, entity_type, urn,
            )


async def backfill_tenant(
    pool,
    tenant_id: str,
    *,
    lister: Callable[[str, str], Listing] = list_entities,
    types: Sequence[str] = GEOMETRY_ENTITY_TYPES,
) -> BackfillSummary:
    """Backfill one tenant, type by type; one failing type never stops the others."""
    summary = BackfillSummary(tenant_id=tenant_id)
    for entity_type in types:
        try:
            await _backfill_type(pool, tenant_id, entity_type, lister, summary)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            retry = is_connection_error(e)
            summary.owe(summary.retry_types if retry else summary.gave_up_types, entity_type)
            logger.error(
                "geometry backfill failed: tenant_id=%s entity_type=%s will_retry=%s error=%s",
                tenant_id, entity_type, "yes" if retry else "no", e, exc_info=True,
            )
    return summary


def _pairs(owed: Optional[Dict[str, List[str]]]) -> str:
    if owed is None:
        return "all"
    return ",".join(f"{t}/{et}" for t, types in owed.items() for et in types) or "-"


async def _backfill_round(
    pool,
    owed: Optional[Dict[str, List[str]]],
    tenants_fn: Callable[[], List[str]],
    lister: Callable[[str, str], Listing],
    types: Sequence[str],
    latest: Dict[str, BackfillSummary],
    settled: Dict[str, str],
) -> Optional[Dict[str, List[str]]]:
    """One pass over what is owed (None: every type of every managed tenant).

    Returns what is still owed: {} when nothing is, None when the tenant list could not
    be read (then everything still is). ``latest`` keeps each tenant's last summary and
    ``settled`` the pairs left as they are ("tenant/type" -> gave_up or unverified, as
    the last listing of that pair found them): both stay bounded however long the
    retry lasts.
    """
    if owed is None:
        try:
            tenants = await asyncio.to_thread(tenants_fn)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(
                "geometry backfill could not read the tenants: will_retry=yes error=%s", e,
                exc_info=True,
            )
            return None
        owed = {}
        for raw in tenants:
            owed.setdefault(orion_tenant(raw), list(types))

    still: Dict[str, List[str]] = {}
    for tenant_id, tenant_types in owed.items():
        s = await backfill_tenant(pool, tenant_id, lister=lister, types=tenant_types)
        latest[tenant_id] = s
        for entity_type in tenant_types:
            pair = f"{tenant_id}/{entity_type}"
            if entity_type in s.gave_up_types:
                settled[pair] = "gave_up"
            elif entity_type in s.unverified_types:
                settled[pair] = "unverified"
            else:
                settled.pop(pair, None)
        level = logging.WARNING if (s.failed or s.incomplete_types) else logging.INFO
        logger.log(
            level,
            "geometry backfill done: tenant_id=%s upserted=%d deleted=%d skipped=%d "
            "failed=%d incomplete_types=%s retry_types=%s",
            s.tenant_id, s.upserted, s.deleted, s.skipped, s.failed,
            ",".join(s.incomplete_types) or "-", ",".join(s.retry_types) or "-",
        )
        if s.retry_types:
            still[tenant_id] = list(s.retry_types)
    return still


async def run_geometry_backfill(
    pool,
    *,
    subscriptions_complete: Optional[asyncio.Event] = None,
    wait_limit_s: float = SUBSCRIPTIONS_WAIT_LIMIT_S,
    tenants_fn: Callable[[], List[str]] = sm.read_managed_tenants,
    lister: Callable[[str, str], Listing] = list_entities,
    types: Sequence[str] = GEOMETRY_ENTITY_TYPES,
    sleep: Callable[[float], Any] = asyncio.sleep,
) -> List[BackfillSummary]:
    """Backfill every managed tenant, then retry what failed until it is done.

    Lists only after ``subscriptions_complete`` is set (the first complete subscription
    pass: the geometry subscription is armed, so a change made while it lists is still
    notified), or after ``wait_limit_s`` without it. A (tenant, type) that failed because
    Orion or the database did not answer (a transport error, a 5xx, a connection error)
    is tried again at the start pass rhythm (10 s, doubling up to 300 s) without giving
    up, one log line per failure; any other failure would come back the same and is
    logged once; a listing not verifiably complete keeps its upserts and prunes nothing.
    The tenant list is read strictly: a read error is retried, never narrowed. Logs ``geometry_backfill_finished`` at the end. Never raises
    (except cancellation at shutdown); returns each tenant's last summary.
    """
    if subscriptions_complete is not None:
        # asyncio.timeout, not wait_for: on 3.11 wait_for can swallow a cancellation.
        try:
            async with asyncio.timeout(wait_limit_s):
                await subscriptions_complete.wait()
        except TimeoutError:
            logger.warning(
                "geometry_backfill_wait_limit waited_s=%s: the subscription start pass is "
                "not complete, backfilling anyway", wait_limit_s,
            )
    latest: Dict[str, BackfillSummary] = {}
    settled: Dict[str, str] = {}
    owed: Optional[Dict[str, List[str]]] = None
    delay = sm.START_RETRY_FIRST_S
    attempts = 0
    while True:
        attempts += 1
        try:
            owed = await _backfill_round(pool, owed, tenants_fn, lister, types, latest, settled)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # what this round held is still owed
            logger.error("geometry backfill round failed: will_retry=yes error=%s", e, exc_info=True)
        if owed == {}:
            gave_up = sum(kind == "gave_up" for kind in settled.values())
            logger.log(
                logging.WARNING if settled else logging.INFO,
                "geometry_backfill_finished attempts=%d gave_up=%d unverified=%d pairs=%s",
                attempts, gave_up, len(settled) - gave_up,
                ",".join(f"{pair}:{kind}" for pair, kind in settled.items()) or "-",
            )
            return list(latest.values())
        logger.warning(
            "geometry_backfill_incomplete attempts=%d retry_s=%s owed=%s",
            attempts, delay, _pairs(owed),
        )
        await sleep(delay)
        delay = min(delay * 2, sm.START_RETRY_MAX_S)
