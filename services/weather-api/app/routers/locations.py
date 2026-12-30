"""
GET /api/weather/locations — list tenant weather locations.
POST /api/weather/locations — create weather location.
GET /api/weather/municipality/near — nearest municipality to coordinates.
"""

from common.tenant_constants import SHARED_TENANT
import json
import logging
from typing import Optional

import requests
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from psycopg2.extras import RealDictCursor

from app.auth import require_auth, require_auth_optional
from app.deps import get_db_connection

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/weather", tags=["locations"])


@router.get("/locations")
def get_weather_locations(
    tenant_id: str = Depends(require_auth_optional),
):
    """Get weather locations configured for the tenant."""
    if not tenant_id:
        tenant_id = SHARED_TENANT

    try:
        with get_db_connection(tenant_id) as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute(
                """
                SELECT
                    twl.id,
                    twl.municipality_code,
                    COALESCE(twl.location_name, cm.name) as municipality_name,
                    COALESCE(twl.latitude, cm.latitude) as latitude,
                    COALESCE(twl.longitude, cm.longitude) as longitude,
                    twl.location_name,
                    twl.station_id,
                    twl.label,
                    twl.is_primary,
                    twl.metadata
                FROM tenant_weather_locations twl
                LEFT JOIN catalog_municipalities cm ON cm.ine_code = twl.municipality_code
                WHERE twl.tenant_id = %s
                ORDER BY twl.is_primary DESC, twl.created_at DESC
                """,
                (tenant_id,),
            )
            locations = cur.fetchall()
            cur.close()

        return {"locations": [dict(loc) for loc in locations]}
    except Exception as e:
        logger.error(f"Error getting weather locations: {e}")
        return JSONResponse({"error": "Database error"}, status_code=500)


# Default search radius when the caller sends none. Beyond it a centroid of the
# catalog is not a credible answer for "which municipality is this point in".
DEFAULT_MUNICIPALITY_RADIUS_KM = 25.0
MAX_MUNICIPALITY_RADIUS_KM = 200.0
# catalog_municipalities is keyed by the Spanish INE code: every row is in Spain.
CATALOG_COUNTRY_CODE = "ES"


@router.get("/municipality/near")
def get_nearest_municipality(
    tenant_id: str = Depends(require_auth_optional),
    latitude: Optional[float] = Query(None, ge=-90, le=90),
    longitude: Optional[float] = Query(None, ge=-180, le=180),
    max_distance_km: float = Query(
        DEFAULT_MUNICIPALITY_RADIUS_KM, gt=0, le=MAX_MUNICIPALITY_RADIUS_KM
    ),
):
    """Nearest catalog municipality within ``max_distance_km`` of the coordinates.

    Returns ``{"municipality": {...}}`` with ``country_code`` when a catalog
    centroid lies within the radius, and ``{"municipality": null}`` (200) when
    none does: no municipality is known for that point.

    Known limit: the catalog holds Spanish municipalities only and the match is
    by distance to the municipality centroid, not by boundary. A point outside
    Spain but within the radius of a Spanish centroid (e.g. near the Pyrenean
    border) still resolves to that Spanish municipality.
    """
    if not tenant_id:
        tenant_id = SHARED_TENANT

    if latitude is None or longitude is None:
        return JSONResponse(
            {"error": "latitude and longitude are required"}, status_code=400
        )

    try:
        with get_db_connection(tenant_id) as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute(
                """
                WITH p AS (
                    SELECT ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography AS g
                )
                SELECT
                    ine_code, name, province, autonomous_community,
                    latitude, longitude,
                    ST_Distance(
                        ST_SetSRID(ST_MakePoint(longitude, latitude), 4326)::geography,
                        p.g
                    ) / 1000.0 as distance_km
                FROM catalog_municipalities, p
                WHERE latitude IS NOT NULL AND longitude IS NOT NULL
                  AND ST_DWithin(
                        ST_SetSRID(ST_MakePoint(longitude, latitude), 4326)::geography,
                        p.g,
                        %s * 1000.0
                  )
                ORDER BY distance_km
                LIMIT 1
                """,
                (longitude, latitude, max_distance_km),
            )
            municipality = cur.fetchone()
            cur.close()

        if not municipality:
            return {"municipality": None}
        result = dict(municipality)
        result["country_code"] = CATALOG_COUNTRY_CODE
        return {"municipality": result}
    except Exception as e:
        logger.error(f"Error finding nearest municipality: {e}")
        return JSONResponse({"error": "Database error"}, status_code=500)


@router.post("/locations")
def create_weather_location(
    request: Request,
    tenant_id: str = Depends(require_auth),
):
    """Create a new weather location for the tenant.

    Accepts either:
    - municipality_code (legacy, Spain-only)
    - latitude + longitude + location_name (international)

    At least one variant must be provided.
    """
    try:
        data = request.json()
    except Exception:
        return JSONResponse(
            {"error": "Invalid JSON body"}, status_code=400
        )

    municipality_code = data.get("municipality_code")
    latitude = data.get("latitude")
    longitude = data.get("longitude")
    location_name = data.get("location_name")
    is_primary = data.get("is_primary", False)
    label = data.get("label") or location_name
    station_id = data.get("station_id")
    metadata = data.get("metadata", {})

    # Validate: at least one location variant
    has_coords = latitude is not None and longitude is not None
    if not municipality_code and not has_coords:
        return JSONResponse(
            {"error": "Either municipality_code or (latitude, longitude) is required"},
            status_code=400,
        )

    try:
        with get_db_connection(tenant_id) as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)

            # Resolve location_name from catalog if only municipality_code given
            if municipality_code and not location_name:
                cur.execute(
                    "SELECT name, latitude, longitude FROM catalog_municipalities WHERE ine_code = %s",
                    (municipality_code,),
                )
                muni = cur.fetchone()
                if muni:
                    location_name = location_name or muni.get("name")
                    if not has_coords:
                        latitude = muni.get("latitude")
                        longitude = muni.get("longitude")

            # If setting as primary, unset other primary locations
            if is_primary:
                cur.execute(
                    "UPDATE tenant_weather_locations SET is_primary = false WHERE tenant_id = %s",
                    (tenant_id,),
                )

            # Insert new location (handle nullable municipality_code in ON CONFLICT)
            if municipality_code:
                cur.execute(
                    """
                    INSERT INTO tenant_weather_locations
                    (tenant_id, municipality_code, latitude, longitude,
                     location_name, station_id, label, is_primary, metadata)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (tenant_id, municipality_code)
                    DO UPDATE SET
                        latitude = EXCLUDED.latitude,
                        longitude = EXCLUDED.longitude,
                        location_name = EXCLUDED.location_name,
                        station_id = EXCLUDED.station_id,
                        label = EXCLUDED.label,
                        is_primary = EXCLUDED.is_primary,
                        metadata = EXCLUDED.metadata,
                        updated_at = CURRENT_TIMESTAMP
                    RETURNING id, municipality_code, latitude, longitude,
                              location_name, station_id, label, is_primary,
                              metadata, created_at, updated_at
                    """,
                    (
                        tenant_id, municipality_code, latitude, longitude,
                        location_name, station_id, label, is_primary,
                        json.dumps(metadata),
                    ),
                )
            else:
                # Coordinate-only location — no municipality_code, no conflict target
                cur.execute(
                    """
                    INSERT INTO tenant_weather_locations
                    (tenant_id, latitude, longitude, location_name,
                     station_id, label, is_primary, metadata)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id, municipality_code, latitude, longitude,
                              location_name, station_id, label, is_primary,
                              metadata, created_at, updated_at
                    """,
                    (
                        tenant_id, latitude, longitude, location_name,
                        station_id, label, is_primary, json.dumps(metadata),
                    ),
                )

            result = cur.fetchone()
            conn.commit()

            if not result:
                return JSONResponse({"error": "Failed to create location"}, status_code=500)

            return JSONResponse({"location": dict(result)}, status_code=201)

    except Exception as e:
        logger.error(f"Error creating weather location: {e}")
        return JSONResponse({"error": "Database error"}, status_code=500)
