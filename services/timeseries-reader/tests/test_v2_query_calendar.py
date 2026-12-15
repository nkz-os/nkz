"""POST /api/timeseries/v2/query with steps of a day, a week or a month: calendar steps of the tenant's clock."""
import logging
import os
import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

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

pytest.importorskip("pyarrow")
import app  # noqa: E402
from test_v2_entity_aggregation import _CAGG_DDL, PGTEST_URL  # noqa: E402

UTC = timezone.utc
MADRID = ZoneInfo("Europe/Madrid")
DEV = "urn:ngsi-ld:Device:tenant-a:dev-1"
START = datetime(2026, 3, 1, tzinfo=UTC)
END = datetime(2026, 9, 1, tzinfo=UTC)


def _dm(dev, attr):
    return f"urn:ngsi-ld:DeviceMeasurement:tenant-a:{dev}:{attr}"


# --- the statement, without a database ----------------------------------------------------------
def _built(monkeypatch, specs, interval="1 day", engine="v2", tz="Europe/Madrid", **kwargs):
    monkeypatch.setattr(app, "TIMESERIES_STATS_ENGINE", engine)
    monkeypatch.setattr(app, "_v2_tenant_timezone", lambda conn, tenant_id: tz)
    conn = MagicMock()
    cur = conn.cursor.return_value
    cur.fetchall.return_value = []
    app._execute_v2_align_unified_sql(
        conn, "tenant-a", START, END, 300, specs, bucket_interval_override=interval, **kwargs)
    sql, params = cur.execute.call_args_list[-1].args
    assert sql.count("%s") == len(params)
    return " ".join(sql.split()), params, cur


def _telemetry(dev="dev-1", attr="airTemperature"):
    return {"kind": "telemetry", "candidates": [f"urn:ngsi-ld:Device:tenant-a:{dev}", dev], "attr": attr}


WEATHER = {"kind": "weather", "key": "st-1", "attr": "temp_avg"}


@pytest.mark.parametrize("interval", ["1 day", "1 week", "1 month"])
def test_calendar_steps_read_the_hourly_aggregate_once_for_every_series(monkeypatch, interval):
    sql, params, _ = _built(monkeypatch, [_telemetry(f"dev-{i}") for i in range(10)], interval)
    assert sql.count("FROM telemetry_1h") == 1           # its planning is paid per read of the aggregate
    assert "telemetry_1d" not in sql
    assert "Europe/Madrid" in params


@pytest.mark.parametrize("interval", ["1 hour", "12 hours"])
def test_shorter_steps_do_not_change(monkeypatch, interval):
    sql, params, _ = _built(monkeypatch, [_telemetry(), WEATHER], interval)
    assert "time_bucket_gapfill(" in sql and "Europe/Madrid" not in params


def test_every_source_is_filtered_by_the_tenant(monkeypatch):
    specs = [_telemetry(), _telemetry("dev-2"), WEATHER, WEATHER]
    sql, params, _ = _built(monkeypatch, specs)
    assert sql.count("tenant_id = %s") == params.count("tenant-a") == 3    # one telemetry read, two of weather
    sql, params, _ = _built(monkeypatch, specs, engine="v1")
    assert "telemetry_1h" not in sql
    assert sql.count("tenant_id = %s") == params.count("tenant-a") == 4


def test_a_weather_key_is_looked_up_once(monkeypatch):
    with patch("app._weather_entity_patterns", return_value=["%:st-1"]) as lookup:
        _built(monkeypatch, [WEATHER, {**WEATHER, "attr": "precip_mm"}, {**WEATHER, "key": "st-2"}])
    assert [c.args[2] for c in lookup.call_args_list] == ["st-1", "st-2"]


def test_without_the_tenant_clock_the_days_are_utc(monkeypatch):
    _, params, _ = _built(monkeypatch, [_telemetry()], daily_local=False)
    assert "UTC" in params and "Europe/Madrid" not in params


def test_the_statement_is_bounded(monkeypatch):
    _, _, cur = _built(monkeypatch, [_telemetry()])
    assert ("SET LOCAL statement_timeout = %s", (app._V2_STATEMENT_TIMEOUT_MS,)) in [
        c.args for c in cur.execute.call_args_list]


# --- real TimescaleDB + toolkit (local; CI deselects pg_integration) ------------------------------
def _hours(first_local_day, days):
    """Every whole hour of `days` Madrid days: 23, 24 or 25 of them each."""
    t = datetime(*first_local_day, tzinfo=MADRID).astimezone(UTC)
    d = datetime(*first_local_day)
    end = (d + timedelta(days=days)).replace(tzinfo=MADRID).astimezone(UTC)
    while t < end:
        yield t
        t += timedelta(hours=1)


@pytest.fixture(scope="module")
def db():
    if not PGTEST_URL:
        pytest.skip("PGTEST_URL (a throwaway TimescaleDB with the toolkit) not set")
    from psycopg2.extras import Json, execute_values

    conn = psycopg2.connect(PGTEST_URL)
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute("CREATE EXTENSION IF NOT EXISTS timescaledb")
    cur.execute("CREATE EXTENSION IF NOT EXISTS timescaledb_toolkit")
    cur.execute("DROP MATERIALIZED VIEW IF EXISTS telemetry_1h CASCADE")
    cur.execute("DROP MATERIALIZED VIEW IF EXISTS telemetry_10m CASCADE")
    for table in ("telemetry_events", "telemetry_measurements", "observation_properties"):
        cur.execute(f"DROP TABLE IF EXISTS {table}")
    cur.execute("DROP SCHEMA IF EXISTS admin_platform CASCADE")
    cur.execute("CREATE SCHEMA admin_platform")
    cur.execute("CREATE TABLE admin_platform.tenant_timezones (tenant_id text PRIMARY KEY, timezone text NOT NULL)")
    # tenant-b has no row, as every tenant of the platform today.
    cur.execute("""INSERT INTO admin_platform.tenant_timezones VALUES
                   ('tenant-a', 'Europe/Madrid'), ('tenant-c', 'Mars/Olympus'), ('tenant-d', 'Asia/Kolkata')""")
    cur.execute("""CREATE TABLE telemetry_events (id bigserial, tenant_id text, observed_at timestamptz,
                   device_id text, entity_id text, entity_type text, payload jsonb, quality_flag text)""")
    cur.execute("""CREATE TABLE telemetry_measurements (tenant_id text NOT NULL, observed_at timestamptz NOT NULL,
                   source_event_id bigint NOT NULL, entity_id text, device_id text, attribute_name text NOT NULL,
                   value double precision NOT NULL)""")
    cur.execute("SELECT create_hypertable('telemetry_measurements', 'observed_at')")
    for ddl in _CAGG_DDL:
        cur.execute(ddl)
    # The daily layer of migration 069, so the reader before this change runs on the same database.
    cur.execute("""CREATE VIEW telemetry_1d_tenant_localized AS
        SELECT time_bucket(INTERVAL '1 day', h.bucket, tz.timezone, TIMESTAMPTZ '2000-01-01 00:00:00+00', INTERVAL '0')
                 AS local_day_bucket, h.tenant_id, h.entity_id, h.attribute_name,
               rollup(h.stats_summary) AS stats_summary, rollup(h.pct_summary) AS pct_summary
        FROM telemetry_1h h JOIN admin_platform.tenant_timezones tz ON tz.tenant_id = h.tenant_id
        GROUP BY 1, h.tenant_id, h.entity_id, h.attribute_name""")

    rows = []

    def put(tenant, t, dev, attr, value):
        rows.append((tenant, t, 0, _dm(dev, attr), dev, attr, float(value)))

    # airTemperature = the Madrid day of the month, so a right local day has exactly that mean.
    for first, days in (((2026, 3, 27), 6), ((2026, 10, 22), 7)):      # around both clock changes
        for t in _hours(first, days):
            day = t.astimezone(MADRID).day
            if (t.astimezone(MADRID).month, day) != (10, 27):          # a day without readings
                for tenant in ("tenant-a", "tenant-c", "tenant-d"):
                    put(tenant, t, "dev-1", "airTemperature", day)
                cur.execute("INSERT INTO telemetry_events (tenant_id, observed_at, device_id, entity_id, entity_type, payload) "
                            "VALUES ('tenant-a', %s, 'st-1', 'urn:ngsi-ld:WeatherObserved:tenant-a:st-1', 'WeatherObserved', %s)",
                            (t, Json({"measurements": {"airTemperature": day + 100}})))
            # Another tenant with the very same ids: only the tenant predicate keeps it out.
            put("tenant-b", t, "dev-1", "airTemperature", 1000 + t.day)
    # An uneven week: 1440 readings of 10 on Monday 2 November, 60 of 70 on Tuesday.
    for m in range(24 * 60):
        put("tenant-a", datetime(2026, 11, 2, tzinfo=MADRID).astimezone(UTC) + timedelta(minutes=m), "dev-2", "soilMoisture", 10)
    for m in range(60):
        put("tenant-a", datetime(2026, 11, 3, tzinfo=MADRID).astimezone(UTC) + timedelta(minutes=m), "dev-2", "soilMoisture", 70)
    # One series kept under two ids: 60 readings of 10 under its measurement's, one of 71 under the device's own.
    noon = datetime(2026, 11, 12, 12, tzinfo=UTC)
    for m in range(60):
        put("tenant-a", noon + timedelta(minutes=m), "dev-4", "airTemperature", 10)
    rows.append(("tenant-a", noon, 0, "urn:ngsi-ld:Device:tenant-a:dev-4", "dev-4", "airTemperature", 71.0))
    insert = "INSERT INTO telemetry_measurements VALUES %s"
    execute_values(cur, insert, rows, page_size=1000)
    cur.execute("CALL refresh_continuous_aggregate('telemetry_10m', NULL, NULL)")
    cur.execute("CALL refresh_continuous_aggregate('telemetry_1h', NULL, NULL)")
    # Readings after the last refresh: only the real-time side of the aggregates has them.
    execute_values(cur, insert, [("tenant-a", datetime(2026, 11, 20, 10, m, tzinfo=UTC), 0, _dm("dev-3", "airTemperature"),
                              "dev-3", "airTemperature", 5.0) for m in range(40)])
    conn.close()


def _ask(time_from, time_to, *series, resolution=1, tenant="tenant-a", **body):
    from psycopg2.extras import RealDictCursor

    def plan(tenant_id, urn):
        if "WeatherObserved" in urn:
            return {"mode": "weather", "weather_key": "st-1"}
        return {"mode": "telemetry", "device_candidates": [urn, urn.rsplit(":", 1)[-1]]}

    with patch("app.plan_timeseries_read", side_effect=plan), patch("app.TIMESERIES_STATS_ENGINE", "v2"), \
            patch("app.get_db_connection",
                  side_effect=lambda: psycopg2.connect(PGTEST_URL, cursor_factory=RealDictCursor)):
        with app.app.test_client() as c:
            return c.post("/api/timeseries/v2/query", headers={"X-Tenant-ID": tenant}, json={
                "time_from": time_from, "time_to": time_to, "resolution": resolution, "fill": "none",
                "series": [{"entity_urn": u, "attribute": a} for u, a in series], **body})


def _local(response, zone=MADRID):
    assert response.status_code == 200, response.get_json()
    return [datetime.fromisoformat(t).astimezone(zone).strftime("%m-%d %H:%M") for t in response.get_json()["timestamps"]]


TEMP = (DEV, "airTemperature")
OCTOBER = ("2026-10-21T22:00:00Z", "2026-10-28T23:00:00Z")       # Madrid days 22 to 28: 169 hours, a day per step from 8 points


@pytest.mark.pg_integration
@pytest.mark.parametrize("window,days,change", [
    (("2026-03-26T23:00:00Z", "2026-04-01T22:00:00Z"), [(3, 27), (3, 28), (3, 29), (3, 30), (3, 31), (4, 1)], "23 h day"),
    (OCTOBER, [(10, d) for d in range(22, 29)], "25 h day"),
])
def test_days_are_the_tenants_on_both_clock_changes(db, window, days, change):
    r = _ask(*window, TEMP, resolution=8)
    assert _local(r) == [f"{m:02d}-{d:02d} 00:00" for m, d in days]          # one label a day, all local midnights
    assert r.get_json()["attributes"]["value_0"] == [None if (m, d) == (10, 27) else float(d) for m, d in days]


@pytest.mark.pg_integration
def test_fill_previous_repeats_the_day_before_and_never_looks_before_the_window(db):
    values = _ask(*OCTOBER, TEMP, resolution=8, fill="previous").get_json()["attributes"]["value_0"]
    assert values == [22.0, 23.0, 24.0, 25.0, 26.0, 26.0, 28.0]
    r = _ask("2026-10-26T23:00:00Z", OCTOBER[1], TEMP, resolution=2, fill="previous")
    assert r.get_json()["attributes"]["value_0"] == [None, 28.0]


@pytest.mark.pg_integration
def test_telemetry_and_weather_share_the_days(db):
    r = _ask(*OCTOBER, TEMP, ("urn:ngsi-ld:WeatherObserved:tenant-a:st-1", "temperature"), TEMP, resolution=8)
    assert len(_local(r)) == 7
    a = r.get_json()["attributes"]
    assert a["value_1"] == [None if v is None else v + 100 for v in a["value_0"]]
    assert a["value_2"] == a["value_0"]                                        # the same series twice


@pytest.mark.pg_integration
def test_weeks_start_on_a_local_monday_and_months_on_their_first_day(db):
    week = _ask("2026-10-19T22:00:00Z", "2026-11-08T23:00:00Z", TEMP, resolution=3)
    assert _local(week) == ["10-19 00:00", "10-26 00:00", "11-02 00:00"]
    month = _ask("2026-03-01T00:00:00Z", "2026-11-30T00:00:00Z", TEMP, resolution=10)
    assert _local(month) == [f"{m:02d}-01 00:00" for m in range(3, 12)]
    values = month.get_json()["attributes"]["value_0"]
    assert values[2:7] == [None] * 5 and values[1] == 1.0


@pytest.mark.pg_integration
def test_the_mean_of_a_week_weighs_every_reading(db):
    r = _ask("2026-11-01T23:00:00Z", "2026-11-08T23:00:00Z", ("urn:ngsi-ld:Device:tenant-a:dev-2", "soilMoisture"))
    assert _local(r) == ["11-02 00:00"]
    assert r.get_json()["attributes"]["value_0"] == [pytest.approx(12.4)]      # not (10 + 70) / 2


@pytest.mark.pg_integration
def test_the_ids_of_a_series_are_one_series(db):
    r = _ask("2026-11-11T23:00:00Z", "2026-11-12T23:00:00Z", ("urn:ngsi-ld:Device:tenant-a:dev-4", "airTemperature"))
    assert r.get_json()["attributes"]["value_0"] == [pytest.approx(671 / 61)]   # not (10 + 71) / 2


@pytest.mark.pg_integration
def test_a_tenant_without_a_clock_gets_utc_days_and_only_its_rows(db):
    r = _ask("2026-10-23T00:00:00Z", "2026-10-26T00:00:00Z", TEMP, resolution=3, tenant="tenant-b")
    assert _local(r, UTC) == ["10-23 00:00", "10-24 00:00", "10-25 00:00"]
    assert r.get_json()["attributes"]["value_0"] == [1023.0, 1024.0, 1025.0]


@pytest.mark.pg_integration
def test_the_hour_in_course_counts(db):
    r = _ask("2026-11-19T23:00:00Z", "2026-11-20T12:00:00Z", ("urn:ngsi-ld:Device:tenant-a:dev-3", "airTemperature"))
    assert _local(r) == ["11-20 00:00"] and r.get_json()["attributes"]["value_0"] == [5.0]


@pytest.mark.pg_integration
def test_an_unknown_clock_falls_back_to_utc_and_says_so(db, caplog):
    with caplog.at_level(logging.WARNING):
        r = _ask("2026-10-23T00:00:00Z", "2026-10-25T00:00:00Z", TEMP, resolution=2, tenant="tenant-c")
    assert _local(r, UTC) == ["10-23 00:00", "10-24 00:00"]
    assert "v2_tenant_timezone_invalid" in caplog.text


@pytest.mark.pg_integration
@pytest.mark.parametrize("tenant,said", [("tenant-d", True), ("tenant-a", False)])
def test_a_clock_off_the_whole_hour_is_declared(db, caplog, tenant, said):
    with caplog.at_level(logging.WARNING):
        r = _ask("2026-10-22T18:30:00Z", "2026-10-25T18:30:00Z", TEMP, resolution=3, tenant=tenant)
    assert r.status_code == 200
    assert ("v2_daily_zone_not_whole_hour" in caplog.text) is said


@pytest.mark.pg_integration
def test_a_read_that_takes_too_long_is_told(db, monkeypatch):
    monkeypatch.setattr(app, "_V2_STATEMENT_TIMEOUT_MS", 1)
    r = _ask("2026-03-01T00:00:00Z", "2026-11-30T00:00:00Z", TEMP, resolution=300)
    assert r.status_code == 503 and r.get_json()["reason"] == "statement_timeout"


@pytest.mark.pg_integration
def test_a_series_without_readings_is_null_not_missing(db):
    r = _ask(*OCTOBER, ("urn:ngsi-ld:Device:tenant-a:nobody", "airTemperature"), resolution=8)
    assert r.get_json()["attributes"]["value_0"] == [None] * 7
