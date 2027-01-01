"""The rules migration 135 enforces on telemetry_tenant_cutoffs, against real PostgreSQL.

Run with TELEMETRY_TEST_DSN pointing at a database with the migrations applied, as the
worker's role (it owns the tables). Every case runs in a transaction that is rolled back,
so no row is left behind.
"""

import asyncio
import os
import sys
import uuid

import asyncpg
import pytest

_SERVICES_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
for _p in [_SERVICES_DIR, os.path.join(_SERVICES_DIR, "common")]:
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

DSN = os.getenv("TELEMETRY_TEST_DSN")
db = pytest.mark.skipif(not DSN, reason="TELEMETRY_TEST_DSN not set")

CUTOFF = "2026-12-30T00:00:00Z"
OLDER = "2026-12-29T11:35:00Z"


def _in_rollback(scenario):
    async def run():
        conn = await asyncpg.connect(DSN)
        tx = conn.transaction()
        await tx.start()
        try:
            return await scenario(conn, f"rules-{uuid.uuid4().hex[:8]}")
        finally:
            await tx.rollback()
            await conn.close()

    return asyncio.run(run())


async def _arm(conn, tenant, cutoff=CUTOFF):
    await conn.execute(
        "INSERT INTO telemetry_tenant_cutoffs (tenant_id, cutoff, set_by, reason) "
        "VALUES ($1, $2::text::timestamptz, 'role:test', 'test')", tenant, cutoff)


async def _refused(conn, sql, *args):
    """The statement fails; the transaction goes on (savepoint)."""
    try:
        async with conn.transaction():
            await conn.execute(sql, *args)
    except asyncpg.PostgresError as exc:
        return str(exc)
    return None


RETIRE = ("UPDATE telemetry_tenant_cutoffs SET retired_by = 'role:test', retire_reason = 'history load' "
          "WHERE tenant_id = $1")


@db
def test_a_cutoff_is_never_lowered_deleted_truncated_or_moved_to_another_tenant():
    async def scenario(conn, tenant):
        await _arm(conn, tenant)
        return (
            await _refused(conn, "UPDATE telemetry_tenant_cutoffs SET cutoff = '2026-12-20T00:00Z' "
                                 "WHERE tenant_id = $1", tenant),
            await _refused(conn, "INSERT INTO telemetry_tenant_cutoffs (tenant_id, cutoff, set_by, reason) "
                                 "VALUES ($1, '2026-12-20T00:00Z', 'r', 'r') ON CONFLICT (tenant_id) "
                                 "DO UPDATE SET cutoff = EXCLUDED.cutoff", tenant),
            await _refused(conn, "DELETE FROM telemetry_tenant_cutoffs WHERE tenant_id = $1", tenant),
            await _refused(conn, "TRUNCATE telemetry_tenant_cutoffs"),
            await _refused(conn, "UPDATE telemetry_tenant_cutoffs SET tenant_id = tenant_id || '-x' "
                                 "WHERE tenant_id = $1", tenant),
        )

    lowered, upserted, deleted, truncated, moved = _in_rollback(scenario)
    assert "only moves forward" in lowered and "only moves forward" in upserted
    assert "never removed" in deleted and "never removed" in truncated
    assert "keeps its tenant" in moved


@db
def test_a_cutoff_is_a_past_finite_midnight_and_is_not_inserted_retired():
    async def scenario(conn, tenant):
        ins = ("INSERT INTO telemetry_tenant_cutoffs (tenant_id, cutoff, set_by, reason, retired_by, retire_reason) "
               "VALUES ($1, $2::text::timestamptz, 'r', 'r', $3, $4)")
        return (
            await _refused(conn, ins, tenant, "2026-12-30T05:00Z", None, None),
            await _refused(conn, ins, tenant, "2099-01-01T00:00Z", None, None),
            await _refused(conn, ins, tenant, "-infinity", None, None),
            await _refused(conn, ins, tenant, CUTOFF, "role:test", "retired"),
        )

    not_midnight, future, infinite, retired = _in_rollback(scenario)
    assert "cutoff_check" in not_midnight and "cutoff_check" in infinite
    assert "future" in future
    assert "not inserted retired" in retired


@db
def test_set_at_and_retired_at_are_the_database_clock():
    async def scenario(conn, tenant):
        await conn.execute(
            "INSERT INTO telemetry_tenant_cutoffs (tenant_id, cutoff, set_by, reason, set_at) "
            "VALUES ($1, $2::text::timestamptz, 'r', 'r', '2000-01-01')", tenant, CUTOFF)
        set_at = await conn.fetchval(
            "SELECT set_at > now() - interval '1 minute' FROM telemetry_tenant_cutoffs WHERE tenant_id = $1", tenant)
        await conn.execute(
            "UPDATE telemetry_tenant_cutoffs SET retired_by = 'role:test', retire_reason = 'x', "
            "retired_at = '2000-01-01' WHERE tenant_id = $1", tenant)
        retired_at = await conn.fetchval(
            "SELECT retired_at > now() - interval '1 minute' FROM telemetry_tenant_cutoffs WHERE tenant_id = $1",
            tenant)
        return set_at, retired_at

    assert _in_rollback(scenario) == (True, True)


@db
def test_a_retirement_is_whole_and_changes_nothing_else():
    async def scenario(conn, tenant):
        await _arm(conn, tenant)
        return (
            await _refused(conn, "UPDATE telemetry_tenant_cutoffs SET retired_by = 'role:test' "
                                 "WHERE tenant_id = $1", tenant),
            await _refused(conn, "UPDATE telemetry_tenant_cutoffs SET retired_by = 'role:test', "
                                 "retire_reason = 'x', cutoff = '2026-12-31T00:00Z' WHERE tenant_id = $1", tenant),
            await _refused(conn, "UPDATE telemetry_tenant_cutoffs SET retired_by = 'role:test', "
                                 "retire_reason = 'x', reason = 'rewritten' WHERE tenant_id = $1", tenant),
        )

    half, moved, rewritten = _in_rollback(scenario)
    assert "needs retired_by and retire_reason" in half
    assert "changes nothing else" in moved and "changes nothing else" in rewritten


@db
@pytest.mark.parametrize("queued", ["inbox", "late_inbox", "dead", "dlq"])
def test_a_retirement_is_refused_while_an_older_reading_is_queued(queued):
    async def scenario(conn, tenant):
        await _arm(conn, tenant)
        entity = f"urn:ngsi-ld:DeviceMeasurement:{tenant}:d:1"
        if queued in ("inbox", "late_inbox"):
            await conn.execute(
                "INSERT INTO notification_inbox (queue, tenant_id, entity_id, entity_type, observed_at, payload) "
                "VALUES ($1, $2, $3, 'DeviceMeasurement', $4::text::timestamptz, '{}'::jsonb)",
                "telemetry" if queued == "inbox" else "telemetry-late", tenant, entity, OLDER)
        elif queued == "dead":
            await conn.execute(
                "INSERT INTO notification_inbox_dead (id, queue, tenant_id, entity_id, entity_type, observed_at, "
                "payload, last_error) VALUES (-1, 'telemetry', $1, $2, 'DeviceMeasurement', $3::text::timestamptz, "
                "'{}'::jsonb, 'boom')", tenant, entity, OLDER)
        else:
            await conn.execute(
                "INSERT INTO telemetry_events_dlq (tenant_id, observed_at, entity_id) VALUES ($1, $2::text::timestamptz, $3)",
                tenant, OLDER, entity)
        return await _refused(conn, RETIRE, tenant)

    assert "still has readings older than its cutoff queued" in (_in_rollback(scenario) or "")


@db
def test_a_retirement_ignores_the_rows_the_cutoff_refused_and_newer_queued_readings():
    async def scenario(conn, tenant):
        await _arm(conn, tenant)
        entity = f"urn:ngsi-ld:DeviceMeasurement:{tenant}:d:1"
        await conn.execute(
            "INSERT INTO notification_inbox_dead (id, queue, tenant_id, entity_id, entity_type, observed_at, payload, "
            "last_error) VALUES (-1, 'telemetry', $1, $2, 'DeviceMeasurement', $3::text::timestamptz, '{}'::jsonb, "
            "'before_tenant_cutoff')", tenant, entity, OLDER)
        await conn.execute(
            "INSERT INTO notification_inbox (queue, tenant_id, entity_id, entity_type, observed_at, payload) "
            "VALUES ('telemetry', $1, $2, 'DeviceMeasurement', now(), '{}'::jsonb)", tenant, entity)
        refused = await _refused(conn, RETIRE, tenant)
        history = await conn.fetch(
            "SELECT cutoff, retired_at FROM telemetry_tenant_cutoff_history WHERE tenant_id = $1", tenant)
        return refused, [(r["retired_at"] is None) for r in history]

    assert _in_rollback(scenario) == (None, [True])       # retired; the in-force row kept in the history


@db
def test_a_retired_cutoff_only_changes_by_re_arming():
    async def scenario(conn, tenant):
        await _arm(conn, tenant)
        await conn.execute(RETIRE, tenant)
        touched = await _refused(conn, "UPDATE telemetry_tenant_cutoffs SET retire_reason = 'other' "
                                       "WHERE tenant_id = $1", tenant)
        deleted = await _refused(conn, "DELETE FROM telemetry_tenant_cutoffs WHERE tenant_id = $1", tenant)
        rearmed = await _refused(
            conn, "UPDATE telemetry_tenant_cutoffs SET cutoff = '2026-12-20T00:00Z', set_by = 'role:test', "
                  "reason = 'second erase', retired_at = NULL, retired_by = NULL, retire_reason = NULL "
                  "WHERE tenant_id = $1", tenant)
        state = await conn.fetchrow(
            "SELECT cutoff = '2026-12-20T00:00Z'::timestamptz AS new_cutoff, retired_at IS NULL AS in_force "
            "FROM telemetry_tenant_cutoffs WHERE tenant_id = $1", tenant)
        history = await conn.fetchval(
            "SELECT count(*) FROM telemetry_tenant_cutoff_history WHERE tenant_id = $1", tenant)
        return touched, deleted, rearmed, tuple(state), history

    touched, deleted, rearmed, state, history = _in_rollback(scenario)
    assert "only changes by re-arming" in touched and "never removed" in deleted
    assert rearmed is None and state == (True, True) and history == 2


@db
def test_the_history_only_grows():
    async def scenario(conn, tenant):
        await _arm(conn, tenant)
        await conn.execute("UPDATE telemetry_tenant_cutoffs SET cutoff = '2026-12-31T00:00Z' WHERE tenant_id = $1",
                           tenant)
        return (
            await _refused(conn, "UPDATE telemetry_tenant_cutoff_history SET cutoff = '2020-01-01T00:00Z' "
                                 "WHERE tenant_id = $1", tenant),
            await _refused(conn, "DELETE FROM telemetry_tenant_cutoff_history WHERE tenant_id = $1", tenant),
            await _refused(conn, "TRUNCATE telemetry_tenant_cutoff_history"),
        )

    assert all("only grows" in (r or "") for r in _in_rollback(scenario))


@db
def test_a_retirement_sees_an_older_reading_a_worker_is_writing_right_now():
    """The worker's transaction has taken the inbox row (deleted, not committed): the retirement still sees it."""
    async def run():
        tenant = f"rules-{uuid.uuid4().hex[:8]}"
        setup, worker, admin = await asyncpg.connect(DSN), await asyncpg.connect(DSN), await asyncpg.connect(DSN)
        try:
            await _arm(setup, tenant)
            row = await setup.fetchval(
                "INSERT INTO notification_inbox (queue, tenant_id, entity_id, entity_type, observed_at, payload) "
                "VALUES ('telemetry', $1, $2, 'DeviceMeasurement', $3::text::timestamptz, '{}'::jsonb) RETURNING id",
                tenant, f"urn:ngsi-ld:DeviceMeasurement:{tenant}:d:1", OLDER)
            tx = worker.transaction()
            await tx.start()
            await worker.execute("DELETE FROM notification_inbox WHERE id = $1", row)   # in flight
            refused = await _refused(admin, RETIRE, tenant)
            await tx.rollback()
            return refused
        finally:
            # This test commits its rows (three connections): it leaves an in-force cutoff for a random tenant.
            await setup.execute("DELETE FROM notification_inbox WHERE tenant_id = $1", tenant)
            for c in (setup, worker, admin):
                await c.close()

    assert "still has readings older than its cutoff queued" in (asyncio.run(run()) or "")


@db
def test_a_cutoff_is_stored_in_the_canonical_tenant_form():
    async def scenario(conn, tenant):
        ins = "INSERT INTO telemetry_tenant_cutoffs (tenant_id, cutoff, set_by, reason) VALUES ($1, $2::text::timestamptz, 'r', 'r')"
        return [await _refused(conn, ins, form, CUTOFF)
                for form in (tenant.upper(), tenant.replace("-", "_"), f" {tenant}", f"{tenant}-")]

    assert all("tenant_id_check" in (r or "") for r in _in_rollback(scenario))


@db
@pytest.mark.parametrize("form", ["upper", "underscore"])
def test_a_retirement_sees_a_queued_reading_in_another_form_of_the_tenant(form):
    async def scenario(conn, tenant):
        await _arm(conn, tenant)
        queued = tenant.upper() if form == "upper" else tenant.replace("-", "_")
        await conn.execute(
            "INSERT INTO notification_inbox (queue, tenant_id, entity_id, entity_type, observed_at, payload) "
            "VALUES ('telemetry', $1, 'urn:e:1', 'DeviceMeasurement', $2::text::timestamptz, '{}'::jsonb)",
            queued, OLDER)
        return await _refused(conn, RETIRE, tenant)

    assert "still has readings older than its cutoff queued" in (_in_rollback(scenario) or "")


@db
def test_a_retirement_is_refused_when_row_security_would_hide_the_queues():
    async def scenario(conn, tenant):
        await _arm(conn, tenant)
        await conn.execute("ALTER TABLE notification_inbox_dead FORCE ROW LEVEL SECURITY")   # rolled back
        return await _refused(conn, RETIRE, tenant)

    assert "row security hides the queues" in (_in_rollback(scenario) or "")


@db
def test_the_tenant_key_is_the_platform_canonical_form_and_one_key_for_every_form():
    """telemetry_tenant_key() agrees with normalize_tenant_id (services/common/tenant_utils.py, '-' not '_')
    for ASCII ids, and gives the same key to the forms a notification may carry."""
    from tenant_utils import normalize_tenant_id

    samples = ["demo-coop", "demo_coop", "Demo_Coop", "DEMO-COOP", " demo  coop ", "demo--coop", "tenant_a_2", "acme"]

    async def scenario(conn, _tenant):
        return [await conn.fetchval("SELECT telemetry_tenant_key($1)", s) for s in samples]

    keys = _in_rollback(scenario)
    assert keys == [normalize_tenant_id(s) for s in samples]
    assert len(set(keys[:6])) == 1 and keys[0] == "demo-coop"


@db
def test_the_tenant_key_does_not_depend_on_the_database_locale():
    """Under a Turkish collation lower('I') is a dotless i; the key must still keep the letter."""
    async def scenario(conn, _tenant):
        has_tr = await conn.fetchval("SELECT count(*) FROM pg_collation WHERE collname = 'tr-TR-x-icu'")
        if not has_tr:
            return None
        return await conn.fetchval("SELECT telemetry_tenant_key('DEMO-INTA' COLLATE \"tr-TR-x-icu\")")

    key = _in_rollback(scenario)
    if key is None:
        pytest.skip("no Turkish ICU collation in this database")
    assert key == "demo-inta"
