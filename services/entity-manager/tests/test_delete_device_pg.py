"""The rows a deleted Device leaves in PostgreSQL, against a real server with the platform schema (pg_integration).

Enabled by POSTGRES_URL (superuser URL of a scratch server with timescaledb and postgis); each run builds a
fresh database from the real migrations, so the foreign key of the `sensors` catalogue on `sensor_profiles`
(migration 010) is the real one. The service's statements run as `nkz_core` (the owner of the core tables, as
in production) with `app.current_tenant` set. The placement lock and the routing rebuild are doubles; the
transaction is not.

CI does not run pg_integration tests; the flow itself is pinned on the fake database in
test_delete_device_agent_owner.py and test_delete_role_by_registration.py.
"""
import importlib.util
import os
import secrets
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlparse, urlunparse

import pytest

import tests.telemetry_fakes  # noqa: F401  (stubs `common` before the service modules load)

import dataloggers  # noqa: E402
import link_confirm  # noqa: E402
from dataloggers import ApiError  # noqa: E402

pytestmark = [pytest.mark.pg_integration, pytest.mark.timeout(60)]

_SCHEMA = Path(__file__).resolve().parents[2] / "tests" / "pg_schema.py"
_MIGRATIONS = Path(__file__).resolve().parents[3] / "config" / "timescaledb" / "migrations"
_LINK_MIGRATIONS = ("099_canonical_device_types.sql", "109_iot_dataloggers.sql", "120_iot_device_dm_writer.sql",
                    "121_sensor_profile_maker.sql", "125_datalogger_link.sql", "126_datalogger_link_grants.sql")
_OWNED = ("sensors", "parcel_sensors", "sensor_profiles", "sensor_profile_history", "iot_dataloggers",
          "iot_datalogger_devices", "iot_datalogger_links", "iot_datalogger_declared_sensors",
          "iot_datalogger_declared_outputs", "device_deployments", "device_deployment_changes",
          "observation_recompute_runs")
_CLEARED = ("sensors", "sensor_profile_history", "iot_dataloggers", "iot_datalogger_declared_sensors",
            "device_deployments", "device_deployment_changes", "observation_recompute_runs", "telemetry_events",
            "telemetry_measurements")
TENANT, OTHER = "acme", "tenant-b"
EXT = "dev-a"
URN = f"urn:ngsi-ld:Device:{TENANT}:{EXT}"
MACHINE = f"urn:ngsi-ld:ManufacturingMachine:{TENANT}:{EXT}"
CODE = f"inst-{EXT}"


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
        pytest.skip(f"no live PostgreSQL at POSTGRES_URL: {type(exc).__name__}")
    name = f"nkz_em_delete_{secrets.token_hex(6)}"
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
                for table in _OWNED:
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
    """`acme`: a paired logger in `platform` state whose sensor s1 sits on the Device `dev-a`, on its instance
    profile (converted from the shared profile `p`), with its catalogue row, an open deployment, one history row
    of the instance profile and two readings. `tenant-b` holds the same names and must never change."""
    import psycopg2
    from psycopg2.extras import Json

    conn = psycopg2.connect(url)
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute("TRUNCATE " + ", ".join(f"public.{t}" for t in _CLEARED) + ", public.sensor_profiles CASCADE")
    cur.execute("INSERT INTO tenants (tenant_id) VALUES (%s), (%s) ON CONFLICT DO NOTHING", (TENANT, OTHER))
    ids = {}
    for tenant in (TENANT, OTHER):
        urn = f"urn:ngsi-ld:Device:{tenant}:{EXT}"
        cur.execute("INSERT INTO iot_dataloggers (tenant_id, name, kind, mqtt_username) "
                    "VALUES (%s, 'bench', 'datak', %s) RETURNING id", (tenant, "dl_" + secrets.token_hex(8)))
        dl_id = str(cur.fetchone()[0])
        ids[tenant] = dl_id
        cur.execute("INSERT INTO iot_datalogger_links (datalogger_id, tenant_id, routing_state) "
                    "VALUES (%s, %s, 'platform')", (dl_id, tenant))
        cur.execute("INSERT INTO iot_datalogger_declared_sensors (datalogger_id, tenant_id, sensor_uid, name, "
                    "active, read_only, state, external_id, device_urn, legacy_external_id, profile_code) "
                    "VALUES (%s, %s, 's1', 'air', true, true, 'connected', %s, %s, %s, %s)",
                    (dl_id, tenant, EXT, urn, EXT, CODE))
        cur.execute("INSERT INTO sensor_profiles (tenant_id, code, name, sdm_entity_type, mapping) "
                    "VALUES (%s, 'p', 'Air probe', 'Device', %s)", (tenant, Json({"measurements": []})))
        cur.execute("INSERT INTO sensor_profiles (tenant_id, code, name, sdm_entity_type, mapping, metadata, "
                    "instance_device_urn) VALUES (%s, %s, 'Air probe', 'Device', %s, %s, %s) RETURNING id",
                    (tenant, CODE, Json({"measurements": []}), Json({"adoptedFrom": "p"}), urn))
        profile_id = cur.fetchone()[0]
        cur.execute("INSERT INTO sensor_profile_history (tenant_id, code, mapping, changed_by) "
                    "VALUES (%s, %s, %s, 'installer-1')", (tenant, CODE, Json({"measurements": []})))
        cur.execute("INSERT INTO sensors (tenant_id, external_id, profile_id, name) VALUES (%s, %s, %s, 'air') "
                    "RETURNING id", (tenant, EXT, profile_id))
        sensor_id = cur.fetchone()[0]
        cur.execute("INSERT INTO device_deployments (tenant_id, device_urn, valid, created_by) "
                    "VALUES (%s, %s, tstzrange(now() - interval '2 days', NULL, '[)'), 'installer-1')",
                    (tenant, urn))
        for hours in (3, 2):
            cur.execute("INSERT INTO telemetry_events (tenant_id, observed_at, sensor_id, device_id, profile_code, "
                        "payload) VALUES (%s, now() - make_interval(hours => %s), %s, %s, %s, %s)",
                        (tenant, hours, sensor_id, EXT, CODE, Json({"measurements": {"airTemperature": 20.5}})))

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

    @contextmanager
    def no_lock(tenant, dl_id, sensor_uid):
        yield

    rebuilt = []
    with patch.object(link_confirm, "get_db_connection_with_tenant", tenant_conn), \
            patch.object(dataloggers, "get_db_connection_with_tenant", tenant_conn), \
            patch.object(link_confirm, "_placement_lock", no_lock), \
            patch.object(link_confirm.link_routing, "rebuild_if_platform",
                         lambda tenant, dl_id, user: rebuilt.append((tenant, dl_id))):
        yield {"dl": ids[TENANT], "other_dl": ids[OTHER], "q": q, "conn": tenant_conn, "rebuilt": rebuilt}
    conn.close()


def snapshot(w, tenant):
    q = w["q"]
    return {
        "sensor": q("SELECT state, external_id, device_urn, profile_code, device_update_pending "
                    "FROM iot_datalogger_declared_sensors WHERE tenant_id = %s", tenant),
        "catalogue": q("SELECT external_id FROM sensors WHERE tenant_id = %s", tenant),
        "profiles": q("SELECT code FROM sensor_profiles WHERE tenant_id = %s ORDER BY code", tenant),
        "history": q("SELECT code FROM sensor_profile_history WHERE tenant_id = %s", tenant),
        "open_deployments": q("SELECT count(*) FROM device_deployments WHERE tenant_id = %s AND upper_inf(valid)",
                              tenant),
        "deployments": q("SELECT count(*) FROM device_deployments WHERE tenant_id = %s", tenant),
        "changes": q("SELECT reason FROM device_deployment_changes WHERE tenant_id = %s", tenant),
        "readings": q("SELECT count(*) FROM telemetry_events WHERE tenant_id = %s AND device_id = %s", tenant, EXT),
        "measurements": q("SELECT count(*) FROM telemetry_measurements WHERE tenant_id = %s AND device_id = %s",
                          tenant, EXT),
    }


def test_deleting_a_converted_device_removes_its_rows_in_one_go_and_keeps_its_history(world):
    other = snapshot(world, OTHER)
    before = snapshot(world, TENANT)
    assert before["readings"] == [(2,)] and before["measurements"] == [(2,)] and before["catalogue"] == [(EXT,)]

    assert link_confirm.device_removed(TENANT, URN, "installer-1") == world["dl"]

    after = snapshot(world, TENANT)
    assert after["sensor"] == [("pending", None, None, None, False)]        # placeable again
    assert after["catalogue"] == []                                           # the catalogue row went first
    assert after["profiles"] == [("p",)]                                      # the instance profile went; shared stays
    assert after["history"] == [(CODE,)]                                      # kept: audit
    assert after["open_deployments"] == [(0,)] and after["deployments"] == [(1,)]   # closed, kept
    assert after["changes"] == [("device deleted",)]
    # the readings are never touched: the same count before and after
    assert (after["readings"], after["measurements"]) == (before["readings"], before["measurements"])
    assert world["rebuilt"] == [(TENANT, world["dl"])]
    assert snapshot(world, OTHER) == other                                    # another tenant's same names


def test_a_second_call_writes_nothing_more(world):
    link_confirm.device_removed(TENANT, URN, "installer-1")
    once = snapshot(world, TENANT)
    assert link_confirm.device_removed(TENANT, URN, "installer-1") is None
    assert snapshot(world, TENANT) == once


def test_a_failure_inside_the_transaction_leaves_everything_and_the_same_call_finishes_it(world):
    before = snapshot(world, TENANT)
    real = world["conn"]

    @contextmanager
    def failing_on_profile_delete(tenant):
        with real(tenant) as c:
            cursor = c.cursor

            def cursor_factory(*a, **kw):
                cur = cursor(*a, **kw)
                execute = cur.execute

                def guarded(sql, params=None):
                    if sql.startswith("DELETE FROM sensor_profiles WHERE tenant_id"):
                        raise RuntimeError("connection lost")
                    return execute(sql, params)
                cur.execute = guarded
                return cur
            c.cursor = cursor_factory
            yield c

    with patch.object(link_confirm, "get_db_connection_with_tenant", failing_on_profile_delete), \
            pytest.raises(ApiError) as exc:
        link_confirm.device_removed(TENANT, URN, "installer-1")
    assert (exc.value.status, exc.value.step) == (502, "db")
    assert snapshot(world, TENANT) == before                                  # all or nothing
    assert world["rebuilt"] == []

    assert link_confirm.device_removed(TENANT, URN, "installer-1") == world["dl"]
    after = snapshot(world, TENANT)
    assert (after["catalogue"], after["profiles"], after["open_deployments"]) == ([], [("p",)], [(0,)])


def test_an_instance_profile_left_without_its_sensor_goes_with_its_catalogue_row(world):
    # The logger was deleted first: its declared sensors went with it, the instance profile and the row stayed.
    world["q"]("DELETE FROM iot_dataloggers WHERE id = %s RETURNING id", world["dl"])
    assert link_confirm.device_removed(TENANT, URN, "installer-1") is None
    after = snapshot(world, TENANT)
    assert (after["catalogue"], after["profiles"], after["history"]) == ([], [("p",)], [(CODE,)])


def test_a_device_on_a_shared_profile_loses_only_its_catalogue_row(world):
    q = world["q"]
    q("UPDATE sensors SET profile_id = (SELECT id FROM sensor_profiles WHERE tenant_id = %s AND code = 'p') "
      "WHERE tenant_id = %s RETURNING id", TENANT, TENANT)
    q("UPDATE iot_datalogger_declared_sensors SET profile_code = NULL WHERE tenant_id = %s RETURNING sensor_uid",
      TENANT)
    q("DELETE FROM sensor_profiles WHERE tenant_id = %s AND code = %s RETURNING id", TENANT, CODE)
    link_confirm.device_removed(TENANT, URN, "installer-1")
    after = snapshot(world, TENANT)
    assert (after["catalogue"], after["profiles"]) == ([], [("p",)])


def test_deleting_a_machine_never_touches_the_catalogue_row_of_the_device_of_the_same_id(world):
    # Only Devices write `sensors` rows. The Device dev-a is on no logger row here (its unlink committed,
    # say): deleting the machine of the same external id still leaves the Device's row and profiles.
    before = snapshot(world, TENANT)
    assert link_confirm.device_removed(TENANT, MACHINE, "installer-1") is None
    after = snapshot(world, TENANT)
    assert after["catalogue"] == [(EXT,)] and after["profiles"] == before["profiles"]
    assert after["sensor"] == before["sensor"]                                # the Device's sensor is not touched


def test_a_device_loses_its_catalogue_row_even_with_a_machine_of_the_same_id_on_a_logger(world):
    q = world["q"]
    q("INSERT INTO iot_datalogger_devices (datalogger_id, tenant_id, device_urn, external_id) "
      "VALUES (%s, %s, %s, %s) RETURNING device_urn", world["dl"], TENANT, MACHINE, EXT)
    link_confirm.device_removed(TENANT, URN, "installer-1")
    after = snapshot(world, TENANT)
    assert (after["catalogue"], after["profiles"]) == ([], [("p",)])


def test_a_sensor_placed_on_another_device_after_the_read_is_not_released(world):
    # The unlocked read found s1 on dev-a; before the transaction it was placed on dev-b. It stays on dev-b.
    other_urn = f"urn:ngsi-ld:Device:{TENANT}:dev-b"
    world["q"]("UPDATE iot_datalogger_declared_sensors SET device_urn = %s, external_id = 'dev-b' "
               "WHERE tenant_id = %s RETURNING sensor_uid", other_urn, TENANT)
    with patch.object(dataloggers, "declared_sensors_on_device", lambda tenant, urn: [(world["dl"], "s1")]):
        assert link_confirm.device_removed(TENANT, URN, "installer-1") is None
    assert snapshot(world, TENANT)["sensor"] == [("connected", "dev-b", other_urn, CODE, False)]
    assert world["rebuilt"] == []
