"""The device profile read against a real PostgreSQL with the platform schema (pg_integration).

Enabled by POSTGRES_URL (superuser URL of a scratch server); each run builds a fresh database from the
real migrations and drops it. A lock held by another session makes a query wait until its statement
timeout: that is how a slow database is reproduced, with the real driver and cursor.
"""

import importlib.util
import os
import secrets
import threading
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlparse, urlunparse

import pytest
from prometheus_client import REGISTRY

from tests.test_device_reading_order import WAIT  # noqa: F401  (sets what the module reads at import)
import blueprints.notifications as notif  # noqa: E402

# A read that waits on the lock forever (no statement timeout) fails the test instead of hanging it.
pytestmark = [pytest.mark.pg_integration, pytest.mark.timeout(60)]

_SCHEMA = Path(__file__).resolve().parents[2] / 'tests' / 'pg_schema.py'
_MIGRATIONS = Path(__file__).resolve().parents[3] / 'config' / 'timescaledb' / 'migrations'
# Beyond the shared minimal schema: the tables of the writer read, from their real migrations.
_DEVICE_MIGRATIONS = ('109_iot_dataloggers.sql', '120_iot_device_dm_writer.sql')
URN = 'urn:ngsi-ld:Device:acme:pg1'


def _schema_module():
    spec = importlib.util.spec_from_file_location('platform_pg_schema', _SCHEMA)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope='module')
def dsn():
    import psycopg2

    admin_url = os.environ.get('POSTGRES_URL')
    if not admin_url:
        pytest.skip('POSTGRES_URL not set')
    try:
        psycopg2.connect(admin_url).close()
    except Exception as exc:
        pytest.skip(f'no live PostgreSQL at POSTGRES_URL: {type(exc).__name__}')
    name = f'nkz_em_test_{secrets.token_hex(6)}'
    admin = psycopg2.connect(admin_url)
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute(f'CREATE DATABASE "{name}"')
    url = urlunparse(urlparse(admin_url)._replace(path='/' + name))
    try:
        conn = psycopg2.connect(url)
        try:
            _schema_module().apply_minimal_schema(conn)
            conn.autocommit = True
            with conn.cursor() as cur:
                for migration in _DEVICE_MIGRATIONS:
                    cur.execute((_MIGRATIONS / migration).read_text(encoding='utf-8'))
                cur.execute(
                    "INSERT INTO sensor_profiles (code, name, sdm_entity_type, mapping) "
                    "VALUES ('pg-code', 'pg profile', 'DeviceMeasurement', '{}')"
                )
        finally:
            conn.close()
        yield url
    finally:
        with admin.cursor() as cur:
            cur.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        admin.close()


class _Lock:
    """Another session holds an exclusive lock on `table` until released."""

    def __init__(self, url, table):
        import psycopg2

        self.conn = psycopg2.connect(url)
        with self.conn.cursor() as cur:
            cur.execute(f'LOCK TABLE {table} IN ACCESS EXCLUSIVE MODE')

    def release(self):
        self.conn.rollback()
        self.conn.close()


def _read(url):
    with patch.object(notif, 'POSTGRES_URL', url), patch.object(notif, 'PROFILE_READ_STATEMENT_TIMEOUT_MS', 300):
        return notif._read_dm_writer_and_profile('acme', URN, 'pg-code')


def test_the_real_read_finds_the_profile(dsn):
    writer, profile = _read(dsn)
    assert writer == 'em' and profile['sdm_entity_type'] == 'DeviceMeasurement'


def test_a_writer_read_past_its_statement_timeout_is_counted_and_the_profile_still_read(dsn):
    before = REGISTRY.get_sample_value('entity_manager_dm_writer_read_failures_total') or 0.0
    lock = _Lock(dsn, 'iot_datalogger_devices')
    try:
        writer, profile = _read(dsn)
    finally:
        lock.release()
    assert writer == 'em' and profile['sdm_entity_type'] == 'DeviceMeasurement'
    assert REGISTRY.get_sample_value('entity_manager_dm_writer_read_failures_total') == before + 1


def test_a_profile_read_past_its_statement_timeout_raises_with_its_sqlstate(dsn):
    lock = _Lock(dsn, 'sensor_profiles')
    try:
        with pytest.raises(notif.ProfileReadError) as raised:
            _read(dsn)
    finally:
        lock.release()
    assert 'QueryCanceled' in str(raised.value) and '57014' in str(raised.value)
    assert urlparse(dsn).password not in str(raised.value)
