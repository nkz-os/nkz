"""
TimescaleClient — typed read-only client for the platform timeseries store.

Design constraint (defense in depth): tenant isolation lives in the
`timeseries-reader-service`, which owns Postgres RLS and is the only service
holding DB credentials. Module backends MUST NOT open direct DB connections —
they go through HTTP to that service, and the SDK auto-injects the canonical
tenant headers so a module cannot accidentally read another tenant's data.

Usage:
    from nkz_platform_sdk import ModuleApp, AuthContext

    app = ModuleApp(id="soil-health")

    @app.get("/parcels/{pid}/moisture")
    async def moisture(pid: str, ctx: AuthContext = app.auth()):
        ts = app.timescale(ctx)
        return await ts.query(
            entity_id=f"urn:ngsi-ld:AgriParcel:{pid}",
            attribute="soilMoisture",
            since="2026-05-01T00:00:00Z",
        )
"""

import os
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urljoin

import httpx

from nkz_platform_sdk.orion import _path_id


def _iso(value: str | datetime) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _http_retries() -> int:
    """Connection-level retry count for the async httpx transport.

    NKZ_HTTP_RETRIES (default 3). httpx.AsyncHTTPTransport retries only
    retry connection-establishment errors, not response statuses.
    """
    return int(os.getenv("NKZ_HTTP_RETRIES", "3"))


class TimescaleClient:
    """Read-only timeseries client scoped to a single tenant.

    All calls go through `timeseries-reader-service`, which enforces
    Postgres row-level security based on the injected tenant headers.
    """

    def __init__(
        self,
        tenant_id: str,
        base_url: str | None = None,
    ):
        self.tenant_id = tenant_id
        self.base_url = base_url or os.getenv(
            "TIMESERIES_READER_URL",
            "http://timeseries-reader-service:5000",
        )
        transport = httpx.AsyncHTTPTransport(retries=_http_retries())
        self._client = httpx.AsyncClient(timeout=30.0, transport=transport)

    def _headers(self) -> dict[str, str]:
        return {
            "X-Tenant-ID": self.tenant_id,
            "NGSILD-Tenant": self.tenant_id,
            "Fiware-Service": self.tenant_id,
            "Content-Type": "application/json",
        }

    def _url(self, path: str) -> str:
        return urljoin(f"{self.base_url}/", path.lstrip("/"))

    async def query(
        self,
        entity_id: str,
        attribute: str,
        since: str | datetime,
        until: str | datetime | None = None,
        limit: int = 1000,
    ) -> list[dict[str, Any]]:
        """Fetch a single attribute timeseries for a single entity.

        Returns a list of `{"ts": iso8601, "value": float}` points, oldest first.
        Non-numeric points are silently filtered out.
        """
        # The reader identifies the series by URN in the PATH and requires both
        # bounds; `attrs` is its parameter name, not `attribute`. The v1 route
        # (/api/timeseries/entities/<id>/data) is deliberately not used: it
        # validates `attribute` against a weather-column whitelist and rejects
        # telemetry measurement names with 400. v2 resolves the series kind from
        # the URN instead.
        params: dict[str, Any] = {
            "time_from": _iso(since),
            "time_to": _iso(until) if until is not None else _now_iso(),
            "attrs": attribute,
            "limit": limit,
        }
        resp = await self._client.get(
            self._url(f"/api/timeseries/v2/entities/{_path_id(entity_id)}/data"),
            params=params,
            headers=self._headers(),
        )
        resp.raise_for_status()
        return _rows_from_columnar(resp.json(), attribute)

    async def query_aggregate(
        self,
        body: dict[str, Any],
    ) -> dict[str, Any]:
        """Run a multi-series aggregation against `/api/timeseries/v2/query`.

        The body is forwarded verbatim — see timeseries-reader-service for the
        accepted shape (entityIds, attributes, aggregation window, etc.).
        """
        resp = await self._client.post(
            self._url("/api/timeseries/v2/query"),
            json=body,
            headers=self._headers(),
        )
        resp.raise_for_status()
        return resp.json()

    async def close(self) -> None:
        await self._client.aclose()


def _now_iso() -> str:
    """Upper bound for an open-ended query — the reader requires `time_to`."""
    return datetime.now(timezone.utc).isoformat()


def _rows_from_columnar(raw: Any, attribute: str) -> list[dict[str, Any]]:
    """Turn the reader's columnar payload into oldest-first `{ts, value}` rows.

    v2 answers `{"timestamps": [...], "attributes": {name: [...]}}`. Columns can
    be ragged, so pair by index and drop the unpaired tail rather than raising.
    Non-numeric and null readings are dropped, as callers expect floats.
    """
    if not isinstance(raw, dict):
        return []
    timestamps = raw.get("timestamps") or []
    values = (raw.get("attributes") or {}).get(attribute)
    if not isinstance(values, list):
        return []

    rows: list[dict[str, Any]] = []
    for ts, value in zip(timestamps, values):
        if ts is None or value is None:
            continue
        try:
            rows.append({"ts": ts, "value": float(value)})
        except (TypeError, ValueError):
            continue
    return rows
