"""
GET /api/weather/alerts — active weather alerts from Orion-LD.

Migrated from direct PostgreSQL read to Orion-LD query (2026-06-05).
WeatherAlert entities live in tenant 'shared' (alerts are geographic,
cross-tenant). For historical alerts, future work will query TimescaleDB
via the telemetry subscription pipeline.
"""

from common.tenant_constants import SHARED_TENANT
import logging
from datetime import datetime, timezone
from typing import Optional

import requests
from fastapi import APIRouter, Depends, Path, Query
from fastapi.responses import JSONResponse

from app.auth import require_auth
from app.config import settings
from app.geo import active_alert_filter, parcel_centroid
from app.routers.parcels import check_parcel_id
from common.api_errors import fastapi_internal_error
from common.ngsi_headers import inject_fiware_headers

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/weather", tags=["alerts"])


def _broker_error(status: int) -> JSONResponse:
    """The broker refused the read: unknown, never "no alerts" (readers close alerts on an empty list)."""
    return JSONResponse({"error": f"Context broker returned {status}"}, status_code=502)


def _no_alert_store(resp) -> bool:
    """The broker creates a tenant with its first entity: no shared tenant means no alert was ever stored."""
    if resp.status_code != 404:
        return False
    try:
        return str(resp.json().get("type", "")).endswith("/NonExistingTenant")
    except (ValueError, AttributeError):
        return False


def _orion_headers(tenant_id: str) -> dict:
    """Build Orion-LD headers with tenant context and JSON-LD Link header."""
    return inject_fiware_headers({}, tenant=tenant_id, has_context_in_body=False)


@router.get("/alerts")
def get_weather_alerts(
    tenant_id: str = Depends(require_auth),
    municipality_code: Optional[str] = Query(None),
    alert_type: Optional[str] = Query(None),
):
    """
    Get active weather alerts from Orion-LD (WeatherAlert entities).

    Queries tenant 'shared' — alerts are geographic (by AEMET zone),
    affecting all tenants in that area. Returns current-state only
    (validTo > now). For historical alerts, query TimescaleDB directly.

    Optional query params:
    - municipality_code: filter by INE municipality code
    - alert_type: filter by severity (minor, moderate, severe)
    """
    try:
        headers = _orion_headers(SHARED_TENANT)  # alerts live in shared tenant

        # Filter: only alerts that haven't expired (validTo > now)
        now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

        params: dict = {
            "type": "WeatherAlert",
            "q": f'validTo>"{now_iso}"',
            "options": "keyValues",
            "limit": 100,
        }

        resp = requests.get(
            f"{settings.orion_url}/ngsi-ld/v1/entities",
            params=params,
            headers=headers,
            timeout=10,
        )

        if _no_alert_store(resp):
            return {"alerts": [], "count": 0, "source": "orion-ld"}
        if resp.status_code != 200:
            logger.warning(
                f"Orion-LD alerts query returned {resp.status_code}: {resp.text[:200]}"
            )
            return _broker_error(resp.status_code)

        raw = resp.json()
        if isinstance(raw, dict):
            alerts = [raw]
        elif isinstance(raw, list):
            alerts = raw
        else:
            alerts = []

        # Optional: filter by municipality_code
        if municipality_code:
            alerts = [
                a
                for a in alerts
                if a.get("municipalityCode", {}).get("value", "") == municipality_code
                if isinstance(a.get("municipalityCode"), dict)
            ]

        # Optional: filter by severity (subCategory)
        if alert_type:
            alerts = [
                a
                for a in alerts
                if alert_type.lower() in [
                    s.lower()
                    for s in (
                        a.get("subCategory", {}).get("value", [])
                        if isinstance(a.get("subCategory"), dict)
                        else []
                    )
                ]
            ]

        # Sort by severity (critical first) and validFrom (newest first)
        severity_order = {"severe": 0, "moderate": 1, "minor": 2, "informational": 3}
        alerts.sort(
            key=lambda a: (
                severity_order.get(
                    (
                        a.get("severity", {}).get("value", "")
                        if isinstance(a.get("severity"), dict)
                        else ""
                    ),
                    99,
                ),
            )
        )

        return {"alerts": alerts, "count": len(alerts), "source": "orion-ld"}

    except Exception as e:
        fastapi_internal_error(e, "weather_alerts", user_message="Failed to query alerts")


@router.get("/parcel/{parcel_id}/alerts")
def get_parcel_alerts(
    parcel_id: str = Path(...),
    tenant_id: str = Depends(require_auth),
):
    """Active WeatherAlerts (validTo>now) whose zone geometry contains the parcel.

    Parcel geometry is read from the caller's tenant store; alerts are geo-queried
    in tenant 'shared' (georel=intersects, Point = parcel centroid).
    """
    check_parcel_id(parcel_id)
    try:
        # 1. Fetch the parcel from the caller's tenant store to get its geometry.
        p_headers = _orion_headers(tenant_id)
        p_resp = requests.get(
            f"{settings.orion_url}/ngsi-ld/v1/entities/{parcel_id}",
            params={"options": "keyValues"},
            headers=p_headers,
            timeout=10,
        )
        if p_resp.status_code == 404:
            return JSONResponse({"error": "Parcel not found"}, status_code=404)
        if p_resp.status_code != 200:
            logger.warning(
                "parcel-alerts parcel read %s: %s",
                p_resp.status_code,
                p_resp.text[:200],
            )
            return _broker_error(p_resp.status_code)

        centroid = parcel_centroid(p_resp.json())
        if not centroid:
            return {"alerts": [], "count": 0, "source": "orion-ld"}
        lon, lat = centroid

        # 2. Geo-query active alerts in tenant 'shared'.
        now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        a_headers = _orion_headers(SHARED_TENANT)
        a_resp = requests.get(
            f"{settings.orion_url}/ngsi-ld/v1/entities",
            params={
                "type": "WeatherAlert",
                "georel": "intersects",
                "geometry": "Point",
                "coordinates": f"[{lon},{lat}]",
                "geoproperty": "location",
                "q": active_alert_filter(now_iso),
                "options": "keyValues",
                "limit": 100,
            },
            headers=a_headers,
            timeout=10,
        )
        if _no_alert_store(a_resp):
            return {"alerts": [], "count": 0, "source": "orion-ld"}
        if a_resp.status_code != 200:
            logger.warning(
                "parcel-alerts geo-query %s: %s",
                a_resp.status_code,
                a_resp.text[:200],
            )
            return _broker_error(a_resp.status_code)

        raw = a_resp.json()
        if isinstance(raw, dict):
            alerts = [raw]
        elif isinstance(raw, list):
            alerts = raw
        else:
            alerts = []
        return {"alerts": alerts, "count": len(alerts), "source": "orion-ld"}

    except Exception as e:
        fastapi_internal_error(
            e, "parcel_alerts", user_message="Failed to query parcel alerts"
        )
