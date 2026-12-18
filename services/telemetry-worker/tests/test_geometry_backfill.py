"""Startup backfill of observation_geometry_cache from Orion (pre-existing features)."""

import asyncio
import logging
import os
import sys
from datetime import datetime, timedelta, timezone

import asyncpg
import psycopg2
import pytest
import requests
from requests.structures import CaseInsensitiveDict

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_SVC_DIR = os.path.normpath(os.path.join(_TEST_DIR, ".."))
_SERVICES_DIR = os.path.normpath(os.path.join(_SVC_DIR, ".."))
for _p in [_SVC_DIR, _SERVICES_DIR]:
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

import telemetry_worker.geometry_backfill as gb
import telemetry_worker.subscription_manager as sm

TENANT = "tenant_a"
POLY = {"type": "Polygon", "coordinates": [[[0, 0], [0, 1], [1, 1], [0, 0]]]}
STARTED = datetime(2026, 11, 20, 10, 0, tzinfo=timezone.utc)


def _parcel(n, location=True, etype="AgriParcel"):
    ent = {"id": f"urn:ngsi-ld:{etype}:{TENANT}:p{n}", "type": etype}
    if location:
        ent["location"] = {"type": "GeoProperty", "value": POLY}
    return ent


class _Resp:
    def __init__(self, status, body, count=None):
        self.status_code = status
        self._body = body
        self.headers = CaseInsensitiveDict()
        if count is not None:
            self.headers["NGSILD-Results-Count"] = str(count)

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


class FakeOrion:
    """Serves GET /ngsi-ld/v1/entities pages by type/offset/limit, with optional faults."""

    def __init__(self, by_type, *, fail_at_offset=None, status=500, count_delta=0,
                 no_count=False, repeat_page=False):
        self.by_type = by_type
        self.fail_at_offset = fail_at_offset
        self.status = status
        self.count_delta = count_delta
        self.no_count = no_count
        self.repeat_page = repeat_page
        self.calls = []

    def __call__(self, url, headers=None, params=None, timeout=None):
        self.calls.append({"url": url, "headers": headers, "params": dict(params)})
        if self.fail_at_offset is not None and params["offset"] == self.fail_at_offset:
            if self.status is None:
                raise requests.ConnectionError("broker down")
            return _Resp(self.status, {"detail": "boom"})
        ents = self.by_type.get(params["type"], [])
        off = 0 if self.repeat_page else params["offset"]
        page = ents[off: off + params["limit"]]
        count = None if self.no_count else len(ents) + self.count_delta
        return _Resp(200, page, count)


class FakeStore:
    """In-memory stand-in for the geometry_cache functions (keyed like the table)."""

    def __init__(self, rows=None, fail_upsert=()):
        # (tenant, urn) -> (entity_type, updated_at)
        self.rows = dict(rows or {})
        self.fail_upsert = set(fail_upsert)
        self.fail_exc = lambda: RuntimeError("db down")
        self.fail_by_urn = {}
        self.attempts = 0
        self.listed_before = []
        self.clock = STARTED
        self.in_orion = set()      # urns a by-id GET still finds
        self.exists_error = None   # exception raised by that GET
        self.exists_calls = []
        self.upserts = []
        self.deletes = []

    async def upsert(self, pool, tenant_id, entity, listed_before=None):
        self.attempts += 1
        self.listed_before.append(listed_before)
        if entity["id"] in self.fail_by_urn:
            raise self.fail_by_urn[entity["id"]]()
        if entity["id"] in self.fail_upsert:
            raise self.fail_exc()
        if not entity.get("location"):
            return False
        cached = self.rows.get((tenant_id, entity["id"]))
        if listed_before is not None and cached is not None and cached[1] >= listed_before:
            return False  # as the SQL: a row written since the listing started is newer
        self.upserts.append((tenant_id, entity["id"]))
        self.clock += timedelta(seconds=1)
        self.rows[(tenant_id, entity["id"])] = (entity["type"], self.clock)
        return True

    async def delete(self, pool, tenant_id, urn):
        self.deletes.append((tenant_id, urn))
        return self.rows.pop((tenant_id, urn), None) is not None

    async def cached(self, pool, tenant_id, entity_type, before):
        return {u for (t, u), (et, ts) in self.rows.items()
                if t == tenant_id and et == entity_type and ts < before}

    def exists(self, tenant_id, urn):
        self.exists_calls.append(urn)
        if self.exists_error is not None:
            raise self.exists_error
        return urn in self.in_orion

    async def now(self, pool):
        """The database clock: it moves with every read and write, so a listing started
        after a write is strictly later than it (as now() in a later transaction)."""
        self.clock += timedelta(seconds=1)
        return self.clock


@pytest.fixture
def store(monkeypatch):
    s = FakeStore()
    monkeypatch.setattr(gb, "upsert_geometry", s.upsert)
    monkeypatch.setattr(gb, "delete_geometry", s.delete)
    monkeypatch.setattr(gb, "cached_urns", s.cached)
    monkeypatch.setattr(gb, "db_now", s.now)
    monkeypatch.setattr(gb, "entity_exists", s.exists)
    return s


def _lister(orion, page_size=2):
    def lister(tenant_id, entity_type):
        return gb.list_entities(tenant_id, entity_type, http_get=orion, page_size=page_size)
    return lister


def _run(store, orion, types=("AgriParcel",), page_size=2):
    return asyncio.run(gb.backfill_tenant(
        None, TENANT, lister=_lister(orion, page_size), types=types))


OLD = STARTED.replace(hour=9)


# ---- listing ---------------------------------------------------------------

def test_listing_pages_until_a_short_page():
    orion = FakeOrion({"AgriParcel": [_parcel(i) for i in range(5)]})
    listing = gb.list_entities(TENANT, "AgriParcel", http_get=orion, page_size=2)
    assert [e["id"] for e in listing.entities] == [_parcel(i)["id"] for i in range(5)]
    assert listing.complete
    assert [c["params"]["offset"] for c in orion.calls] == [0, 2, 4]
    first = orion.calls[0]
    assert first["url"].endswith("/ngsi-ld/v1/entities")
    assert first["params"]["type"] == "AgriParcel"
    assert first["params"]["count"] == "true"
    assert first["headers"] == sm._make_headers(TENANT)  # same headers as the subscriptions


def test_listing_exact_multiple_of_page_size_needs_an_empty_page():
    orion = FakeOrion({"AgriParcel": [_parcel(i) for i in range(4)]})
    listing = gb.list_entities(TENANT, "AgriParcel", http_get=orion, page_size=2)
    assert len(listing.entities) == 4 and listing.complete
    assert [c["params"]["offset"] for c in orion.calls] == [0, 2, 4]


@pytest.mark.parametrize("status", [500, 404, 401, None])
def test_listing_error_raises(status):
    orion = FakeOrion({"AgriParcel": [_parcel(i) for i in range(5)]},
                      fail_at_offset=2, status=status)
    with pytest.raises(gb.ListingFailed):
        gb.list_entities(TENANT, "AgriParcel", http_get=orion, page_size=2)


def test_listing_non_list_body_raises():
    def get(url, headers=None, params=None, timeout=None):
        return _Resp(200, {"not": "a list"}, 0)
    with pytest.raises(gb.ListingFailed):
        gb.list_entities(TENANT, "AgriParcel", http_get=get, page_size=2)


def test_listing_count_mismatch_is_not_complete():
    orion = FakeOrion({"AgriParcel": [_parcel(i) for i in range(3)]}, count_delta=1)
    assert not gb.list_entities(TENANT, "AgriParcel", http_get=orion, page_size=2).complete


def test_listing_without_count_is_not_complete():
    orion = FakeOrion({"AgriParcel": [_parcel(i) for i in range(3)]}, no_count=True)
    assert not gb.list_entities(TENANT, "AgriParcel", http_get=orion, page_size=2).complete


def test_listing_that_never_ends_raises():
    orion = FakeOrion({"AgriParcel": [_parcel(i) for i in range(2)]}, repeat_page=True)
    with pytest.raises(gb.ListingFailed):
        gb.list_entities(TENANT, "AgriParcel", http_get=orion, page_size=2, max_pages=5)


# ---- backfill --------------------------------------------------------------

def test_backfill_upserts_located_and_skips_unlocated(store):
    orion = FakeOrion({"AgriParcel": [_parcel(0), _parcel(1), _parcel(2, location=False)]})
    summary = _run(store, orion)
    assert summary.upserted == 2
    assert summary.skipped == 1
    assert summary.deleted == 0
    assert summary.incomplete_types == []


def test_backfill_invalid_geometry_is_skipped_by_the_real_helper(monkeypatch, store):
    from telemetry_worker import geometry_cache

    monkeypatch.setattr(gb, "upsert_geometry", geometry_cache.upsert_geometry)
    bad = _parcel(0)
    bad["location"] = {"type": "GeoProperty", "value": {"type": "Polygon", "coordinates": []}}
    summary = _run(store, FakeOrion({"AgriParcel": [bad]}))
    assert summary.skipped == 1 and summary.upserted == 0  # no pool touched


def test_backfill_deletes_rows_of_entities_gone_after_full_listing(store):
    gone = _parcel(9)["id"]
    store.rows[(TENANT, gone)] = ("AgriParcel", OLD)
    store.rows[(TENANT, "urn:ngsi-ld:AgriPlant:x")] = ("AgriPlant", OLD)  # other type
    store.rows[("tenant_b", "urn:ngsi-ld:AgriParcel:tenant_b:p1")] = ("AgriParcel", OLD)
    summary = _run(store, FakeOrion({"AgriParcel": [_parcel(0), _parcel(1), _parcel(2)]}))
    assert summary.deleted == 1
    assert store.deletes == [(TENANT, gone)]
    assert store.exists_calls == [gone]  # only candidates are checked, one GET each
    assert (TENANT, "urn:ngsi-ld:AgriPlant:x") in store.rows
    assert ("tenant_b", "urn:ngsi-ld:AgriParcel:tenant_b:p1") in store.rows


def test_backfill_keeps_rows_written_after_the_listing_started(store):
    fresh = "urn:ngsi-ld:AgriParcel:tenant_a:new"  # created by a live notification
    store.rows[(TENANT, fresh)] = ("AgriParcel", STARTED.replace(hour=10, minute=1))
    summary = _run(store, FakeOrion({"AgriParcel": [_parcel(0)]}))
    assert summary.deleted == 0
    assert (TENANT, fresh) in store.rows


def test_backfill_keeps_listed_entity_without_location(store):
    store.rows[(TENANT, _parcel(0)["id"])] = ("AgriParcel", OLD)
    summary = _run(store, FakeOrion({"AgriParcel": [_parcel(0, location=False)]}))
    assert summary.deleted == 0 and summary.skipped == 1


@pytest.mark.parametrize("status", [500, 404, None])
def test_backfill_orion_error_leaves_cache_untouched(store, status):
    gone = _parcel(9)["id"]
    store.rows[(TENANT, gone)] = ("AgriParcel", OLD)
    before = dict(store.rows)
    orion = FakeOrion({"AgriParcel": [_parcel(i) for i in range(5)]},
                      fail_at_offset=2, status=status)
    summary = _run(store, orion)
    assert store.rows == before
    assert store.upserts == [] and store.deletes == []
    assert summary.incomplete_types == ["AgriParcel"]


def test_backfill_partial_listing_upserts_but_never_deletes(store):
    gone = _parcel(9)["id"]
    store.rows[(TENANT, gone)] = ("AgriParcel", OLD)
    summary = _run(store, FakeOrion({"AgriParcel": [_parcel(0), _parcel(1)]}, count_delta=1))
    assert summary.upserted == 2
    assert store.deletes == []
    assert summary.incomplete_types == ["AgriParcel"]


def test_backfill_one_type_failing_does_not_stop_the_others(store):
    class Mixed(FakeOrion):
        def __call__(self, url, headers=None, params=None, timeout=None):
            if params["type"] == "AgriParcelZone":
                return _Resp(503, {})
            return super().__call__(url, headers=headers, params=params, timeout=timeout)

    orion = Mixed({"AgriParcel": [_parcel(0)], "AgriPlant": [_parcel(1, etype="AgriPlant")]})
    summary = _run(store, orion, types=("AgriParcel", "AgriParcelZone", "AgriPlant"))
    assert summary.upserted == 2
    assert summary.incomplete_types == ["AgriParcelZone"]


def test_backfill_upsert_error_is_counted_not_raised(store):
    store.fail_upsert = {_parcel(1)["id"]}
    summary = _run(store, FakeOrion({"AgriParcel": [_parcel(0), _parcel(1)]}))
    assert summary.upserted == 1 and summary.failed == 1


def test_backfill_rerun_is_harmless(store):
    orion = FakeOrion({"AgriParcel": [_parcel(0), _parcel(1)]})
    first = _run(store, orion)
    rows = dict(store.rows)
    second = _run(store, orion)
    assert (first.upserted, first.deleted) == (second.upserted, second.deleted) == (2, 0)
    assert set(store.rows) == set(rows)


def test_run_covers_every_managed_tenant_and_logs_a_summary(store, caplog):
    orion = FakeOrion({"AgriParcel": [_parcel(0)]})
    caplog.set_level(logging.INFO, logger=gb.logger.name)
    summaries = asyncio.run(gb.run_geometry_backfill(
        None, tenants_fn=lambda: [TENANT, "tenant_b"], lister=_lister(orion),
        types=("AgriParcel",)))
    assert [s.tenant_id for s in summaries] == [gb.orion_tenant(TENANT), gb.orion_tenant("tenant_b")]
    lines = [r.getMessage() for r in caplog.records if "geometry backfill" in r.getMessage()]
    assert any(f"tenant_id={gb.orion_tenant(TENANT)}" in m and "upserted=1" in m and "deleted=0" in m
               and "skipped=0" in m for m in lines)




def test_default_types_are_the_geometry_subscription_types():
    assert gb.GEOMETRY_ENTITY_TYPES == sm.GEOMETRY_ENTITY_TYPES
    sub = next(s for s in sm.SUBSCRIPTIONS
               if s["notification"]["endpoint"]["uri"].endswith("/notify/geometry"))
    assert tuple(e["type"] for e in sub["entities"]) == sm.GEOMETRY_ENTITY_TYPES


def test_worker_backfills_in_the_background_after_the_complete_subscription_pass():
    with open(os.path.join(_SVC_DIR, "app.py"), encoding="utf-8") as f:
        src = f.read()
    flat = " ".join(src.split())
    assert ("run_subscription_reconcile( ensure_subscriptions_for_all_tenants, "
            "complete=subscriptions_complete" in flat.replace("(ensure", "( ensure"))
    assert "run_geometry_backfill(sink._pool, subscriptions_complete=subscriptions_complete)" in flat
    assert src.index("backfill_task = asyncio.create_task(") < src.index("    yield")
    assert "backfill_task.cancel()" in src


def test_rows_are_keyed_by_the_tenant_orion_notifies_with(store):
    """Live notifications key the cache by the NGSILD-Tenant header Orion echoes, which is
    the normalized id: the backfill must write the same key, not the raw tenants row."""
    seen = []

    def lister(tenant_id, entity_type):
        seen.append(tenant_id)
        return gb.Listing(entities=[_parcel(0)], complete=True)

    raw = "Tenant_A"
    expected = sm._make_headers(raw)["NGSILD-Tenant"]
    assert expected != raw  # the case this guards
    summaries = asyncio.run(gb.run_geometry_backfill(
        None, tenants_fn=lambda: [raw], lister=lister, types=("AgriParcel",)))
    assert [s.tenant_id for s in summaries] == [expected]
    assert seen == [expected]
    assert store.upserts == [(expected, _parcel(0)["id"])]


# ---- retry until done (the backfill used to run once, possibly with Orion still down) ----


class DownThenUp(FakeOrion):
    """The first `down_calls` requests fail (connection refused, or `down_status`), then it serves."""

    def __init__(self, by_type, down_calls, down_status=None, **kw):
        super().__init__(by_type, **kw)
        self.down_calls = down_calls
        self.down_status = down_status

    def __call__(self, url, headers=None, params=None, timeout=None):
        if len(self.calls) < self.down_calls:
            self.calls.append({"url": url, "headers": headers, "params": dict(params)})
            if self.down_status is None:
                raise requests.ConnectionError("connection refused")
            return _Resp(self.down_status, {"detail": "boom"})
        return super().__call__(url, headers=headers, params=params, timeout=timeout)


class Clock:
    """A fake clock. A run that keeps retrying past `limit` pauses fails the test, not hangs it."""

    def __init__(self, on_sleep=None, limit=30):
        self.sleeps = []
        self.on_sleep = on_sleep
        self.limit = limit

    async def sleep(self, s):
        self.sleeps.append(s)
        assert len(self.sleeps) <= self.limit, f"still retrying after {self.limit} pauses"
        if self.on_sleep:
            self.on_sleep(len(self.sleeps))


def _until_done(orion=None, *, lister=None, tenants=(TENANT,), types=("AgriParcel",), clock=None, **kw):
    clock = clock or Clock()
    summaries = asyncio.run(gb.run_geometry_backfill(
        None, tenants_fn=tenants if callable(tenants) else (lambda: list(tenants)),
        lister=lister or _lister(orion), types=types, sleep=clock.sleep, **kw))
    return summaries, clock.sleeps


def _messages(caplog):
    return [r.getMessage() for r in caplog.records if r.name == gb.logger.name]


T = gb.orion_tenant(TENANT)
PLANT = _parcel(1, etype="AgriPlant")


def test_orion_down_at_start_fills_the_cache_once_orion_answers(store, caplog):
    caplog.set_level(logging.INFO, logger=gb.logger.name)
    orion = DownThenUp({"AgriParcel": [_parcel(0)], "AgriPlant": [PLANT]}, down_calls=4)
    _, sleeps = _until_done(orion, types=("AgriParcel", "AgriPlant"))
    assert set(store.rows) == {(T, _parcel(0)["id"]), (T, PLANT["id"])}
    assert sleeps == [sm.START_RETRY_FIRST_S, 2 * sm.START_RETRY_FIRST_S]
    msgs = _messages(caplog)
    assert sum("listing failed" in m and "will_retry=yes" in m for m in msgs) == 4  # one per failure
    assert any(m.startswith("geometry_backfill_finished attempts=3") for m in msgs)


def test_only_the_pairs_that_failed_are_listed_again(store):

    class PlantDownOnce(FakeOrion):
        def __call__(self, url, headers=None, params=None, timeout=None):
            if params["type"] == "AgriPlant" and not any(
                    c["params"]["type"] == "AgriPlant" for c in self.calls):
                self.calls.append({"url": url, "headers": headers, "params": dict(params)})
                return _Resp(503, {})
            return super().__call__(url, headers=headers, params=params, timeout=timeout)

    orion = PlantDownOnce({"AgriParcel": [_parcel(0)], "AgriPlant": [PLANT]})
    _, sleeps = _until_done(orion, types=("AgriParcel", "AgriPlant"))
    assert [c["params"]["type"] for c in orion.calls] == ["AgriParcel", "AgriPlant", "AgriPlant"]
    assert sleeps == [sm.START_RETRY_FIRST_S]
    assert (T, PLANT["id"]) in store.rows


@pytest.mark.parametrize("status,retryable", [
    (None, True), (500, True), (503, True), (404, False), (400, False), (422, False),
])
def test_a_failed_listing_says_whether_retrying_can_help(status, retryable):
    orion = FakeOrion({"AgriParcel": [_parcel(0)]}, fail_at_offset=0, status=status)
    with pytest.raises(gb.ListingFailed) as exc:
        gb.list_entities(TENANT, "AgriParcel", http_get=orion)
    assert exc.value.retryable is retryable


def test_unusable_answers_are_not_retryable():
    with pytest.raises(gb.ListingFailed) as exc:
        gb.list_entities(TENANT, "AgriParcel", http_get=lambda *a, **k: _Resp(200, {"type": "x"}))
    assert exc.value.retryable is False
    with pytest.raises(gb.ListingFailed) as exc:
        gb.list_entities(TENANT, "AgriParcel", http_get=lambda *a, **k: _Resp(200, ValueError("x")))
    assert exc.value.retryable is False
    with pytest.raises(gb.ListingFailed) as exc:
        gb.list_entities(TENANT, "AgriParcel",
                         http_get=FakeOrion({"AgriParcel": [_parcel(i) for i in range(3)]},
                                            repeat_page=True),
                         page_size=2, max_pages=3)
    assert exc.value.retryable is False


@pytest.mark.parametrize("status", [404, 400])
def test_an_answer_retrying_cannot_fix_is_logged_once_and_not_retried(store, caplog, status):
    caplog.set_level(logging.INFO, logger=gb.logger.name)
    orion = FakeOrion({"AgriParcel": [_parcel(0)]}, fail_at_offset=0, status=status)
    _, sleeps = _until_done(orion)
    assert sleeps == [] and len(orion.calls) == 1
    msgs = _messages(caplog)
    assert sum("listing failed" in m and "will_retry=no" in m for m in msgs) == 1
    assert any(m.startswith("geometry_backfill_finished attempts=1") and "gave_up=1" in m
               for m in msgs)


def test_a_listing_not_verifiably_complete_is_not_retried(store, caplog):
    caplog.set_level(logging.INFO, logger=gb.logger.name)
    orion = FakeOrion({"AgriParcel": [_parcel(0)]}, count_delta=1)
    _, sleeps = _until_done(orion)
    assert sleeps == [] and len(orion.calls) == 1
    assert store.upserts == [(T, _parcel(0)["id"])]
    assert any(m.startswith("geometry_backfill_finished attempts=1") and "unverified=1" in m
               for m in _messages(caplog))


def test_a_database_connection_error_while_writing_is_retried(store):
    store.fail_upsert = {_parcel(1)["id"]}
    store.fail_exc = lambda: ConnectionRefusedError("connection refused")
    clock = Clock(on_sleep=lambda n: store.fail_upsert.clear())
    orion = FakeOrion({"AgriParcel": [_parcel(0), _parcel(1)]})
    _, sleeps = _until_done(orion, clock=clock)
    assert sleeps == [sm.START_RETRY_FIRST_S]
    assert {(T, _parcel(0)["id"]), (T, _parcel(1)["id"])} <= set(store.rows)


def test_a_database_error_about_the_data_is_logged_once_not_retried(store, caplog):
    caplog.set_level(logging.INFO, logger=gb.logger.name)
    store.fail_upsert = {_parcel(1)["id"]}
    store.fail_exc = lambda: asyncpg.exceptions.InvalidParameterValueError("bad geometry")
    _, sleeps = _until_done(FakeOrion({"AgriParcel": [_parcel(0), _parcel(1)]}))
    assert sleeps == []
    assert (T, _parcel(0)["id"]) in store.rows
    msgs = _messages(caplog)
    assert sum("upsert failed" in m and "will_retry=no" in m for m in msgs) == 1
    assert any(m.startswith("geometry_backfill_finished attempts=1") and "gave_up=1" in m
               for m in msgs)


def test_a_type_with_both_kinds_of_write_error_is_retried_while_the_connection_fails(store, caplog):
    caplog.set_level(logging.INFO, logger=gb.logger.name)
    bad, lost = _parcel(1)["id"], _parcel(2)["id"]
    store.fail_by_urn = {
        bad: lambda: asyncpg.exceptions.InvalidParameterValueError("bad geometry"),
        lost: lambda: ConnectionRefusedError("connection refused"),
    }
    clock = Clock(on_sleep=lambda n: store.fail_by_urn.pop(lost, None))
    _, sleeps = _until_done(FakeOrion({"AgriParcel": [_parcel(0), _parcel(1), _parcel(2)]}),
                            clock=clock)
    assert sleeps == [sm.START_RETRY_FIRST_S]  # retried once, then only the bad data is left
    assert (T, lost) in store.rows and (T, bad) not in store.rows
    assert any(m.startswith("geometry_backfill_finished attempts=2") and "gave_up=1" in m
               for m in _messages(caplog))


def test_an_unexpected_error_is_logged_once_not_retried(store, monkeypatch):
    async def now(pool):
        raise RuntimeError("a bug, not an outage")

    monkeypatch.setattr(gb, "db_now", now)
    _, sleeps = _until_done(FakeOrion({"AgriParcel": [_parcel(0)]}))
    assert sleeps == []


def test_a_database_error_before_listing_is_retried(store, monkeypatch):
    calls = []

    async def now(pool):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("connection refused")
        return STARTED

    monkeypatch.setattr(gb, "db_now", now)
    _, sleeps = _until_done(FakeOrion({"AgriParcel": [_parcel(0)]}))
    assert sleeps == [sm.START_RETRY_FIRST_S]
    assert (T, _parcel(0)["id"]) in store.rows


def test_a_tenant_list_that_cannot_be_read_retries_everything(store):
    reads = []

    def tenants():
        reads.append(1)
        if len(reads) == 1:
            raise RuntimeError("db down")
        return [TENANT]

    summaries, sleeps = _until_done(FakeOrion({"AgriParcel": [_parcel(0)]}), tenants=tenants)
    assert sleeps == [sm.START_RETRY_FIRST_S]
    assert len(reads) == 2
    assert (T, _parcel(0)["id"]) in store.rows
    assert [s.tenant_id for s in summaries] == [T]


def test_the_retry_never_gives_up_and_its_pause_is_capped(store):
    orion = DownThenUp({"AgriParcel": [_parcel(0)]}, down_calls=9)
    _, sleeps = _until_done(orion)
    assert sleeps == [10, 20, 40, 80, 160, 300, 300, 300, 300]
    assert sm.START_RETRY_FIRST_S == 10 and sm.START_RETRY_MAX_S == 300
    assert (T, _parcel(0)["id"]) in store.rows


def test_shutdown_cancels_the_retry(store):
    async def cancelled(_):
        raise asyncio.CancelledError

    orion = DownThenUp({"AgriParcel": [_parcel(0)]}, down_calls=99)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(gb.run_geometry_backfill(
            None, tenants_fn=lambda: [TENANT], lister=_lister(orion), types=("AgriParcel",),
            sleep=cancelled))


def test_the_listing_waits_for_the_complete_subscription_pass(store):
    orion = FakeOrion({"AgriParcel": [_parcel(0)]})

    async def scenario():
        complete = asyncio.Event()
        task = asyncio.create_task(gb.run_geometry_backfill(
            None, subscriptions_complete=complete, tenants_fn=lambda: [TENANT],
            lister=_lister(orion), types=("AgriParcel",)))
        for _ in range(20):
            await asyncio.sleep(0)
        before = len(orion.calls)
        complete.set()
        await task
        return before, len(orion.calls)

    assert asyncio.run(scenario()) == (0, 1)


def test_without_a_complete_pass_it_backfills_after_the_wait_limit(store, caplog):
    caplog.set_level(logging.INFO, logger=gb.logger.name)
    orion = FakeOrion({"AgriParcel": [_parcel(0)]})

    async def scenario():
        never = asyncio.Event()
        await gb.run_geometry_backfill(
            None, subscriptions_complete=never, wait_limit_s=0.01, tenants_fn=lambda: [TENANT],
            lister=_lister(orion), types=("AgriParcel",))

    asyncio.run(scenario())
    assert (T, _parcel(0)["id"]) in store.rows
    assert any(m.startswith("geometry_backfill_wait_limit") for m in _messages(caplog))
    assert gb.SUBSCRIPTIONS_WAIT_LIMIT_S == 600


def test_a_tenant_list_that_cannot_be_read_is_retried_not_narrowed(store, monkeypatch):
    """_get_active_tenants turns a read error into [] and then the default tenant only:
    fine for the subscription passes, which read it again; not for the backfill."""
    reads = []

    def read():
        reads.append(1)
        if len(reads) == 1:
            raise OSError("connection refused")
        return [TENANT]

    monkeypatch.setattr(sm, "_read_active_tenants", read)
    clock = Clock()
    asyncio.run(gb.run_geometry_backfill(
        None, lister=_lister(FakeOrion({"AgriParcel": [_parcel(0)]})), types=("AgriParcel",),
        sleep=clock.sleep))
    assert clock.sleeps == [sm.START_RETRY_FIRST_S]
    assert (T, _parcel(0)["id"]) in store.rows


def test_the_strict_tenant_read_raises_where_the_lenient_one_returns_nothing(monkeypatch):
    monkeypatch.setattr(sm, "POSTGRES_URL", "postgresql://u:p@127.0.0.1:1/x?sslmode=disable")
    with pytest.raises(psycopg2.OperationalError):
        sm.read_managed_tenants()
    assert sm._get_active_tenants() == []


def test_an_empty_tenant_table_still_backfills_the_default_tenant(monkeypatch):
    monkeypatch.setattr(sm, "_read_active_tenants", lambda: [])
    assert sm.read_managed_tenants() == [sm.DEFAULT_TENANT]


def test_a_lost_database_stops_the_type_at_once_and_retries_it(store):
    """Not one failed write per entity (a frozen database makes each take its timeout)."""
    entities = [_parcel(i) for i in range(50)]
    store.fail_by_urn = {e["id"]: (lambda: ConnectionRefusedError("connection refused")) for e in entities}
    attempts_in_first_round = []

    def recover(n):
        attempts_in_first_round.append(store.attempts)
        store.fail_by_urn = {}

    _, sleeps = _until_done(FakeOrion({"AgriParcel": entities}, ), clock=Clock(on_sleep=recover))
    assert attempts_in_first_round == [1]
    assert sleeps == [sm.START_RETRY_FIRST_S]
    assert {(T, e["id"]) for e in entities} <= set(store.rows)


def test_the_backfill_gate_does_not_use_wait_for():
    """On 3.11 asyncio.wait_for can swallow a cancellation (see run_periodic_reconcile)."""
    with open(gb.__file__, encoding="utf-8") as f:
        assert "wait_for(" not in f.read()


def test_the_tenant_read_has_a_statement_time_limit(monkeypatch):
    """A frozen database must not hold the start pass or the backfill for ever."""
    seen = {}

    class Conn:
        def cursor(self):
            c = type("C", (), {})()
            c.execute = lambda sql: None
            c.fetchall = lambda: [("acme",)]
            c.close = lambda: None
            return c

        def close(self):
            pass

    def connect(dsn, **kwargs):
        seen.update(kwargs)
        return Conn()

    monkeypatch.setattr(sm, "POSTGRES_URL", "postgresql://u:p@db/x")
    monkeypatch.setattr(psycopg2, "connect", connect)
    assert sm._read_active_tenants() == ["acme"]
    assert seen["connect_timeout"] == sm.POSTGRES_CONNECT_TIMEOUT_SECONDS
    assert f"statement_timeout={sm.POSTGRES_STATEMENT_TIMEOUT_MS}" in seen["options"]


def test_the_listing_never_overwrites_a_geometry_a_live_notification_wrote_after_it_started(store):
    live = STARTED.replace(hour=11)  # written by a live notification after the listing started
    store.rows[(TENANT, _parcel(0)["id"])] = ("AgriParcel", live)
    summary = _run(store, FakeOrion({"AgriParcel": [_parcel(0), _parcel(1)]}))
    assert store.listed_before == [STARTED + timedelta(seconds=1)] * 2
    assert store.upserts == [(TENANT, _parcel(1)["id"])]
    assert store.rows[(TENANT, _parcel(0)["id"])] == ("AgriParcel", live)
    assert summary.upserted == 1 and summary.skipped == 1


def test_a_live_entity_a_shifted_page_hid_is_confirmed_and_kept(store):
    """A delete plus a create between pages keeps the count and hides one live entity."""
    hidden = _parcel(5)["id"]
    store.rows[(TENANT, hidden)] = ("AgriParcel", OLD)
    store.in_orion.add(hidden)
    summary = _run(store, FakeOrion({"AgriParcel": [_parcel(0), _parcel(1)]}))
    assert summary.deleted == 0 and store.deletes == []
    assert (TENANT, hidden) in store.rows


@pytest.mark.parametrize("retryable,owed", [(True, "retry_types"), (False, "gave_up_types")])
def test_a_deletion_that_cannot_be_confirmed_keeps_the_row(store, retryable, owed):
    gone = _parcel(9)["id"]
    store.rows[(TENANT, gone)] = ("AgriParcel", OLD)
    store.exists_error = gb.ListingFailed("HTTP 503", retryable=retryable)
    summary = _run(store, FakeOrion({"AgriParcel": [_parcel(0)]}))
    assert summary.deleted == 0 and (TENANT, gone) in store.rows
    assert getattr(summary, owed) == ["AgriParcel"]


@pytest.mark.parametrize("status,expected", [(200, True), (404, False)])
def test_entity_exists_asks_the_broker_by_id(status, expected):
    calls = []

    def http_get(url, headers=None, timeout=None):
        calls.append((url, headers))
        return _Resp(status, {"id": "x"} if status == 200 else {"type": "ResourceNotFound"})

    urn = "urn:ngsi-ld:AgriParcel:tenant_a:p1"
    assert gb.entity_exists(TENANT, urn, http_get=http_get) is expected
    (url, headers), = calls
    assert url == f"{sm.ORION_URL}/ngsi-ld/v1/entities/{urn}"
    assert headers["NGSILD-Tenant"] == T and headers["Fiware-Service"] == T


@pytest.mark.parametrize("answer,retryable", [
    (503, True), (500, True), (400, False), (requests.ConnectionError("down"), True),
])
def test_entity_exists_that_cannot_answer_raises(answer, retryable):
    def http_get(url, headers=None, timeout=None):
        if isinstance(answer, Exception):
            raise answer
        return _Resp(answer, {"detail": "boom"})

    with pytest.raises(gb.ListingFailed) as e:
        gb.entity_exists(TENANT, "urn:ngsi-ld:AgriParcel:tenant_a:p1", http_get=http_get)
    assert e.value.retryable is retryable
