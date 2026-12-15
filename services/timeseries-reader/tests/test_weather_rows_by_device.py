"""The weather row filter names the device of the entities it matches: same rows, without reading the rest."""
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import psycopg2
import pytest

os.environ.setdefault("POSTGRES_URL", "postgresql://test:test@localhost:5432/test")
os.environ.setdefault("ORION_URL", "http://orion:1026")

sys.path.insert(0, os.path.normpath(os.path.join(os.path.dirname(__file__), "..")))

if "auth_middleware" not in sys.modules:
    _auth_stub = MagicMock()
    _auth_stub.require_auth = lambda f: f
    _auth_stub.inject_fiware_headers = lambda headers, tenant=None: dict(headers or {})
    _auth_stub.internal_error = lambda e: ({"error": "internal"}, 500)
    sys.modules["auth_middleware"] = _auth_stub

import app  # noqa: E402
from test_v2_entity_aggregation import PGTEST_URL  # noqa: E402

UTC = timezone.utc
W = "urn:ngsi-ld:WeatherObserved:tenant-a:"
START = datetime(2026, 1, 1, tzinfo=UTC)
END = datetime(2026, 2, 1, tzinfo=UTC)


def _params(key):
    cur = MagicMock()
    return app._weather_row_params("tenant-a", START, END, app._weather_entity_patterns(cur, "tenant-a", key, START, END))


@pytest.mark.parametrize("key,devices", [
    (W + "parcel-p1", {"parcel-p1"}),
    ("parcel-p1", {"parcel-p1", "parcel-parcel-p1"}),
    ("p1", {"p1", "parcel-p1"}),
    ("parcel-p1-daily", {"parcel-p1-daily", "parcel-parcel-p1-daily"}),
    ("p_1%", {"p_1%", "parcel-p_1%"}),                 # compared by equality: never escaped
    ("p\\1", {"p\\1", "parcel-p\\1"}),
])
def test_the_devices_are_the_last_segments_of_the_ids(key, devices):
    params = _params(key)
    assert app._WEATHER_ROW_FILTER.count("%s") == len(params)
    assert "e.device_id = ANY(%s)" in app._WEATHER_ROW_FILTER and devices <= set(params[-1])
    assert len(params[-1]) == len(set(params[-1])) <= 3


def test_a_municipality_names_the_devices_of_its_entities():
    cur = MagicMock()
    cur.fetchall.return_value = [{"entity_id": W + "parcel-p_1"}, {"entity_id": W + "st-2"}]
    patterns = app._weather_entity_patterns(cur, "tenant-a", "31201", START, END)
    assert set(app._weather_row_params("tenant-a", START, END, patterns)[-1]) == {"parcel-p_1", "st-2"}


def test_a_municipality_without_entities_selects_nothing():
    cur = MagicMock()
    cur.fetchall.return_value = []
    assert app._weather_row_params("tenant-a", START, END, app._weather_entity_patterns(
        cur, "tenant-a", "31201", START, END))[-2:] == [[], []]


# --- real TimescaleDB, compressed as migration 061 (local; CI deselects pg_integration) ------------
NOISE = 30 * 1000


@pytest.fixture(scope="module")
def cur():
    if not PGTEST_URL:
        pytest.skip("PGTEST_URL (a throwaway TimescaleDB) not set")
    from psycopg2.extras import execute_values

    conn = psycopg2.connect(PGTEST_URL)
    conn.autocommit = True
    c = conn.cursor()
    c.execute("CREATE EXTENSION IF NOT EXISTS timescaledb")
    c.execute("DROP TABLE IF EXISTS telemetry_events CASCADE")
    c.execute("""CREATE TABLE telemetry_events (tenant_id text NOT NULL, observed_at timestamptz NOT NULL,
                 device_id text, entity_id text, entity_type text, payload jsonb)""")
    c.execute("SELECT create_hypertable('telemetry_events', 'observed_at', chunk_time_interval => interval '7 days')")
    c.execute("CREATE INDEX ON telemetry_events (tenant_id, device_id, observed_at DESC)")
    c.execute("CREATE INDEX ON telemetry_events (entity_type, observed_at DESC)")
    rows = []

    def put(entity_id, t, tenant="tenant-a", kind="WeatherObserved"):
        # device_id as the telemetry worker stores it: the last segment of the entity id.
        rows.append((tenant, t, entity_id.rsplit(":", 1)[-1], entity_id, kind, '{"measurements": {"airTemperature": 1}}'))

    for h in range(31 * 24):
        t = START + timedelta(hours=h)
        for name in ("parcel-p_1", "parcel-pX1", "parcel-p_1-daily", "p_1", "st-2"):      # _ is a LIKE wildcard
            put(W + name, t)
        put(W + "parcel-p_1", t, tenant="tenant-b")
        put("urn:ngsi-ld:AgriParcel:tenant-a:parcel-p_1", t, kind="AgriParcel")
    for n in range(NOISE):                                        # the sensors of the tenant, in the same chunks
        put(f"urn:ngsi-ld:DeviceMeasurement:tenant-a:dev-{n % 30}:airTemperature",
            START + timedelta(seconds=n * 31 * 86400 // NOISE), kind="DeviceMeasurement")
    execute_values(c, "INSERT INTO telemetry_events VALUES %s", rows, page_size=5000)
    c.execute("""ALTER TABLE telemetry_events SET (timescaledb.compress,
                 timescaledb.compress_segmentby = 'tenant_id, device_id', timescaledb.compress_orderby = 'observed_at DESC')""")
    c.execute("SELECT count(compress_chunk(x)) FROM show_chunks('telemetry_events') x")
    assert c.fetchone()[0] >= 4
    c.execute("ANALYZE telemetry_events")
    yield c
    conn.close()


LIKE_ONLY = ("e.tenant_id = %s AND e.entity_type = ANY(%s) AND e.observed_at >= %s AND e.observed_at < %s"
             " AND e.entity_id LIKE ANY(%s)")


@pytest.mark.pg_integration
@pytest.mark.parametrize("key,names", [
    (W + "parcel-p_1", 1), ("parcel-p_1", 1), ("p_1", 2), ("parcel-p_1-daily", 1), (W + "st-2", 1), ("nobody", 0),
])
def test_the_rows_are_those_of_the_patterns_alone(cur, key, names):
    params = _params(key)
    select = "SELECT tenant_id, entity_id, observed_at FROM telemetry_events e WHERE {} ORDER BY 2, 3"
    cur.execute(select.format(LIKE_ONLY), params[:5])
    by_pattern = cur.fetchall()
    cur.execute(select.format(app._WEATHER_ROW_FILTER), params)
    assert cur.fetchall() == by_pattern
    assert len(by_pattern) == names * 31 * 24 and {r[0] for r in by_pattern} <= {"tenant-a"}


def _discarded(cur, where, params):
    """Rows read out of the compressed chunks, or of the heap, only to be thrown away."""
    cur.execute(f"EXPLAIN (ANALYZE, COSTS OFF, TIMING OFF) SELECT count(*) FROM telemetry_events e WHERE {where}", params)
    plan = "\n".join(r[0] for r in cur.fetchall())
    loops = [int(n) for n in re.findall(r"Rows Removed by Filter: (\d+)", plan)]
    return sum(loops), plan


@pytest.mark.pg_integration
@pytest.mark.parametrize("key", [W + "parcel-p_1", "p_1"])
def test_the_sensors_of_the_tenant_are_not_decompressed(cur, key):
    params = _params(key)
    assert _discarded(cur, LIKE_ONLY, params[:5])[0] >= NOISE            # what it cost before
    discarded, plan = _discarded(cur, app._WEATHER_ROW_FILTER, params)
    assert discarded < 2000, plan                                       # only the other rows of those devices
