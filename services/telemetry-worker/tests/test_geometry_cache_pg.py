"""observation_geometry_cache against a real PostgreSQL with PostGIS and migration 117.

Runs only with TELEMETRY_PG_GEOMETRY_TEST_DSN (a database where migration 117 is applied);
skipped otherwise. Rows use a synthetic tenant and are removed afterwards.
"""

import asyncio
import os
import sys

import pytest

_SVC_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
if _SVC_DIR not in sys.path:
    sys.path.insert(0, _SVC_DIR)

from telemetry_worker import geometry_cache as gc  # noqa: E402

DSN = os.getenv("TELEMETRY_PG_GEOMETRY_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="TELEMETRY_PG_GEOMETRY_TEST_DSN not set")

TENANT = "tenant_geo_test"
URN = "urn:ngsi-ld:AgriParcel:tenant_geo_test:p1"


def _parcel(x):
    ring = [[x, 0], [x, 1], [x + 1, 1], [x, 0]]
    return {"id": URN, "type": "AgriParcel",
            "location": {"type": "GeoProperty", "value": {"type": "Polygon", "coordinates": [ring]}}}


async def _with_pool(body):
    import asyncpg
    pool = await asyncpg.create_pool(DSN, min_size=1, max_size=2)
    try:
        await gc.delete_geometry(pool, TENANT, URN)
        return await body(pool)
    finally:
        await gc.delete_geometry(pool, TENANT, URN)
        await pool.close()


async def _x(pool):
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(gc._SET_TENANT_SQL, TENANT)
            return await conn.fetchval(
                "SELECT ST_XMin(geom::geometry) FROM observation_geometry_cache "
                "WHERE tenant_id = $1 AND entity_urn = $2", TENANT, URN)


async def _clock(pool):
    async with pool.acquire() as conn:
        return await conn.fetchval("SELECT clock_timestamp()")


def test_a_listing_does_not_overwrite_a_geometry_written_after_it_started():
    async def body(pool):
        listed_at = await _clock(pool)            # the backfill starts its listing (sees x=1)
        assert await gc.upsert_geometry(pool, TENANT, _parcel(5))       # a live notification: x=5
        wrote = await gc.upsert_geometry(pool, TENANT, _parcel(1), listed_before=listed_at)
        return wrote, await _x(pool)

    assert asyncio.run(_with_pool(body)) == (False, 5)


def test_a_listing_still_replaces_an_older_geometry_and_inserts_a_missing_one():
    async def body(pool):
        assert await gc.upsert_geometry(pool, TENANT, _parcel(5))       # cached before the listing
        listed_at = await _clock(pool)
        replaced = await gc.upsert_geometry(pool, TENANT, _parcel(1), listed_before=listed_at)
        x_after_replace = await _x(pool)
        await gc.delete_geometry(pool, TENANT, URN)
        inserted = await gc.upsert_geometry(pool, TENANT, _parcel(2), listed_before=listed_at)
        return replaced, x_after_replace, inserted, await _x(pool)

    assert asyncio.run(_with_pool(body)) == (True, 1, True, 2)


def test_a_live_notification_always_writes():
    async def body(pool):
        assert await gc.upsert_geometry(pool, TENANT, _parcel(5))
        assert await gc.upsert_geometry(pool, TENANT, _parcel(7))
        return await _x(pool)

    assert asyncio.run(_with_pool(body)) == 7
