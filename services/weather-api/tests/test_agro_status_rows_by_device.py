"""The weather of a parcel is read by its device: same rows, without reading the rest of the tenant."""

import os
import re
import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import psycopg2
import pytest

_SVC_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
_SERVICES_DIR = os.path.normpath(os.path.join(_SVC_DIR, ".."))
for _p in (_SVC_DIR, _SERVICES_DIR, os.path.join(_SERVICES_DIR, "common")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from app.routers import parcel_daily, parcels  # noqa: E402

PGTEST_URL = os.environ.get("PGTEST_URL", "")
TODAY = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)


def _weather_queries(monkeypatch, parcel):
    """The (sql, params) the route really runs for this parcel: the latest reading, then the closed days."""
    executed = []
    cur = MagicMock()
    cur.execute.side_effect = lambda q, p=None: executed.append((q, p))
    cur.fetchone.return_value = {"observed_at": TODAY, "measurements": {"airTemperature": 18.5}}
    cur.fetchall.return_value = []
    conn = MagicMock()
    conn.cursor.return_value = cur

    def get(url, **_):
        found = "/entities/" in url
        body = {"location": {"type": "GeoProperty", "value": {"type": "Point", "coordinates": [-1.6, 42.8]}}}
        return MagicMock(status_code=200, json=lambda: body if found else [])

    monkeypatch.setattr(parcels.requests, "get", get)
    monkeypatch.setattr(parcels.requests, "patch", lambda *a, **k: MagicMock(status_code=204))
    monkeypatch.setattr(parcels, "_orion_headers", lambda t: {})
    monkeypatch.setattr(parcels, "_orion_query_headers", lambda t: {})
    monkeypatch.setattr(parcels, "_fetch_weather_map_stats", lambda p, t: {})
    monkeypatch.setattr(parcels, "get_db_connection", lambda *_: conn)
    parcels.get_parcel_agro_status(f"urn:ngsi-ld:AgriParcel:{parcel}", tenant_id="tenant-a")
    weather = [(q, p) for q, p in executed if "entity_type IN" in q]
    assert len(weather) == 2
    return weather


@pytest.mark.parametrize("parcel", ["p1", "p_1", "a%b", "0a1b-2c"])
def test_the_device_is_compared_by_equality_and_never_escaped(monkeypatch, parcel):
    latest, closed = _weather_queries(monkeypatch, parcel)
    for (sql, params), device in ((latest, f"parcel-{parcel}"), (closed, f"parcel-{parcel}-daily")):
        assert "device_id = %s" in sql and device in params
        assert "tenant_id = %s" in sql and params[0] == "tenant-a"
        assert sql.count("%s") == len(params)


# --- real TimescaleDB, compressed as migration 061 (local: needs PGTEST_URL) ------------------------
DAYS = 35
NOISE = DAYS * 1000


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

    def put(name, t, n, tenant="tenant-a", kind="WeatherObserved"):
        # device_id as the telemetry worker stores it: the last segment of the entity id.
        rows.append((tenant, t, name.rsplit(":", 1)[-1], f"urn:ngsi-ld:{kind}:{tenant}:{name}", kind,
                     '{"measurements": {"airTemperature": %d}}' % n))

    start = TODAY - timedelta(days=DAYS)
    for h in range(DAYS * 24):
        for n, name in enumerate(("parcel-p_1", "parcel-pX1", "parcel-p1")):      # _ is a LIKE wildcard
            put(name, start + timedelta(hours=h), n)
        put("parcel-p_1", start + timedelta(hours=h, minutes=5), 7, tenant="tenant-b")
    for d in range(DAYS):
        for n, name in enumerate(("parcel-p_1-daily", "parcel-pX1-daily", "parcel-p1-daily")):
            put(name, start + timedelta(days=d), n)
    for n in range(NOISE):                                  # the sensors of the tenant, in the same chunks
        put(f"dev-{n % 30}", start + timedelta(seconds=n * DAYS * 86400 // NOISE), n, kind="DeviceMeasurement")
    execute_values(c, "INSERT INTO telemetry_events VALUES %s", rows, page_size=5000)
    c.execute("""ALTER TABLE telemetry_events SET (timescaledb.compress,
                 timescaledb.compress_segmentby = 'tenant_id, device_id', timescaledb.compress_orderby = 'observed_at DESC')""")
    c.execute("SELECT count(compress_chunk(x)) FROM show_chunks('telemetry_events') x")
    assert c.fetchone()[0] >= 5
    c.execute("ANALYZE telemetry_events")
    yield c
    conn.close()


def _by_pattern_alone(sql, params):
    """The query without the device: what the route ran before."""
    assert "AND device_id = %s" in sql
    at = sql[: sql.index("AND device_id = %s")].count("%s")
    return sql.replace("AND device_id = %s", ""), params[:at] + params[at + 1:]


def _discarded(cur, sql, params):
    """Rows read only to be thrown away."""
    cur.execute(f"EXPLAIN (ANALYZE, COSTS OFF, TIMING OFF) {sql}", params)
    plan = "\n".join(r[0] for r in cur.fetchall())
    return sum(int(n) for n in re.findall(r"Rows Removed by Filter: (\d+)", plan)), plan


@pytest.mark.pg_integration
@pytest.mark.parametrize("parcel, latest, closed", [("p_1", 1, 3), ("p1", 1, 3), ("nobody", 0, 0)])
def test_the_rows_are_those_of_the_pattern_alone(monkeypatch, cur, parcel, latest, closed):
    for (sql, params), expected in zip(_weather_queries(monkeypatch, parcel), (latest, closed)):
        cur.execute(sql, params)
        rows = cur.fetchall()
        cur.execute(*_by_pattern_alone(sql, params))
        assert rows == cur.fetchall()
        assert len(rows) == expected


@pytest.mark.pg_integration
@pytest.mark.parametrize("parcel", ["p_1", "nobody"])
def test_the_history_of_the_tenant_is_not_decompressed(monkeypatch, cur, parcel):
    sql, params = _weather_queries(monkeypatch, parcel)[0]
    assert _discarded(cur, *_by_pattern_alone(sql, params))[0] >= NOISE      # what it cost before
    discarded, plan = _discarded(cur, sql, params)
    assert discarded < NOISE // 100, plan                  # at most one entry per compressed segment


# --- the daily series --------------------------------------------------------------------------------

def _daily_query(monkeypatch, parcel):
    """The (sql, params) the daily route really runs for this parcel over the stored days."""
    executed = []
    cur = MagicMock()
    cur.execute.side_effect = lambda q, p=None: executed.append((q, p))
    cur.fetchall.return_value = []
    conn = MagicMock()
    conn.cursor.return_value = cur
    monkeypatch.setattr(parcel_daily, "get_db_connection", lambda t: conn)
    monkeypatch.setattr(parcel_daily, "_fetch_parcel_entity", lambda u, t: {"id": u})
    monkeypatch.setattr(parcel_daily, "_parcel_devices", lambda u, t: {})
    day = lambda n: (TODAY - timedelta(days=n)).strftime("%Y-%m-%d")  # noqa: E731
    from fastapi.testclient import TestClient
    from app.auth import require_auth
    from app.main import app
    app.dependency_overrides[require_auth] = lambda: "tenant-a"
    try:
        r = TestClient(app).get(f"/api/weather/parcel/{parcel}/daily", params={"start": day(DAYS), "end": day(1)})
    finally:
        app.dependency_overrides.pop(require_auth, None)
    assert r.status_code == 200, r.text
    series = [(q, p) for q, p in executed if "'WeatherObserved'" in q]
    assert len(series) == 1
    return series[0]


@pytest.mark.parametrize("parcel", ["p1", "p_1", "0a1b-2c"])
def test_the_daily_series_names_its_device(monkeypatch, parcel):
    sql, params = _daily_query(monkeypatch, parcel)
    assert "device_id = %s" in sql and f"parcel-{parcel}-daily" in params and params[0] == "tenant-a"
    assert sql.count("%s") == len(params)


@pytest.mark.pg_integration
@pytest.mark.parametrize("parcel, days", [("p_1", DAYS), ("p1", DAYS), ("nobody", 0)])
def test_the_daily_rows_are_those_of_the_pattern_alone(monkeypatch, cur, parcel, days):
    sql, params = _daily_query(monkeypatch, parcel)
    sql = sql.replace("ingested_at ASC, id ASC", "entity_id ASC")            # columns this table does without
    cur.execute(sql, params)
    rows = cur.fetchall()
    cur.execute(*_by_pattern_alone(sql, params))
    assert rows == cur.fetchall() and len(rows) == days


@pytest.mark.pg_integration
def test_the_daily_series_does_not_read_the_rest_of_the_tenant(monkeypatch, cur):
    sql, params = _daily_query(monkeypatch, "p_1")
    sql = sql.replace("ingested_at ASC, id ASC", "entity_id ASC")
    before = _discarded(cur, *_by_pattern_alone(sql, params))[0]
    discarded, plan = _discarded(cur, sql, params)
    assert discarded < max(before, 1) // 10, (before, plan)
