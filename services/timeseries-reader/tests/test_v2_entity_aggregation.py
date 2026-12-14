"""v2 entity read with `aggregation`: the whole window in buckets, one function per attribute.

Without `aggregation` (or with `none`) the read is the raw one, unchanged (other readers rely on it).
"""
import os
import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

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

UTC = timezone.utc
URL = "/api/timeseries/v2/entities/urn:ngsi-ld:Device:tenant-a:dev-1/data"
HEADERS = {"X-Tenant-ID": "tenant-a"}
SEMANTICS = {
    "airTemperature": "instant",
    "precipitation": "cumulative",
    "solarRadiation": "rate",
    "soilMoisture": "someFutureSemantics",
}


# --- bucket plan ------------------------------------------------------------------------------
@pytest.mark.parametrize("days,aggregation,limit,expected", [
    (1, "hourly", 1000, "1 hour"),
    (30, "hourly", 1000, "1 hour"),
    (90, "hourly", 1000, "6 hours"),   # 2160 hours do not fit in 1000 points: coarser, never finer
    (2, "daily", 1000, "1 day"),
    (60, "weekly", 1000, "1 week"),
    (400, "monthly", 1000, "1 month"),
    (1, "hourly", 1, "1 day"),
])
def test_bucket_is_the_requested_one_unless_the_window_does_not_fit(days, aggregation, limit, expected):
    start = datetime(2026, 1, 1, tzinfo=UTC)
    assert app._v2_bucket(start, start + timedelta(days=days), aggregation, limit) == expected


def test_bucket_is_never_finer_than_requested():
    start = datetime(2026, 1, 1, tzinfo=UTC)
    assert app._v2_bucket(start, start + timedelta(hours=2), "daily", 1000) == "1 day"


# --- function per attribute -------------------------------------------------------------------
@pytest.mark.parametrize("attr,fn", [
    ("airTemperature", "avg"),
    ("airTemperatureMin", "min"),
    ("airTemperatureMax", "max"),
    ("airTemperatureStdDev", "avg"),
    ("precipitationAccumulated", "last"),   # catalogue precipitation = cumulative (a counter)
    ("solarRadiation", "avg"),              # rate
])
def test_function_follows_the_catalogue_semantics_and_the_channel_statistic(attr, fn):
    assert app._v2_aggregation_fn(attr, SEMANTICS) == (fn, True)


@pytest.mark.parametrize("attr,fn", [
    ("somethingUnknown", "avg"),
    ("somethingUnknownMax", "max"),         # the statistic of the channel is known without the catalogue
    ("windSpeed", "avg"),
    ("soilMoisture", "avg"),                # a semantics value the reader does not know
])
def test_without_a_known_catalogue_semantics_the_statistic_rule_applies_and_is_flagged(attr, fn):
    assert app._v2_aggregation_fn(attr, SEMANTICS) == (fn, False)


@pytest.mark.parametrize("attr", ["windDirection", "windDirectionMax"])
def test_an_angle_is_never_averaged_linearly(attr):
    fn, _known = app._v2_aggregation_fn(attr, SEMANTICS)
    assert fn == "circular_mean"


# --- pivot ------------------------------------------------------------------------------------
def _row(hour, key, avg, mn, mx, last, circ=None):
    return {"b": datetime(2026, 1, 1, hour, tzinfo=UTC), "k": key, "avg": avg, "min": mn,
            "max": mx, "last": last, "circular_mean": circ}


def test_pivot_keeps_a_bucket_whose_only_value_is_a_null_direction_out():
    rows = [_row(1, "windDirection", 180.0, 90.0, 270.0, 90.0, None)]   # resultant ~0: no direction
    col = app._v2_aggregated_columnar(rows, {"windDirection": "circular_mean"})
    assert col == {"timestamps": [], "attributes": {}}


def test_pivot_picks_each_attribute_function_and_emits_no_empty_bucket():
    rows = [
        _row(1, "airTemperature", 10.0, 5.0, 15.0, 12.0),
        _row(1, "airTemperatureMin", 6.0, 5.0, 7.0, 6.5),
        _row(2, "airTemperature", 20.0, 18.0, 22.0, 21.0),
        _row(2, "precipitationAccumulated", 3.0, 2.0, 4.0, 4.0),
        _row(2, "windDirection", 180.0, 10.0, 350.0, 10.0, 0.0),
        _row(3, "airTemperature", None, None, None, None),   # nothing numeric in the bucket
    ]
    fns = {"airTemperature": "avg", "airTemperatureMin": "min", "precipitationAccumulated": "last",
           "windDirection": "circular_mean"}
    col = app._v2_aggregated_columnar(rows, fns)
    assert col["timestamps"] == [datetime(2026, 1, 1, 1, tzinfo=UTC).isoformat(),
                                 datetime(2026, 1, 1, 2, tzinfo=UTC).isoformat()]
    assert col["attributes"] == {
        "airTemperature": [10.0, 20.0],
        "airTemperatureMin": [5.0, None],
        "precipitationAccumulated": [None, 4.0],
        "windDirection": [None, 0.0],
    }


# --- device series ids -----------------------------------------------------------------------
def test_measurement_prefix_of_a_device_urn():
    assert app._v2_dm_prefixes("tenant-a", ["urn:ngsi-ld:Device:tenant-a:dev-1", "dev-1"]) == [
        "urn:ngsi-ld:DeviceMeasurement:tenant-a:dev-1:"]


def test_no_measurement_prefix_for_an_entity_that_is_not_a_device():
    assert app._v2_dm_prefixes("tenant-a", ["urn:ngsi-ld:AgriParcel:tenant-a:p-1"]) == []


# --- SQL shape ----------------------------------------------------------------------------------
def _executed(fn, *args, **kwargs):
    conn = MagicMock()
    cur = conn.cursor.return_value
    cur.fetchall.return_value = []
    fn(conn, *args, **kwargs)
    return [(" ".join(c.args[0].split()), c.args[1] if len(c.args) > 1 else None)
            for c in cur.execute.call_args_list]


START = datetime(2026, 1, 1, tzinfo=UTC)
END7 = START + timedelta(days=7)


def test_raw_functions_read_exact_measurement_ids_never_the_device_column_under_a_timeout():
    calls = _executed(app._fetch_v2_raw_functions, "tenant-a",
                      entity_ids=["urn:ngsi-ld:DeviceMeasurement:tenant-a:dev-1:xMin"], prefixes=[],
                      attrs=["xMin"], start=START, end=END7, bucket="1 hour", tz=None)
    statements = [sql for sql, _ in calls]
    assert any(sql.startswith("SET LOCAL statement_timeout") for sql in statements)
    sql, params = calls[-1]
    assert "FROM telemetry_measurements" in sql
    assert "entity_id = ANY(%s)" in sql and "device_id" not in sql
    assert "starts_with" not in sql
    assert ["urn:ngsi-ld:DeviceMeasurement:tenant-a:dev-1:xMin"] in params and ["xMin"] in params


def test_summaries_read_the_hourly_aggregate_under_a_timeout():
    calls = _executed(app._fetch_v2_summaries, "tenant-a",
                      candidates=["urn:ngsi-ld:Device:tenant-a:dev-1", "dev-1"],
                      prefixes=["urn:ngsi-ld:DeviceMeasurement:tenant-a:dev-1:"], attrs=None,
                      start=START, end=END7, bucket="1 day", tz="Europe/Madrid")
    assert any(sql.startswith("SET LOCAL statement_timeout") for sql, _ in calls)
    sql, params = calls[-1]
    assert "FROM telemetry_1h" in sql and "average(rollup(stats_summary))" in sql
    assert "device_id" not in sql
    assert "entity_id >= %s AND entity_id < %s AND starts_with(entity_id, %s)" in sql
    assert params.count("urn:ngsi-ld:DeviceMeasurement:tenant-a:dev-1:") == 2
    assert "urn:ngsi-ld:DeviceMeasurement:tenant-a:dev-1;" in params   # upper bound of the prefix range
    assert "Europe/Madrid" in params


# --- route ------------------------------------------------------------------------------------
URN = "urn:ngsi-ld:Device:tenant-a:dev-1"
DM = "urn:ngsi-ld:DeviceMeasurement:tenant-a:dev-1:"


def _client_get(query, *, plan, db_conn, headers=HEADERS):
    plan.return_value = {"mode": "telemetry", "device_candidates": [URN, "dev-1"]}
    db_conn.return_value.__enter__.return_value = MagicMock()
    with app.app.test_client() as c:
        return c.get(URL + query, headers=headers)


def _window(days=0, hours=0):
    end = START + timedelta(days=days, hours=hours)
    return f"?time_from={START:%Y-%m-%dT%H:%M:%SZ}&time_to={end:%Y-%m-%dT%H:%M:%SZ}&limit=1000"


def _summary(hour, key, avg):
    return {"b": datetime(2026, 1, 1, hour, tzinfo=UTC), "k": key, "avg": avg, "ids": [DM + key]}


SUMMARIES = [
    _summary(1, "airTemperature", 10.0),
    _summary(1, "airTemperatureMin", 6.0),
    _summary(1, "precipitationAccumulated", 3.0),
]


def _patched(fn):
    fn = patch("app.TIMESERIES_STATS_ENGINE", "v2")(fn)
    for target, kwargs in (
        ("app.plan_timeseries_read", {}),
        ("app.get_db_connection", {}),
        ("app._fetch_telemetry_rows", {"return_value": []}),
        ("app._fetch_v2_summaries", {"return_value": SUMMARIES}),
        ("app._fetch_v2_raw_functions", {"return_value": [
            _row(1, "airTemperatureMin", 6.0, 5.0, 7.0, 6.5),
            _row(1, "precipitationAccumulated", 3.0, 2.0, 4.0, 4.0)]}),
        ("app._v2_catalogue_semantics", {"return_value": SEMANTICS}),
        ("app._v2_tenant_timezone", {"return_value": "Europe/Madrid"}),
    ):
        fn = patch(target, **kwargs)(fn)
    return fn


@_patched
def test_within_the_exact_range_every_function_is_exact(plan, db_conn, raw, summaries, raw_fns, _sem, _tz):
    r = _client_get(_window(hours=48) + "&aggregation=hourly", plan=plan, db_conn=db_conn)
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    raw.assert_not_called()
    assert summaries.call_args.kwargs["candidates"] == [URN, "dev-1"]
    assert summaries.call_args.kwargs["prefixes"] == [DM]
    assert summaries.call_args.kwargs["bucket"] == "1 hour"
    kw = raw_fns.call_args.kwargs
    assert sorted(kw["attrs"]) == ["airTemperatureMin", "precipitationAccumulated"]
    assert sorted(kw["entity_ids"]) == [DM + "airTemperatureMin", DM + "precipitationAccumulated"]
    assert kw["prefixes"] == []
    assert body["aggregation"] == "hourly" and body["bucket"] == "1 hour"
    assert body["aggregation_fn"] == {"airTemperature": "avg", "airTemperatureMin": "min",
                                      "precipitationAccumulated": "last"}
    assert body["attributes"] == {"airTemperature": [10.0], "airTemperatureMin": [5.0],
                                  "precipitationAccumulated": [4.0]}
    assert body["omitted"] == {}
    assert "raw_attributes" not in body and "quality_flags" not in body


@_patched
def test_beyond_the_exact_range_means_stay_and_the_rest_is_omitted_with_its_reason(
        plan, db_conn, raw, summaries, raw_fns, _sem, _tz):
    r = _client_get(_window(7) + "&aggregation=hourly", plan=plan, db_conn=db_conn)
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    raw_fns.assert_not_called()
    assert body["attributes"] == {"airTemperature": [10.0]}
    assert body["aggregation_fn"] == {"airTemperature": "avg"}
    assert body["omitted"] == {
        "airTemperatureMin": {"fn": "min", "reason": "exact_range_exceeded", "max_window_hours": 48},
        "precipitationAccumulated": {"fn": "last", "reason": "exact_range_exceeded", "max_window_hours": 48},
    }


@_patched
def test_a_one_day_window_across_the_clock_change_is_still_exact(
        plan, db_conn, raw, summaries, raw_fns, _sem, _tz):
    end = START + timedelta(hours=25)          # a local 24-hour preset spans 25 h when the clock goes back
    r = _client_get(f"?time_from={START:%Y-%m-%dT%H:%M:%SZ}&time_to={end:%Y-%m-%dT%H:%M:%SZ}&aggregation=hourly",
                    plan=plan, db_conn=db_conn)
    assert r.status_code == 200
    raw_fns.assert_called_once()
    assert r.get_json()["omitted"] == {}


@_patched
def test_daily_buckets_follow_the_tenant_clock(plan, db_conn, raw, summaries, raw_fns, _sem, _tz):
    r = _client_get(_window(hours=48) + "&aggregation=daily", plan=plan, db_conn=db_conn)
    assert r.status_code == 200
    assert summaries.call_args.kwargs["tz"] == "Europe/Madrid"
    assert raw_fns.call_args.kwargs["tz"] == "Europe/Madrid"


@_patched
def test_hourly_buckets_stay_in_utc(plan, db_conn, raw, summaries, raw_fns, _sem, _tz):
    _client_get(_window(hours=48) + "&aggregation=hourly", plan=plan, db_conn=db_conn)
    assert summaries.call_args.kwargs["tz"] is None


@_patched
def test_a_statement_timeout_of_the_means_answers_503_with_its_reason(
        plan, db_conn, raw, summaries, raw_fns, _sem, _tz):
    summaries.side_effect = psycopg2.errors.QueryCanceled("canceling statement due to statement timeout")
    r = _client_get(_window(hours=48) + "&aggregation=hourly", plan=plan, db_conn=db_conn)
    assert r.status_code == 503
    assert r.get_json()["reason"] == "statement_timeout"


@_patched
def test_a_statement_timeout_of_the_row_functions_keeps_the_means_and_says_why(
        plan, db_conn, raw, summaries, raw_fns, _sem, _tz):
    raw_fns.side_effect = psycopg2.errors.QueryCanceled("canceling statement due to statement timeout")
    r = _client_get(_window(hours=48) + "&aggregation=hourly", plan=plan, db_conn=db_conn)
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body["attributes"] == {"airTemperature": [10.0]}
    assert body["omitted"] == {
        "airTemperatureMin": {"fn": "min", "reason": "statement_timeout", "max_window_hours": 48},
        "precipitationAccumulated": {"fn": "last", "reason": "statement_timeout", "max_window_hours": 48},
    }
    db_conn.return_value.__enter__.return_value.rollback.assert_called()


@_patched
def test_summary_engine_v1_reads_rows_for_everything_within_the_exact_range(
        plan, db_conn, raw, summaries, raw_fns, _sem, _tz):
    with patch("app.TIMESERIES_STATS_ENGINE", "v1"):
        r = _client_get(_window(hours=48) + "&aggregation=hourly", plan=plan, db_conn=db_conn)
        too_long = _client_get(_window(7) + "&aggregation=hourly", plan=plan, db_conn=db_conn)
    assert r.status_code == 200
    summaries.assert_not_called()
    kw = raw_fns.call_args.kwargs
    assert kw["entity_ids"] == [URN, "dev-1"] and kw["prefixes"] == [DM] and kw["attrs"] is None
    assert too_long.status_code == 400


@patch("app._fetch_v2_summaries")
@patch("app._fetch_telemetry_rows", return_value=[])
@patch("app.get_db_connection")
@patch("app.plan_timeseries_read")
@pytest.mark.parametrize("extra", ["", "&aggregation=none", "&aggregation=NONE"])
def test_without_aggregation_the_raw_read_is_unchanged(plan, db_conn, raw, summaries, extra):
    r = _client_get(_window(7) + extra, plan=plan, db_conn=db_conn)
    assert r.status_code == 200
    raw.assert_called_once()
    assert raw.call_args.args[5] == 1000
    summaries.assert_not_called()
    assert "aggregation_fn" not in r.get_json()


@patch("app.get_db_connection")
@patch("app.plan_timeseries_read")
def test_an_unknown_aggregation_is_refused(plan, db_conn):
    r = _client_get(_window(7) + "&aggregation=fortnightly", plan=plan, db_conn=db_conn)
    assert r.status_code == 400


@patch("app.get_db_connection")
@patch("app.plan_timeseries_read")
def test_arrow_with_aggregation_is_refused(plan, db_conn):
    r = _client_get(_window(7) + "&aggregation=hourly&attrs=airTemperature", plan=plan, db_conn=db_conn,
                    headers={**HEADERS, "Accept": "application/vnd.apache.arrow.stream"})
    assert r.status_code == 400


# --- real TimescaleDB + toolkit (local; CI deselects pg_integration) ----------------------------
PGTEST_URL = os.environ.get("PGTEST_URL")
# The two continuous aggregates of migrations 067 and 068 (same SELECTs), on a minimal hypertable.
_CAGG_DDL = (
    """CREATE MATERIALIZED VIEW telemetry_10m WITH (timescaledb.continuous) AS
       SELECT time_bucket(INTERVAL '10 minutes', observed_at) AS bucket, tenant_id, entity_id, attribute_name,
              stats_agg(value) AS stats_summary, percentile_agg(value) AS pct_summary
       FROM telemetry_measurements GROUP BY bucket, tenant_id, entity_id, attribute_name WITH NO DATA""",
    """CREATE MATERIALIZED VIEW telemetry_1h WITH (timescaledb.continuous) AS
       SELECT time_bucket(INTERVAL '1 hour', bucket) AS bucket, tenant_id, entity_id, attribute_name,
              rollup(stats_summary) AS stats_summary, rollup(pct_summary) AS pct_summary
       FROM telemetry_10m GROUP BY time_bucket(INTERVAL '1 hour', bucket), tenant_id, entity_id, attribute_name
       WITH NO DATA""",
)


@pytest.fixture(scope="module")
def real_db():
    if not PGTEST_URL:
        pytest.skip("PGTEST_URL (a throwaway TimescaleDB with the toolkit) not set")
    from psycopg2.extras import Json

    born = START + timedelta(days=1)          # the device is born one day into a 3-day window
    conn = psycopg2.connect(PGTEST_URL)
    conn.autocommit = True                     # continuous aggregates refresh outside a transaction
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
    cur.execute("INSERT INTO admin_platform.tenant_timezones VALUES ('tenant-a', 'Europe/Madrid'), ('tenant-b', 'UTC')")
    cur.execute("""CREATE TABLE telemetry_events (id bigserial, tenant_id text, observed_at timestamptz,
                   device_id text, entity_id text, payload jsonb, quality_flag text)""")
    cur.execute("""CREATE TABLE telemetry_measurements (tenant_id text NOT NULL, observed_at timestamptz NOT NULL,
                   source_event_id bigint NOT NULL, entity_id text, device_id text, attribute_name text NOT NULL,
                   value double precision NOT NULL)""")
    cur.execute("SELECT create_hypertable('telemetry_measurements', 'observed_at')")
    for ddl in _CAGG_DDL:
        cur.execute(ddl)
    cur.execute("""CREATE TABLE observation_properties (id serial, tenant_id text, name text, domain text,
                   unit text, default_medium text, allowed_media text[], temporal_semantics text,
                   valid_min float8, valid_max float8, max_rate_per_hour float8, fusion text,
                   nearby_radius_m float8, max_age_s int, min_coverage float8, sub_context_tolerance jsonb,
                   has_model bool, deprecated_at timestamptz, created_at timestamptz DEFAULT now())""")
    cur.executemany("INSERT INTO observation_properties (tenant_id, name, temporal_semantics) VALUES (%s, %s, %s)", [
        (None, "airTemperature", "instant"), (None, "precipitation", "cumulative"),
        (None, "soilMoisture", "instant"),             # global says instant ...
        ("tenant-a", "soilMoisture", "cumulative"),    # ... the tenant row shadows it
        ("tenant-b", "airTemperature", "cumulative"),  # another tenant's row: never read
    ])
    rows = []
    for i in range(2 * 24 * 60):                     # one event per minute per channel, 2 days
        t = born + timedelta(minutes=i)
        m, h = i % 60, i // 60
        wind = (350.0 if m % 2 else 10.0) if h == 0 else (90.0 if m % 2 else 270.0) if h == 1 else 45.0
        for key, val in (("airTemperature", m), ("airTemperatureMin", m - 1), ("airTemperatureMax", m + 1),
                         ("precipitationAccumulated", round((6550 + i * 0.1) % 6553.6, 6)),  # wraps at i=36
                         ("soilMoisture", m), ("windDirection", wind)):
            rows.append(("tenant-a", t, "dev-1", DM + key, Json({"measurements": {key: val}})))
        # Another tenant whose series carry the very same ids (each tenant is its own namespace):
        # only the tenant predicate keeps these out.
        rows.append(("tenant-b", t, "dev-1", DM + "airTemperature", Json({"measurements": {"airTemperature": 1000.0}})))
        rows.append(("tenant-b", t, "dev-1", DM + "airTemperatureMin",
                     Json({"measurements": {"airTemperatureMin": -1000.0}})))
    cur.executemany("INSERT INTO telemetry_events (tenant_id, observed_at, device_id, entity_id, payload) "
                    "VALUES (%s, %s, %s, %s, %s)", rows)
    # What the AFTER INSERT trigger of telemetry_events writes (migration 116), numeric values only.
    cur.execute("""INSERT INTO telemetry_measurements
                   SELECT e.tenant_id, e.observed_at, e.id, e.entity_id, e.device_id, kv.key, kv.value::float8
                   FROM telemetry_events e, jsonb_each_text(e.payload->'measurements') kv""")
    cur.execute("CALL refresh_continuous_aggregate('telemetry_10m', NULL, NULL)")
    cur.execute("CALL refresh_continuous_aggregate('telemetry_1h', NULL, NULL)")
    conn.close()
    return born


def _real_get(query):
    from psycopg2.extras import RealDictCursor
    with patch("app.plan_timeseries_read", return_value={"mode": "telemetry", "device_candidates": [URN, "dev-1"]}), \
            patch("app.TIMESERIES_STATS_ENGINE", "v2"), \
            patch("app.get_db_connection",
                  side_effect=lambda: psycopg2.connect(PGTEST_URL, cursor_factory=RealDictCursor)):
        with app.app.test_client() as c:
            return c.get(URL + query, headers=HEADERS)


@pytest.mark.pg_integration
def test_real_db_whole_window_in_buckets_with_each_function(real_db):
    born = real_db
    start, end = born - timedelta(hours=1), born + timedelta(hours=47)   # 48 h: every function exact
    window = f"?time_from={start:%Y-%m-%dT%H:%M:%SZ}&time_to={end:%Y-%m-%dT%H:%M:%SZ}&limit=1000"
    r = _real_get(window + "&aggregation=hourly")
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    ts = body["timestamps"]
    assert len(ts) == 47                                         # the whole window, no empty leading bucket
    assert ts[0] == born.isoformat() and ts[-1] == (end - timedelta(hours=1)).isoformat()
    a = body["attributes"]
    assert set(a["airTemperature"]) == {29.5}                    # avg of 0..59, tenant-b's 1000 not mixed in
    assert set(a["airTemperatureMin"]) == {-1.0} and set(a["airTemperatureMax"]) == {60.0}
    assert a["precipitationAccumulated"][0] == pytest.approx(2.3)   # last counter reading after the wrap
    assert set(a["soilMoisture"]) == {59.0}                      # the tenant row (cumulative) shadows the global
    w0, w1, w2 = a["windDirection"][:3]
    assert min(w0, 360.0 - w0) == pytest.approx(0.0, abs=1e-6)   # 350/10 -> north, not 180
    assert w1 is None                                            # 90/270 cancel: no direction
    assert w2 == pytest.approx(45.0)
    assert body["aggregation_fn"] == {
        "airTemperature": "avg", "airTemperatureMin": "min", "airTemperatureMax": "max",
        "precipitationAccumulated": "last", "soilMoisture": "last", "windDirection": "circular_mean"}
    assert body["bucket"] == "1 hour" and body["omitted"] == {}

    # Negative control: without aggregation the raw read keeps its contract (first `limit` rows).
    raw = _real_get(window)
    assert raw.status_code == 200
    assert "aggregation_fn" not in raw.get_json()
    assert raw.get_json()["timestamps"][-1] < (born + timedelta(hours=3)).isoformat()


@pytest.mark.pg_integration
def test_real_db_daily_buckets_are_the_tenant_local_days(real_db):
    born = real_db
    start, end = born - timedelta(hours=1), born + timedelta(hours=47)
    r = _real_get(f"?time_from={start:%Y-%m-%dT%H:%M:%SZ}&time_to={end:%Y-%m-%dT%H:%M:%SZ}&aggregation=daily")
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    # Europe/Madrid in January is UTC+1: the local days start at 23:00 UTC.
    assert body["timestamps"] == ["2026-01-01T23:00:00+00:00", "2026-01-02T23:00:00+00:00"]
    assert set(body["attributes"]["airTemperature"]) == {29.5}
    assert set(body["attributes"]["airTemperatureMin"]) == {-1.0}


@pytest.mark.pg_integration
def test_real_db_beyond_the_exact_range_only_means_are_returned(real_db):
    born, end = real_db, START + timedelta(days=3)
    start = end - timedelta(days=30)
    r = _real_get(f"?time_from={start:%Y-%m-%dT%H:%M:%SZ}&time_to={end:%Y-%m-%dT%H:%M:%SZ}&aggregation=hourly")
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert set(body["attributes"]) == {"airTemperature"}
    assert set(body["attributes"]["airTemperature"]) == {29.5}
    assert body["timestamps"][0] == born.isoformat() and len(body["timestamps"]) == 48
    assert set(body["omitted"]) == {"airTemperatureMin", "airTemperatureMax", "precipitationAccumulated",
                                    "soilMoisture", "windDirection"}
    assert body["omitted"]["windDirection"] == {"fn": "circular_mean", "reason": "exact_range_exceeded",
                                                "max_window_hours": 48}
