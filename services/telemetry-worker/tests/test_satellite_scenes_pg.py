"""A scene row leaves nothing in telemetry_measurements (real PostgreSQL + TimescaleDB).

The measurements trigger (066, replaced by 116) copies only `payload.measurements`;
scene rows carry none. Needs TELEMETRY_PG_TEST_DSN pointing at a server with the
timescaledb and postgis extensions available; skipped otherwise.
"""

import asyncio
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_SVC_DIR = os.path.normpath(os.path.join(_TEST_DIR, ".."))
_SERVICES_DIR = os.path.normpath(os.path.join(_SVC_DIR, ".."))
for _p in [_TEST_DIR, _SVC_DIR, _SERVICES_DIR, os.path.join(_SERVICES_DIR, "common")]:
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

from telemetry_worker import notification_handler as nh
from telemetry_worker.config import Settings
from telemetry_worker.event_sink import PostgreSQLSink
from test_process_entities import RecordingProfileService, _dm
from test_satellite_scenes import SCENE

DSN = os.getenv("TELEMETRY_PG_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="TELEMETRY_PG_TEST_DSN not set")

MIGRATIONS = Path(__file__).resolve().parents[3] / "config/timescaledb/migrations"
NOW = datetime(2026, 11, 30, 2, 10, tzinfo=timezone.utc)

# telemetry_events as migrations 010, 061 and 087 leave it (the columns the sink writes).
EVENTS_DDL = """
CREATE EXTENSION IF NOT EXISTS timescaledb;
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE TABLE telemetry_events (
    tenant_id TEXT NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL,
    id BIGSERIAL,
    sensor_id UUID,
    device_id TEXT,
    profile_code TEXT,
    task_id TEXT,
    ingested_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
    payload JSONB NOT NULL,
    metadata JSONB DEFAULT '{}'::jsonb,
    entity_id TEXT,
    entity_type TEXT,
    quality_flag TEXT,
    PRIMARY KEY (tenant_id, observed_at, id)
);
SELECT create_hypertable('telemetry_events', 'observed_at');
"""


@pytest.fixture(scope="module")
def dsn():
    import asyncpg

    name = f"tw_scene_test_{uuid.uuid4().hex[:8]}"

    async def setup():
        admin = await asyncpg.connect(DSN)
        try:
            await admin.execute(f'CREATE DATABASE "{name}"')
        finally:
            await admin.close()
        conn = await asyncpg.connect(DSN, database=name)
        try:
            await conn.execute(EVENTS_DDL)
            for migration in ("066_telemetry_measurements_long_format.sql",
                              "116_telemetry_measurements_observations.sql"):
                await conn.execute((MIGRATIONS / migration).read_text())
        finally:
            await conn.close()

    async def teardown():
        admin = await asyncpg.connect(DSN)
        try:
            await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        finally:
            await admin.close()

    asyncio.run(setup())
    base, _, _ = DSN.rpartition("/")
    yield f"{base}/{name}"
    asyncio.run(teardown())


def test_a_scene_row_leaves_nothing_in_telemetry_measurements_and_a_dm_does(dsn):
    import asyncpg

    async def scenario():
        sink = PostgreSQLSink(dsn=dsn, min_pool=1, max_pool=2)
        await sink.start()
        try:
            nh.init_handler(
                settings=Settings(postgres_url=dsn),
                profile_service=RecordingProfileService(),
                event_sink=sink,
            )
            await nh.process_entities([SCENE], "tenant-a", fallback_observed_at=NOW)
            await nh.process_entities([_dm()], "tenant-a", fallback_observed_at=NOW)
        finally:
            await sink.stop()
        conn = await asyncpg.connect(dsn)
        try:
            events = await conn.fetch(
                "SELECT entity_type, payload ? 'measurements' AS has_m FROM telemetry_events")
            measured = await conn.fetch(
                "SELECT entity_type, count(*) AS n FROM telemetry_measurements GROUP BY 1")
        finally:
            await conn.close()
        return ({r["entity_type"]: r["has_m"] for r in events},
                {r["entity_type"]: r["n"] for r in measured})

    events, measured = asyncio.run(scenario())
    assert events == {"EOSatelliteImagery": False, "DeviceMeasurement": True}
    assert "EOSatelliteImagery" not in measured
    assert measured.get("DeviceMeasurement") == 1  # control: the trigger does copy a DM
