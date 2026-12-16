#!/usr/bin/env python3
# =============================================================================
# Timeseries Reader Service - API for querying historical telemetry from TimescaleDB
# =============================================================================

from __future__ import annotations

import io
import os
import sys
import tempfile
import uuid
import json
import functools
import logging
import math
import re
from datetime import datetime, timedelta, timezone
from typing import Dict, Any, List, Optional, Tuple, Union
from flask import Flask, request, jsonify, g, Response, make_response
from flask_cors import CORS
import psycopg2
import psycopg2.errors
from psycopg2 import sql
from psycopg2.extras import RealDictCursor
from dateutil.parser import isoparse
from gdd_response import gdd_json_response

try:
    import pyarrow as pa
    import pyarrow.csv as pa_csv
    import pyarrow.parquet as pa_parquet

    HAS_PYARROW = True
except ImportError:
    HAS_PYARROW = False
    pa = None
    pa_csv = None
    pa_parquet = None

ARROW_STREAM_TYPE = "application/vnd.apache.arrow.stream"
# Parquet exports written under this prefix. Configure MinIO lifecycle (ILM) to delete objects
# under this prefix after 1 hour to prevent storage leaks. See docs/DEPLOYMENT_EXPORTS_MINIO.md
EXPORT_BUCKET_PREFIX = "exports/"
PRESIGNED_EXPIRY_SECONDS = 3600  # 1 hour; must match MinIO ILM TTL for exports/

# Add common directory to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "common"))

# Imported unguarded: a missing module_auth must crash, never fall into the
# auth-disabled branch below.
from module_auth import accept_module_signature
from common.context_aliases import canonical_attribute
from common.controlled_property import MAPPING as CONTROLLED_PROPERTY_MAPPING
from common.window_statistics import SUFFIXES as STATISTIC_SUFFIXES, base_attribute
from observations.catalogue import visible_properties

try:
    import auth_middleware as _auth_middleware
    from auth_middleware import require_auth, inject_fiware_headers
    from api_errors import internal_error

    # Module backends call without a user JWT; see module_auth.
    require_auth = accept_module_signature(require_auth, _auth_middleware)
except ImportError:
    logging.warning("auth_middleware not available - auth will be disabled")

    def require_auth(f):
        return f

    from ngsi_headers import inject_fiware_headers as _canonical

    def inject_fiware_headers(headers, tenant):
        return _canonical(headers, tenant=tenant, has_context_in_body=False)


# Configure logging
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

try:
    from urn_resolution import (
        WEATHER_OBSERVED_ENTITY_TYPES,
        InvalidQuery,
        nearest_weather_entity,
        normalize_device_id,
        plan_timeseries_read,
        plant_sample_ids,
    )
except ImportError as e:
    # This service is fundamentally broken without URN resolution (every /v2
    # read 503s). CRITICAL, not silent: a missing import here must page someone,
    # not degrade quietly (packaging bug 2026-09-19: flat /common copy made
    # common.ngsi_headers unimportable only inside the Docker image).
    logging.critical(
        "urn_resolution unavailable (%s) — /v2 URN endpoints will return 503", e
    )
    plan_timeseries_read = None  # type: ignore
    nearest_weather_entity = None  # type: ignore

    class InvalidQuery(ValueError):  # type: ignore
        pass

    WEATHER_OBSERVED_ENTITY_TYPES = [  # type: ignore
        "WeatherObserved",
        "https://saref.etsi.org/saref4agri/WeatherObserved",
    ]

    def plant_sample_ids(tenant_id, entity_type, plant_id):  # type: ignore
        raise RuntimeError("urn_resolution unavailable")

    def normalize_device_id(x):  # type: ignore
        return x.rsplit(":", 1)[-1] if x and ":" in x else (x or "")


# Whitelist of valid legacy weather column names (SQL identifiers are never built from user input).
# Never interpolate user input into SQL as identifiers except values verified against these sets.
VALID_ATTRIBUTES = frozenset(
    {
        "temp_avg",
        "temp_min",
        "temp_max",
        "humidity_avg",
        "precip_mm",
        "solar_rad_w_m2",
        "eto_mm",
        "soil_moisture_0_10cm",
        "wind_speed_ms",
        "pressure_hpa",
        "wind_direction_deg",
    }
)

# NGSI-LD (Smart Data Models) attribute name -> legacy weather column name
_WEATHER_ATTRIBUTE_MAP: Dict[str, str] = {
    "temperature": "temp_avg",
    "relativeHumidity": "humidity_avg",
    "windSpeed": "wind_speed_ms",
    "windDirection": "wind_direction_deg",
    "atmosphericPressure": "pressure_hpa",
    "precipitation": "precip_mm",
    "et0": "eto_mm",
    "solarRadiation": "solar_rad_w_m2",
    "soilMoisture": "soil_moisture_0_10cm",
}
# DB column names also accepted (passthrough for scripts, direct API)
for _col in VALID_ATTRIBUTES:
    _WEATHER_ATTRIBUTE_MAP.setdefault(_col, _col)


def _require_weather_column(name: str) -> str:
    """Whitelist gate for legacy weather column names."""
    if name not in VALID_ATTRIBUTES:
        raise ValueError(f"Invalid weather column: {name}")
    return name


def _sql_weather_column_list(columns: List[str]) -> sql.SQL:
    """Build a safe comma-separated column list for SELECT projections."""
    validated = [_require_weather_column(c) for c in columns]
    return sql.SQL(", ").join(sql.Identifier(c) for c in validated)


def _resolve_weather_attribute(requested: str) -> Optional[str]:
    """Map NGSI-LD attribute name or legacy column name to the legacy weather column name."""
    r = (requested or "").strip() if requested else ""
    return _WEATHER_ATTRIBUTE_MAP.get(r)


# Form of a payload.measurements key. The key is always bound as a SQL parameter; the sensor
# profiles decide which keys exist, so a list here would refuse real measurements.
_MEASUREMENT_KEY = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,127}")

# Legacy weather column -> telemetry_events payload.measurements key of a
# WeatherObserved row (per-parcel entity `...:parcel-<id>`; `...-daily` rows carry
# the closed-day tempMin/tempMax).
_WEATHER_COLUMN_TO_MEASUREMENT: Dict[str, str] = {
    "temp_avg": "airTemperature",
    "temp_min": "tempMin",
    "temp_max": "tempMax",
    "humidity_avg": "humidity",
    "precip_mm": "precipitation",
    "eto_mm": "et0",
    "solar_rad_w_m2": "solarRadiation",
    "soil_moisture_0_10cm": "soilMoistureTop",
    "soil_moisture_10_40cm": "soilMoistureSub",
    "wind_speed_ms": "windSpeed",
    "wind_gusts_ms": "windGusts",
    "wind_direction_deg": "windDirection",
    "pressure_hpa": "atmosphericPressure",
    "delta_t": "deltaT",
    "gdd_accumulated": "gddAccumulated",
}

# NGSI-LD / provisioning typos vs Smart Data Models: UI may show these names but
# telemetry_events.measurements uses the canonical JSON key (right-hand side).
# Also maps legacy weather column names to WeatherObserved measurement keys.
_TELEMETRY_MEASUREMENT_UI_ALIASES: Dict[str, str] = {
    "sensorsinsolation": "solarRadiation",
    **_WEATHER_COLUMN_TO_MEASUREMENT,
    "solar_rad_ghi_w_m2": "solarRadiation",
    "solar_rad_dni_w_m2": "solarRadiation",
}


def _resolve_telemetry_measurement_key(requested: str) -> Optional[str]:
    """Map a requested attribute to its key inside payload.measurements, or None when it
    is not a well-formed key."""
    r = (requested or "").strip()
    r = _TELEMETRY_MEASUREMENT_UI_ALIASES.get(r, r)
    return r if _MEASUREMENT_KEY.fullmatch(r) else None


# SQL aggregate of each value of a series' `agg` in POST /v2/query.
_SERIES_AGGREGATES: Dict[str, str] = {"avg": "AVG", "min": "MIN", "max": "MAX"}

# Minimum and maximum read the measurements themselves, so their reach is bounded; and the
# daily summaries follow the tenant's clock, which those buckets do not.
_MAX_EXTREMES_RANGE = timedelta(days=92)

_DEVICE_URN = re.compile(
    r"urn:ngsi-ld:(?:Device|ManufacturingMachine|AgriSensor|AgriDevice):(.+)"
)


def _device_measurement_tails(tenant_id: str, candidates: List[str]) -> List[str]:
    """`{tenant}:{externalId}` of the devices among the candidates (see _measurement_entity_ids)."""
    tails = [m.group(1) for m in map(_DEVICE_URN.fullmatch, candidates) if m]
    if not tails:
        # A bare device id. Next to a URN it is left out: it is only the URN's last
        # segment, and another device may be called that.
        tails = [f"{tenant_id}:{c}" for c in candidates if ":" not in c]
        if len(tails) != len(candidates):
            tails = []  # the URN of something that is not a device
    return tails


def _measurement_entity_ids(
    tenant_id: str, candidates: List[str], attr: str
) -> List[str]:
    """Ids under which telemetry_measurements and its aggregates keep a device's series.

    They have no device key: a sensor reading is stored under its DeviceMeasurement id,
    `urn:ngsi-ld:DeviceMeasurement:{tenant}:{externalId}:{attr}`
    (common.device_measurement_shape). Other entities are stored under their own id.
    """
    tails = _device_measurement_tails(tenant_id, candidates)
    return candidates + [f"urn:ngsi-ld:DeviceMeasurement:{t}:{attr}" for t in tails]


def _ceil_time(t: datetime, step_seconds: int) -> datetime:
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return datetime.fromtimestamp(
        math.ceil(t.timestamp() / step_seconds) * step_seconds, tz=timezone.utc
    )


def _telemetry_series_spec(
    plan: Dict[str, Any], urn: str, attr: str
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Build a telemetry ordered_spec for POST /v2/query, or (None, error)."""
    storage_attr = _resolve_telemetry_measurement_key(attr)
    if storage_attr is None:
        return None, f"Invalid telemetry attribute: {attr}"
    candidates = [
        str(c).strip()
        for c in (plan.get("device_candidates") or [])
        if str(c).strip()
    ]
    if not candidates:
        dev = normalize_device_id(urn)
        if dev and _SAFE_DEVICE_ID.match(dev):
            candidates = [dev]
    if not candidates:
        return None, "invalid telemetry candidates"
    return (
        {"kind": "telemetry", "candidates": candidates, "attr": storage_attr},
        None,
    )


# Hard cap for POST /v2/query series count (DoS / query size). Override via env if needed.
MAX_V2_QUERY_SERIES = int(os.getenv("MAX_V2_QUERY_SERIES", "10"))
TIMESERIES_STATS_ENGINE = os.getenv("TIMESERIES_STATS_ENGINE", "v1").strip().lower()
USE_TENANT_LOCAL_DAILY = (
    os.getenv("TIMESERIES_USE_TENANT_LOCAL_DAILY", "true").strip().lower() == "true"
)

app = Flask(__name__)
_cors_origins = [
    o.strip()
    for o in os.getenv(
        "CORS_ORIGINS", "http://localhost:3000,http://localhost:5173"
    ).split(",")
    if o.strip()
]
CORS(app, origins=_cors_origins, supports_credentials=True)

# Configuration
POSTGRES_URL = os.getenv("POSTGRES_URL")
if not POSTGRES_URL:
    raise ValueError("POSTGRES_URL environment variable is required")

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
logger.setLevel(getattr(logging, LOG_LEVEL))


# =============================================================================
# Database Connection
# =============================================================================
def get_db_connection():
    """Get PostgreSQL connection"""
    try:
        conn = psycopg2.connect(POSTGRES_URL, cursor_factory=RealDictCursor)
        return conn
    except Exception as e:
        logger.error(f"Database connection error: {e}")
        raise


# =============================================================================
# Helper Functions
# =============================================================================
def parse_datetime(value: str) -> datetime:
    """Parse ISO 8601 datetime string"""
    if isinstance(value, datetime):
        return value
    return isoparse(value)


def get_tenant_from_request() -> Optional[str]:
    """Extract tenant ID: must agree with JWT (g.tenant) when gateway sends X-Tenant-ID/Fiware-Service."""
    if getattr(g, "system_gateway_delegation", False):
        t = getattr(g, "tenant", None) or getattr(g, "tenant_id", None)
        if t and str(t).strip():
            return str(t).strip()
        return None

    jwt_tenant = getattr(g, "tenant", None) or getattr(g, "tenant_id", None)
    header_tenant = request.headers.get("X-Tenant-ID") or request.headers.get(
        "Fiware-Service"
    )
    if header_tenant:
        header_tenant = header_tenant.strip() or None
    g._tenant_mismatch = False
    if jwt_tenant and header_tenant and jwt_tenant != header_tenant:
        g._tenant_mismatch = True
        logger.warning("Tenant header does not match token tenant")
        return None
    return jwt_tenant or header_tenant


def _resolve_tenant_context() -> Union[str, Tuple[Any, int]]:
    """Return tenant_id or (jsonify body, status_code)."""
    tenant_id = get_tenant_from_request()
    if getattr(g, "_tenant_mismatch", False):
        return jsonify({"error": "Tenant header does not match token"}), 403
    if not tenant_id:
        return jsonify({"error": "Tenant ID required"}), 400
    return tenant_id


def format_time_bucket(aggregation: str) -> Optional[str]:
    """Convert aggregation type to TimescaleDB time_bucket interval"""
    mapping = {
        "none": None,  # No aggregation
        "hourly": "1 hour",
        "daily": "1 day",
        "weekly": "7 days",
        "monthly": "1 month",
    }
    return mapping.get(aggregation.lower(), "1 hour")


# Standard intervals for quantization (seconds, PostgreSQL interval string).
# Using standard intervals optimizes TimescaleDB query planner and cache.
STANDARD_INTERVALS: List[Tuple[int, str]] = [
    (1, "1 second"),
    (5, "5 seconds"),
    (10, "10 seconds"),
    (15, "15 seconds"),
    (30, "30 seconds"),
    (60, "1 minute"),
    (300, "5 minutes"),
    (900, "15 minutes"),
    (1800, "30 minutes"),
    (3600, "1 hour"),
    (7200, "2 hours"),
    (21600, "6 hours"),
    (43200, "12 hours"),
    (86400, "1 day"),
    (604800, "1 week"),
    (2592000, "1 month"),
]
STANDARD_INTERVAL_STRINGS = frozenset(pg for _, pg in STANDARD_INTERVALS)

# Device / weather-key sanity (parameter values, not SQL identifiers)
_SAFE_DEVICE_ID = re.compile(r"^[a-zA-Z0-9_:.\-]{1,256}$")
# Municipality INE-style or alphanumeric station keys (parameter binding only)
_SAFE_WEATHER_ENTITY_KEY = re.compile(r"^[a-zA-Z0-9_.\-]{1,64}$")
# ISO date for GDD season_start validation (CodeQL sanitizer boundary)
_SAFE_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _execute_align_query(
    conn,
    tenant_id: str,
    start_dt: datetime,
    end_dt: datetime,
    resolution: int,
    validated_series: List[Tuple[str, str]],
    bucket_interval_override: Optional[str] = None,
) -> pa.Table:
    """
    Run the same horizontal pivot SQL as Phase 2 (time_bucket_gapfill + locf + FILTER).
    Returns a pyarrow.Table: timestamp (float64) + value_0, value_1, ... (float64).
    Used by both /align (Arrow IPC) and /export (CSV/Parquet).
    If bucket_interval_override is set (e.g. "1 hour", "1 day"), use it; else derive from resolution.
    """
    n = len(validated_series)
    entity_ids = [eid for eid, _ in validated_series]
    if (
        bucket_interval_override
        and bucket_interval_override in STANDARD_INTERVAL_STRINGS
    ):
        bucket_interval = bucket_interval_override
    else:
        bucket_interval = calculate_dynamic_bucket(start_dt, end_dt, resolution)
    if bucket_interval not in STANDARD_INTERVAL_STRINGS:
        bucket_interval = "1 hour"
    patterns_by_entity = {
        eid: _resolve_weather_patterns(conn, tenant_id, eid, start_dt, end_dt)
        for eid in dict.fromkeys(entity_ids)
    }
    locf_parts = []
    params: List[Any] = [bucket_interval]
    for idx, (entity_id, attribute) in enumerate(validated_series):
        if attribute not in VALID_ATTRIBUTES:
            raise ValueError(f"Invalid attribute: {attribute}")
        # SAFE: idx is an integer from enumerate(); attribute is whitelisted.
        locf_parts.append(
            f"locf(AVG({_weather_value_sql(attribute)}) FILTER (WHERE e.entity_id LIKE ANY(%s)))::float8 AS value_{idx}"
        )
        params.append(patterns_by_entity[entity_id])
    all_patterns = list(
        dict.fromkeys(p for pats in patterns_by_entity.values() for p in pats)
    )
    params.extend(_weather_row_params(tenant_id, start_dt, end_dt, all_patterns))
    params.append(bucket_interval)
    sql = f"""
        SELECT
            EXTRACT(EPOCH FROM time_bucket_gapfill(%s::interval, e.observed_at))::float8 AS timestamp,
            {", ".join(locf_parts)}
        FROM telemetry_events e
        WHERE {_WEATHER_ROW_FILTER}
        GROUP BY time_bucket_gapfill(%s::interval, e.observed_at)
        ORDER BY timestamp ASC
    """
    cursor = conn.cursor()
    try:
        try:
            cursor.execute(
                "SELECT set_config('app.current_tenant', %s, true)", (tenant_id,)
            )
        except Exception as e:
            logger.warning(
                f"Failed to set RLS tenant context for {tenant_id}: {e}. "
                "Row-level security may not be enforced for this query."
            )
        cursor.execute(sql, params)
        rows = cursor.fetchall()
    finally:
        cursor.close()
    if not rows:
        cols: Dict[str, pa.Array] = {"timestamp": pa.array([], type=pa.float64())}
        for idx in range(n):
            cols[f"value_{idx}"] = pa.array([], type=pa.float64())
        return pa.table(cols)
    timestamps = pa.array([r["timestamp"] for r in rows], type=pa.float64())
    cols = {"timestamp": timestamps}
    for idx in range(n):
        cols[f"value_{idx}"] = pa.array(
            [r[f"value_{idx}"] for r in rows], type=pa.float64()
        )
    return pa.table(cols)


# payload.measurements mixes numeric readings with text keys (sourceConfidence,
# municipalityCode). A bare ::double precision on text aborts the whole aligned
# query, so non-numeric values become NULL. Binds the measurement key twice.
_NUMERIC_TEXT_PATTERN = r"^\s*[-+]?([0-9]+([.][0-9]*)?|[.][0-9]+)([eE][-+]?[0-9]+)?\s*$"
_MEASUREMENT_AS_FLOAT_SQL = (
    "(CASE WHEN e.payload->'measurements'->>%s ~ '" + _NUMERIC_TEXT_PATTERN + "'"
    " THEN (e.payload->'measurements'->>%s)::double precision END)"
)

# --- Weather series read from telemetry_events (WeatherObserved rows) ---------
# Request keys are WeatherObserved entity ids (full URN, `parcel-<id>` or `<id>`;
# the closed-day series is only read when the key names it, `...-daily`: its daily
# totals must not be averaged with the live instantaneous rows) or a
# municipality INE code, which selects the WeatherObserved entities of the tenant
# whose nearest catalog municipality is that code (catalog geom is a Point).
# The patterns alone would read every row of the tenant in the compressed chunks, which are kept by
# (tenant_id, device_id): the filter also names the devices of the entities it looks for.
_MUNICIPALITY_KEY_RE = re.compile(r"^\d{4,6}$")
_WEATHER_LOCATION_LOOKBACK_DAYS = 30
_WEATHER_ROW_FILTER = (
    "e.tenant_id = %s AND e.entity_type = ANY(%s)"
    " AND e.observed_at >= %s AND e.observed_at < %s"
    " AND e.entity_id LIKE ANY(%s) AND e.device_id = ANY(%s)"
)


def _weather_value_sql(column: str) -> str:
    """Numeric SQL expression for a legacy weather column over telemetry_events alias `e`.

    The measurement key comes from a constant map keyed by a whitelisted column,
    never from request input, so it is safe to embed as a literal. Missing or
    non-numeric values are NULL (never defaulted to 0).
    """
    key = _WEATHER_COLUMN_TO_MEASUREMENT[_require_weather_column(column)]
    ref = f"e.payload->'measurements'->>'{key}'"
    return f"(CASE WHEN {ref} ~ '{_NUMERIC_TEXT_PATTERN}' THEN ({ref})::double precision END)"


def _like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _weather_device_ids(patterns: List[str]) -> List[str]:
    """device_id of the entities a weather pattern selects: the last segment of their id, as the
    telemetry worker stores it. Every pattern spells it whole, escaped for LIKE; here it is plain."""
    return sorted({re.sub(r"\\(.)", r"\1", p.rsplit(":", 1)[-1]) for p in patterns})


def _weather_entity_patterns(
    cursor, tenant_id: str, key: str, start_dt: datetime, end_dt: datetime
) -> List[str]:
    """LIKE patterns over telemetry_events.entity_id selecting the rows for a weather key."""
    key = (key or "").strip()
    if _MUNICIPALITY_KEY_RE.match(key):
        cursor.execute(
            """
            SELECT ent.entity_id
            FROM (
                SELECT DISTINCT ON (x.entity_id) x.entity_id,
                       (x.payload#>>'{raw,location,value,coordinates,0}')::double precision AS lon,
                       (x.payload#>>'{raw,location,value,coordinates,1}')::double precision AS lat
                FROM telemetry_events x
                WHERE x.tenant_id = %s AND x.entity_type = ANY(%s)
                  AND x.observed_at >= %s AND x.observed_at < %s
                  AND x.payload#>>'{raw,location,value,coordinates,1}' IS NOT NULL
                  AND x.entity_id NOT LIKE '%%-daily'
                ORDER BY x.entity_id, x.observed_at DESC
            ) ent
            JOIN LATERAL (
                SELECT m.ine_code FROM catalog_municipalities m
                WHERE m.geom IS NOT NULL
                ORDER BY m.geom <-> ST_SetSRID(ST_MakePoint(ent.lon, ent.lat), 4326)
                LIMIT 1
            ) nm ON TRUE
            WHERE nm.ine_code = %s
            """,
            (tenant_id, list(WEATHER_OBSERVED_ENTITY_TYPES), start_dt, end_dt, key),
        )
        return [_like_escape(str(r["entity_id"])) for r in cursor.fetchall()]
    k = _like_escape(key)
    return [k, f"%:{k}", f"%:parcel-{k}"]


def _weather_row_params(
    tenant_id: str, start_dt: datetime, end_dt: datetime, patterns: List[str]
) -> List[Any]:
    return [
        tenant_id,
        list(WEATHER_OBSERVED_ENTITY_TYPES),
        start_dt,
        end_dt,
        patterns,
        _weather_device_ids(patterns),
    ]


def _resolve_weather_patterns(
    conn, tenant_id: str, key: str, start_dt: datetime, end_dt: datetime
) -> List[str]:
    cur = conn.cursor()
    try:
        return _weather_entity_patterns(cur, tenant_id, key, start_dt, end_dt)
    finally:
        cur.close()


def _execute_telemetry_align_query(
    conn,
    tenant_id: str,
    start_dt: datetime,
    end_dt: datetime,
    resolution: int,
    validated_series: List[Tuple[str, str]],
    bucket_interval_override: Optional[str] = None,
) -> pa.Table:
    """
    Align multiple IoT series on telemetry_events using direct JSONB key reads
    (payload.measurements->>key). Each row contributes at most one value per series per bucket.

    Arrow: Float64 epoch seconds on timestamp column.
    """
    n = len(validated_series)
    if (
        bucket_interval_override
        and bucket_interval_override in STANDARD_INTERVAL_STRINGS
    ):
        bucket_interval = bucket_interval_override
    else:
        bucket_interval = calculate_dynamic_bucket(start_dt, end_dt, resolution)
    if bucket_interval not in STANDARD_INTERVAL_STRINGS:
        bucket_interval = "1 hour"

    flat_meas = _MEASUREMENT_AS_FLOAT_SQL

    locf_parts: List[str] = []
    params: List[Any] = [bucket_interval]
    for idx, (device_id, meas_type) in enumerate(validated_series):
        # SAFE: idx is an integer from enumerate(), immune to SQLi.
        locf_parts.append(
            f"""locf(avg(
    (CASE WHEN e.device_id = %s THEN {flat_meas} END)
  ))::float8 AS value_{idx}"""
        )
        params.extend([device_id, meas_type, meas_type])

    unique_devices = list(dict.fromkeys(d for d, _ in validated_series))
    params.extend([tenant_id, start_dt, end_dt, unique_devices, bucket_interval])

    sql = f"""
        SELECT
            EXTRACT(EPOCH FROM time_bucket_gapfill(%s::interval, e.observed_at))::float8 AS timestamp,
            {", ".join(locf_parts)}
        FROM telemetry_events e
        WHERE e.tenant_id = %s
          AND e.observed_at >= %s AND e.observed_at < %s
          AND e.device_id = ANY(%s)
        GROUP BY time_bucket_gapfill(%s::interval, e.observed_at)
        ORDER BY timestamp ASC
    """
    cursor = conn.cursor()
    try:
        try:
            cursor.execute(
                "SELECT set_config('app.current_tenant', %s, true)", (tenant_id,)
            )
        except Exception as e:
            logger.warning(
                f"Failed to set RLS tenant context for {tenant_id}: {e}. "
                "Row-level security may not be enforced for this query."
            )
        cursor.execute(sql, params)
        rows = cursor.fetchall()
    finally:
        cursor.close()
    if not rows:
        cols: Dict[str, pa.Array] = {"timestamp": pa.array([], type=pa.float64())}
        for idx in range(n):
            cols[f"value_{idx}"] = pa.array([], type=pa.float64())
        return pa.table(cols)
    timestamps = pa.array([r["timestamp"] for r in rows], type=pa.float64())
    cols: Dict[str, pa.Array] = {"timestamp": timestamps}
    for idx in range(n):
        cols[f"value_{idx}"] = pa.array(
            [r[f"value_{idx}"] for r in rows], type=pa.float64()
        )
    return pa.table(cols)


def _execute_v2_align_unified_sql(
    conn,
    tenant_id: str,
    start_dt: datetime,
    end_dt: datetime,
    resolution: int,
    ordered_specs: List[Dict[str, Any]],
    bucket_interval_override: Optional[str] = None,
    daily_local: bool = USE_TENANT_LOCAL_DAILY,
    fill_previous: bool = True,
) -> pa.Table:
    """
    Single SQL for POST /v2/query: dynamic CTEs per series, then chained
    FULL OUTER JOIN … USING (bucket); `EXTRACT(EPOCH FROM bucket)::float8` for Arrow/uPlot.

    ordered_specs:
      - weather: {"kind":"weather","key":<station_or_municipality>,"attr":<weather_column>}
      - telemetry: {"kind":"telemetry","candidates":[...], "attr":<measurement_key>}
      Either may carry "agg": "avg" (default), "min" or "max".
    fill_previous: an empty bucket repeats the value before it; otherwise it is NULL.
    Steps of a day, a week or a month are calendar steps (_execute_v2_calendar_query), on the
    tenant's clock when daily_local.
    Weather attr must be in VALID_ATTRIBUTES (identifier-safe). Telemetry attr is a well-formed measurement key.

    Output timestamp: Float64 epoch seconds for Arrow / uPlot.
    """
    n = len(ordered_specs)
    if n == 0:
        raise ValueError("no series")

    if (
        bucket_interval_override
        and bucket_interval_override in STANDARD_INTERVAL_STRINGS
    ):
        bucket_interval = bucket_interval_override
    else:
        bucket_interval = calculate_dynamic_bucket(start_dt, end_dt, resolution)
    if bucket_interval not in STANDARD_INTERVAL_STRINGS:
        bucket_interval = "1 hour"

    if any(spec.get("agg", "avg") != "avg" for spec in ordered_specs):
        if end_dt - start_dt > _MAX_EXTREMES_RANGE:
            raise ValueError(
                f"min and max reach {_MAX_EXTREMES_RANGE.days} days at most"
            )
        if bucket_interval in _CALENDAR_STEPS:
            raise ValueError("min and max need steps shorter than a day")

    if bucket_interval in _CALENDAR_STEPS:
        return _execute_v2_calendar_query(
            conn,
            tenant_id,
            start_dt,
            end_dt,
            ordered_specs,
            bucket_interval,
            tz=_v2_tenant_timezone(conn, tenant_id) if daily_local else "UTC",
            fill_previous=fill_previous,
        )

    cte_sql_parts: List[str] = []
    params: List[Any] = []

    def bucket_value(aggregate: str) -> str:
        return (f"locf({aggregate})" if fill_previous else aggregate) + "::float8"

    def telemetry_cagg_source(interval: str) -> Optional[Tuple[str, str]]:
        # Mapping is intentionally explicit to avoid accidental heavy scans.
        if interval in {"10 minutes", "15 minutes", "30 minutes"}:
            return ("telemetry_10m", "bucket")
        if interval in {"1 hour", "2 hours", "6 hours", "12 hours"}:
            return ("telemetry_1h", "bucket")
        return None

    for i, spec in enumerate(ordered_specs):
        kind = spec.get("kind")
        attr = str(spec.get("attr") or "").strip()
        agg = spec.get("agg") or "avg"
        agg_sql = _SERIES_AGGREGATES[agg]
        # SAFE: i is an integer from enumerate() and agg_sql a constant, immune to SQLi.
        if kind == "weather":
            key = str(spec.get("key") or "").strip()
            if attr not in VALID_ATTRIBUTES:
                raise ValueError(f"Invalid weather attribute: {attr}")
            patterns = _resolve_weather_patterns(conn, tenant_id, key, start_dt, end_dt)
            cte_sql_parts.append(
                f"""series_{i} AS (
  SELECT time_bucket_gapfill(%s::interval, e.observed_at) AS bucket,
         {bucket_value(f"{agg_sql}({_weather_value_sql(attr)})")} AS value_{i}
  FROM telemetry_events e
  WHERE {_WEATHER_ROW_FILTER}
  GROUP BY time_bucket_gapfill(%s::interval, e.observed_at)
)"""
            )
            params.extend(
                [
                    bucket_interval,
                    *_weather_row_params(tenant_id, start_dt, end_dt, patterns),
                    bucket_interval,
                ]
            )
        elif kind == "telemetry":
            candidates = [
                str(c).strip() for c in (spec.get("candidates") or []) if str(c).strip()
            ]
            if not candidates:
                raise ValueError("Invalid telemetry series: no candidates")
            cagg_source = (
                telemetry_cagg_source(bucket_interval)
                if TIMESERIES_STATS_ENGINE == "v2"
                else None
            )
            if cagg_source:
                table_name, bucket_col = cagg_source
                w0, w1 = start_dt, end_dt
                value_sql = "AVG(average(stats_summary))"
                if agg != "avg":
                    # The summaries only approximate the extremes. Same rows as the
                    # mean's: whole summary steps that begin inside the range.
                    step = 600 if table_name == "telemetry_10m" else 3600
                    w0, w1 = _ceil_time(start_dt, step), _ceil_time(end_dt, step)
                    table_name, bucket_col = "telemetry_measurements", "observed_at"
                    value_sql = f"{agg_sql}(value)"
                cte_sql_parts.append(
                    f"""series_{i} AS (
  SELECT time_bucket_gapfill(%s::interval, {bucket_col}) AS bucket,
         {bucket_value(value_sql)} AS value_{i}
  FROM {table_name}
  WHERE tenant_id = %s
    AND {bucket_col} >= %s AND {bucket_col} < %s
    AND attribute_name = %s
    AND entity_id = ANY(%s)
  GROUP BY time_bucket_gapfill(%s::interval, {bucket_col})
)"""
                )
                params.extend(
                    [
                        bucket_interval,
                        tenant_id,
                        w0,
                        w1,
                        attr,
                        _measurement_entity_ids(tenant_id, candidates, attr),
                        bucket_interval,
                    ]
                )
            else:
                cte_sql_parts.append(
                    f"""series_{i} AS (
  SELECT time_bucket_gapfill(%s::interval, e.observed_at) AS bucket,
         {bucket_value(f"{agg_sql}({_MEASUREMENT_AS_FLOAT_SQL})")} AS value_{i}
  FROM telemetry_events e
  WHERE e.tenant_id = %s AND e.observed_at >= %s AND e.observed_at < %s
    AND (e.entity_id = ANY(%s) OR e.device_id = ANY(%s))
  GROUP BY time_bucket_gapfill(%s::interval, e.observed_at)
)"""
                )
                params.extend(
                    [
                        bucket_interval,
                        attr,
                        attr,
                        tenant_id,
                        start_dt,
                        end_dt,
                        candidates,
                        candidates,
                        bucket_interval,
                    ]
                )
        else:
            raise ValueError(f"Unknown series kind: {kind}")

    select_vals = ", ".join(f"s{i}.value_{i}" for i in range(n))

    if n == 1:
        from_sql = "series_0 s0"
    else:
        join_lines = [
            f"FULL OUTER JOIN series_{i} s{i} USING (bucket)" for i in range(1, n)
        ]
        from_sql = "series_0 s0\n" + "\n".join(join_lines)

    sql = f"""
WITH {", ".join(cte_sql_parts)}
SELECT
  EXTRACT(EPOCH FROM bucket)::float8 AS timestamp,
  {select_vals}
FROM {from_sql}
ORDER BY timestamp ASC
"""

    cursor = conn.cursor()
    try:
        try:
            cursor.execute(
                "SELECT set_config('app.current_tenant', %s, true)", (tenant_id,)
            )
        except Exception as e:
            logger.warning(
                f"Failed to set RLS tenant context for {tenant_id}: {e}. "
                "Row-level security may not be enforced for this query."
            )
        cursor.execute(sql, params)
        rows = cursor.fetchall()
    finally:
        cursor.close()

    if not rows:
        cols: Dict[str, pa.Array] = {"timestamp": pa.array([], type=pa.float64())}
        for idx in range(n):
            cols[f"value_{idx}"] = pa.array([], type=pa.float64())
        return pa.table(cols)

    ts_col = pa.array([r["timestamp"] for r in rows], type=pa.float64())
    cols_out: Dict[str, pa.Array] = {"timestamp": ts_col}
    for idx in range(n):
        cols_out[f"value_{idx}"] = pa.array(
            [r[f"value_{idx}"] for r in rows], type=pa.float64()
        )
    return pa.table(cols_out)


# Steps that follow a calendar, and their date_trunc field (weeks start on Monday).
_CALENDAR_STEPS: Dict[str, str] = {"1 day": "day", "1 week": "week", "1 month": "month"}


def _execute_v2_calendar_query(
    conn,
    tenant_id: str,
    start_dt: datetime,
    end_dt: datetime,
    ordered_specs: List[Dict[str, Any]],
    step: str,
    *,
    tz: str,
    fill_previous: bool,
) -> pa.Table:
    """Means of POST /v2/query per calendar day, week or month of the clock `tz`.

    Every series is grouped by its local wall time and laid on one grid of local steps, so a day of
    23 or 25 hours is one step and the series of a query meet on the same labels (the instant each
    step begins). Telemetry comes from the hourly summaries, every reading with the same weight, in
    ONE read for all the series: planning a read of the real-time aggregate visits every chunk below
    it, and costs more than the read. The summaries hold whole UTC hours: on a clock that is not a
    whole number of hours from UTC a step takes the hours that begin inside it, which is logged.
    """
    field = _CALENDAR_STEPS[step]
    local = "date_trunc(%s, {} AT TIME ZONE %s)"
    parts: List[str] = []
    params: List[Any] = []
    wanted: List[Tuple[int, str, str]] = []     # (series, entity id, attribute) in the summaries
    patterns: Dict[str, List[str]] = {}         # of each weather key: a municipality's is a slow lookup

    cursor = conn.cursor()
    try:
        _v2_start_statement(cursor, tenant_id, _V2_STATEMENT_TIMEOUT_MS)
        for i, spec in enumerate(ordered_specs):
            kind = spec.get("kind")
            attr = str(spec.get("attr") or "").strip()
            # SAFE: i is an integer from enumerate(), immune to SQLi.
            if kind == "weather":
                if attr not in VALID_ATTRIBUTES:
                    raise ValueError(f"Invalid weather attribute: {attr}")
                key = str(spec.get("key") or "").strip()
                if key not in patterns:
                    patterns[key] = _resolve_weather_patterns(conn, tenant_id, key, start_dt, end_dt)
                parts.append(
                    f"""SELECT {i} AS series, {local.format("e.observed_at")} AS b,
       AVG({_weather_value_sql(attr)}) AS value
FROM telemetry_events e
WHERE {_WEATHER_ROW_FILTER}
GROUP BY 2"""
                )
                params += [field, tz, *_weather_row_params(tenant_id, start_dt, end_dt, patterns[key])]
            elif kind == "telemetry":
                candidates = [str(c).strip() for c in (spec.get("candidates") or []) if str(c).strip()]
                if not candidates:
                    raise ValueError("Invalid telemetry series: no candidates")
                if TIMESERIES_STATS_ENGINE == "v2":
                    ids = dict.fromkeys(_measurement_entity_ids(tenant_id, candidates, attr))
                    wanted += [(i, entity_id, attr) for entity_id in ids]
                    continue
                parts.append(
                    f"""SELECT {i} AS series, {local.format("e.observed_at")} AS b,
       AVG({_MEASUREMENT_AS_FLOAT_SQL}) AS value
FROM telemetry_events e
WHERE e.tenant_id = %s AND e.observed_at >= %s AND e.observed_at < %s
  AND (e.entity_id = ANY(%s) OR e.device_id = ANY(%s))
GROUP BY 2"""
                )
                params += [field, tz, attr, attr, tenant_id, start_dt, end_dt, candidates, candidates]
            else:
                raise ValueError(f"Unknown series kind: {kind}")
        if wanted:
            series, ids, attrs = (list(column) for column in zip(*wanted))
            parts.append(
                f"""SELECT w.series, h.b, average(rollup(h.summary)) AS value
FROM (
  SELECT {local.format("bucket")} AS b, entity_id, attribute_name, rollup(stats_summary) AS summary
  FROM telemetry_1h
  WHERE tenant_id = %s AND bucket >= %s AND bucket < %s
    AND entity_id = ANY(%s) AND attribute_name = ANY(%s)
  GROUP BY 1, 2, 3
) h
JOIN unnest(%s::int[], %s::text[], %s::text[]) AS w(series, entity_id, attribute_name)
  USING (entity_id, attribute_name)
GROUP BY 1, 2"""
            )
            params += [field, tz, tenant_id, start_dt, end_dt, sorted(set(ids)), sorted(set(attrs)),
                       series, ids, attrs]
        cursor.execute(
            f"""
WITH grid AS (
  SELECT generate_series({local.format("%s::timestamptz")},
                         (%s::timestamptz - interval '1 microsecond') AT TIME ZONE %s,
                         %s::interval) AS b
), series_values AS (
{" UNION ALL ".join(parts)}
)
SELECT EXTRACT(EPOCH FROM g.b AT TIME ZONE %s)::float8 AS timestamp, v.series, v.value::float8 AS value
FROM grid g LEFT JOIN series_values v USING (b)
ORDER BY g.b
""",
            [field, start_dt, tz, end_dt, tz, step, *params, tz],
        )
        rows = cursor.fetchall()
    finally:
        cursor.close()

    labels = list(dict.fromkeys(row["timestamp"] for row in rows))
    if wanted and any(label % 3600 for label in labels):
        logger.warning(
            "v2_daily_zone_not_whole_hour",
            extra={"tenant_id": tenant_id, "timezone": tz, "step": step},
        )
    read = {(row["series"], row["timestamp"]): row["value"] for row in rows}
    columns: Dict[str, pa.Array] = {"timestamp": pa.array(labels, type=pa.float64())}
    for i in range(len(ordered_specs)):
        values = [read.get((i, label)) for label in labels]
        if fill_previous:
            for n in range(1, len(values)):
                if values[n] is None:
                    values[n] = values[n - 1]
        columns[f"value_{i}"] = pa.array(values, type=pa.float64())
    return pa.table(columns)


def calculate_dynamic_bucket(
    start_time: datetime, end_time: datetime, resolution: int
) -> str:
    """
    Compute the time_bucket interval so that the number of points does not exceed
    resolution, using only standard PostgreSQL intervals (quantization).
    """
    delta_seconds = (end_time - start_time).total_seconds()
    if delta_seconds <= 0 or resolution <= 0:
        return "1 second"
    raw_bucket_sec = delta_seconds / resolution
    for sec, pg_interval in STANDARD_INTERVALS:
        if raw_bucket_sec <= sec:
            return pg_interval
    return "1 month"


# =============================================================================
# API Endpoints
# =============================================================================
@app.route("/health", methods=["GET"])
def health():
    """Health check endpoint"""
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT 1")
            cursor.close()
        return jsonify({"status": "healthy"}), 200
    except Exception as e:
        logger.error(f"Health check failed: {e}", exc_info=True)
        return internal_error(e, "timeseries_health", user_message="Service unhealthy")


@app.route("/api/timeseries/entities", methods=["GET"])
@require_auth
def list_timeseries_entities():
    """
    List entity IDs that have timeseries data (WeatherObserved entities and municipality codes).
    Used by DataHub and other clients to show which "entities" can be queried for temp_avg, humidity_avg, etc.
    Returns: { "entities": [ { "id": "<entity id or municipality_code>", "name": "<label>", "attributes": [...] } ] }
    """
    ctx = _resolve_tenant_context()
    if isinstance(ctx, tuple):
        return ctx
    tenant_id = ctx
    attributes_list = sorted(VALID_ATTRIBUTES)
    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    "SELECT set_config('app.current_tenant', %s, true)", (tenant_id,)
                )
            except Exception as e:
                logger.warning(
                    f"Failed to set RLS tenant context: {e}. "
                    "Row-level security may not be enforced for this query."
                )
            list_since = datetime.utcnow() - timedelta(
                days=_WEATHER_LOCATION_LOOKBACK_DAYS
            )
            types = list(WEATHER_OBSERVED_ENTITY_TYPES)
            cursor.execute(
                """
                SELECT DISTINCT e.entity_id AS id FROM telemetry_events e
                WHERE e.tenant_id = %s AND e.entity_type = ANY(%s)
                  AND e.observed_at >= %s AND e.entity_id NOT LIKE '%%-daily'
                ORDER BY id
            """,
                (tenant_id, types, list_since),
            )
            ids = [r["id"] for r in cursor.fetchall()]
            cursor.execute(
                """
                SELECT DISTINCT nm.ine_code AS id
                FROM (
                    SELECT DISTINCT ON (x.entity_id)
                           (x.payload#>>'{raw,location,value,coordinates,0}')::double precision AS lon,
                           (x.payload#>>'{raw,location,value,coordinates,1}')::double precision AS lat
                    FROM telemetry_events x
                    WHERE x.tenant_id = %s AND x.entity_type = ANY(%s)
                      AND x.observed_at >= %s
                      AND x.payload#>>'{raw,location,value,coordinates,1}' IS NOT NULL
                    ORDER BY x.entity_id, x.observed_at DESC
                ) ent
                JOIN LATERAL (
                    SELECT m.ine_code FROM catalog_municipalities m
                    WHERE m.geom IS NOT NULL
                    ORDER BY m.geom <-> ST_SetSRID(ST_MakePoint(ent.lon, ent.lat), 4326)
                    LIMIT 1
                ) nm ON TRUE
                ORDER BY id
            """,
                (tenant_id, types, list_since),
            )
            ids.extend(r["id"] for r in cursor.fetchall())
            cursor.close()
        entities = [
            {
                "id": str(eid),
                "name": str(eid),
                "attributes": attributes_list,
                "source": "timescale",
            }
            for eid in ids
        ]
        return jsonify({"entities": entities})
    except Exception as e:
        logger.error(f"Error listing timeseries entities: {e}", exc_info=True)
        return internal_error(e, "timeseries")


@app.route("/api/timeseries/entities/<entity_id>/data", methods=["GET"])
@require_auth
def get_entity_timeseries(entity_id: str):
    """
    Get historical timeseries data for an entity.

    Query params:
        - start_time: ISO 8601 datetime (required)
        - end_time: ISO 8601 datetime (default: now)
        - aggregation: 'none' | 'hourly' | 'daily' | 'weekly' | 'monthly' (ignored when resolution is set)
        - resolution: target number of points; bucket is quantized to a standard interval (optional)
        - attribute: attribute name (required when format=arrow)
        - limit: max number of points (default: 1000)
        - format: 'json' | 'arrow' (default: json). When 'arrow', returns Apache Arrow IPC stream (timestamp float64 epoch sec, value float64).
    """
    ctx = _resolve_tenant_context()
    if isinstance(ctx, tuple):
        return ctx
    tenant_id = ctx

    try:
        start_time = request.args.get("start_time")
        end_time = request.args.get("end_time")
        aggregation = request.args.get("aggregation", "none")
        resolution_param = request.args.get("resolution", type=int)
        attribute = request.args.get("attribute")
        limit = int(request.args.get("limit", 1000))
        fmt = (
            (request.args.get("format") or request.headers.get("Accept", ""))
            .split(",")[0]
            .strip()
            .lower()
        )
        if "arrow" in fmt or request.args.get("format") == "arrow":
            fmt = "arrow"
        else:
            fmt = "json"

        if not start_time:
            return jsonify({"error": "start_time parameter is required"}), 400
        if attribute and attribute not in VALID_ATTRIBUTES:
            return jsonify({"error": f"Invalid attribute: {attribute}"}), 400
        if fmt == "arrow":
            if not HAS_PYARROW:
                return jsonify(
                    {"error": "Arrow format not available (pyarrow not installed)"}
                ), 503
            if not attribute:
                return jsonify(
                    {"error": "attribute is required when format=arrow"}
                ), 400

        start_dt = parse_datetime(start_time)
        end_dt = parse_datetime(end_time) if end_time else datetime.utcnow()
        if start_dt >= end_dt:
            return jsonify({"error": "start_time must be before end_time"}), 400

        # When resolution is set, use quantized standard bucket; otherwise use aggregation
        if resolution_param is not None and resolution_param > 0:
            bucket_interval = calculate_dynamic_bucket(
                start_dt, end_dt, min(resolution_param, limit)
            )
            if bucket_interval not in STANDARD_INTERVAL_STRINGS:
                bucket_interval = "1 hour"
            time_bucket = bucket_interval
        else:
            time_bucket = format_time_bucket(aggregation)

        with get_db_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    "SELECT set_config('app.current_tenant', %s, true)", (tenant_id,)
                )
            except Exception as e:
                logger.warning(
                    f"Failed to set RLS tenant context: {e}. "
                    "Row-level security may not be enforced for this query."
                )

            if fmt == "arrow" and time_bucket:
                # Arrow path: single attribute, epoch float8 + value float8 (parameterised bucket)
                col = _require_weather_column(attribute)
                patterns = _weather_entity_patterns(
                    cursor, tenant_id, entity_id, start_dt, end_dt
                )
                query_arrow = f"""
                    SELECT
                        EXTRACT(EPOCH FROM time_bucket(%s::interval, e.observed_at))::float8 AS timestamp,
                        AVG({_weather_value_sql(col)})::float8 AS value
                    FROM telemetry_events e
                    WHERE {_WEATHER_ROW_FILTER}
                    GROUP BY time_bucket(%s::interval, e.observed_at)
                    ORDER BY timestamp ASC
                """
                cursor.execute(
                    query_arrow,
                    (
                        time_bucket,
                        *_weather_row_params(tenant_id, start_dt, end_dt, patterns),
                        time_bucket,
                    ),
                )
                rows = cursor.fetchall()
                cursor.close()
                timestamps = pa.array([r["timestamp"] for r in rows], type=pa.float64())
                values = pa.array([r["value"] for r in rows], type=pa.float64())
                table = pa.table({"timestamp": timestamps, "value": values})
                sink = pa.BufferOutputStream()
                with pa.ipc.new_stream(sink, table.schema) as writer:
                    writer.write_table(table)
                body = sink.getvalue().to_pybytes()
                return Response(
                    body,
                    status=200,
                    mimetype=ARROW_STREAM_TYPE,
                    headers={"Content-Length": str(len(body))},
                )
            elif fmt == "arrow":
                return jsonify(
                    {"error": "format=arrow requires aggregation or resolution"}
                ), 400

            # JSON path
            patterns = _weather_entity_patterns(
                cursor, tenant_id, entity_id, start_dt, end_dt
            )
            row_params = _weather_row_params(tenant_id, start_dt, end_dt, patterns)
            if time_bucket:
                query = f"""
                    SELECT
                        time_bucket(%s::interval, e.observed_at) AS timestamp,
                        AVG({_weather_value_sql("temp_avg")}) AS temp_avg,
                        MIN({_weather_value_sql("temp_min")}) AS temp_min,
                        MAX({_weather_value_sql("temp_max")}) AS temp_max,
                        AVG({_weather_value_sql("humidity_avg")}) AS humidity_avg,
                        AVG({_weather_value_sql("precip_mm")}) AS precip_mm,
                        AVG({_weather_value_sql("solar_rad_w_m2")}) AS solar_rad_w_m2,
                        AVG({_weather_value_sql("eto_mm")}) AS eto_mm,
                        AVG({_weather_value_sql("soil_moisture_0_10cm")}) AS soil_moisture_0_10cm,
                        AVG({_weather_value_sql("wind_speed_ms")}) AS wind_speed_ms,
                        AVG({_weather_value_sql("pressure_hpa")}) AS pressure_hpa
                    FROM telemetry_events e
                    WHERE {_WEATHER_ROW_FILTER}
                    GROUP BY time_bucket(%s::interval, e.observed_at)
                    ORDER BY timestamp ASC
                    LIMIT %s
                """
                cursor.execute(query, (time_bucket, *row_params, time_bucket, limit))
            else:
                query = f"""
                    SELECT
                        e.observed_at AS timestamp,
                        {_weather_value_sql("temp_avg")} AS temp_avg,
                        {_weather_value_sql("temp_min")} AS temp_min,
                        {_weather_value_sql("temp_max")} AS temp_max,
                        {_weather_value_sql("humidity_avg")} AS humidity_avg,
                        {_weather_value_sql("precip_mm")} AS precip_mm,
                        {_weather_value_sql("solar_rad_w_m2")} AS solar_rad_w_m2,
                        {_weather_value_sql("eto_mm")} AS eto_mm,
                        {_weather_value_sql("soil_moisture_0_10cm")} AS soil_moisture_0_10cm,
                        {_weather_value_sql("wind_speed_ms")} AS wind_speed_ms,
                        {_weather_value_sql("pressure_hpa")} AS pressure_hpa
                    FROM telemetry_events e
                    WHERE {_WEATHER_ROW_FILTER}
                    ORDER BY e.observed_at ASC
                    LIMIT %s
                """
                cursor.execute(query, (*row_params, limit))

            rows = cursor.fetchall()
            cursor.close()
            data = []
            for row in rows:
                point = {
                    "timestamp": row["timestamp"].isoformat()
                    if row["timestamp"]
                    else None,
                }
                for attr in VALID_ATTRIBUTES:
                    if (not attribute or attribute == attr) and row.get(
                        attr
                    ) is not None:
                        point[attr] = float(row[attr])
                if len(point) > 1:
                    data.append(point)
            return jsonify(
                {
                    "entity_id": entity_id,
                    "start_time": start_dt.isoformat(),
                    "end_time": end_dt.isoformat(),
                    "aggregation": aggregation,
                    "count": len(data),
                    "data": data,
                }
            ), 200

    except Exception as e:
        logger.error(f"Error querying timeseries: {e}", exc_info=True)
        return internal_error(e, "timeseries")


# ---------------------------------------------------------------------------
# Query timeseries by entity type + parcel ID (CropHealthAssessment, etc.)
# ---------------------------------------------------------------------------
# Longest range whose days are listed one by one; a longer one is read without the device filter.
ASSESSMENT_MAX_LISTED_DAYS = 3660


def _assessment_devices(parcel_id: str, start: datetime, end: datetime) -> Optional[List[str]]:
    """Every device_id a parcel's CropHealthAssessment rows can carry in a range, or None when too long.

    The telemetry worker stores the last segment of the entity id: `<parcel>-<YYYYMMDD>` (UTC day of
    the assessment), and `aggregated` for the roll-up of a parent parcel, which every parent shares.
    The day comes from `assessedAt` and the row's time from its notification, hence one day of margin.
    `telemetry_events` is compressed by (tenant_id, device_id): naming them skips the other devices.
    """
    first, last = (
        (d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)).date()
        for d in (start, end)
    )
    days = (last - first).days + 1
    if days > ASSESSMENT_MAX_LISTED_DAYS:
        return None
    short = parcel_id.rsplit(":", 1)[-1]
    return [f"{short}-{first + timedelta(days=i):%Y%m%d}" for i in range(-1, days + 1)] + ["aggregated"]


@app.route("/api/timeseries/type/<entity_type>/parcel/<parcel_id>/data", methods=["GET"])
@require_auth
def get_timeseries_by_type_and_parcel(entity_type: str, parcel_id: str):
    """Return time-series data for all entities of a given type belonging to a parcel.

    Useful for endpoints that need historical assessment/computation data
    grouped by parcel (e.g., CropHealthAssessment history, RiskAssessment
    correlation). Replaces direct asyncpg reads banned by platform policy.

    Query params:
        - from: ISO datetime (optional, defaults to 30 days ago)
        - to:   ISO datetime (optional, defaults to now)
        - attrs: comma-separated attribute names (optional, all if omitted)
        - limit: max rows (default 1000)

    Returns standard timeseries format: {entity_type, parcel_id, count, data: [...]}
    """
    ctx = _resolve_tenant_context()
    if isinstance(ctx, tuple):
        return ctx
    tenant_id = ctx

    from_str = request.args.get("from")
    to_str = request.args.get("to")
    attrs_str = request.args.get("attrs")
    limit = request.args.get("limit", 1000, type=int)

    now = datetime.utcnow()
    default_from = now - timedelta(days=30)

    start_dt = parse_datetime(from_str) if from_str else default_from
    end_dt = parse_datetime(to_str) if to_str else now

    if not start_dt or not end_dt:
        return jsonify({"error": "Invalid from/to date format"}), 400

    attr_filter: List[str] = []
    if attrs_str:
        attr_filter = [a.strip() for a in attrs_str.split(",") if a.strip()]

    # Build LIKE pattern: entity_id contains the parcel_id fragment
    # Entity IDs follow pattern: urn:ngsi-ld:<Type>:<parcel>-<date>
    parcel_like = f"%{parcel_id}%"
    devices = (
        _assessment_devices(parcel_id, start_dt, end_dt)
        if entity_type == "CropHealthAssessment"
        else None
    )
    device_filter = "" if devices is None else "\n                  AND device_id = ANY(%s)"

    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    "SELECT set_config('app.current_tenant', %s, true)",
                    (tenant_id,),
                )
            except Exception:
                pass

            # telemetry_events stores entity payload as JSONB.
            # Filter by entity_type + entity_id LIKE parcel for all assessments
            # belonging to a given parcel.
            query = f"""
                SELECT
                    entity_id,
                    entity_type,
                    observed_at,
                    payload
                FROM telemetry_events
                WHERE tenant_id = %s
                  AND entity_type = %s
                  AND entity_id LIKE %s{device_filter}
                  AND observed_at >= %s
                  AND observed_at < %s
                ORDER BY observed_at DESC
                LIMIT %s
            """
            params: list = [tenant_id, entity_type, parcel_like]
            if devices is not None:
                params.append(devices)
            params += [start_dt, end_dt, limit]

            cursor.execute(query, params)
            rows = cursor.fetchall()
            cursor.close()

        data = []
        for row in rows:
            payload = row["payload"] or {}
            measurements = payload.get("measurements", {})
            point: dict = {
                "entity_id": row["entity_id"],
                "observed_at": row["observed_at"].isoformat()
                if hasattr(row["observed_at"], "isoformat")
                else str(row["observed_at"]),
            }
            if attr_filter:
                for attr in attr_filter:
                    if attr in measurements:
                        point[attr] = measurements[attr]
            else:
                point["measurements"] = measurements
            data.append(point)

        return (
            jsonify(
                {
                    "entity_type": entity_type,
                    "parcel_id": parcel_id,
                    "start_time": start_dt.isoformat(),
                    "end_time": end_dt.isoformat(),
                    "count": len(data),
                    "data": data,
                }
            ),
            200,
        )

    except Exception as e:
        logger.error(f"Error querying timeseries by type/parcel: {e}", exc_info=True)
        return internal_error(e, "timeseries")


# ---------------------------------------------------------------------------
# Query timeseries of the samples taken from one plant (AgriPlantSample, ...)
# ---------------------------------------------------------------------------
PLANT_SERIES_DEFAULT_DAYS = 3650  # samples are yearly: a 30-day window would hide them


def _plant_object(payload: dict):
    rel = ((payload or {}).get("raw") or {}).get("hasAgriPlant")
    return rel.get("object") if isinstance(rel, dict) else rel


def _plant_tissue(payload: dict):
    t = ((payload or {}).get("raw") or {}).get("plantTissue")
    return t.get("value") if isinstance(t, dict) else t


@app.route("/api/timeseries/type/<entity_type>/plant/<plant_id>/data", methods=["GET"])
@require_auth
def get_timeseries_by_type_and_plant(entity_type: str, plant_id: str):
    """Series of the entities of ``entity_type`` taken from exactly one plant.

    A sample of several plants (a composite) belongs to its zone or parcel, not to
    each plant, so it is excluded. When a sample was re-imported with corrected
    values, only the latest ingested row of each (entity, instant) is returned.
    ``tissue`` keeps only samples of that plant tissue (leaf, fruit...); each row
    carries its ``plantTissue``.
    """
    ctx = _resolve_tenant_context()
    if isinstance(ctx, tuple):
        return ctx
    tenant_id = ctx

    attrs_str = request.args.get("attrs")
    tissue = (request.args.get("tissue") or "").strip() or None
    limit = request.args.get("limit", 1000, type=int)
    now = datetime.utcnow()
    start_dt = parse_datetime(request.args["from"]) if request.args.get("from") else now - timedelta(days=PLANT_SERIES_DEFAULT_DAYS)
    end_dt = parse_datetime(request.args["to"]) if request.args.get("to") else now
    if not start_dt or not end_dt:
        return jsonify({"error": "Invalid from/to date format"}), 400
    attr_filter = [a.strip() for a in (attrs_str or "").split(",") if a.strip()]

    # Resolve the plant's samples in Orion first: telemetry_events is compressed and
    # segmented by (tenant_id, device_id), so filtering on device_id reads only these
    # samples' rows instead of decompressing all of the tenant's telemetry.
    try:
        sample_ids = plant_sample_ids(tenant_id, entity_type, plant_id)
    except InvalidQuery:
        return jsonify({"error": "Invalid entity type or plant id"}), 400
    except Exception as e:
        logger.error(f"Cannot resolve samples of plant {plant_id}: {e}")
        return jsonify({"error": "Plant samples unavailable"}), 502
    if not sample_ids:
        return jsonify({"entity_type": entity_type, "plant_id": plant_id, "count": 0, "data": []}), 200
    device_ids = [i.rsplit(":", 1)[-1] for i in sample_ids]

    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute("SELECT set_config('app.current_tenant', %s, true)", (tenant_id,))
            except Exception:
                pass
            cursor.execute(
                """
                SELECT entity_id, entity_type, observed_at, ingested_at, payload
                FROM telemetry_events
                WHERE tenant_id = %s
                  AND entity_type = %s
                  AND device_id = ANY(%s)
                  AND entity_id = ANY(%s)
                  AND payload->'raw'->'hasAgriPlant'->>'object' = %s
                  AND observed_at >= %s
                  AND observed_at < %s
                ORDER BY observed_at, ingested_at
                """,
                [tenant_id, entity_type, device_ids, sample_ids, plant_id, start_dt, end_dt],
            )
            rows = cursor.fetchall()
            cursor.close()

        latest: dict = {}
        for row in rows:
            if _plant_object(row["payload"]) != plant_id:
                continue
            if tissue and _plant_tissue(row["payload"]) != tissue:
                continue
            # rows come ordered by ingested_at: the last one of each key is the latest import
            latest[(row["entity_id"], row["observed_at"])] = row

        data = []
        for row in sorted(latest.values(), key=lambda r: r["observed_at"])[:limit]:
            measurements = (row["payload"] or {}).get("measurements", {})
            point: dict = {
                "entity_id": row["entity_id"],
                "plantTissue": _plant_tissue(row["payload"]),
                "observed_at": row["observed_at"].isoformat()
                if hasattr(row["observed_at"], "isoformat")
                else str(row["observed_at"]),
            }
            if attr_filter:
                for attr in attr_filter:
                    if attr in measurements:
                        point[attr] = measurements[attr]
            else:
                point["measurements"] = measurements
            data.append(point)

        return jsonify({"entity_type": entity_type, "plant_id": plant_id, "count": len(data), "data": data}), 200

    except Exception as e:
        logger.error(f"Error querying timeseries by type/plant: {e}", exc_info=True)
        return internal_error(e, "timeseries")


@app.route("/api/timeseries/align", methods=["POST"])
@require_auth
def post_timeseries_align():
    """
    Align multiple series on a single time grid (semi-open range [start_time, end_time)).
    Body: {"start_time": "...", "end_time": "...", "resolution": 1000, "series": [{"entity_id": "...", "attribute": "..."}, ...]}.
    Returns Arrow IPC: timestamp (Float64, epoch sec) + value_0, value_1, ... (Float64). LOCF applied to fill gaps.
    """
    ctx = _resolve_tenant_context()
    if isinstance(ctx, tuple):
        return ctx
    tenant_id = ctx
    if not HAS_PYARROW:
        return jsonify(
            {"error": "Arrow format not available (pyarrow not installed)"}
        ), 503

    try:
        body = request.get_json(force=True, silent=True) or {}
        start_time = body.get("start_time")
        end_time = body.get("end_time")
        resolution = int(body.get("resolution", 1000))
        series = body.get("series") or []

        if not start_time or not end_time:
            return jsonify({"error": "start_time and end_time are required"}), 400
        if not isinstance(series, list) or len(series) == 0:
            return jsonify(
                {"error": "series must be a non-empty array of {entity_id, attribute}"}
            ), 400

        start_dt = parse_datetime(start_time)
        end_dt = parse_datetime(end_time)
        if start_dt >= end_dt:
            return jsonify({"error": "start_time must be before end_time"}), 400

        resolution = max(100, min(resolution, 10000))

        validated_series: List[Tuple[str, str]] = []
        for i, item in enumerate(series):
            if not isinstance(item, dict):
                return jsonify(
                    {
                        "error": f"series[{i}] must be an object with entity_id and attribute"
                    }
                ), 400
            eid = item.get("entity_id")
            attr = item.get("attribute")
            if not eid or not attr:
                return jsonify(
                    {"error": f"series[{i}] must have entity_id and attribute"}
                ), 400
            if attr not in VALID_ATTRIBUTES:
                return jsonify(
                    {"error": f'Invalid attribute "{attr}" in series[{i}]'}
                ), 400
            validated_series.append((str(eid).strip(), attr))

        with get_db_connection() as conn:
            table = _execute_align_query(
                conn, tenant_id, start_dt, end_dt, resolution, validated_series
            )
            sink = pa.BufferOutputStream()
            with pa.ipc.new_stream(sink, table.schema) as writer:
                writer.write_table(table)
            body_bytes = sink.getvalue().to_pybytes()
            return Response(
                body_bytes,
                status=200,
                mimetype=ARROW_STREAM_TYPE,
                headers={"Content-Length": str(len(body_bytes))},
            )
    except (ValueError, TypeError) as e:
        logger.warning(f"Align request validation error: {e}")
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.error(f"Error in align: {e}", exc_info=True)
        return internal_error(e, "timeseries")


def _get_s3_client():
    """S3 client for MinIO (exports bucket). Requires S3_* env vars."""
    import boto3
    from botocore.config import Config

    endpoint = os.getenv("S3_ENDPOINT_URL", "http://minio-service:9000")
    key = os.getenv("S3_ACCESS_KEY")
    secret = os.getenv("S3_SECRET_KEY")
    if not key or not secret:
        return None
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=key,
        aws_secret_access_key=secret,
        config=Config(signature_version="s3v4"),
        region_name=os.getenv("S3_REGION", "us-east-1"),
    )


# Spool to disk above 25 MB to avoid OOM in the pod (Parquet export).
_PARQUET_SPOOL_MAX_SIZE = 25 * 1024 * 1024


def _upload_parquet_and_presign(table: pa.Table, tenant_id: str) -> Optional[str]:
    """
    Write table to MinIO under exports/<tenant_id>/<uuid>.parquet; return presigned GET URL or None.
    Uses SpooledTemporaryFile so data above 25 MB is spilled to disk instead of RAM.
    """
    client = _get_s3_client()
    if not client:
        return None
    bucket = os.getenv("S3_BUCKET", "nekazari-frontend")
    key = f"{EXPORT_BUCKET_PREFIX}{tenant_id}/{uuid.uuid4().hex}.parquet"
    try:
        with tempfile.SpooledTemporaryFile(
            max_size=_PARQUET_SPOOL_MAX_SIZE, mode="wb"
        ) as spool_tmp:
            pa_parquet.write_table(table, spool_tmp, compression="snappy")
            spool_tmp.seek(0)
            client.upload_fileobj(
                spool_tmp,
                bucket,
                key,
                ExtraArgs={"ContentType": "application/vnd.apache.parquet"},
            )
        url = client.generate_presigned_url(
            "get_object",
            Params={"Bucket": bucket, "Key": key},
            ExpiresIn=PRESIGNED_EXPIRY_SECONDS,
        )
        return url
    except Exception as e:
        logger.error(f"MinIO upload/presign failed: {e}", exc_info=True)
        return None


# Export aggregation: analytical granularity, not screen resolution. "raw" = finest (1 second).
EXPORT_AGGREGATION_MAP = {
    "raw": "1 second",
    "1 hour": "1 hour",
    "1 day": "1 day",
}


@app.route("/api/timeseries/export", methods=["POST"])
@require_auth
def post_timeseries_export():
    """
    Export aligned timeseries as CSV (streamed) or Parquet (MinIO + presigned URL).
    Body: start_time, end_time, series, format ('csv'|'parquet'), aggregation ('raw'|'1 hour'|'1 day').
    aggregation is analytical granularity (not screen resolution). Reuses Phase 2 SQL.
    """
    ctx = _resolve_tenant_context()
    if isinstance(ctx, tuple):
        return ctx
    tenant_id = ctx
    if not HAS_PYARROW or not pa_csv or not pa_parquet:
        return jsonify({"error": "Export requires pyarrow (csv + parquet)"}), 503

    try:
        body = request.get_json(force=True, silent=True) or {}
        start_time = body.get("start_time")
        end_time = body.get("end_time")
        series = body.get("series") or []
        fmt = (body.get("format") or "csv").strip().lower()
        aggregation = (body.get("aggregation") or "1 hour").strip().lower()
        if fmt not in ("csv", "parquet"):
            return jsonify({"error": "format must be csv or parquet"}), 400
        if aggregation not in EXPORT_AGGREGATION_MAP:
            return jsonify({"error": "aggregation must be raw, 1 hour, or 1 day"}), 400

        if not start_time or not end_time:
            return jsonify({"error": "start_time and end_time are required"}), 400
        if not isinstance(series, list) or len(series) == 0:
            return jsonify(
                {"error": "series must be a non-empty array of {entity_id, attribute}"}
            ), 400

        start_dt = parse_datetime(start_time)
        end_dt = parse_datetime(end_time)
        if start_dt >= end_dt:
            return jsonify({"error": "start_time must be before end_time"}), 400

        bucket_interval = EXPORT_AGGREGATION_MAP[aggregation]
        validated_series: List[Tuple[str, str]] = []
        for i, item in enumerate(series):
            if not isinstance(item, dict):
                return jsonify(
                    {
                        "error": f"series[{i}] must be an object with entity_id and attribute"
                    }
                ), 400
            eid = item.get("entity_id")
            attr = item.get("attribute")
            if not eid or not attr:
                return jsonify(
                    {"error": f"series[{i}] must have entity_id and attribute"}
                ), 400
            if attr not in VALID_ATTRIBUTES:
                return jsonify(
                    {"error": f'Invalid attribute "{attr}" in series[{i}]'}
                ), 400
            validated_series.append((str(eid).strip(), attr))

        with get_db_connection() as conn:
            table = _execute_align_query(
                conn,
                tenant_id,
                start_dt,
                end_dt,
                resolution=1000,
                validated_series=validated_series,
                bucket_interval_override=bucket_interval,
            )

        if fmt == "csv":
            # Stream CSV by record batches to avoid one giant BytesIO (OOM). Header only on first chunk.
            write_opts_header = pa_csv.WriteOptions(include_header=True)
            write_opts_no_header = pa_csv.WriteOptions(include_header=False)

            def stream():
                for i, batch in enumerate(table.to_batches()):
                    chunk_buf = io.BytesIO()
                    small_table = pa.Table.from_batches([batch])
                    opts = write_opts_header if i == 0 else write_opts_no_header
                    pa_csv.write_csv(small_table, chunk_buf, write_options=opts)
                    chunk_buf.seek(0)
                    yield chunk_buf.getvalue()

            return Response(
                stream(),
                status=200,
                mimetype="text/csv",
                headers={
                    "Content-Disposition": 'attachment; filename="timeseries_export.csv"',
                },
                direct_passthrough=True,
            )
        else:
            download_url = _upload_parquet_and_presign(table, tenant_id)
            if not download_url:
                return jsonify(
                    {
                        "error": "Parquet export failed (MinIO not configured or upload failed)"
                    }
                ), 503
            return jsonify(
                {
                    "download_url": download_url,
                    "expires_in": PRESIGNED_EXPIRY_SECONDS,
                    "format": "parquet",
                }
            ), 200
    except (ValueError, TypeError) as e:
        logger.warning(f"Export request validation error: {e}")
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.error(f"Error in export: {e}", exc_info=True)
        return internal_error(e, "timeseries")


def _build_telemetry_columnar(
    rows: List[Dict[str, Any]], attrs_filter: Optional[List[str]]
) -> Dict[str, Any]:
    """Build unified timestamp list + attribute arrays from telemetry_events payloads.

    Returns a dict with keys:
      - timestamps (list[str])
      - attributes (dict[str, list])
      - raw_attributes (dict[str, list], only if any non-None raw values exist)
      - quality_flags (list[Optional[str]], only if any non-None flags exist)
    """
    flt: Optional[set] = set(attrs_filter) if attrs_filter else None
    by_ts: Dict[datetime, Dict[str, Any]] = {}
    by_ts_raw: Dict[datetime, Dict[str, Any]] = {}
    by_qf: Dict[datetime, Optional[str]] = {}

    def _store_measurement(ts_key: datetime, name: str, val: Any) -> None:
        if flt is not None and name not in flt:
            return
        if ts_key not in by_ts:
            by_ts[ts_key] = {}
        by_ts[ts_key][name] = (
            float(val) if val is not None and isinstance(val, (int, float)) else val
        )

    def _store_raw_measurement(ts_key: datetime, name: str, val: Any) -> None:
        if flt is not None and name not in flt:
            return
        if ts_key not in by_ts_raw:
            by_ts_raw[ts_key] = {}
        by_ts_raw[ts_key][name] = (
            float(val) if val is not None and isinstance(val, (int, float)) else val
        )

    for row in rows:
        ts = row.get("observed_at")
        if not ts:
            continue
        # Per-row quality flag
        qf_val = row.get("quality_flag")
        by_qf[ts] = str(qf_val) if qf_val is not None else None

        payload = row.get("payload")
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except json.JSONDecodeError:
                payload = {}
        if not isinstance(payload, dict):
            payload = {}

        # Calibrated measurements
        raw_meas = payload.get("measurements")
        if isinstance(raw_meas, dict):
            for name, val in raw_meas.items():
                if not name or not isinstance(name, str):
                    continue
                _store_measurement(ts, name, val)
        elif isinstance(raw_meas, list):
            for m in raw_meas:
                if not isinstance(m, dict):
                    continue
                name = m.get("type") or m.get("name")
                if not name:
                    continue
                val = m.get("value")
                _store_measurement(ts, str(name), val)

        # Raw (pre-calibration) measurements
        raw_meas_raw = payload.get("raw_measurements")
        if isinstance(raw_meas_raw, dict):
            for name, val in raw_meas_raw.items():
                if not name or not isinstance(name, str):
                    continue
                _store_raw_measurement(ts, name, val)
        elif isinstance(raw_meas_raw, list):
            for m in raw_meas_raw:
                if not isinstance(m, dict):
                    continue
                name = m.get("type") or m.get("name")
                if not name:
                    continue
                val = m.get("value")
                _store_raw_measurement(ts, str(name), val)

    sorted_ts = sorted(by_ts.keys())
    all_attrs = set()
    for d in by_ts.values():
        all_attrs |= set(d.keys())
    if flt is not None:
        all_attrs &= flt
    attr_list = sorted(all_attrs)
    timestamps = [
        t.isoformat() if hasattr(t, "isoformat") else str(t) for t in sorted_ts
    ]
    attributes: Dict[str, List[Any]] = {a: [] for a in attr_list}
    for t in sorted_ts:
        rd = by_ts[t]
        for a in attr_list:
            attributes[a].append(rd.get(a))

    result: Dict[str, Any] = {
        "timestamps": timestamps,
        "attributes": attributes,
    }

    # Build raw_attributes (parallel structure to attributes)
    if by_ts_raw:
        all_raw_attrs = set()
        for d in by_ts_raw.values():
            all_raw_attrs |= set(d.keys())
        if flt is not None:
            all_raw_attrs &= flt
        raw_attr_list = sorted(all_raw_attrs)
        raw_attributes: Dict[str, List[Any]] = {a: [] for a in raw_attr_list}
        for t in sorted_ts:
            rd = by_ts_raw.get(t, {})
            for a in raw_attr_list:
                raw_attributes[a].append(rd.get(a))
        # Only include if any non-None value exists
        has_any = any(
            v is not None
            for vals in raw_attributes.values()
            for v in vals
        )
        if has_any:
            result["raw_attributes"] = raw_attributes

    # Build quality_flags parallel to timestamps
    qf_list: List[Optional[str]] = []
    has_qf = False
    for t in sorted_ts:
        qf = by_qf.get(t)
        qf_list.append(qf)
        if qf is not None:
            has_qf = True
    if has_qf:
        result["quality_flags"] = qf_list

    return result


def _fetch_telemetry_rows(
    conn,
    tenant_id: str,
    device_candidates: List[str],
    start_dt: datetime,
    end_dt: datetime,
    limit: int,
    attrs: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """Telemetry rows of the devices in the window; with ``attrs``, only rows carrying
    one of them, so the limit counts those rows and not every reading of the device."""
    if not device_candidates:
        return []
    candidates = list(dict.fromkeys(device_candidates))  # preserve order, unique
    cur = conn.cursor()
    try:
        try:
            cur.execute(
                "SELECT set_config('app.current_tenant', %s, true)", (tenant_id,)
            )
        except Exception as e:
            logger.warning(
                f"Failed to set RLS tenant context for {tenant_id}: {e}. "
                "Row-level security may not be enforced for this query."
            )
        attr_filter = ""
        attr_params: tuple = ()
        if attrs:
            attr_filter = (
                "AND (payload->'measurements' ?| %s::text[]"
                " OR payload->'raw_measurements' ?| %s::text[])"
            )
            attr_params = (list(attrs), list(attrs))
        cur.execute(
            f"""
            SELECT observed_at, payload, quality_flag
            FROM telemetry_events
            WHERE tenant_id = %s
              AND (device_id = ANY(%s) OR entity_id = ANY(%s))
              AND observed_at >= %s AND observed_at < %s
              {attr_filter}
            ORDER BY observed_at ASC
            LIMIT %s
            """,
            (tenant_id, candidates, candidates, start_dt, end_dt, *attr_params, limit),
        )
        return list(cur.fetchall())
    finally:
        cur.close()


def _weather_query_columnar(
    conn,
    tenant_id: str,
    weather_key: str,
    start_dt: datetime,
    end_dt: datetime,
    attrs_requested: Optional[List[str]],
    limit: int,
) -> Dict[str, Any]:
    want = [a for a in (attrs_requested or []) if a in VALID_ATTRIBUTES]
    if not want:
        want = sorted(VALID_ATTRIBUTES)
    cur = conn.cursor()
    try:
        try:
            cur.execute(
                "SELECT set_config('app.current_tenant', %s, true)", (tenant_id,)
            )
        except Exception as e:
            logger.warning(
                f"Failed to set RLS tenant context for {tenant_id}: {e}. "
                "Row-level security may not be enforced for this query."
            )
        patterns = _weather_entity_patterns(cur, tenant_id, weather_key, start_dt, end_dt)
        cols_sql = ", ".join(
            f'{_weather_value_sql(c)} AS "{_require_weather_column(c)}"' for c in want
        )
        query = f"""
            SELECT e.observed_at AS timestamp, {cols_sql}
            FROM telemetry_events e
            WHERE {_WEATHER_ROW_FILTER}
            ORDER BY e.observed_at ASC
            LIMIT %s
            """
        cur.execute(
            query,
            (*_weather_row_params(tenant_id, start_dt, end_dt, patterns), limit),
        )
        rows = cur.fetchall()
    finally:
        cur.close()
    timestamps: List[str] = []
    attributes: Dict[str, List[Any]] = {a: [] for a in want}
    for row in rows:
        ts = row["timestamp"]
        timestamps.append(ts.isoformat() if ts else "")
        for a in want:
            v = row.get(a)
            attributes[a].append(float(v) if v is not None else None)
    return {"timestamps": timestamps, "attributes": attributes}


# --- v2 entity read with `aggregation` -------------------------------------------------------
# The requested aggregation and its bucket (seconds, time_bucket interval). Daily and coarser
# buckets follow the tenant's clock when USE_TENANT_LOCAL_DAILY.
_V2_AGGREGATIONS: Dict[str, Tuple[int, str]] = {
    "hourly": (3600, "1 hour"),
    "daily": (86400, "1 day"),
    "weekly": (604800, "1 week"),
    "monthly": (2592000, "1 month"),
}
_INTERVAL_SECONDS: Dict[str, int] = {pg: sec for sec, pg in STANDARD_INTERVALS}
# Properties measured as an angle in degrees: a linear mean of 350 and 10 is 180, the opposite
# direction, so they get the circular mean. An explicit set, not a name pattern.
_ANGULAR_PROPERTIES = frozenset({"windDirection"})
# A circular mean whose mean resultant length is below this has no direction (opposite readings
# or calm): the bucket gets null instead of an arbitrary angle.
_MIN_RESULTANT_LENGTH = 0.05
_STATISTIC_FN = {suffix: stat for stat, suffix in STATISTIC_SUFFIXES.items() if stat in ("min", "max")}
# Functions the continuous aggregates give exactly; the others read the measurement rows, scattered
# on disk, whose cost grows with the window (measured on a dense logger with a cold cache: under a
# second for two days, more than 10 s for a week), so they are served for windows up to
# _V2_EXACT_RANGE and listed in `omitted` beyond it, or when their statement times out.
_V2_SUMMARY_FNS = frozenset({"avg"})
_V2_EXACT_RANGE = timedelta(hours=48)
_V2_STATEMENT_TIMEOUT_MS = 15000
_V2_ROW_STATEMENT_TIMEOUT_MS = 8000
_V2_LOCAL_CLOCK_BUCKETS = frozenset(_CALENDAR_STEPS)


def _v2_bucket(start_dt: datetime, end_dt: datetime, aggregation: str, limit: int) -> str:
    """The requested bucket, or the smallest standard one that keeps the window within `limit`
    buckets when the requested one does not; never finer than requested."""
    requested_sec, requested = _V2_AGGREGATIONS[aggregation]
    dynamic = calculate_dynamic_bucket(start_dt, end_dt, limit)
    return dynamic if _INTERVAL_SECONDS[dynamic] > requested_sec else requested


def _v2_property_names(attr: str) -> List[str]:
    """Catalogue names an attribute may stand for, most specific first: its base name (window
    statistic suffix stripped), the canonical alias, then the official controlled property."""
    base = base_attribute(attr)
    names = [base, canonical_attribute(base)]
    for name in list(names):
        row = CONTROLLED_PROPERTY_MAPPING.get(name)
        if row is not None and row.value:
            names.append(row.value)
    return list(dict.fromkeys(names))


def _v2_aggregation_fn(attr: str, semantics: Dict[str, str]) -> Tuple[str, bool]:
    """(bucket function, whether the catalogue semantics of the property was known).

    Angles: circular mean. A counter (`cumulative`): its last reading, so the series shows the
    counter as the device measured it (increments per period are /api/observations/best's job).
    Otherwise the window statistic of the channel: Min -> min, Max -> max, anything else -> avg.
    """
    names = _v2_property_names(attr)
    known_semantics = None
    for name in names:
        if name in semantics:
            known_semantics = semantics[name]
            break
    known = known_semantics in ("instant", "rate", "cumulative")
    if any(name in _ANGULAR_PROPERTIES for name in names):
        return "circular_mean", known
    if known_semantics == "cumulative":
        return "last", True
    for suffix, fn in _STATISTIC_FN.items():
        if attr.endswith(suffix) and len(attr) > len(suffix):
            return fn, known
    return "avg", known


def _v2_catalogue_semantics(conn, tenant_id: str) -> Dict[str, str]:
    """name -> temporal_semantics of the observable properties the tenant sees (a tenant row
    shadows the global one; deprecated ones are left out)."""
    cur = conn.cursor(cursor_factory=RealDictCursor)
    try:
        cur.execute("SELECT set_config('app.current_tenant', %s, true)", (tenant_id,))
        return {
            row["name"]: row["temporal_semantics"]
            for row in visible_properties(cur, tenant_id)
        }
    finally:
        cur.close()


def _v2_dm_prefixes(tenant_id: str, candidates: List[str]) -> List[str]:
    """Id prefixes of the DeviceMeasurement series of the devices among the candidates."""
    return [f"urn:ngsi-ld:DeviceMeasurement:{t}:" for t in _device_measurement_tails(tenant_id, candidates)]


def _v2_tenant_timezone(conn, tenant_id: str) -> str:
    """The tenant's clock (admin_platform.tenant_timezones); UTC if unset, and also if the database
    does not know it (logged: the stored name is wrong, and no read must fail for it)."""
    cur = conn.cursor()
    try:
        cur.execute("SELECT timezone FROM admin_platform.tenant_timezones WHERE tenant_id = %s", (tenant_id,))
        row = cur.fetchone()
        value = (row["timezone"] if isinstance(row, dict) else row[0]) if row else None
        if not value:
            return "UTC"
        cur.execute("SAVEPOINT tenant_clock")
        try:
            cur.execute("SELECT now() AT TIME ZONE %s", (value,))
        except psycopg2.errors.InvalidParameterValue:
            cur.execute("ROLLBACK TO SAVEPOINT tenant_clock")
            logger.warning("v2_tenant_timezone_invalid", extra={"tenant_id": tenant_id, "timezone": value})
            return "UTC"
        cur.execute("RELEASE SAVEPOINT tenant_clock")
        return value
    finally:
        cur.close()


def _v2_start_statement(cur, tenant_id: str, timeout_ms: int = _V2_STATEMENT_TIMEOUT_MS) -> None:
    """Bound every aggregated statement (a timeout must not hold a worker for the gunicorn minute)
    and set the tenant for row-level security, both for this transaction only."""
    cur.execute("SET LOCAL statement_timeout = %s", (timeout_ms,))
    cur.execute("SELECT set_config('app.current_tenant', %s, true)", (tenant_id,))


def _v2_series_predicate(prefixes: List[str]) -> Tuple[str, List[str]]:
    """SQL (after `entity_id = ANY(%s)`) and parameters naming the series under the id prefixes.

    The range lets the entity_id indexes of the aggregates and the compression segments serve the
    prefix (starts_with alone cannot). ASSUMPTION: the database collation orders by bytes (C.UTF-8,
    verified 2026-12-14); starts_with keeps the match exact under any collation, so another one
    could only make the range miss rows, never add foreign ones. Every prefix ends with ':'."""
    sql = "".join(" OR (entity_id >= %s AND entity_id < %s AND starts_with(entity_id, %s))" for _ in prefixes)
    params: List[str] = []
    for prefix in prefixes:
        params += [prefix, prefix[:-1] + chr(ord(prefix[-1]) + 1), prefix]
    return sql, params


def _v2_bucket_sql(column: str, tz: Optional[str]) -> str:
    """time_bucket over `column`; with a time zone, the buckets follow that clock (DST-aware)."""
    return f"time_bucket(%s::interval, {column}, %s)" if tz else f"time_bucket(%s::interval, {column})"


def _fetch_v2_summaries(
    conn,
    tenant_id: str,
    *,
    candidates: List[str],
    prefixes: List[str],
    attrs: Optional[List[str]],
    start: datetime,
    end: datetime,
    bucket: str,
    tz: Optional[str],
) -> List[Dict[str, Any]]:
    """Mean per (bucket, attribute) from the hourly continuous aggregate (telemetry_1h), plus the
    exact series ids found, for the candidates' own ids and their DeviceMeasurement series."""
    if bucket not in STANDARD_INTERVAL_STRINGS:
        raise ValueError(f"non-standard bucket: {bucket}")
    prefix_sql, prefix_params = _v2_series_predicate(prefixes)
    series = "entity_id = ANY(%s)" + prefix_sql
    attr_filter = "AND attribute_name = ANY(%s)" if attrs else ""
    bucket_sql = _v2_bucket_sql("bucket", tz)
    params: List[Any] = [bucket] + ([tz] if tz else [])
    params += [tenant_id, list(candidates), *prefix_params, start, end] + ([list(attrs)] if attrs else [])
    cur = conn.cursor(cursor_factory=RealDictCursor)
    try:
        _v2_start_statement(cur, tenant_id)
        cur.execute(
            f"""
            SELECT {bucket_sql} AS b,
                   attribute_name AS k,
                   average(rollup(stats_summary)) AS avg,
                   array_agg(DISTINCT entity_id) AS ids
            FROM telemetry_1h
            WHERE tenant_id = %s
              AND ({series})
              AND bucket >= %s AND bucket < %s
              {attr_filter}
            GROUP BY 1, 2
            ORDER BY 1, 2
            """,
            params,
        )
        return list(cur.fetchall())
    finally:
        cur.close()


def _fetch_v2_raw_functions(
    conn,
    tenant_id: str,
    *,
    entity_ids: List[str],
    prefixes: List[str],
    attrs: Optional[List[str]],
    start: datetime,
    end: datetime,
    bucket: str,
    tz: Optional[str],
    timeout_ms: int = _V2_STATEMENT_TIMEOUT_MS,
) -> List[Dict[str, Any]]:
    """Every row-level function per (bucket, attribute) from telemetry_measurements (the numeric
    measurements of telemetry_events, written by its insert trigger): the extremes, a counter's
    last reading and an angle's circular mean, which the summaries cannot give, and the mean.

    The series are named by id (the compression segments), never by the device column, which
    would decompress the whole tenant. A circular mean whose mean resultant length is below
    _MIN_RESULTANT_LENGTH has no direction and is NULL."""
    if bucket not in STANDARD_INTERVAL_STRINGS:
        raise ValueError(f"non-standard bucket: {bucket}")
    prefix_sql, prefix_params = _v2_series_predicate(prefixes)
    series = "entity_id = ANY(%s)" + prefix_sql
    attr_filter = "AND attribute_name = ANY(%s)" if attrs else ""
    bucket_sql = _v2_bucket_sql("observed_at", tz)
    params: List[Any] = [bucket] + ([tz] if tz else [])
    params += [tenant_id, list(entity_ids), *prefix_params, start, end] + ([list(attrs)] if attrs else [])
    params.append(_MIN_RESULTANT_LENGTH)
    cur = conn.cursor(cursor_factory=RealDictCursor)
    try:
        _v2_start_statement(cur, tenant_id, timeout_ms)
        cur.execute(
            f"""
            WITH agg AS (
                SELECT {bucket_sql} AS b,
                       attribute_name AS k,
                       avg(value) AS avg,
                       min(value) AS min,
                       max(value) AS max,
                       last(value, observed_at) AS last,
                       avg(sin(radians(value))) AS s,
                       avg(cos(radians(value))) AS c
                FROM telemetry_measurements
                WHERE tenant_id = %s
                  AND ({series})
                  AND observed_at >= %s AND observed_at < %s
                  {attr_filter}
                GROUP BY 1, 2
            )
            SELECT b, k, avg, min, max, last,
                   CASE WHEN sqrt(s * s + c * c) < %s THEN NULL
                        ELSE (degrees(atan2(s, c)) + 360.0)::numeric %% 360 END AS circular_mean
            FROM agg
            ORDER BY b, k
            """,
            params,
        )
        return list(cur.fetchall())
    finally:
        cur.close()


def _v2_aggregated_columnar(rows: List[Dict[str, Any]], fns: Dict[str, str]) -> Dict[str, Any]:
    """Columnar series from the bucket rows, each attribute with its own function. A bucket where
    no attribute has a value is left out (a device born mid-window starts at its first bucket)."""
    by_bucket: Dict[datetime, Dict[str, float]] = {}
    for row in rows:
        fn = fns.get(row["k"])
        value = row.get(fn) if fn else None
        if value is None:
            continue
        by_bucket.setdefault(row["b"], {})[row["k"]] = float(value)
    buckets_sorted = sorted(by_bucket)
    names = sorted({k for values in by_bucket.values() for k in values})
    return {
        "timestamps": [b.isoformat() for b in buckets_sorted],
        "attributes": {k: [by_bucket[b].get(k) for b in buckets_sorted] for k in names},
    }


def _v2_aggregated_read(
    conn,
    tenant_id: str,
    entity_urn: str,
    candidates: List[str],
    start_dt: datetime,
    end_dt: datetime,
    aggregation: str,
    limit: int,
    attrs: Optional[List[str]],
) -> Tuple[Dict[str, Any], int]:
    """(body, status) of a v2 telemetry read with `aggregation`: the whole window in buckets.

    Means come from the continuous aggregates (summary engine v2) and cover any window. The
    functions they cannot give (min, max, a counter's last reading, an angle's circular mean) read
    the measurement rows, only up to _V2_EXACT_RANGE and under their own statement timeout; beyond
    it, or on that timeout, those attributes are listed in `omitted` instead of being approximated
    (the means are still returned). Without the summary engine every function reads rows, so the
    whole read is limited to _V2_EXACT_RANGE.
    """
    bucket = _v2_bucket(start_dt, end_dt, aggregation, limit)
    tz = (
        _v2_tenant_timezone(conn, tenant_id)
        if USE_TENANT_LOCAL_DAILY and bucket in _V2_LOCAL_CLOCK_BUCKETS
        else None
    )
    prefixes = _v2_dm_prefixes(tenant_id, candidates)
    within_exact_range = end_dt - start_dt <= _V2_EXACT_RANGE
    max_hours = int(_V2_EXACT_RANGE.total_seconds() // 3600)
    omitted: Dict[str, Dict[str, Any]] = {}

    def omit(names: List[str], reason: str) -> None:
        for k in names:
            omitted[k] = {"fn": fns[k], "reason": reason, "max_window_hours": max_hours}

    if TIMESERIES_STATS_ENGINE == "v2":
        summaries = _fetch_v2_summaries(
            conn, tenant_id, candidates=candidates, prefixes=prefixes, attrs=attrs,
            start=start_dt, end=end_dt, bucket=bucket, tz=tz,
        )
        ids_by_attr: Dict[str, set] = {}
        for row in summaries:
            ids_by_attr.setdefault(row["k"], set()).update(row.get("ids") or [])
        keys = sorted(ids_by_attr)
    else:
        if not within_exact_range:
            return {
                "error": f"Aggregation reaches {max_hours} hours at most without the summary engine",
            }, 400
        summaries = []
        keys = []

    semantics = _v2_catalogue_semantics(conn, tenant_id)
    fns: Dict[str, str] = {}
    unclassified: List[str] = []

    def classify(names: List[str]) -> None:
        for key in names:
            if key not in fns:
                fns[key], known = _v2_aggregation_fn(key, semantics)
                if not known:
                    unclassified.append(key)

    classify(keys)
    raw_rows: List[Dict[str, Any]] = []
    if TIMESERIES_STATS_ENGINE == "v2":
        row_attrs = [k for k in keys if fns[k] not in _V2_SUMMARY_FNS]
        if row_attrs and within_exact_range:
            try:
                # The summaries hold whole hours that begin inside the window: read the same span.
                raw_rows = _fetch_v2_raw_functions(
                    conn, tenant_id,
                    entity_ids=sorted(set().union(*(ids_by_attr[k] for k in row_attrs))),
                    prefixes=[], attrs=row_attrs,
                    start=_ceil_time(start_dt, 3600), end=_ceil_time(end_dt, 3600),
                    bucket=bucket, tz=tz, timeout_ms=_V2_ROW_STATEMENT_TIMEOUT_MS,
                )
            except psycopg2.errors.QueryCanceled:
                conn.rollback()
                logger.warning(
                    "v2_aggregation_row_functions_timeout",
                    extra={"tenant_id": tenant_id, "entity_urn": entity_urn, "attributes": row_attrs},
                )
                omit(row_attrs, "statement_timeout")
        else:
            omit(row_attrs, "exact_range_exceeded")
    else:
        raw_rows = _fetch_v2_raw_functions(
            conn, tenant_id, entity_ids=list(candidates), prefixes=prefixes, attrs=attrs,
            start=start_dt, end=end_dt, bucket=bucket, tz=tz,
        )
        classify(sorted({row["k"] for row in raw_rows}))

    if unclassified:
        logger.info(
            "v2_aggregation_without_catalogue_semantics",
            extra={
                "tenant_id": tenant_id,
                "entity_urn": entity_urn,
                "attributes": unclassified,
                "functions": {k: fns[k] for k in unclassified},
            },
        )
    col = _v2_aggregated_columnar(summaries + raw_rows, fns)
    return {
        "entity_urn": entity_urn,
        "series_kind": "telemetry",
        "aggregation": aggregation,
        "bucket": bucket,
        "aggregation_fn": {k: fns[k] for k in col["attributes"]},
        "omitted": omitted,
        "timestamps": col["timestamps"],
        "attributes": col["attributes"],
    }, 200


@app.route("/api/timeseries/v2/entities/<path:entity_urn>/data", methods=["GET"])
@require_auth
def get_v2_entity_timeseries(entity_urn: str):
    """
    Unified historical read by canonical NGSI-LD URN (or passthrough id).
    Query: time_from, time_to (or start_time, end_time), attrs (comma-separated), limit,
    aggregation (none | hourly | daily | weekly | monthly; default none = raw rows, first `limit`).
    With an aggregation, a telemetry series covers the whole window in buckets (at most `limit`,
    coarser than requested only when needed); the response adds `aggregation`, `bucket` and
    `aggregation_fn` (the function of each attribute). Weather series ignore it.
    Accept: application/json (columnar) or application/vnd.apache.arrow.stream (single attr or first attr only for telemetry multi-attr returns JSON).
    """
    ctx = _resolve_tenant_context()
    if isinstance(ctx, tuple):
        return ctx
    tenant_id = ctx

    if not plan_timeseries_read:
        return jsonify({"error": "URN resolution not available"}), 503

    time_from = request.args.get("time_from") or request.args.get("start_time")
    time_to = request.args.get("time_to") or request.args.get("end_time")
    attrs_raw = request.args.get("attrs") or request.args.get("attribute")
    limit = int(request.args.get("limit", 5000))
    aggregation = (request.args.get("aggregation") or "none").strip().lower()
    if aggregation != "none" and aggregation not in _V2_AGGREGATIONS:
        return jsonify({"error": f"Unknown aggregation: {aggregation}"}), 400

    if not time_from or not time_to:
        return jsonify({"error": "time_from and time_to are required"}), 400

    start_dt = parse_datetime(time_from)
    end_dt = parse_datetime(time_to)
    if start_dt >= end_dt:
        return jsonify({"error": "time_from must be before time_to"}), 400

    attrs_list: Optional[List[str]] = None
    if attrs_raw:
        attrs_list = [a.strip() for a in attrs_raw.split(",") if a.strip()]

    accept = (
        (request.headers.get("Accept") or "application/json")
        .split(",")[0]
        .strip()
        .lower()
    )
    want_arrow = accept == ARROW_STREAM_TYPE or "arrow" in accept
    if want_arrow and aggregation != "none":
        return jsonify({"error": "Arrow stream is not available with aggregation"}), 400

    plan = plan_timeseries_read(tenant_id, entity_urn)
    mode = plan.get("mode")

    with get_db_connection() as conn:
        if mode == "telemetry":
            if attrs_list:
                resolved_attrs: List[str] = []
                for a in attrs_list:
                    sk = _resolve_telemetry_measurement_key(a)
                    if sk is None:
                        return jsonify(
                            {"error": f"Unknown telemetry attribute: {a}"}
                        ), 400
                    resolved_attrs.append(sk)
                attrs_list = list(dict.fromkeys(resolved_attrs))
            if aggregation != "none":
                try:
                    body, status = _v2_aggregated_read(
                        conn,
                        tenant_id,
                        entity_urn,
                        plan.get("device_candidates") or [],
                        start_dt,
                        end_dt,
                        aggregation,
                        limit,
                        attrs_list,
                    )
                except psycopg2.errors.QueryCanceled:
                    conn.rollback()
                    logger.warning(
                        "v2_aggregation_statement_timeout",
                        extra={"tenant_id": tenant_id, "entity_urn": entity_urn,
                               "aggregation": aggregation, "window_s": (end_dt - start_dt).total_seconds()},
                    )
                    return jsonify({
                        "error": "The aggregated read took too long; try a shorter window or a coarser aggregation",
                        "reason": "statement_timeout",
                    }), 503
                return jsonify(body), status
            rows = _fetch_telemetry_rows(
                conn,
                tenant_id,
                plan.get("device_candidates") or [],
                start_dt,
                end_dt,
                limit,
                attrs=attrs_list,
            )
            col = _build_telemetry_columnar(rows, attrs_list)
            if want_arrow:
                if not HAS_PYARROW:
                    return jsonify({"error": "Arrow format not available"}), 503
                if attrs_list and len(attrs_list) == 1:
                    attr = attrs_list[0]
                    ts_arr = []
                    val_arr = []
                    val_raw_arr = []
                    raw_available = "raw_attributes" in col and attr in col.get("raw_attributes", {})
                    for i, t in enumerate(col["timestamps"]):
                        v = col["attributes"].get(
                            attr, [None] * len(col["timestamps"])
                        )[i]
                        raw_v = col["raw_attributes"].get(
                            attr, [None] * len(col["timestamps"])
                        )[i] if raw_available else None
                        if v is None and raw_v is None:
                            continue  # skip row entirely — no data at all
                        try:
                            epoch = parse_datetime(t.replace("Z", "+00:00")).timestamp()
                        except Exception:
                            continue
                        ts_arr.append(epoch)
                        val_arr.append(float(v) if v is not None else float('nan'))
                        if raw_available:
                            val_raw_arr.append(float(raw_v) if raw_v is not None else float('nan'))
                    table_dict = {
                        "timestamp": pa.array(ts_arr, type=pa.float64()),
                        "value": pa.array(val_arr, type=pa.float64()),
                    }
                    if raw_available and val_raw_arr:
                        table_dict["value_raw"] = pa.array(val_raw_arr, type=pa.float64())
                    table = pa.table(table_dict)
                    sink = pa.BufferOutputStream()
                    with pa.ipc.new_stream(sink, table.schema) as writer:
                        writer.write_table(table)
                    body = sink.getvalue().to_pybytes()
                    return Response(
                        body,
                        status=200,
                        mimetype=ARROW_STREAM_TYPE,
                        headers={"Content-Length": str(len(body))},
                    )
                return jsonify(
                    {
                        "error": "Arrow stream for v2 telemetry requires exactly one attrs= parameter",
                    }
                ), 400
            return jsonify(
                {
                    "entity_urn": entity_urn,
                    "series_kind": "telemetry",
                    "timestamps": col["timestamps"],
                    "attributes": col["attributes"],
                    **{k: col[k] for k in ("raw_attributes", "quality_flags") if k in col},
                }
            )

        # weather
        wkey = plan.get("weather_key")
        if not wkey:
            return jsonify(
                {"error": "No weather or device timeseries resolved for this entity"}
            ), 404
        if not _SAFE_WEATHER_ENTITY_KEY.match(str(wkey).strip()):
            return jsonify({"error": "Invalid weather timeseries key"}), 400

        weather_attrs = attrs_list
        all_weather = True
        if attrs_list:
            resolved_attrs = []
            for a in attrs_list:
                resolved = _resolve_weather_attribute(a)
                if resolved is None:
                    # The legacy weather columns cannot serve this
                    # attribute; keep the original name and fall through to the
                    # telemetry_events fallback below (which 400s if the name is
                    # unknown there too).
                    all_weather = False
                    break
                resolved_attrs.append(resolved)
            if all_weather:
                weather_attrs = resolved_attrs

        col = (
            {"timestamps": [], "attributes": {}}
            if not all_weather
            else _weather_query_columnar(
                conn, tenant_id, wkey, start_dt, end_dt, weather_attrs, limit
            )
        )

        # Fallback: if the WeatherObserved series for the key is empty, retry with
        # the raw telemetry_events rows of the entity URN (Orion-LD subscription pipeline).
        if not col["timestamps"]:
            logger.info(
                "weather_fallback_to_telemetry",
                extra={"entity_urn": entity_urn, "tenant_id": tenant_id, "weather_key": wkey},
            )
            # Retry with telemetry mode using entity URN as candidate
            device_candidates = plan.get("device_candidates") or [entity_urn]
            telemetry_attrs: Optional[List[str]] = None
            if attrs_list:
                resolved_attrs = []
                for a in attrs_list:
                    # Map weather column names back to NGSI-LD measurement keys
                    # (legacy weather columns → telemetry_events payload.measurements keys)
                    sk = _resolve_telemetry_measurement_key(a)
                    if sk is None:
                        return jsonify(
                            {"error": f"Unknown telemetry attribute: {a}"}
                        ), 400
                    resolved_attrs.append(sk)
                telemetry_attrs = list(dict.fromkeys(resolved_attrs))

            telemetry_rows = _fetch_telemetry_rows(
                conn, tenant_id, device_candidates, start_dt, end_dt, limit,
                attrs=telemetry_attrs,
            )
            col = _build_telemetry_columnar(telemetry_rows, telemetry_attrs)
            # Override series_kind for the response
            plan["mode"] = "telemetry_fallback"

        if want_arrow:
            if not HAS_PYARROW:
                return jsonify({"error": "Arrow format not available"}), 503
            use_attrs = list(col["attributes"].keys())
            if len(use_attrs) != 1:
                return jsonify(
                    {
                        "error": "Arrow stream for v2 weather requires exactly one attrs= parameter"
                    }
                ), 400
            attr = use_attrs[0]
            ts_arr = []
            val_arr = []
            val_raw_arr = []
            raw_available = "raw_attributes" in col and attr in col.get("raw_attributes", {})
            for i, t in enumerate(col["timestamps"]):
                v = col["attributes"][attr][i]
                raw_v = col["raw_attributes"].get(
                    attr, [None] * len(col["timestamps"])
                )[i] if raw_available else None
                if v is None and raw_v is None:
                    continue  # skip row entirely — no data at all
                try:
                    epoch = parse_datetime(t.replace("Z", "+00:00")).timestamp()
                except Exception:
                    continue
                ts_arr.append(epoch)
                val_arr.append(float(v) if v is not None else float('nan'))
                if raw_available:
                    val_raw_arr.append(float(raw_v) if raw_v is not None else float('nan'))
            table_dict = {
                "timestamp": pa.array(ts_arr, type=pa.float64()),
                "value": pa.array(val_arr, type=pa.float64()),
            }
            if raw_available and val_raw_arr:
                table_dict["value_raw"] = pa.array(val_raw_arr, type=pa.float64())
            table = pa.table(table_dict)
            sink = pa.BufferOutputStream()
            with pa.ipc.new_stream(sink, table.schema) as writer:
                writer.write_table(table)
            body = sink.getvalue().to_pybytes()
            return Response(
                body,
                status=200,
                mimetype=ARROW_STREAM_TYPE,
                headers={"Content-Length": str(len(body))},
            )

        return jsonify(
            {
                "entity_urn": entity_urn,
                "series_kind": plan.get("mode", "weather"),
                "timeseries_key": wkey,
                "weather_source": plan.get("weather_source"),
                "timestamps": col["timestamps"],
                "attributes": col["attributes"],
                **{k: col[k] for k in ("raw_attributes", "quality_flags") if k in col},
            }
        )


@app.route("/api/timeseries/v2/query", methods=["POST"])
@require_auth
def post_v2_timeseries_query():
    """
    Multi-series align in one SQL round-trip: dynamic CTEs per series, then chained
    FULL OUTER JOIN ... USING (bucket) (Postgres merges bucket); at most MAX_V2_QUERY_SERIES series (413).

    Body: time_from, time_to, resolution, series: [{ entity_urn | entity_id, attribute, agg? }, ...],
    fill?. ``agg``: avg (default) | min | max
    (these two within 92 days and with steps shorter than a day). ``fill``: previous (default: an empty bucket
    repeats the value before it) | none (it is null). Steps of a day, a week or a month follow the
    tenant's clock; if they take too long the answer is 503 with ``reason``: statement_timeout.

    Arrow IPC: timestamp is Float64 epoch seconds (mandate §6 / uPlot worker).
    """
    cmd = _resolve_tenant_context()
    if isinstance(cmd, tuple):
        return cmd
    tenant_id = cmd

    if not plan_timeseries_read:
        return jsonify({"error": "URN resolution not available"}), 503
    if not HAS_PYARROW:
        return jsonify({"error": "Arrow format not available"}), 503

    body = request.get_json(force=True, silent=True) or {}
    time_from = body.get("time_from") or body.get("start_time")
    time_to = body.get("time_to") or body.get("end_time")
    resolution = int(body.get("resolution", 1000))
    series = body.get("series") or []

    if not time_from or not time_to:
        return jsonify({"error": "time_from and time_to are required"}), 400
    if not isinstance(series, list) or len(series) == 0:
        return jsonify({"error": "series must be a non-empty array"}), 400
    if len(series) > MAX_V2_QUERY_SERIES:
        return jsonify(
            {
                "error": f"Too many series: maximum is {MAX_V2_QUERY_SERIES}",
                "max_series": MAX_V2_QUERY_SERIES,
            }
        ), 413

    start_dt = parse_datetime(time_from)
    end_dt = parse_datetime(time_to)
    if start_dt >= end_dt:
        return jsonify({"error": "time_from must be before time_to"}), 400

    fill = body.get("fill", "previous")
    if fill not in ("previous", "none"):
        return jsonify({"error": "fill must be previous or none"}), 400

    ordered_specs: List[Dict[str, Any]] = []

    for i, item in enumerate(series):
        if not isinstance(item, dict):
            return jsonify({"error": f"series[{i}] must be an object"}), 400
        urn = item.get("entity_urn") or item.get("entity_id")
        attr = item.get("attribute")
        if not urn or not attr:
            return jsonify(
                {"error": f"series[{i}] needs entity_urn and attribute"}
            ), 400
        agg = item.get("agg", "avg")
        if not isinstance(agg, str) or agg not in _SERIES_AGGREGATES:
            return jsonify({"error": f"series[{i}]: agg must be avg, min or max"}), 400
        attr_s = str(attr).strip()
        plan = plan_timeseries_read(tenant_id, str(urn).strip())
        mode = plan.get("mode")

        if mode == "weather":
            wcol = _resolve_weather_attribute(attr_s)
            wk = str(plan.get("weather_key") or "").strip()
            if wcol and wk and _SAFE_WEATHER_ENTITY_KEY.match(wk):
                ordered_specs.append(
                    {"kind": "weather", "key": wk, "attr": wcol, "agg": agg}
                )
                continue
            # Attributes without a legacy weather
            # column (or entities without a key) are served from telemetry_events
            # like any other NGSI-LD measurement attribute.
        spec, err = _telemetry_series_spec(plan, str(urn).strip(), attr_s)
        if err:
            return jsonify({"error": f"series[{i}]: {err}"}), 400
        ordered_specs.append({**spec, "agg": agg})

    accept = (request.headers.get("Accept") or "").split(",")[0].strip().lower()
    kinds = {str(s.get("kind")) for s in ordered_specs}
    if kinds == {"weather"}:
        series_kind = "weather"
    elif kinds == {"telemetry"}:
        series_kind = "telemetry"
    else:
        series_kind = "mixed"

    try:
        with get_db_connection() as conn:
            table = _execute_v2_align_unified_sql(
                conn,
                tenant_id,
                start_dt,
                end_dt,
                resolution,
                ordered_specs,
                daily_local=USE_TENANT_LOCAL_DAILY,
                fill_previous=fill == "previous",
            )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except psycopg2.errors.QueryCanceled:
        logger.warning(
            "v2_query_statement_timeout",
            extra={"tenant_id": tenant_id, "series": len(ordered_specs),
                   "window_s": (end_dt - start_dt).total_seconds()},
        )
        return jsonify({
            "error": "The read took too long; try a shorter window or fewer series",
            "reason": "statement_timeout",
        }), 503

    if accept == ARROW_STREAM_TYPE:
        sink = pa.BufferOutputStream()
        with pa.ipc.new_stream(sink, table.schema) as writer:
            writer.write_table(table)
        body_bytes = sink.getvalue().to_pybytes()
        return Response(
            body_bytes,
            status=200,
            mimetype=ARROW_STREAM_TYPE,
            headers={"Content-Length": str(len(body_bytes))},
        )

    cols = table.to_pydict()
    ts = cols.get("timestamp") or []
    keys = [k for k in cols if k != "timestamp"]
    timestamps = []
    for t in ts:
        try:
            timestamps.append(
                datetime.fromtimestamp(float(t), tz=timezone.utc).isoformat()
            )
        except Exception:
            timestamps.append(str(t))
    attributes = {
        k: [float(x) if x is not None else None for x in cols[k]] for k in keys
    }
    return jsonify(
        {
            "timestamps": timestamps,
            "attributes": attributes,
            "series_kind": series_kind,
        }
    )


@app.route("/api/timeseries/entities/<entity_id>/stats", methods=["GET"])
@require_auth
def get_entity_stats(entity_id: str):
    """
    Get statistical summary for entity timeseries data

    Query params:
        - start_time: ISO 8601 datetime (required)
        - end_time: ISO 8601 datetime (default: now)
        - attribute: attribute name (optional, returns stats for all if not specified)
    """
    ctx = _resolve_tenant_context()
    if isinstance(ctx, tuple):
        return ctx
    tenant_id = ctx

    try:
        start_time = request.args.get("start_time")
        end_time = request.args.get("end_time")
        attribute = request.args.get("attribute")

        if not start_time:
            return jsonify({"error": "start_time parameter is required"}), 400

        start_dt = parse_datetime(start_time)
        end_dt = parse_datetime(end_time) if end_time else datetime.utcnow()

        with get_db_connection() as conn:
            cursor = conn.cursor()

            # Set tenant context
            try:
                cursor.execute(
                    "SELECT set_config('app.current_tenant', %s, true)", (tenant_id,)
                )
            except Exception as e:
                logger.warning(
                    f"Failed to set RLS tenant context: {e}. "
                    "Row-level security may not be enforced for this query."
                )

            # Build stats query (only whitelisted column names)
            attributes = ["temp_avg", "humidity_avg", "precip_mm", "pressure_hpa"]
            if attribute:
                if attribute not in VALID_ATTRIBUTES:
                    return jsonify({"error": f"Invalid attribute: {attribute}"}), 400
                attributes = [attribute]

            stats = {}
            patterns = _weather_entity_patterns(
                cursor, tenant_id, entity_id, start_dt, end_dt
            )
            for attr in attributes:
                val = _weather_value_sql(attr)
                query = f"""
                    SELECT
                        MIN({val}) as min_val,
                        MAX({val}) as max_val,
                        AVG({val}) as avg_val,
                        COUNT({val}) as count_val,
                        MIN(e.observed_at) as first_observed,
                        MAX(e.observed_at) as last_observed
                    FROM telemetry_events e
                    WHERE {_WEATHER_ROW_FILTER}
                        AND {val} IS NOT NULL
                """
                cursor.execute(
                    query,
                    _weather_row_params(tenant_id, start_dt, end_dt, patterns),
                )
                row = cursor.fetchone()

                if row and row["count_val"] > 0:
                    stats[attr] = {
                        "min": float(row["min_val"])
                        if row["min_val"] is not None
                        else None,
                        "max": float(row["max_val"])
                        if row["max_val"] is not None
                        else None,
                        "avg": float(row["avg_val"])
                        if row["avg_val"] is not None
                        else None,
                        "count": int(row["count_val"]),
                        "first_observed": row["first_observed"].isoformat()
                        if row["first_observed"]
                        else None,
                        "last_observed": row["last_observed"].isoformat()
                        if row["last_observed"]
                        else None,
                    }

            cursor.close()

            return jsonify(
                {
                    "entity_id": entity_id,
                    "start_time": start_dt.isoformat(),
                    "end_time": end_dt.isoformat(),
                    "stats": stats,
                }
            ), 200

    except Exception as e:
        logger.error(f"Error querying stats: {e}", exc_info=True)
        return internal_error(e, "timeseries")


def _deprecated_endpoint(view):
    """Mark a route deprecated: `Deprecation: true` header + one WARNING per call."""

    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        logger.warning(
            "deprecated_endpoint tenant=%s path=%s user_agent=%r",
            get_tenant_from_request() or "-",
            request.path,
            (request.headers.get("User-Agent") or "-")[:200],
        )
        resp = make_response(view(*args, **kwargs))
        resp.headers["Deprecation"] = "true"
        return resp

    return wrapper


@app.route("/api/weather/gdd", methods=["GET"])
@require_auth
@_deprecated_endpoint
def get_weather_gdd():
    """Accumulated Growing Degree Days for a parcel from daily Tmin/Tmax."""
    ctx = _resolve_tenant_context()
    if isinstance(ctx, tuple):
        return ctx
    tenant_id = ctx

    season_start = request.args.get("season_start")
    base_temp = request.args.get("base_temp")  # lgtm[py/reflected-xss]
    upper_cutoff = request.args.get("upper_cutoff")  # lgtm[py/reflected-xss]
    lat = request.args.get("lat", type=float)
    lon = request.args.get("lon", type=float)
    parcel_id = request.args.get("parcel_id")

    if not season_start:
        return jsonify({"error": "season_start is required (ISO date)"}), 400
    if not base_temp:
        return jsonify({"error": "base_temp is required (float, °C)"}), 400
    try:
        base_temp_f = float(base_temp)
    except (ValueError, TypeError):
        return jsonify({"error": "base_temp must be a number"}), 400

    upper_cutoff_f: Optional[float] = 30.0
    if upper_cutoff:
        try:
            upper_cutoff_f = float(upper_cutoff)
        except (ValueError, TypeError):
            return jsonify({"error": "upper_cutoff must be a number"}), 400

    if not _SAFE_DATE_RE.match(season_start):
        return jsonify({"error": "season_start must be ISO date (YYYY-MM-DD)"}), 400
    try:
        start_dt = parse_datetime(season_start)
    except Exception:
        return jsonify({"error": "Invalid season_start date"}), 400

    end_dt = datetime.utcnow()
    if start_dt >= end_dt:
        return jsonify({"error": "season_start must be in the past"}), 400

    try:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute("SELECT set_config('app.current_tenant', %s, true)", (tenant_id,))
            except Exception as e:
                logger.warning(f"Failed to set RLS tenant context for {tenant_id}: {e}")

            use_lat, use_lon = lat, lon
            if use_lat is None and use_lon is None and parcel_id:
                try:
                    import httpx as _httpx
                    orion_url = os.getenv("ORION_URL", "http://orion-ld-service:1026")
                    ctx_url = os.getenv("CONTEXT_URL", "http://api-gateway-service:5000/ngsi-ld-context.json")
                    orion_headers = {
                        "NGSILD-Tenant": tenant_id,
                        "Fiware-Service": tenant_id,
                        "Link": f'<{ctx_url}>; rel="http://www.w3.org/ns/json-ld#context"; type="application/ld+json"',
                    }
                    entity_url = f"{orion_url}/ngsi-ld/v1/entities/{parcel_id}?options=keyValues"
                    resp = _httpx.get(entity_url, headers=orion_headers, timeout=5.0)
                    if resp.status_code == 200:
                        ent = resp.json()
                        loc = ent.get("location")
                        if isinstance(loc, dict) and loc.get("type") == "Point":
                            coords = loc.get("coordinates", [])
                            if len(coords) == 2:
                                use_lon, use_lat = float(coords[0]), float(coords[1])
                except Exception as e:
                    logger.warning(f"Failed to resolve parcel {parcel_id} from Orion: {e}")

            row_filter = (
                "e.tenant_id = %s AND e.entity_type = ANY(%s)"
                " AND e.observed_at >= %s AND e.observed_at < %s"
            )
            filter_params: List[Any] = [
                tenant_id,
                list(WEATHER_OBSERVED_ENTITY_TYPES),
                start_dt,
                end_dt,
            ]
            no_station = False
            if use_lat is not None and use_lon is not None:
                # Nearest WeatherObserved entity of the tenant; the closed-day
                # `-daily` twin belongs to the same parcel.
                nearest = (
                    nearest_weather_entity(
                        cursor, tenant_id, use_lat, use_lon, start_dt, end_dt
                    )
                    if nearest_weather_entity
                    else None
                )
                if nearest:
                    base = nearest[: -len("-daily")] if nearest.endswith("-daily") else nearest
                    row_filter += " AND e.entity_id = ANY(%s)"
                    filter_params.append([base, f"{base}-daily"])
                else:
                    no_station = True

            daily_rows = []
            if not no_station:
                # Per entity and UTC day: the -daily row's tempMin/tempMax when
                # present, else min/max of the live airTemperature readings.
                tmin_v = _weather_value_sql("temp_min")
                tmax_v = _weather_value_sql("temp_max")
                air_v = _weather_value_sql("temp_avg")
                daily_query = f"""
                    WITH per_entity AS (
                        SELECT (e.observed_at AT TIME ZONE 'UTC')::date AS obs_date,
                               regexp_replace(e.entity_id, '-daily$', '') AS base_id,
                               AVG({tmin_v}) AS d_min,
                               AVG({tmax_v}) AS d_max,
                               MIN({air_v}) AS a_min,
                               MAX({air_v}) AS a_max
                        FROM telemetry_events e
                        WHERE {row_filter}
                        GROUP BY 1, 2
                    )
                    SELECT obs_date,
                           AVG(COALESCE(d_min, a_min)) AS tmin,
                           AVG(COALESCE(d_max, a_max)) AS tmax
                    FROM per_entity
                    WHERE COALESCE(d_min, a_min) IS NOT NULL
                      AND COALESCE(d_max, a_max) IS NOT NULL
                    GROUP BY obs_date
                    ORDER BY obs_date ASC
                """
                cursor.execute(daily_query, filter_params)
                daily_rows = cursor.fetchall()

            cursor.close()

        total_gdd = 0.0
        days_count = 0
        for row in daily_rows:
            tmin = float(row["tmin"])
            tmax = float(row["tmax"])
            capped_tmax = min(tmax, upper_cutoff_f)
            avg_temp = (capped_tmax + tmin) / 2.0
            daily_gdd = max(0.0, avg_temp - base_temp_f)
            total_gdd += daily_gdd
            days_count += 1

        mean_daily = round(total_gdd / days_count, 2) if days_count > 0 else 0.0

        # Days without data are reported, never filled.
        seen_days = {row["obs_date"] for row in daily_rows}
        missing_days = []
        day = start_dt.date()
        while day <= end_dt.date():
            if day not in seen_days:
                missing_days.append(day.isoformat())
            day += timedelta(days=1)

        return gdd_json_response(
            gdd_total=total_gdd,
            mean_daily_gdd=mean_daily,
            days_count=days_count,
            missing_days=missing_days,
        )

    except Exception as e:
        logger.error(f"Error computing GDD: {e}", exc_info=True)
        return jsonify({"error": "Internal error computing GDD"}), 500


# Observation read API (/api/observations/*): routes live in the observations package.
from observations.routes import register as _register_observation_routes  # noqa: E402

_register_observation_routes(
    app,
    require_auth=require_auth,
    resolve_tenant=_resolve_tenant_context,
    get_connection=lambda: get_db_connection(),
    internal_error=lambda e, ctx: internal_error(e, ctx),
)


if __name__ == "__main__":
    port = int(os.getenv("PORT", 5000))
    debug = os.getenv("DEBUG", "false").lower() == "true"
    app.run(host="0.0.0.0", port=port, debug=debug)
