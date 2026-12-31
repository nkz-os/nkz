"""The SQL of `link_adopt` against a real PostgreSQL with the platform schema (pg_integration).

Enabled by POSTGRES_URL (superuser URL of a scratch server with timescaledb and postgis); each run
builds a fresh database from the real migrations and drops it. The service's statements run as
`nkz_core` (the owner of the core tables, as in production) with `app.current_tenant` set, so the
row-level security of the link tables applies. The broker is a double; nothing else is.

CI does not run pg_integration tests; the flow itself is pinned on the fake database in
test_link_adopt.py.
"""
import importlib.util
import json
import os
import secrets
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlparse, urlunparse

import pytest

import tests.telemetry_fakes  # noqa: F401  (stubs `common` before the service modules load)

import dataloggers  # noqa: E402
import link_adopt  # noqa: E402
import link_routing  # noqa: E402
from dataloggers import ApiError  # noqa: E402

pytestmark = [pytest.mark.pg_integration, pytest.mark.timeout(60)]

_SCHEMA = Path(__file__).resolve().parents[2] / "tests" / "pg_schema.py"
_MIGRATIONS = Path(__file__).resolve().parents[3] / "config" / "timescaledb" / "migrations"
_LINK_MIGRATIONS = ("099_canonical_device_types.sql", "109_iot_dataloggers.sql", "120_iot_device_dm_writer.sql",
                    "121_sensor_profile_maker.sql", "125_datalogger_link.sql", "126_datalogger_link_grants.sql")
_TABLES = ("sensor_profiles", "sensor_profile_history", "iot_dataloggers", "iot_datalogger_devices",
           "iot_datalogger_links", "iot_datalogger_declared_sensors", "iot_datalogger_declared_outputs")
TENANT, OTHER = "acme", "tenant-b"
URN = f"urn:ngsi-ld:Device:{TENANT}:dev-a"
CODE = "inst-dev-a"
MAPPING = {"windowSeconds": 60, "measurements": [
    {"type": "t", "incomingKey": "t", "sdmAttribute": "airTemperature", "unit": "°C"},
    {"type": "h", "incomingKey": "h", "sdmAttribute": "relativeHumidity", "unit": "%"}]}


def _schema_module():
    spec = importlib.util.spec_from_file_location("platform_pg_schema", _SCHEMA)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def url():
    import psycopg2

    admin_url = os.environ.get("POSTGRES_URL")
    if not admin_url:
        pytest.skip("POSTGRES_URL not set")
    try:
        psycopg2.connect(admin_url).close()
    except Exception as exc:
        # A CI job sets POSTGRES_URL without a server: the same skip as test_profile_read_pg.py
        pytest.skip(f"no live PostgreSQL at POSTGRES_URL: {type(exc).__name__}")
    name = f"nkz_em_adopt_{secrets.token_hex(6)}"
    admin = psycopg2.connect(admin_url)
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute(f'CREATE DATABASE "{name}"')
    db_url = urlunparse(urlparse(admin_url)._replace(path="/" + name))
    try:
        conn = psycopg2.connect(db_url)
        try:
            _schema_module().apply_minimal_schema(conn)
            conn.autocommit = True
            with conn.cursor() as cur:
                for migration in _LINK_MIGRATIONS:
                    cur.execute((_MIGRATIONS / migration).read_text(encoding="utf-8"))
                for table in _TABLES:
                    cur.execute(f"ALTER TABLE public.{table} OWNER TO nkz_core")
        finally:
            conn.close()
        yield db_url
    finally:
        with admin.cursor() as cur:
            cur.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        admin.close()


@pytest.fixture
def world(url):
    """A paired logger of `acme` with one recognised legacy sensor (two outputs) and its Device."""
    import psycopg2
    from psycopg2.extras import Json

    conn = psycopg2.connect(url)
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute("TRUNCATE " + ", ".join(f"public.{t}" for t in _TABLES) + " CASCADE")
    cur.execute("INSERT INTO tenants (tenant_id) VALUES (%s), (%s) ON CONFLICT DO NOTHING", (TENANT, OTHER))
    cur.execute("INSERT INTO iot_dataloggers (tenant_id, name, kind, mqtt_username) "
                "VALUES (%s, 'bench', 'datak', %s) RETURNING id", (TENANT, "dl_" + secrets.token_hex(8)))
    dl_id = str(cur.fetchone()[0])
    cur.execute("INSERT INTO iot_datalogger_links (datalogger_id, tenant_id, routing_state) "
                "VALUES (%s, %s, 'platform')", (dl_id, TENANT))
    cur.execute("INSERT INTO iot_datalogger_devices (datalogger_id, tenant_id, device_urn, external_id) "
                "VALUES (%s, %s, %s, 'dev-a')", (dl_id, TENANT, URN))
    cur.execute("INSERT INTO iot_datalogger_declared_sensors (datalogger_id, tenant_id, sensor_uid, name, active, "
                "read_only, state, external_id, device_urn, legacy_external_id) "
                "VALUES (%s, %s, 's1', 'air', true, true, 'connected', 'dev-a', %s, 'dev-a')", (dl_id, TENANT, URN))
    for uid, key in (("o1", "airTemperature"), ("o2", "relativeHumidity")):
        cur.execute("INSERT INTO iot_datalogger_declared_outputs (datalogger_id, tenant_id, sensor_uid, output_uid, "
                    "name, value_type, legacy_key) VALUES (%s, %s, 's1', %s, %s, 'number', %s)",
                    (dl_id, TENANT, uid, uid, key))
    cur.execute("INSERT INTO sensor_profiles (tenant_id, code, name, sdm_entity_type, mapping, brand_name) "
                "VALUES (%s, 'p', 'Air probe', 'Device', %s, 'ACME')", (TENANT, Json(MAPPING)))

    @contextmanager
    def tenant_conn(tenant):
        c = psycopg2.connect(url)
        try:
            with c.cursor() as k:
                k.execute("SET ROLE nkz_core")
                k.execute("SELECT set_config('app.current_tenant', %s, false)", (tenant,))
            c.commit()
            yield c
        finally:
            c.rollback()
            c.close()

    def q(sql, *params):
        cur.execute(sql, params)
        return cur.fetchall()

    with patch.object(link_adopt, "get_db_connection_with_tenant", tenant_conn), \
            patch.object(dataloggers, "get_db_connection_with_tenant", tenant_conn), \
            patch.object(link_routing, "device_profile_codes", lambda t, urns: {u: "p" for u in urns}):
        yield {"dl": dl_id, "q": q}
    conn.close()


def sensor(w):
    return w["q"]("SELECT state, external_id, device_urn, profile_code, device_update_pending "
                  "FROM iot_datalogger_declared_sensors WHERE sensor_uid = 's1'")[0]


def plan(w):
    """(profile, entries, a store that uses the plan's output rows)."""
    row = dict(zip(("sensor_uid", "external_id", "device_urn"), ("s1", "dev-a", URN)))
    profile, entries, planned = link_adopt._plan(TENANT, w["dl"], row, "p")
    return profile, entries, lambda: link_adopt._store(TENANT, w["dl"], "s1", profile, "installer-1", planned)


def test_the_reads_run_on_the_real_tables(world):
    assert [o["output_uid"] for o in link_adopt._outputs(TENANT, world["dl"], "s1")] == ["o1", "o2"]
    assert link_adopt._pending(TENANT, world["dl"], "s1") is False
    assert link_adopt._connected_sensors(TENANT, world["dl"]) == ["s1"]


def test_the_instance_profile_is_a_copy_stored_with_its_sensor_at_once(world):
    profile, entries, store = plan(world)
    assert [e["outputUid"] for e in entries] == ["o1", "o2"]
    store()
    stored = dataloggers.read_profile(TENANT, CODE)
    assert stored["instance_device_urn"] == URN and stored["mapping"] == MAPPING
    assert stored["brand_name"] == "ACME" and stored["model_name"] == "p" and stored["name"] == "Air probe"
    assert stored["metadata"] == {"linkOutputs": {"o1": "airTemperature", "o2": "relativeHumidity"},
                                  "adoptedFrom": "p", "adoptInProgress": True}   # half done until step 4
    assert world["q"]("SELECT tenant_id, changed_by FROM sensor_profile_history WHERE code = %s", CODE) == \
        [(TENANT, "installer-1")]
    assert sensor(world)[3:] == (CODE, True)
    # what `build` makes of it is what the legacy rule made
    assert link_routing.sensor_entries(stored, "s1", link_adopt._outputs(TENANT, world["dl"], "s1"), True) == entries


def test_finishing_clears_the_flag_and_the_mark_and_keeps_the_rest(world):
    _, _, store = plan(world)
    store()
    link_adopt._finish(TENANT, world["dl"], "s1", CODE)
    stored = dataloggers.read_profile(TENANT, CODE)
    assert stored["metadata"] == {"linkOutputs": {"o1": "airTemperature", "o2": "relativeHumidity"},
                                  "adoptedFrom": "p"}
    assert sensor(world)[3:] == (CODE, False)


def test_a_sensor_changed_meanwhile_leaves_no_profile_and_no_history(world):
    _, _, store = plan(world)
    world["q"]("UPDATE iot_datalogger_declared_sensors SET profile_code = 'someone-else' "
               "WHERE sensor_uid = 's1' RETURNING 1")
    with pytest.raises(ApiError) as exc:
        store()
    assert (exc.value.status, exc.value.message) == (409, "sensor_changed")
    assert world["q"]("SELECT count(*) FROM sensor_profiles WHERE code = %s", CODE) == [(0,)]
    assert world["q"]("SELECT count(*) FROM sensor_profile_history") == [(0,)]


def test_one_instance_profile_per_device(world):
    from psycopg2.extras import Json

    world["q"]("INSERT INTO sensor_profiles (tenant_id, code, name, sdm_entity_type, mapping, instance_device_urn) "
               "VALUES (%s, 'inst-other', 'x', 'Device', %s, %s) RETURNING 1", TENANT, Json(MAPPING), URN)
    _, _, store = plan(world)
    with pytest.raises(ApiError) as exc:
        store()
    assert (exc.value.status, exc.value.step) == (502, "db")
    assert sensor(world)[3:] == (None, False)


def test_the_undo_puts_the_sensor_back_and_drops_only_its_profile(world):
    _, _, store = plan(world)
    store()
    link_adopt._undo_unless_switched(TENANT, world["dl"], "s1", URN, CODE, "p")
    assert sensor(world)[3:] == (None, False)
    assert world["q"]("SELECT code FROM sensor_profiles ORDER BY code") == [("p",)]


def test_the_undo_keeps_the_sensor_pending_when_the_device_moved_on(world):
    _, _, store = plan(world)
    store()
    with patch.object(link_routing, "device_profile_codes", lambda t, urns: {u: CODE for u in urns}):
        link_adopt._undo_unless_switched(TENANT, world["dl"], "s1", URN, CODE, "p")
    assert sensor(world)[3:] == (CODE, True)


def test_another_tenant_sees_nothing_to_convert(world):
    assert link_adopt._outputs(OTHER, world["dl"], "s1") == []
    with pytest.raises(ApiError) as exc:
        link_adopt._connected_sensors(OTHER, world["dl"])
    assert exc.value.message == "link_not_active"


def test_the_payload_is_json_the_column_reads_back(world):
    _, _, store = plan(world)
    store()
    raw = world["q"]("SELECT mapping::text FROM sensor_profiles WHERE code = %s", CODE)[0][0]
    assert json.loads(raw) == MAPPING


def test_a_declaration_committed_after_the_plan_is_seen_under_the_link_lock(world):
    _, _, store = plan(world)
    world["q"]("UPDATE iot_datalogger_declared_outputs SET legacy_key = 'changed' "
               "WHERE output_uid = 'o2' RETURNING 1")
    with pytest.raises(ApiError) as exc:
        store()
    assert exc.value.message == "sensor_changed"
    assert world["q"]("SELECT count(*) FROM sensor_profiles WHERE code = %s", CODE) == [(0,)]


def test_the_store_waits_for_a_declaration_holding_the_link_row(world, url):
    """The declaration PUT holds the link row FOR UPDATE: the store waits, then sees its outputs."""
    import threading

    import psycopg2

    _, _, store = plan(world)
    holder = psycopg2.connect(url)
    cur = holder.cursor()
    cur.execute("SELECT 1 FROM iot_datalogger_links WHERE datalogger_id = %s FOR UPDATE", (world["dl"],))
    cur.execute("UPDATE iot_datalogger_declared_outputs SET declared = false WHERE output_uid = 'o2'")
    outcome = {}

    def run():
        try:
            store()
            outcome["result"] = "stored"
        except ApiError as exc:
            outcome["result"] = exc.message

    t = threading.Thread(target=run)
    t.start()
    t.join(1.5)
    assert t.is_alive()                                   # blocked on the link row
    holder.commit()
    holder.close()
    t.join(10)
    assert outcome == {"result": "sensor_changed"}


def test_the_device_profile_lock_excludes_the_same_device_only(url):
    import psycopg2

    with patch.object(dataloggers, "_connect_device_lock", lambda: psycopg2.connect(url)):
        with dataloggers.device_profile_lock(TENANT, URN):
            with pytest.raises(ApiError) as exc, dataloggers.device_profile_lock(TENANT, URN):
                pass
            assert (exc.value.status, exc.value.step) == (409, "device_profile")
            with dataloggers.device_profile_lock(TENANT, URN + "-other"):
                pass
            with dataloggers.device_profile_lock(OTHER, URN):          # keyed on the tenant too
                pass
        with dataloggers.device_profile_lock(TENANT, URN):             # released on exit
            pass
