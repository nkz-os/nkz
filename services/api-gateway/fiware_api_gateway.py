#!/usr/bin/env python3
# =============================================================================
# FIWARE API Gateway - NGSI-LD Production Service
# =============================================================================

import os
import json
import logging
import sys
import time
from flask import Flask, Response, g, request, jsonify, make_response
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.middleware.proxy_fix import ProxyFix
from flask_cors import cross_origin
import jwt
import requests

# Module routes blueprint
from module_routes import module_bp
from storage_routes import storage_bp
from module_csp import is_entity_type_allowed, is_timeseries_allowed
import psycopg2
from psycopg2.extras import RealDictCursor
from datetime import datetime, timezone
import hashlib
import hmac
import threading
import uuid
import boto3
import re
import ipaddress
from collections import OrderedDict, defaultdict, deque
from urllib.parse import unquote

# Configure logging FIRST
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class PatSanitizingFilter(logging.Filter):
    """Redact nkz_pat_ tokens from log records."""

    _pat_re = re.compile(r"nkz_pat_[A-Za-z0-9_-]{32,}")
    _dl_re = re.compile(r"nkz_dl_[A-Za-z0-9_-]{20,}")

    @classmethod
    def _redact(cls, text):
        text = cls._pat_re.sub("nkz_pat_[REDACTED]", text)
        return cls._dl_re.sub("nkz_dl_[REDACTED]", text)

    def filter(self, record):
        if isinstance(record.msg, str):
            record.msg = self._redact(record.msg)
        if record.args:
            if isinstance(record.args, dict):
                record.args = {
                    k: self._redact(v) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
            else:
                record.args = tuple(
                    self._redact(a) if isinstance(a, str) else a
                    for a in record.args
                )
        return True


# A filter on a logger only sees records made by that very logger, so attach it
# to the root logger and to every handler it has: records from named loggers
# (this module's `logger`) reach the handlers, not the root logger's filters.
logging.getLogger().addFilter(PatSanitizingFilter())
for _root_handler in logging.getLogger().handlers:
    _root_handler.addFilter(PatSanitizingFilter())


# CORS configuration
_cors_env_raw = os.getenv("CORS_ORIGINS")
if _cors_env_raw is None:
    logger.critical(
        "CORS_ORIGINS is not set: using local-development origins only, so every "
        "cookie-authenticated browser mutation from another origin will be rejected"
    )
_cors_env = _cors_env_raw or "http://localhost:3000,http://localhost:5173"
ALLOWED_ORIGINS = {o.strip() for o in _cors_env.split(",") if o.strip()}
_cors_origins = list(ALLOWED_ORIGINS)
if not ALLOWED_ORIGINS:
    logger.critical(
        "CORS_ORIGINS is empty: every cookie-authenticated browser mutation will be rejected"
    )

# Add common directory to path for keycloak_auth and tenant_utils
# Try both relative path (for local dev) and absolute path (for Docker)
common_paths = [os.path.join(os.path.dirname(__file__), "..", "common"), "/common"]
for path in common_paths:
    if os.path.exists(path) and path not in sys.path:
        sys.path.insert(0, path)

from api_errors import internal_error  # noqa: E402
from log_helpers import redact  # noqa: E402
from hash_utils import api_key_digest, salted_credential_digest  # noqa: E402
from proxy_helpers import safe_json_proxy_response  # noqa: E402
from ngsi_payload_guard import shorthand_null_attributes  # noqa: E402
from entity_type_guard import EntityTypeGuard, declared_types  # noqa: E402
from ngsi_read_guard import (  # noqa: E402
    InvalidQuery,
    entity_params,
    list_params,
    percent_decoded,
    query_body,
    query_params,
    types_params,
    valid_entity_path,
)
from ngsi_write_guard import attribute_problem, valid_write  # noqa: E402
from device_guard import is_registered_device_id  # noqa: E402
from parcel_guard import (  # noqa: E402
    creates_parcel_id,
    creates_plant_id,
    declares_parcel,
    declares_plant,
    is_parcel_id,
)

# Import Keycloak authentication
try:
    from keycloak_auth import (
        validate_keycloak_token,
        TokenValidationError,
        extract_tenant_id,
        generate_hmac_signature,
        get_request_token,
    )

    KEYCLOAK_AUTH_AVAILABLE = True
except ImportError as e:
    logger.error(f"Failed to import keycloak_auth: {e}")
    KEYCLOAK_AUTH_AVAILABLE = False

    def get_request_token():
        auth_header = request.headers.get("Authorization")
        if auth_header and auth_header.startswith("Bearer "):
            return auth_header.split(" ")[1]
        return request.cookies.get("nkz_token")


try:
    from gateway_pat import (
        is_pat_token,
        obtain_gateway_service_jwt,
        resolve_pat_info,
        resolve_pat_tenant_id,
    )
except ImportError:
    is_pat_token = lambda t: False  # noqa: E731

    def obtain_gateway_service_jwt():
        return None

    def resolve_pat_info(raw, base):
        return None

    def resolve_pat_tenant_id(raw, base):
        return None


# Built once: the lists are read at import and a guard that cannot load them
# lets everything through (and says so), so startup never fails on it.
ENTITY_TYPE_GUARD = EntityTypeGuard.from_env("api-gateway")

app = Flask(__name__)
# Cap request bodies: unbounded uploads are a trivial memory-DoS vector
app.config["MAX_CONTENT_LENGTH"] = int(
    os.getenv("MAX_CONTENT_LENGTH_BYTES", str(16 * 1024 * 1024))
)
# Trust X-Forwarded-For from Traefik (needed for GitHub Actions IP allowlist)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)


@app.errorhandler(requests.exceptions.Timeout)
def _upstream_timeout(_e):
    return jsonify({"error": "Upstream service timeout"}), 504

# CORS: Handled by Traefik Middleware at infrastructure level

# Configuration - All environment variables are REQUIRED for security
POSTGRES_URL = os.getenv("POSTGRES_URL")
ORION_URL = os.getenv("ORION_URL")
if not ORION_URL:
    raise ValueError("ORION_URL environment variable is required")

KEYCLOAK_URL = os.getenv("KEYCLOAK_URL")
if not KEYCLOAK_URL:
    raise ValueError("KEYCLOAK_URL environment variable is required")

CONTEXT_URL = os.getenv("CONTEXT_URL")
if not CONTEXT_URL:
    raise ValueError("CONTEXT_URL environment variable is required")

# CONTEXT_URL is what Orion-LD resolves, usually an in-cluster address that clients
# outside the cluster cannot reach. When set, NGSI-LD responses name this public copy
# of the same file instead. Empty keeps responses untouched.
PUBLIC_CONTEXT_URL = os.getenv("PUBLIC_CONTEXT_URL", "").strip()

GEOSERVER_URL = os.getenv("GEOSERVER_URL", "http://geoserver-service:8080")
TENANT_WEBHOOK_URL = os.getenv("TENANT_WEBHOOK_URL", "http://tenant-webhook:8080")
ENTITY_MANAGER_URL = os.getenv("ENTITY_MANAGER_URL", "http://entity-manager:5000")
DATAHUB_BFF_URL = os.getenv("DATAHUB_BFF_URL", "http://datahub-bff-service:8000")
TENANT_USER_API_URL = os.getenv("TENANT_USER_API_URL", "http://tenant-user-api:5000")
CADASTRAL_API_URL = os.getenv("CADASTRAL_API_URL", "http://catastro-spain-api-service:5000")
SDM_INTEGRATION_URL = os.getenv(
    "SDM_INTEGRATION_URL", "http://sdm-integration-service:5000"
)
VEGETATION_API_URL = os.getenv(
    "VEGETATION_API_URL", "http://vegetation-prime-api-service:8000"
)
WEATHER_API_URL = os.getenv("WEATHER_API_URL", "http://weather-api-service:8000")
WEATHER_MAP_API_URL = os.getenv("WEATHER_MAP_API_URL", "http://weather-map-backend:8080")
HYDROLOGY_API_URL = os.getenv("HYDROLOGY_API_URL", "http://hydrology-api-service:8000")
ELEVATION_API_URL = os.getenv("ELEVATION_API_URL", "http://elevation-api-service:80")
GEOCODE_URL = os.getenv("GEOCODE_URL", "https://photon.komoot.io")
INTELLIGENCE_API_URL = os.getenv(
    "INTELLIGENCE_API_URL", "http://intelligence-api-service:8000"
)
AGRIENERGY_API_URL = os.getenv(
    "AGRIENERGY_API_URL", "http://agrienergy-api-service:8000"
)
N8N_NKZ_API_URL = os.getenv("N8N_NKZ_API_URL", "http://n8n-nkz-api-service:8000")
# The virtual host the per-tenant n8n proxy answers on. Empty disables the
# route: an installation that does not run per-tenant n8n should not have it
# responding at all, and no default can name anyone's deployment.
N8N_PROXY_HOST = os.getenv("N8N_PROXY_HOST", "").strip().lower()

# Single-tenant installations may name the tenant to serve when a request
# arrives without enough context to identify one. Empty means refuse, because
# guessing hands one tenant's workflows to another.
N8N_DEFAULT_TENANT = os.getenv("N8N_DEFAULT_TENANT", "").strip().lower()
LIDAR_API_URL = os.getenv("LIDAR_API_URL", "http://lidar-api-service:80")
BIOORCHESTRATOR_API_URL = os.getenv(
    "BIOORCHESTRATOR_API_URL", "http://bioorchestrator-api-service:8420"
)
CROP_HEALTH_API_URL = os.getenv(
    "CROP_HEALTH_API_URL", "http://crop-health-api-service:8000"
)
GREENHOUSE_DT_URL = os.getenv(
    "GREENHOUSE_DT_URL", "http://greenhouse-dt-backend:8420"
)
FIELD_OPERATIONS_API_URL = os.getenv(
    "FIELD_OPERATIONS_API_URL", "http://field-operations-api-service:8420"
)
CARBON_API_URL = os.getenv(
    "CARBON_API_URL", "http://carbon-api-service:8000"
)
ROBOTICS_API_URL = os.getenv("ROBOTICS_API_URL", "http://robotics-api-service:80")
ROUTING_API_URL = os.getenv(
    "ROUTING_API_URL", "http://nkz-module-gis-routing-service:8000"
)
SOIL_API_URL = os.getenv("SOIL_API_URL", "http://soil-module-service:8000")
JD_CONNECT_URL = os.getenv("JD_CONNECT_URL", "http://jd-connect-service:8000")
AGENT_API_URL = os.getenv(
    "AGENT_API_URL", "http://agent-backend-service.nekazari.svc.cluster.local:8000"
)
ZULIP_SERVICE_URL = os.getenv("ZULIP_SERVICE_URL", "http://zulip-service:80")
ZULIP_BOT_EMAIL = os.getenv("ZULIP_BOT_EMAIL", "")
ZULIP_BOT_API_KEY = os.getenv("ZULIP_BOT_API_KEY", "")
# Host header for the Zulip vhost. No default can name an installation, and
# an empty one simply forwards without overriding it.
ZULIP_HOST = os.getenv("ZULIP_HOST", "")


def _zulip_host_header() -> dict:
    """Host override for the Zulip vhost, omitted when none is configured.

    Sending an empty Host is worse than sending none: the upstream sees a
    malformed request instead of routing by the URL it was given.
    """
    return {"Host": ZULIP_HOST} if ZULIP_HOST else {}

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
REQUESTS_PER_MINUTE = int(
    os.getenv("REQUESTS_PER_MINUTE", "120")
)  # Default: 60 req/min per tenant
# The session cookie is host-only on purpose. A ``Domain`` attribute would hand
# it to every sibling subdomain of the installation, some of which run
# tenant-controlled code; there is deliberately no knob to widen it.
SESSION_COOKIE = "nkz_token"


def _cookies_for_upstream() -> dict:
    """Browser cookies an upstream may see.

    Identity reaches upstreams as ``Authorization`` + ``X-Auth-Signature``;
    the session cookie itself never does. A tenant-controlled upstream (an
    automation workflow echoing request headers) must not be able to read it.
    """
    return {k: v for k, v in request.cookies.items() if k != SESSION_COOKIE}

# Default timeout for proxied backend calls: a hung backend must never
# exhaust the gunicorn worker pool
PROXY_TIMEOUT = int(os.getenv("PROXY_TIMEOUT_SECONDS", "30"))


# =========================================================================
# Module Auto-Proxy Registry — SOTA dynamic routing via marketplace_modules
# =========================================================================

_route_cache: dict[str, dict] = {}
_route_cache_ts: float = 0.0
_ROUTE_CACHE_TTL = 300


# A module's backend_service is operator-supplied data in marketplace_modules;
# the gateway only ever proxies to a plain in-cluster service name, optionally
# namespace-qualified, with an explicit port and no path/userinfo/query. The
# host label starts with a letter (Kubernetes Service names are DNS-1035), so
# numeric or hex IP spellings such as 2130706433 or 0x7f000001 never match.
PLATFORM_NAMESPACE = os.getenv("PLATFORM_NAMESPACE", "nekazari")
_MODULE_BACKEND_URL_RE = re.compile(
    r"^http://[a-z](?:[a-z0-9-]*[a-z0-9])?"
    rf"(?:\.{re.escape(PLATFORM_NAMESPACE)}(?:\.svc(?:\.cluster\.local)?)?)?"
    r":\d{2,5}$"
)
_MODULE_API_PREFIX_RE = re.compile(r"^/api/[a-z0-9][a-z0-9/_-]*$")
# backend_mount is concatenated straight after backend_service, and
# strip_remainder_prefix is matched against the request path: both must be plain
# paths, or "@host" style values would redirect the request off the allowlisted
# service. The strip prefix may omit the leading slash (it is normalised later).
_MODULE_MOUNT_RE = re.compile(r"^/[a-z0-9][a-z0-9/_-]*$")
_MODULE_STRIP_RE = re.compile(r"^/?[a-z0-9][a-z0-9/_-]*$")


def _refresh_route_registry() -> dict[str, dict]:
    """Load active module routes from marketplace_modules.metadata JSONB."""
    global _route_cache, _route_cache_ts
    now = time.time()
    if _route_cache and (now - _route_cache_ts) < _ROUTE_CACHE_TTL:
        return _route_cache
    routes: dict[str, dict] = {}
    try:
        conn = psycopg2.connect(POSTGRES_URL, connect_timeout=3)
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            "SELECT id, metadata FROM marketplace_modules WHERE is_active = true"
        )
        for row in cur.fetchall():
            meta = row.get("metadata") or {}
            if isinstance(meta, str):
                meta = json.loads(meta)
            prefix = meta.get("api_prefix", "")
            backend = meta.get("backend_service", "")
            if not prefix or not backend:
                continue
            mount = meta.get("backend_mount") or prefix
            strip = meta.get("strip_remainder_prefix") or ""
            if not (
                all(isinstance(v, str) for v in (prefix, backend, mount, strip))
                and _MODULE_API_PREFIX_RE.match(prefix)
                and _MODULE_BACKEND_URL_RE.match(backend)
                and _MODULE_MOUNT_RE.match(mount)
                and (not strip or _MODULE_STRIP_RE.match(strip))
            ):
                logger.error(
                    "Route registry: module %s skipped, unsafe api_prefix=%r "
                    "backend_service=%r backend_mount=%r strip_remainder_prefix=%r",
                    row["id"], prefix, backend, mount, strip,
                )
                continue
            routes[prefix] = {
                "backend_service": backend,
                "backend_mount": mount,
                "module_id": row["id"],
                "requires_auth": meta.get("requires_auth", True),
                "strip_remainder_prefix": strip,
            }
        cur.close()
        conn.close()
    except Exception as exc:
        logger.warning("Route registry refresh failed: %s", exc)
    _route_cache = routes
    _route_cache_ts = now
    return routes


def _invalidate_route_registry():
    global _route_cache_ts
    _route_cache_ts = 0.0


# Set logging level
logging.getLogger().setLevel(getattr(logging, LOG_LEVEL))

# Rate limiting simple por tenant (ventana deslizante en memoria)
tenant_requests = defaultdict(deque)

# PAT scope -> allowed (method, path_prefix) tuples
PAT_SCOPE_ROUTES = {
    "timeseries": [
        ("GET", "/api/timeseries/"),
        ("POST", "/api/timeseries/"),
    ],
    "entities": [
        ("GET", "/ngsi-ld/v1/entities"),
        ("GET", "/ngsi-ld/v1/types"),
        ("POST", "/ngsi-ld/v1/entityOperations/query"),
    ],
    "export": [
        ("POST", "/api/datahub/export"),
        ("POST", "/api/datahub/timeseries/align"),
    ],
    "telemetry": [
        ("GET", "/api/devices/"),
        # Exact paths: /api/sensors/dataloggers* and /api/sensors/register expose or
        # change datalogger credentials and must never be reachable with a read-only PAT.
        ("GET", "/api/sensors", True),
        ("GET", "/api/sensors/stats", True),
    ],
}


def _scope_hint_for_path(path: str) -> str:
    """Map path to scope name for 403 hints (no info leak)."""
    if path.startswith("/api/timeseries"):
        return "timeseries"
    if path.startswith("/ngsi-ld/v1/entities") or path.startswith(
        "/ngsi-ld/v1/entityOperations"
    ):
        return "entities"
    if path.startswith("/api/datahub/export") or path.startswith(
        "/api/datahub/timeseries/align"
    ):
        return "export"
    if path.startswith("/api/devices/") or path.startswith("/api/sensors"):
        return "telemetry"
    return "unknown"


def _tenant_zulip_stream_prefix(tenant: str) -> str:
    """Canonical Zulip stream prefix for a tenant.

    Centralized so callers cannot drift. Matches the on-disk DB tenant_id
    exactly — tenant_id values are already canonical (see
    services/common/tenant_utils.py), so no extra normalization is done here.
    """
    return f"tenant-{tenant}-"


_suspended_tenant_cache: dict[str, tuple[bool, float]] = {}
_SUSPENDED_CACHE_TTL = 300  # 5 minutes


def _is_tenant_suspended(tenant_id: str) -> bool:
    """Check if a tenant is suspended, with a 5-minute cache. Fail-open on DB errors."""
    now = time.time()
    cached = _suspended_tenant_cache.get(tenant_id)
    if cached and (now - cached[1]) < _SUSPENDED_CACHE_TTL:
        return cached[0]

    try:
        postgres_url = os.getenv("POSTGRES_URL")
        if not postgres_url:
            logger.critical("POSTGRES_URL is required but not set. Refusing to start.")
            raise RuntimeError("POSTGRES_URL environment variable is required")
        conn = psycopg2.connect(postgres_url, connect_timeout=3)
        cur = conn.cursor()
        cur.execute("SELECT deleted_at FROM tenants WHERE tenant_id = %s", (tenant_id,))
        row = cur.fetchone()
        cur.close()
        conn.close()
        is_suspended = row is not None and row[0] is not None
    except Exception as e:
        logger.warning(f"Failed to check tenant suspension for {tenant_id}: {e}")
        is_suspended = False  # Fail-open

    _suspended_tenant_cache[tenant_id] = (is_suspended, now)
    return is_suspended


# ---------------------------------------------------------------------------
# GitHub Actions IP allowlist for internal CI-only endpoints
# ---------------------------------------------------------------------------

_github_actions_cache = {"ips": None, "fetched_at": 0.0}
_GH_IPS_TTL = 86400  # refresh every 24h


def _github_actions_ip_ranges():
    """Fetch GitHub Actions IP ranges from meta API, cached 24h."""
    now = time.time()
    cached = _github_actions_cache
    if cached["ips"] is not None and (now - cached["fetched_at"]) < _GH_IPS_TTL:
        return cached["ips"]
    try:
        resp = requests.get("https://api.github.com/meta", timeout=10)
        if resp.status_code == 200:
            data = resp.json()
            actions_ips = data.get("actions", [])
            logger.info(f"Loaded {len(actions_ips)} GitHub Actions IP ranges")
            _github_actions_cache["ips"] = frozenset(actions_ips)
            _github_actions_cache["fetched_at"] = now
            return _github_actions_cache["ips"]
    except Exception as e:
        logger.error(f"Failed to fetch GitHub Actions IP ranges: {e}")
    # Fail-closed: if we can't fetch, deny all
    return cached["ips"] or frozenset()


def _is_github_actions_ip(client_ip: str) -> bool:
    """Check if the given IP is within any GitHub Actions range."""
    if not client_ip:
        return False
    try:
        ip = ipaddress.ip_address(client_ip)
    except ValueError:
        return False
    for cidr in _github_actions_ip_ranges():
        try:
            if ip in ipaddress.ip_network(cidr):
                return True
        except ValueError:
            pass
    return False


# ---------------------------------------------------------------------------
# GitHub Actions OIDC JWT validation for internal CI endpoints
# Replaces IP-based allowlisting. The runner requests an OIDC token from
# token.actions.githubusercontent.com; the gateway validates the JWT
# against GitHub's JWKS and checks claims (iss, aud, repo, ref).
# ---------------------------------------------------------------------------

_GITHUB_OIDC_ISSUER = "https://token.actions.githubusercontent.com"
_GITHUB_OIDC_JWKS_URL = f"{_GITHUB_OIDC_ISSUER}/.well-known/jwks"
_GITHUB_OIDC_AUDIENCE = "nkz-publish"
# Owner of the repositories allowed to publish, set by the deployment. There is
# no default on purpose: an empty value refuses every publish, loudly.
_GITHUB_OIDC_ALLOWED_OWNER = os.getenv("OIDC_ALLOWED_REPO_OWNER", "").strip().lower()
if not _GITHUB_OIDC_ALLOWED_OWNER:
    logger.critical(
        "OIDC_ALLOWED_REPO_OWNER is not set: every module publish will be refused"
    )
# Secret the gateway presents to entity-manager once it has authenticated the
# publisher by OIDC. CI never carries it.
_PUBLISH_FORWARD_SECRET = os.getenv("NKZ_PUBLISH_SECRET") or os.getenv(
    "INTERNAL_SERVICE_SECRET", ""
)
_OIDC_JWKS_CLIENT = None
_OIDC_JWKS_LAST_FETCH = 0.0
_OIDC_JWKS_TTL = 3600.0


def _get_oidc_signing_key(token_headers):
    """Fetch the signing key from GitHub JWKS, cached 1h."""
    global _OIDC_JWKS_CLIENT, _OIDC_JWKS_LAST_FETCH
    now = time.time()
    if _OIDC_JWKS_CLIENT is None or (now - _OIDC_JWKS_LAST_FETCH) > _OIDC_JWKS_TTL:
        _OIDC_JWKS_CLIENT = jwt.PyJWKClient(_GITHUB_OIDC_JWKS_URL, cache_keys=False)
        _OIDC_JWKS_LAST_FETCH = now
        logger.info("OIDC: refreshed JWKS from GitHub")
    try:
        kid = token_headers.get("kid")
        return _OIDC_JWKS_CLIENT.get_signing_key(kid).key
    except Exception as e:
        logger.error(f"OIDC: cannot fetch signing key for kid={kid}: {e}")
        return None


def _validate_oidc_token(token, module_id=""):
    """
    Validate a GitHub Actions OIDC JWT.
    Returns the claims the publish decision rests on (repository, ref, sha)
    when the token is valid and comes from the allowed owner on a release
    ref, else None.
    """
    if not token:
        return None
    try:
        # Log token length for debugging
        logger.info(
            f"OIDC: validating token ({len(token)} chars) for module={module_id}"
        )
        headers = jwt.get_unverified_header(token)
        signing_key = _get_oidc_signing_key(headers)
        if signing_key is None:
            return None

        payload = jwt.decode(
            token,
            key=signing_key,
            algorithms=["RS256"],
            issuer=_GITHUB_OIDC_ISSUER,
            audience=_GITHUB_OIDC_AUDIENCE,
            options={"require": ["exp", "iss", "aud"]},
        )

        repo = payload.get("repository", "")
        repo_owner = payload.get("repository_owner", "")
        ref = payload.get("ref", "")

        if not _GITHUB_OIDC_ALLOWED_OWNER:
            logger.error("OIDC: OIDC_ALLOWED_REPO_OWNER unset, refusing publish")
            return None
        if (repo_owner or "").lower() != _GITHUB_OIDC_ALLOWED_OWNER:
            logger.warning(f"OIDC: rejected repo_owner={repo_owner}")
            return None

        # Accept default branch pushes (main/master) and tags
        if ref not in ("refs/heads/main", "refs/heads/master") and not ref.startswith("refs/tags/"):
            logger.warning(f"OIDC: rejected ref={ref}")
            return None

        logger.info(f"OIDC: validated repo={repo} ref={ref} module={module_id}")
        return {
            "repository": repo,
            "repository_owner": repo_owner,
            "ref": ref,
            "sha": payload.get("sha", "") or "",
        }

    except jwt.ExpiredSignatureError:
        logger.warning("OIDC: token expired")
        return None
    except jwt.InvalidTokenError as e:
        logger.warning(f"OIDC: invalid token: {e}")
        return None
    except Exception as e:
        logger.error(f"OIDC: validation error: {e}")
        return None


def _module_source_repo(module_id):
    """The repository registered as the owner of ``module_id`` (lowercase), or None."""
    if not POSTGRES_URL:
        return None
    try:
        conn = psycopg2.connect(POSTGRES_URL, connect_timeout=3)
        try:
            cur = conn.cursor()
            cur.execute(
                "SELECT metadata->>'source_repo' FROM marketplace_modules WHERE id = %s",
                (module_id,),
            )
            row = cur.fetchone()
        finally:
            conn.close()
    except Exception as e:
        logger.error(f"OIDC: cannot read source_repo for module={module_id}: {e}")
        return None
    value = row[0] if row else None
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip().lower()


def _oidc_repo_owns_module(claims, module_id):
    """Only the repository registered for the module may publish it.

    A module without ``source_repo`` cannot be published until a platform
    admin registers its repository: the binding is the whole point.
    """
    source_repo = _module_source_repo(module_id)
    if not source_repo:
        logger.warning(
            f"OIDC: module={module_id} has no source_repo registered; refusing publish"
        )
        return False
    repo = (claims.get("repository") or "").strip().lower()
    if repo != source_repo:
        logger.warning(
            f"OIDC: rejected repo={repo} for module={module_id} (registered: {source_repo})"
        )
        return False
    return True


def _has_dot_segment(path: str) -> bool:
    """True when any segment of the fully decoded path is '.' or '..'.

    Segments end at '/', '?' or '#': once decoded, an encoded '?' or '#' makes
    the HTTP client cut the URL there, so '..%3F' would still collapse '..'.
    Decoding is repeated until stable so a double-encoded sequence (%252E%252E)
    cannot slip past a single unquote and be collapsed later by the HTTP client.
    """
    decoded = path
    for _ in range(5):
        nxt = unquote(decoded)
        if nxt == decoded:
            break
        decoded = nxt
    return any(seg in (".", "..") for seg in re.split(r"[/?#]", decoded))


# Registered first: Flask runs before_request hooks in registration order, and
# this must run before any auth, PAT or proxy hook sees the request.
@app.before_request
def reject_dot_segments():
    """Proxies build upstream URLs from <path:> captures; a '.' or '..' segment
    would be collapsed by the HTTP client and hit a different upstream resource."""
    if _has_dot_segment(request.path):
        logger.warning("Rejected path with dot segment: %s", request.path)
        return jsonify({"error": "Invalid path"}), 400
    return None


DATALOGGER_LINK_PREFIX = "/api/datalogger-link/v1/"
DATALOGGER_CREDENTIAL_HEADER = "X-Datalogger-Credential"
_DL_LINK_ZONE = "/api/datalogger-link"
_DL_LINK_CALLS = {"pair": "POST", "declaration": "PUT", "routing": "GET", "applied": "POST"}
_DL_LINK_MAX_BODY = 1_048_576
_DL_LINK_PAIR_LIMIT = 10
_DL_LINK_CALL_LIMIT = 30
_DL_LINK_MAX_KEYS = 10_000
_DL_LINK_ADDRESS_LIMIT_DEFAULT = 600


def _dl_link_address_limit(raw):
    """Per-address calls per minute. Unset, unparsable, zero or negative values
    give the default: the limit is never switched off by accident."""
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return _DL_LINK_ADDRESS_LIMIT_DEFAULT
    return value if value > 0 else _DL_LINK_ADDRESS_LIMIT_DEFAULT


_DL_LINK_ADDRESS_LIMIT = _dl_link_address_limit(os.getenv("DL_LINK_ADDRESS_LIMIT_PER_MINUTE"))
# Three tables, each capped on its own, so a flood of one kind of key cannot
# evict the counters of another: credential keys, pair keys, address keys.
_dl_link_window = OrderedDict()
_dl_pair_window = OrderedDict()
_dl_addr_window = OrderedDict()
_dl_link_lock = threading.Lock()


def _in_datalogger_link_zone(path):
    """Everything under /api/datalogger-link is answered by the link route alone."""
    return path == _DL_LINK_ZONE or path.startswith(_DL_LINK_ZONE + "/")


@app.before_request
def reject_datalogger_credential_elsewhere():
    """Keep the link zone and the logger credential on the link route.

    The decision is on the ROUTED ENDPOINT, not on the path text: a path such as
    /api/datalogger-link//v1/routing is inside the zone by text yet is matched by
    the module catch-all. Inside the zone, any request not routed to the link
    route (no match, wrong method, redirect, catch-all) is answered 404 here,
    with or without the credential. Outside the zone the credential header is
    refused with 401 before any hook or proxy sees it.
    """
    if _in_datalogger_link_zone(request.path):
        if request.endpoint == "proxy_datalogger_link":
            return None
        return jsonify({"error": "Not Found"}), 404
    if DATALOGGER_CREDENTIAL_HEADER in request.headers:
        return jsonify({"error": "unauthorized"}), 401
    return None


def _dl_link_allow(key, limit, table=None):
    """Fixed 60 s window per key: state is one (window_start, count) tuple, so a
    key costs a constant amount of memory however many calls it makes. A table
    holds at most _DL_LINK_MAX_KEYS keys (oldest out). Default table: credential
    keys. Across a window boundary a key can make up to twice the limit within
    60 s; that is accepted."""
    if table is None:
        table = _dl_link_window
    now = time.monotonic()
    with _dl_link_lock:
        state = table.get(key)
        if state is None:
            while len(table) >= _DL_LINK_MAX_KEYS:
                table.popitem(last=False)
            state = (now, 0)
        else:
            table.move_to_end(key)
            if now - state[0] >= 60:
                state = (now, 0)
        if state[1] >= limit:
            table[key] = state
            return False
        table[key] = (state[0], state[1] + 1)
        return True


@app.before_request
def record_request_start_time():
    """Record start time for request duration logging."""
    g.start_time = time.time()


_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


@app.before_request
def reject_cross_site_cookie_auth():
    """Same-site CSRF guard for mutations authenticated by the cookie alone.

    ``SameSite=Strict`` keeps the session cookie off cross-site requests, but
    sibling subdomains of the same registrable domain are same-site, and some
    of them run tenant-controlled code. Browsers stamp every mutating request
    with its ``Origin`` and scripts cannot forge it, so a mutation that relies
    on the cookie must come from an origin this installation serves its UI
    from. Bearer-authenticated requests are not ambient and are left alone;
    requests without ``Origin`` are not browser-initiated.
    """
    if request.method not in _MUTATING_METHODS:
        return None
    if request.headers.get("Authorization"):
        return None
    if SESSION_COOKIE not in request.cookies:
        return None
    origin = request.headers.get("Origin")
    if origin is None or origin in ALLOWED_ORIGINS:
        return None
    logger.warning(
        "Cross-site cookie-authenticated %s %s rejected (origin=%s)",
        request.method, request.path, origin,
    )
    return jsonify({"error": "Cross-site request rejected"}), 403


@app.before_request
def enforce_pat_scopes():
    """Validate PAT tokens: check scope covers (method, path)."""
    if request.method == "OPTIONS":
        return None
    path = request.path or ""
    if path == "/health" or path.startswith("/health"):
        return None

    auth = request.headers.get("Authorization") or ""
    if not auth.startswith("Bearer "):
        return None

    tok = auth[7:].strip()
    if not tok.startswith("nkz_pat_"):
        return None

    # Resolve PAT metadata
    info = resolve_pat_info(tok, TENANT_WEBHOOK_URL)
    if not info:
        return jsonify({"error": "Invalid or expired PAT"}), 401
    if _is_tenant_suspended(info["tenant_id"]):
        logger.warning("Rejected PAT request from suspended tenant %s", info["tenant_id"])
        return jsonify({"error": "TENANT_SUSPENDED"}), 403

    scopes = info.get("scopes") or []
    if not scopes:
        return jsonify(
            {
                "error": "PAT has no scopes assigned",
                "required_scope_hint": _scope_hint_for_path(path),
            }
        ), 403

    # Check if any scope allows this (method, path)
    allowed = False
    for scope in scopes:
        for method, prefix, *exact in PAT_SCOPE_ROUTES.get(scope, []):
            if request.method != method:
                continue
            if (path == prefix) if exact else path.startswith(prefix):
                allowed = True
                break
        if allowed:
            break

    if not allowed:
        return jsonify(
            {
                "error": "PAT does not have required scope for this route",
                "required_scope_hint": _scope_hint_for_path(path),
            }
        ), 403

    # Store for downstream routes
    g.pat_info = info
    g.pat_tenant_id = info["tenant_id"]

    # Sanitize Authorization header for logging
    g.pat_auth_truncated = f"nkz_pat_...{tok[-8:]}"

    return None


PAT_ENTITIES_MAX_LIMIT = 500
PAT_ENTITIES_DEFAULT_LIMIT = 100
PAT_EXPORT_MAX_ROWS = 10000


def _capped_pat_limit(raw):
    """Page size of a PAT request: the one asked for, within bounds."""
    try:
        limit = int(raw) if raw else PAT_ENTITIES_DEFAULT_LIMIT
    except (ValueError, TypeError):
        limit = PAT_ENTITIES_DEFAULT_LIMIT
    if limit < 1:
        return PAT_ENTITIES_DEFAULT_LIMIT
    return min(limit, PAT_ENTITIES_MAX_LIMIT)


@app.before_request
def enforce_pat_pagination():
    """Cap pagination and max_rows for PAT requests to entities/export endpoints."""
    if not hasattr(g, "pat_info"):
        return None

    path = request.path or ""
    scopes = g.pat_info.get("scopes") or []

    # Entities scope: cap pagination
    if "entities" in scopes:
        # GET /ngsi-ld/v1/entities — cap query param 'limit'
        if request.method == "GET" and path.startswith("/ngsi-ld/v1/entities"):
            # Store capped limit for route handlers (request.args is immutable)
            g.pat_entity_limit = _capped_pat_limit(request.args.get("limit"))
            return None

        # POST /ngsi-ld/v1/entityOperations/query — the broker pages it by URL too
        if request.method == "POST" and path == "/ngsi-ld/v1/entityOperations/query":
            g.pat_entity_limit = _capped_pat_limit(request.args.get("limit"))
            return None

    # Export scope: cap max_rows
    if (
        request.method == "POST"
        and path.startswith("/api/datahub/export")
        and "export" in scopes
    ):
        if request.is_json:
            body = request.get_json(silent=True) or {}
            max_rows = body.get("max_rows")
            if max_rows is not None:
                try:
                    max_rows = int(max_rows)
                except (ValueError, TypeError):
                    max_rows = PAT_EXPORT_MAX_ROWS
                if max_rows > PAT_EXPORT_MAX_ROWS:
                    max_rows = PAT_EXPORT_MAX_ROWS
                elif max_rows < 1:
                    max_rows = PAT_EXPORT_MAX_ROWS
            else:
                max_rows = PAT_EXPORT_MAX_ROWS
            body["max_rows"] = max_rows
            g.pat_modified_body = body

        return None


NGSILD_NAMED_RESOURCES = tuple(
    f"{prefix}/ngsi-ld/v1/{resource}/" for prefix in ("", "/api") for resource in ("entities", "types")
)


@app.before_request
def check_named_resources():
    """Refuse an entity id or type name that is not just a path."""
    if request.method == "OPTIONS":
        return None
    path = request.path or ""
    for prefix in NGSILD_NAMED_RESOURCES:
        if path.startswith(prefix) and not valid_entity_path(path[len(prefix):]):
            return jsonify({"error": "Invalid identifier"}), 400
    return None


@app.before_request
def enforce_module_csp_of_data():
    """Fase A.2.3c — when a module-originated request (X-Module-Id) hits
    NGSI-LD or Timescale routes, validate the requested entity type or
    hypertable against the module's declared `data.entities` /
    `data.timeseries` in its published manifest. Fail-open when the
    manifest is missing or hasn't declared a list — no breaking change
    for modules that pre-date the manifest publish flow."""
    if request.method == "OPTIONS":
        return None
    module_id = request.headers.get("X-Module-Id")
    if not module_id:
        return None
    p = request.path or ""

    # NGSI-LD entity routes — the type lives in the query string for list/GET,
    # in the JSON body for POST/PATCH.
    if p.startswith("/api/ngsi-ld/v1/entities"):
        entity_type = request.args.get("type")
        if entity_type is None and request.method in ("POST", "PATCH"):
            body = request.get_json(silent=True) or {}
            entity_type = body.get("type") if isinstance(body, dict) else None
        if entity_type:
            allowed, reason = is_entity_type_allowed(module_id, entity_type)
            if not allowed:
                logger.warning("CSP block: %s", reason)
                return jsonify(
                    {
                        "error": "module-csp",
                        "detail": reason,
                    }
                ), 403
        return None

    # Timeseries routes — hypertable name is the segment immediately
    # following `/api/timeseries/`.
    if p.startswith("/api/timeseries/"):
        rest = p[len("/api/timeseries/") :].split("/", 1)[0]
        if rest:
            allowed, reason = is_timeseries_allowed(module_id, rest)
            if not allowed:
                logger.warning("CSP block: %s", reason)
                return jsonify(
                    {
                        "error": "module-csp",
                        "detail": reason,
                    }
                ), 403
        return None

    return None


PLANT_CREATION_REFUSED = {
    "error": "AgriPlant entities must be created through entity-manager API",
    "hint": "Use POST /api/entities/plants",
}


@app.before_request
def enforce_agriparcel_single_writer():
    """Parcela SoT: block direct AgriParcel writes to Orion unless from entity-manager.

    Entity-manager is the single writer for AgriParcel entities.
    All other clients (FE, catastro, etc.) must go through
    POST/PATCH/DELETE /api/entities/parcels.
    """
    if request.method in ("OPTIONS", "GET", "HEAD"):
        return None

    path = request.path
    if not (path.startswith("/ngsi-ld/v1/entities") or path.startswith("/api/ngsi-ld/v1/entities")):
        return None

    # Allow entity-manager (identified by internal service secret)
    internal_secret = request.headers.get("X-Internal-Service-Secret", "")
    expected = os.getenv("INTERNAL_SERVICE_SECRET", "")
    if expected and hmac.compare_digest(internal_secret, expected):
        return None

    # Check body for AgriParcel type
    try:
        body = request.get_json(silent=True) or {}
    except Exception:
        body = {}

    # Direct entity body: the declared type, or the id when creating
    if declares_parcel(body) or (request.method == "POST" and creates_parcel_id(body)):
        logger.warning("AgriParcel write blocked: %s %s from %s", request.method, path, request.remote_addr)
        return jsonify({
            "error": "AgriParcel writes must go through entity-manager API",
            "hint": "Use POST/PATCH/DELETE /api/entities/parcels",
        }), 403

    # Plants are created only by entity-manager; editing and deleting them stays open,
    # because entity-manager has no such operations for plants.
    if request.method == "POST" and path.rstrip("/").endswith("/ngsi-ld/v1/entities") and (
        declares_plant(body) or creates_plant_id(body)
    ):
        logger.warning("AgriPlant creation blocked: %s from %s", path, request.remote_addr)
        return jsonify(PLANT_CREATION_REFUSED), 403

    # Entity id is an AgriParcel URN: /ngsi-ld/v1/entities/urn:ngsi-ld:AgriParcel:...
    # Only the id segment counts; attribute names such as /attrs/hasAgriParcel
    # belong to other entities that reference a parcel.
    entity_id = path.split("/ngsi-ld/v1/entities", 1)[1].lstrip("/").split("/", 1)[0]
    if is_parcel_id(entity_id) and request.method in ("PUT", "PATCH", "DELETE"):
        logger.warning("AgriParcel write blocked: %s %s from %s", request.method, path, request.remote_addr)
        return jsonify({
            "error": "AgriParcel writes must go through entity-manager API",
            "hint": "Use POST/PATCH/DELETE /api/entities/parcels",
        }), 403

    return None


_ID_END = re.compile(r"[?#\x00-\x1f\x7f]")

REGISTERED_DEVICE_REFUSED = {
    "error": "A registered sensor or machine is removed or replaced only through the sensors API",
    "hint": "Use DELETE /api/sensors/devices/<urn>",
}


def _verified_ngsi_tenant():
    """The NGSILD-Tenant this request would be forwarded with, from its verified credential.

    The tenant enforce_pat_scopes resolved for a PAT, or the tenant of a JWT that validates,
    normalised exactly as the route's headers are; never a tenant header the client sent.
    None when neither resolves or the check itself fails.
    """
    try:
        token = get_request_token()
        if not token:
            return None
        if is_pat_token(token):
            tenant = getattr(g, "pat_tenant_id", None)
        else:
            payload = validate_jwt_token(token)
            tenant = extract_tenant_id(payload) if payload else None
        if not tenant:
            return None
        return inject_fiware_headers({}, tenant=tenant).get("NGSILD-Tenant") or None
    except Exception as exc:
        logger.warning("Registered device guard could not resolve the tenant: %s", type(exc).__name__)
        return None


@app.before_request
def enforce_registered_device_writer():
    """A registered sensor or machine is deleted or replaced only through the sensors API.

    Its IoT Agent device, datalogger link and broker ACL entry go with it there, and
    entity-manager decides who may remove it; a direct DELETE or PUT of the entity would
    leave them behind. Attribute edits stay open. Only ids of the caller's verified tenant
    count; without one (no or invalid credential) the shape alone is refused.
    """
    if request.method not in ("PUT", "DELETE"):
        return None
    path = request.path
    if not (path.startswith("/ngsi-ld/v1/entities/") or path.startswith("/api/ngsi-ld/v1/entities/")):
        return None
    # Compared as bytes: a header with non-ASCII characters would make a str comparison raise
    # (a 500); here it is simply not the secret, and the rule below applies.
    internal_secret = request.headers.get("X-Internal-Service-Secret", "").encode("utf-8")
    expected = os.getenv("INTERNAL_SERVICE_SECRET", "").encode("utf-8")
    if expected and hmac.compare_digest(internal_secret, expected):
        return None
    # Decode first, split after: the broker decodes the path once more, so `<id>%252F` reaches
    # it as `<id>/` (the same entity). What does not settle counts as a registered sensor.
    target = percent_decoded(path.split("/ngsi-ld/v1/entities/", 1)[1])
    if target is not None:
        # A query, fragment or control character after the id ends it for the broker: what
        # comes before is what it would delete or replace.
        target = _ID_END.split(target, 1)[0]
        entity_id, _, rest = target.strip("/").partition("/")
        if rest or not is_registered_device_id(entity_id):
            return None
        tenant = _verified_ngsi_tenant()
        if tenant is not None and not is_registered_device_id(entity_id, tenant):
            return None
    logger.warning("Registered device %s blocked: %s from %s", request.method, path, request.remote_addr)
    return jsonify(REGISTERED_DEVICE_REFUSED), 403


def rate_limit(tenant: str) -> bool:
    """Devuelve True si permitido, False si excede el límite."""
    if REQUESTS_PER_MINUTE <= 0:
        return True
    now = time.time()
    window_start = now - 60
    q = tenant_requests[tenant]
    # limpiar ventana
    while q and q[0] < window_start:
        q.popleft()
    if len(q) >= REQUESTS_PER_MINUTE:
        return False
    q.append(now)
    return True


def resolve_request_auth(
    *,
    allow_pat=True,
    header_mode="canonical",
    pat_rate_limit=True,
    jwt_rate_limit=True,
    block_expired_mutations=True,
    pat_tenant_missing_message="Invalid or expired PAT",
):
    """Resolve the caller's tenant + build forward headers from JWT or PAT.

    Returns ``(tenant, headers, error)`` where ``error`` is a
    ``(response, status)`` tuple when auth fails (caller must ``return error``
    verbatim) or ``None`` on success. Consolidates the token->tenant->headers
    block duplicated across ~20 proxy routes in this file.

    Every migrated route must pass the keyword flags that reproduce ITS
    current behavior exactly — this helper does not have a single "default"
    behavior that is correct for every route; see call sites for the mapping.

    header_mode:
      "canonical" — headers built via the shared ``inject_fiware_headers()``
        (normalized NGSILD-Tenant/Fiware-Service + Fiware-ServicePath +
        Content-Type/Link per @context-in-body + Accept), plus X-Tenant-ID
        and, in the JWT branch only, X-Auth-Signature via
        ``generate_hmac_signature``. Matches entity_by_id / entities.
      "raw" — headers built with the literal (non-normalized) tenant string
        assigned directly to NGSILD-Tenant/Fiware-Service, no Link/
        ServicePath/Accept, no HMAC signature, with an explicit
        Content-Type: application/json for JSON POST bodies. Matches
        timeseries_proxy (forwards to timeseries-reader-service, not Orion).

    pat_rate_limit / jwt_rate_limit: some current routes only rate-limit on
    one of the two branches (or neither) — pass the flag matching the
    specific route being migrated, do not assume both are True.

    pat_tenant_missing_message: the JSON "error" text returned when a PAT
    token has no resolvable tenant differs verbatim between routes today
    ("Invalid or expired PAT" vs "PAT tenant not resolved") — pass the exact
    current string for the route being migrated.
    """
    token = get_request_token()
    if not token:
        return None, None, (jsonify({"error": "Missing or invalid authorization"}), 401)

    if allow_pat and is_pat_token(token):
        tenant = getattr(g, "pat_tenant_id", None)
        if not tenant:
            return None, None, (jsonify({"error": pat_tenant_missing_message}), 401)
        if pat_rate_limit and not rate_limit(tenant):
            return None, None, (jsonify({"error": "Rate limit exceeded"}), 429)
        gw_jwt = obtain_gateway_service_jwt()
        if not gw_jwt:
            return None, None, (jsonify({"error": "Service authentication not configured"}), 503)
        if header_mode == "canonical":
            headers = {
                "Authorization": f"Bearer {gw_jwt}",
                "X-Delegated-Tenant-ID": tenant,
                "X-Tenant-ID": tenant,
            }
            headers = inject_fiware_headers(headers, tenant)
        else:  # "raw"
            headers = {
                "Authorization": f"Bearer {gw_jwt}",
                "X-Delegated-Tenant-ID": tenant,
                "NGSILD-Tenant": tenant,
                "Fiware-Service": tenant,
                "X-Tenant-ID": tenant,
            }
            if request.method == "POST" and request.is_json:
                headers["Content-Type"] = "application/json"
    else:
        payload = validate_jwt_token(token)
        if not payload:
            return None, None, (jsonify({"error": "Invalid or expired token"}), 401)

        tenant = extract_tenant_id(payload)
        if not tenant:
            return None, None, (jsonify({"error": "Tenant not present in token"}), 401)

        if jwt_rate_limit and not rate_limit(tenant):
            return None, None, (jsonify({"error": "Rate limit exceeded"}), 429)

        if (
            block_expired_mutations
            and has_role("role_pro_expired", payload)
            and request.method in ("POST", "PUT", "PATCH", "DELETE")
        ):
            logger.warning(
                f"Blocked mutation request to {request.path} for user with role_pro_expired"
            )
            return None, None, (
                jsonify({"error": "Subscription expired. Read-only mode active."}),
                403,
            )

        if header_mode == "canonical":
            headers = {}
            headers = inject_fiware_headers(headers, tenant)
            headers["X-Tenant-ID"] = tenant
            signature = generate_hmac_signature(token, tenant)
            if signature:
                headers["X-Auth-Signature"] = signature
        else:  # "raw"
            headers = {
                "Authorization": f"Bearer {token}",
                "NGSILD-Tenant": tenant,
                "Fiware-Service": tenant,
                "X-Tenant-ID": tenant,
            }
            if request.method == "POST" and request.is_json:
                headers["Content-Type"] = "application/json"

    return tenant, headers, None


def safe_proxy_response(response):
    """Forward an upstream response, but never leak a 5xx body (may contain
    stack traces / internal detail) to the client.

    For status < 500 this is byte-for-byte identical to the inline
    ``make_response(response.content, response.status_code,
    dict(response.headers))`` calls it replaces. For status >= 500 it logs
    the upstream failure and returns a generic error body instead — this is
    an intentional hardening bundled with the extraction (see
    ``proxy_helpers.safe_json_proxy_response`` for the established precedent
    of not passing raw upstream bodies straight to the client), not an
    accidental behavior change on the passthrough path.
    """
    if response.status_code >= 500:
        logger.error("Upstream %s returned %s", request.path, response.status_code)
        return jsonify({"error": "Upstream service error"}), response.status_code
    return make_response(response.content, response.status_code, dict(response.headers))


def ngsi_proxy_response(response):
    """``safe_proxy_response`` for Orion-LD reads and writes, naming the public @context.

    Orion echoes the @context URL it was given (in the body for ld+json, in the Link
    header for json). Only the exact quoted URL and the Link target are replaced, so
    the JSON is never re-serialized. The upstream Content-Length is dropped because
    the body length changes; Flask computes the right one.
    """
    if response.status_code >= 500 or not PUBLIC_CONTEXT_URL or PUBLIC_CONTEXT_URL == CONTEXT_URL:
        return safe_proxy_response(response)
    internal = CONTEXT_URL.encode()
    public = PUBLIC_CONTEXT_URL.encode()
    content = response.content.replace(b'"' + internal + b'"', b'"' + public + b'"')
    headers = {}
    for name, value in dict(response.headers).items():
        if name.lower() == "content-length":
            continue
        if name.lower() == "link":
            value = value.replace(f"<{CONTEXT_URL}>", f"<{PUBLIC_CONTEXT_URL}>")
        headers[name] = value
    return make_response(content, response.status_code, headers)


def get_cors_origin():
    """Return the validated CORS origin or None if not allowed.

    Returns the matching entry FROM the trusted allowlist rather than the
    client-supplied Origin string, so the reflected value never originates
    from request input (avoids reflected-XSS taint on the CORS header).
    """
    origin = request.headers.get("Origin")
    if origin:
        for allowed in ALLOWED_ORIGINS:
            if origin == allowed:
                return allowed
    return None


def set_cors_headers(response, origin=None):
    """Set CORS headers on a response if origin is allowed"""
    cors_origin = origin or get_cors_origin()
    if cors_origin:
        response.headers["Access-Control-Allow-Origin"] = cors_origin
        response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers["Access-Control-Allow-Headers"] = (
            "Authorization, Content-Type, X-Tenant-ID, X-Module-Id, Cookie"
        )
        response.headers["Vary"] = "Origin"
    return response


@app.after_request
def add_security_headers(response):
    """Add security + CORS headers to all responses, log request duration."""
    # Every answer of the datalogger link endpoint (proxied, own errors, guard
    # refusals, bodiless) carries a credential or configuration: never storable.
    # Set here, on the finalised response, so no return path can skip it.
    if request.endpoint == "proxy_datalogger_link":
        response.headers["Cache-Control"] = "no-store"
    # Log request duration for observability
    if hasattr(g, 'start_time'):
        duration = int((time.time() - g.start_time) * 1000)  # ms
        # Only log slow requests (>500ms) + all 4xx/5xx for debugging
        if duration > 500 or response.status_code >= 400:
            logger.info(
                '%s %s %s %sms',
                request.method, request.path,
                response.status_code, duration,
            )

    if not _in_datalogger_link_zone(request.path):
        set_cors_headers(response)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Strict-Transport-Security"] = (
        "max-age=31536000; includeSubDomains"
    )
    # Skip CSP for n8n tenant proxy — n8n sets its own CSP
    if not getattr(g, "skip_csp", False):
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'"
        )
    response.headers.pop("Server", None)
    return response


def _validate_jwt_signature(token):
    """Validate a JWT against Keycloak's JWKS (RS256). Fail-closed: a token
    that cannot be verified that way is rejected."""
    if not KEYCLOAK_AUTH_AVAILABLE:
        logger.error("keycloak_auth unavailable; rejecting token (fail-closed)")
        return None
    try:
        return validate_keycloak_token(token)
    except TokenValidationError as e:
        logger.warning(f"Keycloak validation failed: {e}")
        return None
    except Exception as e:
        logger.error(f"Unexpected error in keycloak validation: {e}")
        return None


def validate_jwt_token(token, *, check_suspension=True):
    """Validate the JWT and, by default, refuse tokens of suspended tenants.

    Suspension is checked here so every route inherits it; ``create_session``
    passes ``check_suspension=False`` to return its explicit TENANT_SUSPENDED
    answer instead of a generic 401.
    """
    payload = _validate_jwt_signature(token)
    if not payload or not check_suspension:
        return payload
    tenant = extract_tenant_id(payload)
    if tenant and tenant != "platform" and _is_tenant_suspended(tenant):
        logger.warning("Rejected request from suspended tenant %s", tenant)
        return None
    return payload


def inject_fiware_headers(headers, tenant=None):
    """Inject FIWARE service headers for NGSI-LD.

    Delegates to canonical ngsi_headers implementation.
    Auto-detects @context in request body for POST/PUT/PATCH requests.
    """
    from ngsi_headers import inject_fiware_headers as _canonical

    # Auto-detect @context in body (only for mutation requests)
    has_context_in_body = False
    if request.method in ("POST", "PUT", "PATCH") and request.is_json:
        json_body = request.get_json(silent=True)
        if isinstance(json_body, dict) and "@context" in json_body:
            has_context_in_body = True

    return _canonical(headers, tenant=tenant, has_context_in_body=has_context_in_body)


# The body of a session request is one token (MAX_TOKEN_LENGTH in keycloak_auth) in JSON.
_SESSION_MAX_BODY = 16 * 1024


@app.route("/api/auth/session", methods=["POST", "OPTIONS"])
def create_session():
    """Set httpOnly cookie with JWT token (BFF session endpoint)"""
    if request.method == "OPTIONS":
        resp = make_response("", 204)
        return set_cors_headers(resp)

    request.max_content_length = _SESSION_MAX_BODY
    try:
        data = request.get_json(silent=True)
    except RequestEntityTooLarge:
        return jsonify({"error": "Payload too large"}), 413
    if not isinstance(data, dict) or not data.get("token"):
        return jsonify({"error": "Missing token in request body"}), 400

    token = data["token"]

    # STRICT VALIDATION: Restore JWKS signature and issuer check
    payload = validate_jwt_token(token, check_suspension=False)
    if not payload:
        logger.warning("Session creation failed: Invalid or expired token")
        return jsonify({"error": "Invalid or expired token"}), 401

    # Block login for suspended tenants
    tenant = extract_tenant_id(payload)
    if tenant and tenant != "platform" and _is_tenant_suspended(tenant):
        logger.warning(f"Blocked login for suspended tenant: {tenant}")
        return jsonify(
            {
                "error": "TENANT_SUSPENDED",
                "message": "Tu cuenta ha sido suspendida. Contacta con el administrador de la plataforma.",
            }
        ), 403

    # Extract expiration for cookie max_age
    exp = payload.get("exp")
    max_age = max(int(exp - time.time()), 0) if exp else 3600

    resp = make_response(jsonify({"ok": True}))
    resp.set_cookie(
        SESSION_COOKIE,
        token,
        httponly=True,
        secure=os.getenv("COOKIE_SECURE", "true").lower() == "true",
        samesite="Strict",  # Standard SOTA for BFF session cookies
        path="/",
        max_age=max_age,
    )
    return set_cors_headers(resp)


@app.route("/api/auth/session", methods=["DELETE"])
def delete_session():
    """Clear httpOnly session cookie"""
    resp = make_response(jsonify({"ok": True}))
    resp.delete_cookie(SESSION_COOKIE, path="/")
    return set_cors_headers(resp)


@app.route("/health", methods=["GET"])
def health_check():
    """Health check endpoint"""
    return jsonify(
        {
            "status": "healthy",
            "timestamp": datetime.utcnow().isoformat(),
            "service": "fiware-api-gateway",
        }
    )


@app.route("/internal/cache/invalidate", methods=["POST"])
def internal_cache_invalidate():
    """Invalidate cache entries. Called internally by backend services after state changes."""
    expected = os.getenv("INTERNAL_SERVICE_SECRET", "")
    provided = request.headers.get("X-Internal-Service-Secret", "")
    if not expected or not hmac.compare_digest(provided, expected):
        return jsonify({"error": "Invalid or missing internal service secret"}), 401

    data = request.get_json(silent=True) or {}
    key = data.get("key", "")
    if key.startswith("suspended:"):
        tenant_id = key.split(":", 1)[1]
        _suspended_tenant_cache.pop(tenant_id, None)
    if key == "routes" or key == "modules":
        _invalidate_route_registry()
        logger.info("Route registry cache invalidated")
    return jsonify({"ok": True}), 200


def _reject_unaccepted_entity_type(body, tenant):
    """422 when an entity creation declares a type outside the closed list.

    Called with the body as the client sent it: the platform context is
    injected afterwards, and a client-supplied @context must be logged as such.
    The guard logs and decides; with enforcement off it returns nothing.
    """
    foreign_context = isinstance(body, dict) and "@context" in body
    types = declared_types(body)
    if types is None and not foreign_context:
        return None
    rejected = ENTITY_TYPE_GUARD.check(
        types,
        tenant=tenant,
        path=request.path,
        module_id=request.headers.get("X-Module-Id"),
        foreign_context=foreign_context,
    )
    if not rejected:
        return None
    return jsonify({
        "error": "Entity type not accepted",
        "types": rejected,
        "hint": "Accepted types are listed in config/entity-types of the platform repository",
    }), 422


def _names_one_attribute(entity_path):
    """True when the path after `entities/` goes on past `attrs/`: the body is one attribute.

    The name may be an IRI, with slashes of its own.
    """
    segments = [segment for segment in entity_path.split("/") if segment]
    return "attrs" in segments[1:-1]


def _reject_attribute_shape(body, single):
    """400 when an attribute of a write has a shape that is not forwarded."""
    name = attribute_problem(body, single)
    if name is None:
        return None
    return jsonify({"error": "Invalid entity body", "attribute": name[:128]}), 400


def _reject_shorthand_null(body, tenant, target):
    """400 when a mutation body uses the bare null token as an attribute value.

    The broker mishandles it on attribute-fragment endpoints; attribute removal
    goes through DELETE /entities/{id}/attrs/{name}.
    """
    offending = shorthand_null_attributes(body)
    if not offending:
        return None
    logger.warning(
        "Rejected NGSI-LD null shorthand: tenant=%s target=%s method=%s attributes=%s",
        tenant, target, request.method, offending,
    )
    return jsonify({
        "error": "Bare 'urn:ngsi-ld:null' is not accepted as an attribute value",
        "attributes": offending,
        "hint": "Remove attributes with DELETE /ngsi-ld/v1/entities/{id}/attrs/{name}",
    }), 400


def _invalid_query(exc):
    return jsonify({"error": "Invalid query parameter", "parameter": exc.parameter[:64]}), 400


MAX_QUERY_BODY_BYTES = 65536


def _read_query_body():
    """(body to forward, error response)."""
    try:
        if len(request.get_data()) > MAX_QUERY_BODY_BYTES:
            raise InvalidQuery("body")
        return query_body(request.get_json(silent=True)), None
    except InvalidQuery as exc:
        return None, _invalid_query(exc)


def _read_params(validate, *, paged=False):
    """(parameters to forward, error response). A PAT page is capped before judging it."""
    args = list(request.args.items(multi=True))
    if paged and hasattr(g, "pat_entity_limit"):
        if sum(name == "limit" for name, _ in args) > 1:
            return None, _invalid_query(InvalidQuery("limit"))
        args = [item for item in args if item[0] != "limit"]
        args.append(("limit", str(g.pat_entity_limit)))
    try:
        return validate(args), None
    except InvalidQuery as exc:
        return None, _invalid_query(exc)


@app.route(
    "/ngsi-ld/v1/entities/<path:entity_id>", methods=["GET", "PUT", "PATCH", "DELETE"]
)
@app.route(
    "/api/ngsi-ld/v1/entities/<path:entity_id>", methods=["GET", "PUT", "PATCH", "DELETE"]
)
def entity_by_id(entity_id):
    """Proxy to Orion-LD Context Broker for individual entity operations"""
    tenant, headers, err = resolve_request_auth(
        header_mode="canonical",
        pat_rate_limit=False,
        pat_tenant_missing_message="PAT tenant not resolved",
    )
    if err:
        return err

    params = None
    if request.method in ("GET", "HEAD"):
        params, invalid = _read_params(entity_params)
        if invalid:
            return invalid

    if request.method in ("PUT", "PATCH"):
        if not valid_write(request.get_json(silent=True)):
            return jsonify({"error": "Invalid entity body"}), 400
        rejected = _reject_attribute_shape(request.get_json(silent=True), _names_one_attribute(entity_id))
        if rejected:
            return rejected
        rejected = _reject_shorthand_null(request.get_json(silent=True), tenant, entity_id)
        if rejected:
            return rejected

    # Forward request to Orion-LD
    try:
        orion_url = f"{ORION_URL}/ngsi-ld/v1/entities/{entity_id}"
        if request.method in ("GET", "HEAD"):
            response = requests.get(orion_url, headers=headers, params=params, timeout=PROXY_TIMEOUT)
        elif request.method == "PUT":
            response = requests.put(orion_url, headers=headers, json=request.json, timeout=PROXY_TIMEOUT)
        elif request.method == "PATCH":
            response = requests.patch(orion_url, headers=headers, json=request.json, timeout=PROXY_TIMEOUT)
        elif request.method == "DELETE":
            response = requests.delete(orion_url, headers=headers, timeout=PROXY_TIMEOUT)
        if response.status_code >= 400:
            logger.error(
                f"Orion-LD error {response.status_code} for entity {entity_id}: {response.text}"
            )

        return ngsi_proxy_response(response)

    except requests.exceptions.RequestException as e:
        logger.error(
            f"Error forwarding request to Orion-LD for entity {entity_id}: {e}"
        )
        return jsonify({"error": "Internal server error"}), 500


@app.route("/ngsi-ld/v1/entities", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
@app.route("/api/ngsi-ld/v1/entities", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
def entities():
    """Proxy to Orion-LD Context Broker entities endpoint"""
    tenant, headers, err = resolve_request_auth(
        header_mode="canonical",
        pat_rate_limit=False,
        pat_tenant_missing_message="PAT tenant not resolved",
    )
    if err:
        return err

    params = None
    if request.method in ("GET", "HEAD"):
        params, invalid = _read_params(list_params, paged=True)
        if invalid:
            return invalid

    if request.method in ("PUT", "PATCH", "DELETE"):
        return jsonify({"error": "Method not allowed"}), 405

    # Inject @context into body for mutation requests so Orion-LD preserves
    # short entity types (e.g. "AgriParcel") instead of expanding to full
    # JSON-LD URIs (e.g. "https://saref.etsi.org/saref4agri/AgriParcel").
    # Without this, entities created via api-gateway are invisible to
    # queries by short type name.
    json_body = (
        request.get_json(silent=True)
        if request.method in ("POST", "PUT", "PATCH")
        else None
    )
    if request.method == "POST" and not valid_write(json_body):
        return jsonify({"error": "Invalid entity body"}), 400
    if request.method == "POST":
        rejected = _reject_attribute_shape(json_body, False)
        if rejected:
            return rejected
    rejected = _reject_shorthand_null(json_body, tenant, "entities")
    if rejected:
        return rejected
    if request.method == "POST":
        rejected = _reject_unaccepted_entity_type(json_body, tenant)
        if rejected:
            return rejected
    if isinstance(json_body, dict) and "@context" not in json_body:
        # The core context goes last, as NGSI-LD reads it whatever the order written.
        json_body["@context"] = [
            CONTEXT_URL,
            "https://uri.etsi.org/ngsi-ld/v1/ngsi-ld-core-context-v1.6.jsonld",
        ]
        headers["Content-Type"] = "application/ld+json"
        headers.pop("Link", None)  # Remove Link header; @context is now in body
    # Forward request to Orion-LD
    try:
        orion_url = f"{ORION_URL}/ngsi-ld/v1/entities"
        if request.method in ("GET", "HEAD"):
            response = requests.get(orion_url, headers=headers, params=params, timeout=PROXY_TIMEOUT)
        elif request.method == "POST":
            response = requests.post(orion_url, headers=headers, json=json_body, timeout=PROXY_TIMEOUT)
        elif request.method == "PUT":
            response = requests.put(orion_url, headers=headers, json=json_body, timeout=PROXY_TIMEOUT)
        elif request.method == "PATCH":
            response = requests.patch(orion_url, headers=headers, json=json_body, timeout=PROXY_TIMEOUT)
        elif request.method == "DELETE":
            response = requests.delete(orion_url, headers=headers, timeout=PROXY_TIMEOUT)
        if response.status_code >= 400:
            logger.error(f"Orion-LD error {response.status_code}: {response.text}")

        return ngsi_proxy_response(response)

    except requests.exceptions.RequestException as e:
        logger.error(f"Error forwarding request to Orion-LD: {e}")
        return jsonify({"error": "Internal server error"}), 500


@app.route("/ngsi-ld/v1/entityOperations/query", methods=["POST", "GET"])
def entity_operations_query():
    """Proxy NGSI-LD entityOperations/query to Orion-LD (complex queries with filters in body)."""
    # header_mode="canonical" matches this route's pre-existing header build
    # 1:1 in both branches (PAT: gw_jwt + X-Delegated-Tenant-ID + X-Tenant-ID
    # + inject_fiware_headers; JWT: inject_fiware_headers + X-Tenant-ID +
    # X-Auth-Signature). pat_rate_limit=False and block_expired_mutations=False
    # because neither check exists in this route's original code — passing
    # the defaults here would add behavior, not just deduplicate it.
    tenant, headers, err = resolve_request_auth(
        header_mode="canonical",
        pat_rate_limit=False,
        block_expired_mutations=False,
        pat_tenant_missing_message="PAT tenant not resolved",
    )
    if err:
        return err

    if request.method != "POST":
        return jsonify({"error": "Method not allowed"}), 405
    params, invalid = _read_params(query_params, paged=True)
    if invalid:
        return invalid
    json_body, invalid = _read_query_body()
    if invalid:
        return invalid

    try:
        orion_url = f"{ORION_URL}/ngsi-ld/v1/entityOperations/query"
        headers["Content-Type"] = "application/json"
        response = requests.post(
            orion_url, headers=headers, params=params, json=json_body, timeout=60
        )

        if response.status_code >= 400:
            logger.error(
                f"Orion-LD entityOperations/query error {response.status_code}: {response.text[:300]}"
            )

        return ngsi_proxy_response(response)

    except requests.exceptions.RequestException as e:
        logger.error(f"Error forwarding to Orion-LD entityOperations/query: {e}")
        return jsonify({"error": "Internal server error"}), 500


@app.route("/ngsi-ld/v1/types", methods=["GET"])
@app.route("/ngsi-ld/v1/types/<path:type_name>", methods=["GET"])
def entity_types(type_name=None):
    """Read-only proxy to Orion-LD /types, scoped to the caller's tenant."""
    tenant, headers, err = resolve_request_auth(
        header_mode="canonical",
        pat_rate_limit=False,
        pat_tenant_missing_message="PAT tenant not resolved",
    )
    if err:
        return err
    params, invalid = _read_params(types_params)
    if invalid:
        return invalid
    path = "/ngsi-ld/v1/types" + (f"/{type_name}" if type_name else "")
    try:
        response = requests.get(
            f"{ORION_URL}{path}", headers=headers, params=params, timeout=PROXY_TIMEOUT
        )
        if response.status_code >= 400:
            logger.error(f"Orion-LD error {response.status_code} on {path}: {response.text[:300]}")
        return ngsi_proxy_response(response)
    except requests.exceptions.RequestException as e:
        logger.error(f"Error forwarding to Orion-LD {path}: {e}")
        return jsonify({"error": "Internal server error"}), 500


# Subscription management is not a user-facing API: Orion returns receiverInfo
# (internal auth headers) verbatim, and users must not aim notifications at
# internal services. Workers and modules register subscriptions in-cluster.


@app.route("/api/devices/stats", methods=["GET"])
def get_device_stats():
    """Get device statistics (AutonomousMobileRobot count)"""
    # Validate JWT token
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401

    # Extract tenant
    tenant = extract_tenant_id(payload)
    if not tenant:
        return jsonify({"error": "Tenant not present in token"}), 401

    # Prepare headers for Orion-LD
    headers = {}
    headers = inject_fiware_headers(headers, tenant)

    # Query Orion for AutonomousMobileRobot count
    try:
        orion_url = f"{ORION_URL}/ngsi-ld/v1/entities"
        params = {"type": "AutonomousMobileRobot", "limit": 1, "count": "true"}

        response = requests.get(orion_url, headers=headers, params=params, timeout=10)

        count = 0
        if response.status_code == 200:
            # Check Ngsild-Results-Count header
            count_header = response.headers.get(
                "Ngsild-Results-Count"
            ) or response.headers.get("Content-Range")
            if count_header:
                if "/" in count_header:
                    count = int(count_header.split("/")[-1])
                else:
                    count = int(count_header)

        # AdminPanel expects 'active' for devices
        return jsonify({"active": count}), 200

    except Exception as e:
        logger.error(f"Error getting device stats: {e}")
        return jsonify({"error": "Internal server error"}), 500


# Device is the canonical sensor type; AgriSensor and AgriDevice are legacy types
# still read until nothing writes them. Orion-LD treats a comma list as OR.
SENSOR_ENTITY_TYPES = "Device,AgriSensor,AgriDevice"


@app.route("/api/sensors/stats", methods=["GET"])
def get_sensor_stats():
    """Get sensor statistics (count of sensor entities)"""
    # Validate JWT token
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401

    # Extract tenant
    tenant = extract_tenant_id(payload)
    if not tenant:
        return jsonify({"error": "Tenant not present in token"}), 401

    # Prepare headers for Orion-LD
    headers = {}
    headers = inject_fiware_headers(headers, tenant)

    # Query Orion for the sensor count
    try:
        orion_url = f"{ORION_URL}/ngsi-ld/v1/entities"
        params = {"type": SENSOR_ENTITY_TYPES, "limit": 1, "count": "true"}

        response = requests.get(orion_url, headers=headers, params=params, timeout=10)

        count = 0
        if response.status_code == 200:
            count_header = response.headers.get(
                "Ngsild-Results-Count"
            ) or response.headers.get("Content-Range")
            if count_header:
                if "/" in count_header:
                    count = int(count_header.split("/")[-1])
                else:
                    count = int(count_header)

        return jsonify({"total": count}), 200

    except Exception as e:
        logger.error(f"Error getting sensor stats: {e}")
        return jsonify({"error": "Internal server error"}), 500


@app.route("/api/sensors", methods=["GET"])
def get_sensors():
    """Proxy to Orion-LD for sensor entities (Legacy API support)"""
    # Validate JWT token
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401

    # Extract tenant from JWT payload
    tenant = extract_tenant_id(payload)
    if not tenant:
        return jsonify({"error": "Tenant not present in token"}), 401

    # Prepare headers for Orion-LD
    headers = {}
    headers = inject_fiware_headers(headers, tenant)
    headers["X-Tenant-ID"] = tenant

    given, invalid = _read_params(list_params)
    if invalid:
        return invalid

    # Forward request to Orion-LD
    try:
        orion_url = f"{ORION_URL}/ngsi-ld/v1/entities"
        params = {"type": SENSOR_ENTITY_TYPES, **given}

        response = requests.get(orion_url, headers=headers, params=params, timeout=PROXY_TIMEOUT)
        if response.status_code >= 400:
            logger.error(f"Orion-LD error {response.status_code}: {response.text}")

        return make_response(
            response.content, response.status_code, dict(response.headers)
        )

    except requests.exceptions.RequestException as e:
        logger.error(f"Error forwarding request to Orion-LD: {e}")
        return jsonify({"error": "Internal server error"}), 500


@app.route("/api/devices/<path:device_id>/telemetry/latest", methods=["GET"])
def get_device_latest_telemetry(device_id):
    """Get latest telemetry for a device (Proxy to Orion-LD)"""
    # Validate JWT token
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401

    # Extract tenant
    tenant = extract_tenant_id(payload)
    if not tenant:
        return jsonify({"error": "Tenant not present in token"}), 401

    # Rate limit
    if not rate_limit(tenant):
        return jsonify({"error": "Rate limit exceeded"}), 429

    if not valid_entity_path(device_id):
        return jsonify({"error": "Invalid identifier"}), 400

    # Prepare headers for Orion-LD
    headers = {}
    headers = inject_fiware_headers(headers, tenant)
    headers["X-Tenant-ID"] = tenant

    # Forward request to Orion-LD (keyValues mode for simple JSON)
    try:
        # Handle URNs properly (pass through as is)
        orion_url = f"{ORION_URL}/ngsi-ld/v1/entities/{device_id}"
        params = {"options": "keyValues"}

        response = requests.get(orion_url, headers=headers, params=params, timeout=10)

        if response.status_code >= 400:
            logger.error(f"Orion-LD error {response.status_code}: {response.text}")

        return make_response(
            response.content, response.status_code, dict(response.headers)
        )

    except requests.exceptions.RequestException as e:
        logger.error(f"Error forwarding request to Orion-LD: {e}")
        return jsonify({"error": "Internal server error"}), 500


@app.route("/api/timeseries/<path:path>", methods=["GET", "POST"])
def timeseries_proxy(path):
    """Proxy to Timeseries Reader Service (GET for data/align, POST for export)."""
    # ADR 003: PAT only on this route; strip any client-supplied delegation
    # header (do not forward) — header_mode="raw" builds NGSILD-Tenant/
    # Fiware-Service/X-Delegated-Tenant-ID from the server-resolved tenant
    # only, same as before. This route rate-limits the PAT branch but NOT
    # the JWT branch (the inverse of entity_by_id/entities),
    # and never sets X-Auth-Signature (not needed by timeseries-reader).
    tenant, headers, err = resolve_request_auth(
        header_mode="raw",
        pat_rate_limit=True,
        jwt_rate_limit=False,
    )
    if err:
        return err

    # Forward request
    try:
        service_url = f"http://timeseries-reader-service:5000/api/timeseries/{path}"
        if request.method == "GET":
            response = requests.get(
                service_url, headers=headers, params=request.args, timeout=60
            )
        else:
            response = requests.post(
                service_url,
                headers=headers,
                params=request.args,
                json=request.get_json(silent=True) or {},
                timeout=120,
            )
        return safe_proxy_response(response)
    except requests.exceptions.RequestException as e:
        logger.error(f"Error forwarding request to timeseries-reader: {e}")
        return jsonify({"error": "Internal server error"}), 500


# Response headers of the observations API that reach the client: the body type
# (JSON or CSV) and the CSV download name. Hop-by-hop and internal headers stay out.
_OBSERVATIONS_RESPONSE_HEADERS = ("Content-Type", "Content-Disposition")
_OBSERVATIONS_CHUNK_BYTES = 64 * 1024


def _observations_streamed_response(upstream):
    """Stream a 2xx reply, pass a 4xx body through, scrub a 5xx body (as safe_proxy_response).

    The upstream connection is always closed: after the last chunk, on a client abort
    (the generator is closed), or right away for a non-2xx reply.
    """
    status = upstream.status_code
    if status >= 500:
        try:
            logger.error("Upstream %s returned %s", request.path, status)
        finally:
            upstream.close()
        return jsonify({"error": "Upstream service error"}), status
    headers = {
        name: upstream.headers[name]
        for name in _OBSERVATIONS_RESPONSE_HEADERS
        if name in upstream.headers
    }
    if not 200 <= status < 300:
        try:
            body = upstream.content
        finally:
            upstream.close()
        return make_response(body, status, headers)

    path = request.path

    def generate():
        try:
            for chunk in upstream.iter_content(chunk_size=_OBSERVATIONS_CHUNK_BYTES):
                if chunk:
                    yield chunk
        except Exception as e:
            # The status is already sent: aborting the transfer is the only honest signal.
            logger.error("Observations stream from upstream broke: path=%s error=%s", path, e)
            raise
        finally:
            upstream.close()

    return Response(generate(), status=status, headers=headers, direct_passthrough=True)


def _proxy_observations(suffix):
    """Forward /api/observations{suffix} to timeseries-reader (contract 8.14).

    Auth, tenant headers and timeouts are those of timeseries_proxy: header_mode="raw"
    builds every tenant header from the server-resolved tenant, so client-supplied
    tenant, delegation or signature headers are never forwarded. Two differences, both
    needed by the raw endpoint: the client's Accept is forwarded (the reader returns CSV
    for text/csv) and the reply is streamed (long CSV exports).
    """
    tenant, headers, err = resolve_request_auth(
        header_mode="raw",
        pat_rate_limit=True,
        jwt_rate_limit=False,
    )
    if err:
        return err
    accept = request.headers.get("Accept")
    if accept:
        headers["Accept"] = accept

    service_url = f"http://timeseries-reader-service:5000/api/observations{suffix}"
    try:
        if request.method == "GET":
            upstream = requests.get(
                service_url, headers=headers, params=request.args, timeout=60, stream=True
            )
        else:
            upstream = requests.post(
                service_url,
                headers=headers,
                params=request.args,
                json=request.get_json(silent=True) or {},
                timeout=120,
                stream=True,
            )
    except requests.exceptions.RequestException as e:
        logger.error(
            "Error forwarding request to timeseries-reader: tenant=%s path=%s error=%s",
            tenant, request.path, e,
        )
        return jsonify({"error": "Internal server error"}), 500
    return _observations_streamed_response(upstream)


@app.route("/api/observations", methods=["GET", "POST"])
def observations_root_proxy():
    """Proxy POST /api/observations (raw rows, JSON pages or CSV) to timeseries-reader."""
    return _proxy_observations("")


@app.route("/api/observations/<path:path>", methods=["GET", "POST"])
def observations_proxy(path):
    """Proxy /api/observations/<path> (best, properties) to timeseries-reader."""
    return _proxy_observations(f"/{path}")


@app.route("/api/gis/<path:path>", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
def geoserver_proxy(path):
    """Proxy to GeoServer with JWT validation and tenant isolation"""
    # Validate JWT token
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401

    # Extract tenant from JWT payload
    tenant = extract_tenant_id(payload)
    if not tenant:
        return jsonify({"error": "Tenant not present in token"}), 401

    # Rate limit por tenant
    if not rate_limit(tenant):
        return jsonify({"error": "Rate limit exceeded"}), 429

    # Prepare GeoServer URL
    # Remove /api/gis prefix from path and forward to GeoServer
    geoserver_path = (
        path if not path.startswith("api/gis/") else path.replace("api/gis/", "", 1)
    )

    # Build full GeoServer URL
    geoserver_url = f"{GEOSERVER_URL}/{geoserver_path}"

    # Add tenant_id as parameter for GeoServer filtering
    # GeoServer can use this to filter data by tenant
    params = dict(request.args)
    params["viewparams"] = f"tid:{tenant}"  # Add tenant_id as view parameter

    # Prepare headers for GeoServer
    headers = {
        "X-Tenant-ID": tenant,
        "Content-Type": request.headers.get("Content-Type", "application/json"),
    }

    # Forward request to GeoServer
    try:
        if request.method == "GET":
            response = requests.get(
                geoserver_url, headers=headers, params=params, timeout=30
            )
        elif request.method == "POST":
            response = requests.post(
                geoserver_url,
                headers=headers,
                params=params,
                json=request.json if request.is_json else None,
                data=request.data if not request.is_json else None,
                timeout=30,
            )
        elif request.method == "PUT":
            response = requests.put(
                geoserver_url,
                headers=headers,
                params=params,
                json=request.json if request.is_json else None,
                data=request.data if not request.is_json else None,
                timeout=30,
            )
        elif request.method == "PATCH":
            response = requests.patch(
                geoserver_url,
                headers=headers,
                params=params,
                json=request.json if request.is_json else None,
                data=request.data if not request.is_json else None,
                timeout=30,
            )
        elif request.method == "DELETE":
            response = requests.delete(
                geoserver_url, headers=headers, params=params, timeout=30
            )

        # Forward response from GeoServer
        return make_response(
            response.content, response.status_code, dict(response.headers)
        )

    except requests.exceptions.Timeout:
        logger.error(f"Timeout forwarding request to GeoServer: {geoserver_url}")
        return jsonify({"error": "GeoServer request timeout"}), 504
    except requests.exceptions.RequestException as e:
        logger.error(f"Error forwarding request to GeoServer: {e}")
        return jsonify({"error": "Internal server error"}), 500


@app.route(
    "/api/greenhouse",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    strict_slashes=False,
)
@app.route(
    "/api/greenhouse/<path:path>",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
def greenhouse_proxy(path=""):
    """Proxy to Greenhouse DT backend with JWT auth and tenant injection.

    Skips JWT validation for paths under /api/greenhouse/internal/
    (module activation flow uses X-Internal-Service-Secret).
    """
    # Internal paths: skip JWT, require X-Internal-Service-Secret
    if path.startswith("internal/"):
        expected = os.getenv("INTERNAL_SERVICE_SECRET", "")
        provided = request.headers.get("X-Internal-Service-Secret", "")
        if not expected or not hmac.compare_digest(provided, expected):
            return jsonify({"error": "Invalid or missing internal service secret"}), 401
        # NOTE: normalize_tenant_id() is not imported in this module, so the
        # tenant is forwarded as received. If a platform-wide normalizer is
        # ever imported here, apply it to this value too.
        tenant = request.headers.get("X-Tenant-ID", "")
        user_id = request.headers.get("X-User-ID", "internal")
        user_roles = request.headers.get("X-User-Roles", "internal")
    else:
        # Standard auth: JWT validation
        token = get_request_token()
        if not token:
            return jsonify({"error": "Missing or invalid authorization"}), 401
        payload = validate_jwt_token(token)
        if not payload:
            return jsonify({"error": "Invalid or expired token"}), 401

        tenant = extract_tenant_id(payload)
        if not tenant:
            return jsonify({"error": "Tenant not present in token"}), 401

        if not rate_limit(tenant):
            return jsonify({"error": "Rate limit exceeded"}), 429

        user_id = payload.get("sub", "")
        user_roles = ",".join(payload.get("realm_access", {}).get("roles", []))

    # Build target URL
    target = f"{GREENHOUSE_DT_URL}/api/greenhouse"
    if path:
        target += f"/{path}"

    # Forward headers
    headers = {
        "X-Tenant-ID": tenant,
        "X-User-ID": user_id,
        "X-User-Roles": user_roles,
        "Content-Type": request.headers.get("Content-Type", "application/json"),
    }
    if path.startswith("internal/"):
        headers["X-Internal-Service-Secret"] = request.headers.get(
            "X-Internal-Service-Secret", ""
        )

    try:
        response = requests.request(
            method=request.method,
            url=target,
            headers=headers,
            params=request.args,
            json=request.get_json(silent=True) if request.is_json else None,
            data=request.get_data() if not request.is_json else None,
            timeout=30.0,
        )
        return make_response(
            response.content, response.status_code, dict(response.headers)
        )
    except requests.exceptions.Timeout:
        logger.error(f"Timeout forwarding to greenhouse-dt: {target}")
        return jsonify({"error": "Greenhouse backend timeout"}), 504
    except requests.exceptions.RequestException as e:
        logger.error(f"Error forwarding to greenhouse-dt: {e}")
        return jsonify({"error": "Internal server error"}), 500


@app.route("/api/ngsi-ld/notify", methods=["POST"])
def ngsi_ld_notify_proxy():
    """Proxy NGSI-LD subscription notifications to greenhouse-dt.

    Called by Orion-LD when watched attributes change on AgriSensor entities.
    No JWT required — validated by greenhouse backend via subscription payload.
    """
    target = f"{GREENHOUSE_DT_URL}/api/ngsi-ld/notify"
    headers = {
        "Content-Type": request.headers.get("Content-Type", "application/json"),
        "NGSILD-Tenant": request.headers.get("NGSILD-Tenant", ""),
        "Fiware-Service": request.headers.get("Fiware-Service", ""),
    }
    try:
        response = requests.post(
            url=target,
            headers=headers,
            json=request.get_json(silent=True) or {},
            timeout=10.0,
        )
        return make_response(
            response.content, response.status_code, dict(response.headers)
        )
    except requests.exceptions.RequestException as e:
        logger.error(f"Error forwarding NGSI-LD notify to greenhouse-dt: {e}")
        return jsonify({"error": "Greenhouse backend unreachable"}), 502


@app.route("/ngsi-ld-context.json", methods=["GET"])
def get_context():
    """Serve NGSI-LD context file"""
    try:
        # Context file is copied to /config/ngsi-ld-context.json in Dockerfile
        context_file = "/config/ngsi-ld-context.json"
        with open(context_file, "r") as f:
            context = json.load(f)
        response = jsonify(context)
        # Public file, read by JSON-LD tools in any browser. A listed origin gets
        # its own headers afterwards, so the answer still varies by Origin.
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Vary"] = "Origin"
        return response
    except Exception as e:
        logger.error(f"Error loading context file: {e}")
        return jsonify({"error": "Context file not found"}), 404


@app.route("/version", methods=["GET"])
def version():
    """Get service version"""
    return jsonify(
        {
            "service": "fiware-api-gateway",
            "version": "1.0.0",
            "timestamp": datetime.utcnow().isoformat(),
        }
    )


# =============================================================================
# External API Credentials Management Endpoints (PlatformAdmin only)
# =============================================================================


def has_role(role: str, payload: dict = None) -> bool:
    """Check if user has a specific role - checks multiple locations"""
    if not payload:
        return False
    # Check realm_access first
    roles = payload.get("realm_access", {}).get("roles", []) or []
    # Also check resource_access
    resource_roles = []
    for resource in payload.get("resource_access", {}).values():
        if isinstance(resource, dict) and "roles" in resource:
            resource_roles.extend(resource["roles"])
    # Also check root level
    all_roles = list(set(roles + resource_roles + payload.get("roles", [])))
    return role in all_roles


@app.route("/admin/external-api-credentials", methods=["GET"])
def list_external_api_credentials():
    """List all external API credentials (PlatformAdmin only)"""
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401

    if not has_role("PlatformAdmin", payload):
        return jsonify({"error": "Only PlatformAdmin can access this endpoint"}), 403

    try:
        import psycopg2
        from psycopg2.extras import RealDictCursor

        # Use global POSTGRES_URL
        if not POSTGRES_URL:
            return jsonify({"error": "POSTGRES_URL not configured"}), 500

        conn = psycopg2.connect(POSTGRES_URL)
        cur = conn.cursor(cursor_factory=RealDictCursor)

        cur.execute("""
            SELECT 
                id,
                service_name,
                service_url,
                auth_type,
                username,
                description,
                is_active,
                created_at,
                updated_at,
                last_used_at,
                last_used_by
            FROM external_api_credentials
            ORDER BY service_name
        """)

        credentials = cur.fetchall()
        cur.close()
        conn.close()

        return jsonify({"credentials": [dict(c) for c in credentials]}), 200

    except Exception as e:
        logger.error("Error listing credentials: %s", redact(e))
        return jsonify({"error": "Internal server error"}), 500


@app.route("/admin/external-api-credentials", methods=["POST"])
def create_external_api_credential():
    """Create new external API credential (PlatformAdmin only)"""
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401

    if not has_role("PlatformAdmin", payload):
        return jsonify({"error": "Only PlatformAdmin can access this endpoint"}), 403

    try:
        import psycopg2
        from psycopg2.extras import RealDictCursor
        import hashlib

        data = request.json
        # Use global POSTGRES_URL
        if not POSTGRES_URL:
            return jsonify({"error": "POSTGRES_URL not configured"}), 500

        # Validate required fields
        required = ["service_name", "service_url", "auth_type"]
        for field in required:
            if field not in data:
                return jsonify({"error": f"Missing required field: {field}"}), 400

        # Validate auth_type
        if data["auth_type"] not in ["api_key", "bearer", "basic_auth", "none"]:
            return jsonify({"error": "Invalid auth_type"}), 400

        # Encrypt credentials
        def encrypt_credential(plain_text: str) -> str:
            salt = os.getenv(
                "CREDENTIAL_ENCRYPTION_SALT", "default-salt-change-in-production"
            )
            return salted_credential_digest(plain_text, salt)

        password_encrypted = None
        api_key_encrypted = None

        if data["auth_type"] == "basic_auth":
            if "username" not in data or not data["username"]:
                return jsonify({"error": "Username required for basic_auth"}), 400
            if "password" not in data or not data["password"]:
                return jsonify({"error": "Password required for basic_auth"}), 400
            password_encrypted = encrypt_credential(data["password"])
        elif data["auth_type"] in ["api_key", "bearer"]:
            if "api_key" not in data or not data["api_key"]:
                return jsonify({"error": "API key required"}), 400
            api_key_encrypted = encrypt_credential(data["api_key"])

        conn = psycopg2.connect(POSTGRES_URL)
        cur = conn.cursor(cursor_factory=RealDictCursor)

        user_email = payload.get("email") or payload.get(
            "preferred_username", "unknown"
        )

        cur.execute(
            """
            INSERT INTO external_api_credentials (
                service_name,
                service_url,
                auth_type,
                username,
                password_encrypted,
                api_key_encrypted,
                additional_params,
                description,
                is_active,
                created_by
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
            )
            RETURNING id
        """,
            (
                data["service_name"],
                data["service_url"],
                data["auth_type"],
                data.get("username"),
                password_encrypted,
                api_key_encrypted,
                json.dumps(data.get("additional_params", {})),
                data.get("description"),
                data.get("is_active", True),
                user_email,
            ),
        )

        credential_id = cur.fetchone()["id"]
        conn.commit()
        cur.close()
        conn.close()

        logger.info(f"Created external API credential: {data['service_name']}")
        return jsonify(
            {"id": credential_id, "message": "Credential created successfully"}
        ), 201

    except psycopg2.IntegrityError:
        return jsonify({"error": "Service name already exists"}), 409
    except Exception as e:
        logger.error("Error creating credential: %s", redact(e))
        return jsonify({"error": "Internal server error"}), 500


@app.route("/admin/external-api-credentials/<credential_id>", methods=["PUT"])
def update_external_api_credential(credential_id):
    """Update external API credential (PlatformAdmin only)"""
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401

    if not has_role("PlatformAdmin", payload):
        return jsonify({"error": "Only PlatformAdmin can access this endpoint"}), 403

    try:
        import psycopg2
        from psycopg2.extras import RealDictCursor
        import hashlib

        data = request.json
        # Use global POSTGRES_URL
        if not POSTGRES_URL:
            return jsonify({"error": "POSTGRES_URL not configured"}), 500

        def encrypt_credential(plain_text: str) -> str:
            salt = os.getenv(
                "CREDENTIAL_ENCRYPTION_SALT", "default-salt-change-in-production"
            )
            return salted_credential_digest(plain_text, salt)

        conn = psycopg2.connect(POSTGRES_URL)
        cur = conn.cursor(cursor_factory=RealDictCursor)

        # Build update query
        updates = []
        values = []

        if "service_url" in data:
            updates.append("service_url = %s")
            values.append(data["service_url"])

        if "auth_type" in data:
            if data["auth_type"] not in ["api_key", "bearer", "basic_auth", "none"]:
                return jsonify({"error": "Invalid auth_type"}), 400
            updates.append("auth_type = %s")
            values.append(data["auth_type"])

        if "username" in data:
            updates.append("username = %s")
            values.append(data["username"])

        if "password" in data and data["password"]:
            updates.append("password_encrypted = %s")
            values.append(encrypt_credential(data["password"]))

        if "api_key" in data and data["api_key"]:
            updates.append("api_key_encrypted = %s")
            values.append(encrypt_credential(data["api_key"]))

        if "additional_params" in data:
            updates.append("additional_params = %s")
            values.append(json.dumps(data["additional_params"]))

        if "description" in data:
            updates.append("description = %s")
            values.append(data["description"])

        if "is_active" in data:
            updates.append("is_active = %s")
            values.append(data["is_active"])

        if not updates:
            return jsonify({"error": "No fields to update"}), 400

        updates.append("updated_at = NOW()")
        values.append(credential_id)

        query = f"""
            UPDATE external_api_credentials
            SET {", ".join(updates)}
            WHERE id = %s
            RETURNING id
        """

        cur.execute(query, values)
        updated = cur.fetchone()
        conn.commit()
        cur.close()
        conn.close()

        if not updated:
            return jsonify({"error": "Credential not found"}), 404

        return jsonify({"message": "Credential updated successfully"}), 200

    except Exception as e:
        logger.error("Error updating credential: %s", redact(e))
        return jsonify({"error": "Internal server error"}), 500


@app.route("/admin/external-api-credentials/<credential_id>", methods=["DELETE"])
def delete_external_api_credential(credential_id):
    """Delete external API credential (PlatformAdmin only)"""
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401

    if not has_role("PlatformAdmin", payload):
        return jsonify({"error": "Only PlatformAdmin can access this endpoint"}), 403

    try:
        import psycopg2
        from psycopg2.extras import RealDictCursor

        # Use global POSTGRES_URL
        if not POSTGRES_URL:
            return jsonify({"error": "POSTGRES_URL not configured"}), 500

        conn = psycopg2.connect(POSTGRES_URL)
        cur = conn.cursor(cursor_factory=RealDictCursor)

        cur.execute(
            "DELETE FROM external_api_credentials WHERE id = %s RETURNING id",
            (credential_id,),
        )
        deleted = cur.fetchone()
        conn.commit()
        cur.close()
        conn.close()

        if not deleted:
            return jsonify({"error": "Credential not found"}), 404

        logger.info(f"Deleted external API credential: {credential_id}")
        return jsonify({"message": "Credential deleted successfully"}), 200

    except Exception as e:
        logger.error("Error deleting credential: %s", redact(e))
        return jsonify({"error": "Internal server error"}), 500


# =============================================================================
# Platform API Credentials Management Endpoints (PlatformAdmin only)
# =============================================================================
# Manages platform-wide credentials (Copernicus CDSE, AEMET) stored in Kubernetes secrets


def create_or_update_k8s_secret(secret_name: str, namespace: str, data: dict) -> bool:
    """Create or update Kubernetes secret"""
    try:
        from kubernetes import client as k8s_client, config as k8s_config
        from kubernetes.client import ApiException

        # Load in-cluster config (runs inside Kubernetes)
        try:
            k8s_config.load_incluster_config()
        except Exception:
            # Fallback to kubeconfig (for local development)
            k8s_config.load_kube_config()

        v1 = k8s_client.CoreV1Api()

        # Prepare secret data (base64 encoded)
        import base64

        secret_data = {}
        for key, value in data.items():
            if value:
                secret_data[key] = base64.b64encode(value.encode("utf-8")).decode(
                    "utf-8"
                )

        # Check if secret exists
        try:
            existing = v1.read_namespaced_secret(secret_name, namespace)
            # Update existing secret
            existing.data = secret_data
            v1.replace_namespaced_secret(secret_name, namespace, existing)
            logger.info(f"Updated Kubernetes secret: {secret_name}")
            return True
        except ApiException as e:
            if e.status == 404:
                # Create new secret
                secret = k8s_client.V1Secret(
                    metadata=k8s_client.V1ObjectMeta(name=secret_name),
                    data=secret_data,
                    type="Opaque",
                )
                v1.create_namespaced_secret(namespace, secret)
                logger.info(f"Created Kubernetes secret: {secret_name}")
                return True
            else:
                logger.error(f"Error managing Kubernetes secret: {e}")
                return False
    except ImportError:
        logger.warning("kubernetes library not available, cannot manage secrets")
        return False
    except Exception as e:
        logger.error(f"Error managing Kubernetes secret: {e}")
        return False


@app.route("/api/admin/platform-credentials/copernicus-cdse", methods=["GET"])
def get_copernicus_credentials():
    """Get Copernicus CDSE credentials status (PlatformAdmin only)"""
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401

    if not has_role("PlatformAdmin", payload):
        return jsonify({"error": "Only PlatformAdmin can access this endpoint"}), 403

    try:
        from kubernetes import client as k8s_client, config as k8s_config
        import base64

        try:
            k8s_config.load_incluster_config()
        except Exception:
            k8s_config.load_kube_config()

        v1 = k8s_client.CoreV1Api()

        try:
            secret = v1.read_namespaced_secret("copernicus-cdse-secret", "nekazari")
            username = (
                base64.b64decode(secret.data.get("username", "")).decode("utf-8")
                if secret.data.get("username")
                else ""
            )

            return jsonify(
                {
                    "configured": True,
                    "username": username,
                    "url": "https://dataspace.copernicus.eu",
                }
            ), 200
        except Exception as e:
            if "404" in str(e) or "Not Found" in str(e):
                return jsonify(
                    {
                        "configured": False,
                        "username": "",
                        "url": "https://dataspace.copernicus.eu",
                    }
                ), 200
            raise
    except ImportError:
        return jsonify(
            {
                "configured": False,
                "username": "",
                "url": "https://dataspace.copernicus.eu",
            }
        ), 200
    except Exception as e:
        logger.error("Error getting Copernicus credentials: %s", redact(e))
        return jsonify({"error": "Internal server error"}), 500


@app.route("/api/admin/platform-credentials/copernicus-cdse", methods=["POST"])
def save_copernicus_credentials():
    """Save Copernicus CDSE credentials to Kubernetes secret (PlatformAdmin only)"""
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401

    if not has_role("PlatformAdmin", payload):
        return jsonify({"error": "Only PlatformAdmin can access this endpoint"}), 403

    try:
        data = request.json
        username = data.get("username", "").strip()
        password = data.get("password", "").strip()
        url = data.get("url", "https://dataspace.copernicus.eu").strip()

        if not username:
            return jsonify({"error": "Username (Client ID) is required"}), 400
        if not password:
            return jsonify({"error": "Password (Client Secret) is required"}), 400

        # Save to Kubernetes secret
        secret_data = {"username": username, "password": password}

        if create_or_update_k8s_secret(
            "copernicus-cdse-secret", "nekazari", secret_data
        ):
            # Also save to database for reference
            try:
                import psycopg2
                from psycopg2.extras import RealDictCursor
                import hashlib

                # Use global POSTGRES_URL
                if POSTGRES_URL:
                    conn = psycopg2.connect(POSTGRES_URL)
                    cur = conn.cursor(cursor_factory=RealDictCursor)

                    # Check if exists
                    cur.execute("""
                        SELECT id FROM external_api_credentials
                        WHERE service_name = 'copernicus-cdse'
                    """)
                    existing = cur.fetchone()

                    password_hash = salted_credential_digest(
                        password,
                        os.getenv(
                            "CREDENTIAL_ENCRYPTION_SALT",
                            "default-salt-change-in-production",
                        ),
                    )

                    if existing:
                        cur.execute(
                            """
                            UPDATE external_api_credentials
                            SET username = %s, password_encrypted = %s, service_url = %s,
                                updated_at = NOW()
                            WHERE service_name = 'copernicus-cdse'
                        """,
                            (username, password_hash, url),
                        )
                    else:
                        cur.execute(
                            """
                            INSERT INTO external_api_credentials
                            (service_name, service_url, auth_type, username, password_encrypted, is_active)
                            VALUES ('copernicus-cdse', %s, 'basic_auth', %s, %s, true)
                        """,
                            (url, username, password_hash),
                        )

                    conn.commit()
                    cur.close()
                    conn.close()
            except Exception as db_err:
                logger.warning(f"Could not save to database: {db_err}")

            return jsonify(
                {
                    "message": "Copernicus CDSE credentials saved successfully",
                    "configured": True,
                }
            ), 200
        else:
            return jsonify({"error": "Failed to save credentials to Kubernetes"}), 500

    except Exception as e:
        logger.error("Error saving Copernicus credentials: %s", redact(e))
        return jsonify({"error": "Internal server error"}), 500


@app.route("/api/admin/platform-credentials/aemet", methods=["GET"])
def get_aemet_credentials():
    """Get AEMET credentials status (PlatformAdmin only)"""
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401

    if not has_role("PlatformAdmin", payload):
        return jsonify({"error": "Only PlatformAdmin can access this endpoint"}), 403

    try:
        from kubernetes import client as k8s_client, config as k8s_config
        import base64

        try:
            k8s_config.load_incluster_config()
        except Exception:
            k8s_config.load_kube_config()

        v1 = k8s_client.CoreV1Api()

        try:
            secret = v1.read_namespaced_secret("aemet-secret", "nekazari")
            # Check both possible key names
            api_key = ""
            if secret.data.get("api_key"):
                api_key = base64.b64decode(secret.data["api_key"]).decode("utf-8")
            elif secret.data.get("api-key"):
                api_key = base64.b64decode(secret.data["api-key"]).decode("utf-8")

            return jsonify(
                {
                    "configured": bool(api_key),
                    "url": "https://opendata.aemet.es/opendata/api",
                }
            ), 200
        except Exception as e:
            if "404" in str(e) or "Not Found" in str(e):
                return jsonify(
                    {
                        "configured": False,
                        "url": "https://opendata.aemet.es/opendata/api",
                    }
                ), 200
            raise
    except ImportError:
        return jsonify(
            {"configured": False, "url": "https://opendata.aemet.es/opendata/api"}
        ), 200
    except Exception as e:
        logger.error("Error getting AEMET credentials: %s", redact(e))
        return jsonify({"error": "Internal server error"}), 500


@app.route("/api/admin/platform-credentials/aemet", methods=["POST"])
def save_aemet_credentials():
    """Save AEMET credentials to Kubernetes secret (PlatformAdmin only)"""
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401

    if not has_role("PlatformAdmin", payload):
        return jsonify({"error": "Only PlatformAdmin can access this endpoint"}), 403

    try:
        data = request.json
        api_key = data.get("api_key", "").strip()
        url = data.get("url", "https://opendata.aemet.es/opendata/api").strip()

        if not api_key:
            return jsonify({"error": "API Key is required"}), 400

        # Save to Kubernetes secret (use 'api_key' as key name for consistency)
        secret_data = {
            "api_key": api_key,
            "api-key": api_key,  # Also add legacy key name for backward compatibility
        }

        if create_or_update_k8s_secret("aemet-secret", "nekazari", secret_data):
            # Also save to database for reference
            try:
                import psycopg2
                from psycopg2.extras import RealDictCursor
                import hashlib

                # Use global POSTGRES_URL
                if POSTGRES_URL:
                    conn = psycopg2.connect(POSTGRES_URL)
                    cur = conn.cursor(cursor_factory=RealDictCursor)

                    # Check if exists
                    cur.execute("""
                        SELECT id FROM external_api_credentials
                        WHERE service_name = 'aemet'
                    """)
                    existing = cur.fetchone()

                    api_key_hash = api_key_digest(api_key)

                    if existing:
                        cur.execute(
                            """
                            UPDATE external_api_credentials
                            SET api_key_encrypted = %s, service_url = %s,
                                updated_at = NOW()
                            WHERE service_name = 'aemet'
                        """,
                            (api_key_hash, url),
                        )
                    else:
                        cur.execute(
                            """
                            INSERT INTO external_api_credentials
                            (service_name, service_url, auth_type, api_key_encrypted, is_active)
                            VALUES ('aemet', %s, 'api_key', %s, true)
                        """,
                            (url, api_key_hash),
                        )

                    conn.commit()
                    cur.close()
                    conn.close()
            except Exception as db_err:
                logger.warning(f"Could not save to database: {db_err}")

            return jsonify(
                {"message": "AEMET credentials saved successfully", "configured": True}
            ), 200
        else:
            return jsonify({"error": "Failed to save credentials to Kubernetes"}), 500

    except Exception as e:
        logger.error("Error saving AEMET credentials: %s", redact(e))
        return jsonify({"error": "Internal server error"}), 500


@app.route("/api/assets/<path:subpath>", methods=["GET", "POST", "DELETE", "OPTIONS"])
@cross_origin(origins=_cors_origins, supports_credentials=True)
def proxy_assets_requests(subpath):
    """Proxy asset management requests to entity-manager"""
    if request.method == "OPTIONS":
        return "", 204

    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing authorization"}), 401

    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid token"}), 401

    target_url = f"{ENTITY_MANAGER_URL}/api/assets/{subpath}"
    headers = {"Authorization": f"Bearer {token}"}

    try:
        if request.method == "GET":
            response = requests.get(
                target_url, headers=headers, params=request.args, timeout=10
            )
        elif request.method == "POST":
            # Handle multipart upload if present
            if "multipart/form-data" in request.content_type:
                response = requests.post(
                    target_url,
                    headers=headers,
                    data=request.data,
                    files=request.files,
                    timeout=30,
                )
            else:
                response = requests.post(
                    target_url,
                    headers=headers,
                    json=request.get_json(silent=True),
                    timeout=30,
                )
        elif request.method == "DELETE":
            response = requests.delete(target_url, headers=headers, timeout=10)
        else:
            return jsonify({"error": "Method not supported"}), 405

        return (response.content, response.status_code, response.headers.items())
    except Exception as e:
        logger.error(f"Error proxying asset request: {e}")
        return jsonify({"error": "Internal service connection error"}), 502


_OSM_TYPE_MAP = {
    "country": "country", "state": "region", "region": "region", "county": "county",
    "city": "city", "town": "town", "village": "village", "hamlet": "village",
    "street": "street", "residential": "street", "house": "house", "house_number": "house",
}


def _normalise_photon(payload):
    """Normalise Photon JSON to the frozen frontend contract.

    ``label`` stays the full comma-joined string (backwards compatible);
    ``name``/``secondary`` are optional richer fields the viewer may show.
    """
    out = []
    for f in (payload or {}).get("features", []):
        p = f.get("properties", {}) or {}
        coords = (f.get("geometry", {}) or {}).get("coordinates", [None, None])
        lon, lat = coords[0], coords[1]
        if lon is None or lat is None:
            continue
        name = p.get("name") or ""
        street = p.get("street") or ""
        housenumber = p.get("housenumber") or ""
        if not name and street:
            # Photon may omit name for house/street hits; rebuild from address parts.
            name = f"{housenumber} {street}".strip() if housenumber else street
        city = p.get("city") or p.get("town") or p.get("village") or p.get("locality") or ""
        county = p.get("county") or ""
        state = p.get("state") or ""
        country = p.get("country") or ""
        context_parts = []
        for part in (city, county, state, country):
            if part and part != name and part not in context_parts:
                context_parts.append(part)
        out.append({
            "label": ", ".join([x for x in [name] + context_parts if x]) or p.get("name", ""),
            "name": name,
            "secondary": ", ".join(context_parts),
            "lat": lat, "lon": lon,
            "bbox": _photon_extent_bbox(p.get("extent")),
            "type": _OSM_TYPE_MAP.get(p.get("osm_value") or p.get("type"), "other"),
            "countryCode": (p.get("countrycode") or "").upper(),
        })
    return out


def _photon_extent_bbox(ext):
    """Photon extent is [minLon, maxLat, maxLon, minLat]; contract bbox is [w, s, e, n]."""
    if ext and len(ext) == 4:
        try:
            return [float(ext[0]), float(ext[3]), float(ext[2]), float(ext[1])]
        except (TypeError, ValueError):
            return None
    return None


# Photon only supports these UI languages; anything else (es, eu, ...) is omitted
# so Photon returns local official names instead of rejecting the query.
_PHOTON_SUPPORTED_LANGS = frozenset(("de", "en", "fr"))


def _validated_float(value):
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if (f == f and f not in (float("inf"), float("-inf"))) else None


def _geocode_upstream_params(args):
    """Build the Photon query string from request args, dropping invalid values.

    Photon answers 400 for unsupported ``lang`` or malformed bbox/lat/lon, which
    surfaces to users as an opaque 502 — never forward unvalidated input.
    """
    q = args.get("q", "").strip()
    params = {"q": q}
    try:
        limit = min(int(args.get("limit", 5)), 10)
    except ValueError:
        limit = 5
    params["limit"] = max(1, limit)
    lang = (args.get("lang") or "").strip().lower()
    if lang in _PHOTON_SUPPORTED_LANGS:
        params["lang"] = lang
    bbox_raw = (args.get("bbox") or "").strip()
    if bbox_raw:
        parts = bbox_raw.split(",")
        if len(parts) == 4:
            w, s, e, n = (_validated_float(x) for x in parts)
            if None not in (w, s, e, n) and w < e and s < n and \
                    -180 <= w <= 180 and -180 <= e <= 180 and \
                    -90 <= s <= 90 and -90 <= n <= 90:
                params["bbox"] = f"{w:.6f},{s:.6f},{e:.6f},{n:.6f}"
    for k in ("lat", "lon"):
        v = _validated_float(args.get(k))
        if v is not None and ((k == "lat" and -90 <= v <= 90) or (k == "lon" and -180 <= v <= 180)):
            params[k] = f"{v:.6f}"
    return params


@app.route("/api/geocode", methods=["GET"])
@cross_origin(origins=_cors_origins, supports_credentials=True)
def proxy_geocode():
    token = get_request_token()
    if not token:
        return jsonify({"error": "unauthorized"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid token"}), 401
    tenant = extract_tenant_id(payload)
    if not tenant:
        return jsonify({"error": "Tenant not present in token"}), 403
    if not rate_limit(tenant):
        return jsonify({"error": "Rate limit exceeded"}), 429
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify({"results": []}), 200
    try:
        limit = min(int(request.args.get("limit", 5)), 10)
    except ValueError:
        limit = 5
    params = _geocode_upstream_params(request.args)
    try:
        r = requests.get(f"{GEOCODE_URL}/api", params=params, timeout=8,
                       headers={"User-Agent": "Nekazari-Geocoder/1.0"})
        r.raise_for_status()
        return jsonify({"results": _normalise_photon(r.json())[:limit]}), 200
    except Exception as e:
        app.logger.warning("geocode upstream error: %s", e)
        return jsonify({"error": "geocode_unavailable"}), 502


@app.route("/api/entities/parcels", methods=["POST", "OPTIONS"])
@app.route("/api/entities/parcels/<parcel_id>", methods=["PATCH", "DELETE", "OPTIONS"])
@cross_origin(origins=_cors_origins, supports_credentials=True)
def proxy_parcel_crud(parcel_id=None):
    """Proxy parcel CRUD to entity-manager (single writer for AgriParcel).

    Entity-manager serves at /entities/parcels (no /api prefix in its blueprint).
    The gateway path (/api/entities/parcels) strips /api and forwards.
    """
    if request.method == "OPTIONS":
        return "", 204

    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401
    tenant = extract_tenant_id(payload)
    if not tenant:
        return jsonify({"error": "Tenant not present in token"}), 401
    if not rate_limit(tenant):
        return jsonify({"error": "Rate limit exceeded"}), 429

    suffix = f"/{parcel_id}" if parcel_id else ""
    target_url = f"{ENTITY_MANAGER_URL}/entities/parcels{suffix}"
    headers = {"Authorization": f"Bearer {token}", "X-Tenant-ID": tenant}
    content_type = request.headers.get("Content-Type")
    if content_type:
        headers["Content-Type"] = content_type
    if KEYCLOAK_AUTH_AVAILABLE:
        try:
            signature = generate_hmac_signature(token, tenant)
            if signature:
                headers["X-Auth-Signature"] = signature
        except Exception as e:
            logger.warning(f"Failed to generate HMAC signature for parcel-crud: {e}")
    try:
        response = requests.request(
            request.method, target_url, headers=headers,
            params=request.args, data=request.get_data(), timeout=30,
        )
        return (response.content, response.status_code, response.headers.items())
    except Exception as e:
        logger.error(f"Error proxying parcel-crud request: {e}")
        return jsonify({"error": "Internal service connection error"}), 502


@app.route("/api/entities/plants", methods=["POST", "OPTIONS"])
@app.route("/api/entities/plants/<action>", methods=["POST", "OPTIONS"])
@cross_origin(origins=_cors_origins, supports_credentials=True)
def proxy_plants(action=None):
    """Proxy individual plant writes (AgriPlant) to entity-manager, their single writer.

    Entity-manager serves /entities/plants and /entities/plants/preview (no /api prefix).
    """
    if request.method == "OPTIONS":
        return "", 204
    if action not in (None, "preview"):
        return jsonify({"error": "Not found"}), 404

    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401
    tenant = extract_tenant_id(payload)
    if not tenant:
        return jsonify({"error": "Tenant not present in token"}), 401
    if not rate_limit(tenant):
        return jsonify({"error": "Rate limit exceeded"}), 429

    suffix = f"/{action}" if action else ""
    target_url = f"{ENTITY_MANAGER_URL}/entities/plants{suffix}"
    headers = {"Authorization": f"Bearer {token}", "X-Tenant-ID": tenant}
    content_type = request.headers.get("Content-Type")
    if content_type:
        headers["Content-Type"] = content_type
    if KEYCLOAK_AUTH_AVAILABLE:
        try:
            signature = generate_hmac_signature(token, tenant)
            if signature:
                headers["X-Auth-Signature"] = signature
        except Exception as e:
            logger.warning(f"Failed to generate HMAC signature for plants: {e}")
    try:
        response = requests.request(
            request.method, target_url, headers=headers,
            params=request.args, data=request.get_data(), timeout=60,
        )
        return (response.content, response.status_code, response.headers.items())
    except Exception as e:
        logger.error(f"Error proxying plants request: {e}")
        return jsonify({"error": "Internal service connection error"}), 502


@app.route("/api/entities/parcels/<path:subpath>", methods=["GET", "POST", "OPTIONS"])
@cross_origin(origins=_cors_origins, supports_credentials=True)
def proxy_parcel_modules(subpath):
    """Proxy the parcel-module CONTROL plane to entity-manager.

    Parcel CRUD goes through proxy_parcel_crud above; this handler is for
    /api/entities/parcels/<id>/modules/... only.
    """
    if request.method == "OPTIONS":
        return "", 204
    if "/modules" not in f"/{subpath}":
        return jsonify({"error": "not_found"}), 404

    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401
    tenant = extract_tenant_id(payload)
    if not tenant:
        return jsonify({"error": "Tenant not present in token"}), 401
    if not rate_limit(tenant):
        return jsonify({"error": "Rate limit exceeded"}), 429

    target_url = f"{ENTITY_MANAGER_URL}/api/entities/parcels/{subpath}"
    headers = {"Authorization": f"Bearer {token}", "X-Tenant-ID": tenant}
    content_type = request.headers.get("Content-Type")
    if content_type:
        headers["Content-Type"] = content_type
    if KEYCLOAK_AUTH_AVAILABLE:
        try:
            signature = generate_hmac_signature(token, tenant)
            if signature:
                headers["X-Auth-Signature"] = signature
        except Exception as e:
            logger.warning(f"Failed to generate HMAC signature for parcel-modules: {e}")
    try:
        response = requests.request(
            request.method, target_url, headers=headers,
            params=request.args, data=request.get_data(), timeout=30,
        )
        return (response.content, response.status_code, response.headers.items())
    except Exception as e:
        logger.error(f"Error proxying parcel-module request: {e}")
        return jsonify({"error": "Internal service connection error"}), 502


@app.route("/api/entities/parents", methods=["GET", "OPTIONS"])
@app.route("/api/entities/inventory", methods=["GET", "OPTIONS"])
@cross_origin(origins=_cors_origins, supports_credentials=True)
def proxy_entity_catalog():
    """Proxy entity-manager catalog endpoints (parents/inventory).

    GET-only read endpoints on the entities blueprint (/api/entities/parents,
    /api/entities/inventory) used by the entity wizard and dashboard. The
    entities blueprint serves them at /api/entities/<endpoint> (no
    /entity-manager prefix). Forwarded with auth + HMAC like the parcels proxy.
    """
    if request.method == "OPTIONS":
        return "", 204

    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401
    tenant = extract_tenant_id(payload)
    if not tenant:
        return jsonify({"error": "Tenant not present in token"}), 401
    if not rate_limit(tenant):
        return jsonify({"error": "Rate limit exceeded"}), 429

    endpoint = "parents" if request.path.endswith("/parents") else "inventory"
    target_url = f"{ENTITY_MANAGER_URL}/api/entities/{endpoint}"

    headers = {"Authorization": f"Bearer {token}", "X-Tenant-ID": tenant}
    if KEYCLOAK_AUTH_AVAILABLE:
        try:
            signature = generate_hmac_signature(token, tenant)
            if signature:
                headers["X-Auth-Signature"] = signature
        except Exception as e:
            logger.warning(f"Failed to generate HMAC signature for entity-catalog: {e}")
    try:
        response = requests.request(
            request.method, target_url, headers=headers,
            params=request.args, timeout=30,
        )
        return (response.content, response.status_code, response.headers.items())
    except Exception as e:
        logger.error(f"Error proxying entity-catalog request: {e}")
        return jsonify({"error": "Internal service connection error"}), 502


@app.route("/api/sensors/<path:subpath>", methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"])
@cross_origin(origins=_cors_origins, supports_credentials=True)
def proxy_sensor_management(subpath):
    """Proxy the tenant sensor API (register, dataloggers, devices, profiles) to entity-manager.

    The explicit GET /api/sensors and /api/sensors/stats routes above stay as they are.
    Forwarded with auth + HMAC like the parcels proxy.
    """
    if request.method == "OPTIONS":
        return "", 204

    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401
    tenant = extract_tenant_id(payload)
    if not tenant:
        return jsonify({"error": "Tenant not present in token"}), 401
    if not rate_limit(tenant):
        return jsonify({"error": "Rate limit exceeded"}), 429

    target_url = f"{ENTITY_MANAGER_URL}/api/sensors/{subpath}"
    headers = {"Authorization": f"Bearer {token}", "X-Tenant-ID": tenant}
    content_type = request.headers.get("Content-Type")
    if content_type:
        headers["Content-Type"] = content_type
    if KEYCLOAK_AUTH_AVAILABLE:
        try:
            signature = generate_hmac_signature(token, tenant)
            if signature:
                headers["X-Auth-Signature"] = signature
        except Exception as e:
            logger.warning(f"Failed to generate HMAC signature for sensors: {e}")
    try:
        response = requests.request(
            request.method, target_url, headers=headers,
            params=request.args, data=request.get_data(), timeout=30,
        )
        return (response.content, response.status_code, response.headers.items())
    except Exception as e:
        logger.error(f"Error proxying sensors request: {e}")
        return jsonify({"error": "Internal service connection error"}), 502


@app.route("/api/datalogger-link/", defaults={"rest": ""}, strict_slashes=False,
           methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
@app.route("/api/datalogger-link/<path:rest>", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
def proxy_datalogger_link(rest):
    """Forward the four datalogger link calls to entity-manager's internal twins.

    A logger is not a user: no cookie and no Authorization header go upstream,
    only the credential header (which entity-manager alone can verify) and the
    gateway's own internal-service secret. No CORS. Anything under this prefix
    that is not exactly v1/<call> is answered here, so it never falls through
    to the module catch-all.
    """
    parts = rest.split("/")
    raw = request.environ.get("RAW_URI") or request.environ.get("REQUEST_URI") or ""
    if len(parts) != 2 or parts[0] != "v1" or parts[1] not in _DL_LINK_CALLS or "%" in raw.split("?", 1)[0]:
        return jsonify({"error": "Not Found"}), 404
    call = parts[1]
    if request.method != _DL_LINK_CALLS[call]:
        return jsonify({"error": "Method Not Allowed"}), 405

    # Per-address cap first, on every call: rotating garbage credentials from
    # one address ends here, before any body read or upstream call.
    address = request.remote_addr or "unknown"
    if not _dl_link_allow(address, _DL_LINK_ADDRESS_LIMIT, _dl_addr_window):
        return jsonify({"error": "Rate limit exceeded"}), 429

    credential = request.headers.get(DATALOGGER_CREDENTIAL_HEADER)
    if call == "pair":
        allowed = _dl_link_allow(address, _DL_LINK_PAIR_LIMIT, _dl_pair_window)
    else:
        if not credential:
            return jsonify({"error": "unauthorized"}), 401
        key = hashlib.sha256(credential.encode("utf-8")).hexdigest()
        allowed = _dl_link_allow(key, _DL_LINK_CALL_LIMIT)
    if not allowed:
        return jsonify({"error": "Rate limit exceeded"}), 429

    # Size is checked on the declared length first and then while reading, so an
    # oversized body is never held in memory.
    if request.content_length is not None and request.content_length > _DL_LINK_MAX_BODY:
        return jsonify({"error": "Payload too large"}), 413
    # One read() may return fewer bytes than asked: loop to EOF, in bounded chunks.
    chunks, total = [], 0
    while total <= _DL_LINK_MAX_BODY:
        chunk = request.stream.read(min(65536, _DL_LINK_MAX_BODY + 1 - total))
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
    if total > _DL_LINK_MAX_BODY:
        return jsonify({"error": "Payload too large"}), 413
    body = b"".join(chunks)

    secret = os.getenv("INTERNAL_SERVICE_SECRET", "")
    if not secret:
        logger.error("Datalogger link unavailable: internal service secret not configured")
        return jsonify({"error": "Service unavailable"}), 503

    headers = {"X-Internal-Service-Secret": secret}
    content_type = request.headers.get("Content-Type")
    if content_type:
        headers["Content-Type"] = content_type
    if credential:
        headers[DATALOGGER_CREDENTIAL_HEADER] = credential
    try:
        response = requests.request(
            request.method,
            f"{ENTITY_MANAGER_URL}/internal/datalogger-link/v1/{call}",
            headers=headers, params=request.args if call == "routing" else None,
            data=body, timeout=30,
            allow_redirects=False,
        )
    except Exception as e:
        # Class name only: exception text can carry the upstream URL.
        logger.error("Datalogger link upstream error on %s: %s", call, type(e).__name__)
        return jsonify({"error": "Internal service connection error"}), 502
    if 300 <= response.status_code < 400:
        logger.error("Datalogger link upstream redirect on %s refused", call)
        return jsonify({"error": "Internal service connection error"}), 502
    return (
        response.content,
        response.status_code,
        {"Content-Type": response.headers.get("Content-Type", "application/json")},
    )


@app.route("/api/core/sync/vectorial", methods=["GET", "POST", "OPTIONS"])
@cross_origin(origins=_cors_origins, supports_credentials=True)
def proxy_vector_sync_requests():
    """Proxy WatermelonDB vector sync (GET pull, POST push) to entity-manager."""
    if request.method == "OPTIONS":
        return "", 204

    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing authorization"}), 401

    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid token"}), 401

    tenant = extract_tenant_id(payload)
    if not tenant:
        return jsonify({"error": "Tenant not present in token"}), 401

    target_url = f"{ENTITY_MANAGER_URL}/api/core/sync/vectorial"
    headers = {"Authorization": f"Bearer {token}", "X-Tenant-ID": tenant}
    if KEYCLOAK_AUTH_AVAILABLE:
        try:
            signature = generate_hmac_signature(token, tenant)
            if signature:
                headers["X-Auth-Signature"] = signature
        except Exception as e:
            logger.warning(f"Failed to generate HMAC signature for vector-sync: {e}")

    try:
        if request.method == "GET":
            response = requests.get(
                target_url, headers=headers, params=request.args, timeout=30
            )
        elif request.method == "POST":
            response = requests.post(
                target_url,
                headers=headers,
                params=request.args,
                json=request.get_json(silent=True),
                timeout=60,
            )
        else:
            return jsonify({"error": "Method not supported"}), 405
        return (response.content, response.status_code, response.headers.items())
    except Exception as e:
        logger.error(f"Error proxying vector sync request: {e}")
        return jsonify({"error": "Internal service connection error"}), 502


@app.route("/api/routing/tiles/<path:subpath>", methods=["GET", "OPTIONS"])
@cross_origin(origins=_cors_origins, supports_credentials=True)
def proxy_routing_tiles(subpath):
    """Proxy PMTiles download requests to GIS routing module."""
    if request.method == "OPTIONS":
        return "", 204
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid token"}), 401
    tenant = extract_tenant_id(payload)
    if not tenant:
        return jsonify({"error": "Tenant not present in token"}), 401
    if not subpath or ".." in subpath or "/" in subpath:
        return jsonify({"error": "Invalid tile path"}), 400
    target_url = f"{ROUTING_API_URL}/api/routing/tiles"
    req_params = dict(request.args)
    req_params["parcel_id"] = subpath
    headers = {"Authorization": f"Bearer {token}", "X-Tenant-ID": tenant}
    if KEYCLOAK_AUTH_AVAILABLE:
        try:
            signature = generate_hmac_signature(token, tenant)
            if signature:
                headers["X-Auth-Signature"] = signature
        except Exception as e:
            logger.warning(f"Failed to generate HMAC signature for routing-tiles: {e}")
    try:
        response = requests.get(
            target_url, headers=headers, params=req_params, timeout=120
        )
        return (response.content, response.status_code, response.headers.items())
    except Exception as e:
        logger.error(f"Error proxying PMTiles request: {e}")
        return jsonify({"error": "Internal service connection error"}), 502


# Field-image parcel resolution constants (generous buffer by design — see spec).
PARCEL_BUFFER_K = 3.0
PARCEL_BUFFER_FLOOR_M = 50


def resolve_parcel_for_point(tenant, lng, lat, accuracy):
    """Best-effort resolution of the AgriParcel a field photo belongs to.

    Two-step NGSI-LD geo-query against Orion-LD, tenant-scoped:
      1. georel=intersects  -> parcel strictly containing the point.
      2. georel=near;maxDistance==<margin> -> nearest parcel within buffer.
    Margin = max(accuracy * K, FLOOR_M). Never raises; returns parcel id or None.
    """
    try:
        from ngsi_headers import inject_fiware_headers as _inject_headers

        orion = os.getenv("ORION_URL", "http://orion-service:1026")
        headers = _inject_headers({"Accept": "application/json"}, tenant)
        coords = f"[{lng},{lat}]"
        base = {
            "type": "AgriParcel",
            "geometry": "Point",
            "coordinates": coords,
            "limit": "1",
        }
        intersects = dict(base, georel="intersects")
        r = requests.get(
            f"{orion}/ngsi-ld/v1/entities",
            params=intersects,
            headers=headers,
            timeout=8,
        )
        if r.status_code == 200 and r.json():
            return r.json()[0].get("id")
        margin = int(max((accuracy or 0) * PARCEL_BUFFER_K, PARCEL_BUFFER_FLOOR_M))
        near = dict(base, georel=f"near;maxDistance=={margin}")
        r = requests.get(
            f"{orion}/ngsi-ld/v1/entities", params=near, headers=headers, timeout=8
        )
        if r.status_code == 200 and r.json():
            return r.json()[0].get("id")
    except Exception as e:
        logger.warning("Parcel resolution failed (non-fatal): %s", e)
    return None


FIELD_IMAGE_TAGS = (
    "pest",
    "disease",
    "weed",
    "damage",
    "crop_status",
    "soil_water",
    "other",
)
_AGRI_PARCEL_URN_RE = re.compile(r"^urn:ngsi-ld:AgriParcel:[A-Za-z0-9._~:-]+$")
_UUID4_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)
_ORION_WRITE_OK = (200, 201, 204)  # 207 (partial) is a failure for a single entity


def _normalise_captured_at(raw):
    """ISO-8601 -> UTC '%Y-%m-%dT%H:%M:%SZ'; naive = UTC. None if unparseable."""
    try:
        text = raw.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
    except (ValueError, AttributeError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _s3_object_exists(s3, bucket, key):
    """True unless MinIO says the key is absent. Unknown errors count as
    'exists' so a failed Orion write never deletes an object we did not create."""
    try:
        s3.head_object(Bucket=bucket, Key=key)
        return True
    except Exception as e:  # botocore ClientError carries the code in .response
        code = str(getattr(e, "response", {}).get("Error", {}).get("Code", ""))
        return code not in ("404", "NoSuchKey", "NotFound")


@app.route("/api/field-images/upload", methods=["POST", "OPTIONS"])
@cross_origin(origins=_cors_origins, supports_credentials=True)
def field_image_upload():
    """Upload field-captured image to MinIO and optionally create NGSI-LD observation."""
    if request.method == "OPTIONS":
        return "", 204
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid token"}), 401
    tenant = extract_tenant_id(payload)
    if not tenant:
        return jsonify({"error": "Tenant not present in token"}), 401
    image_file = request.files.get("image")
    if not image_file:
        return jsonify({"error": "image file is required"}), 400
    filename = image_file.filename or "capture.jpg"
    if not filename.lower().endswith((".jpg", ".jpeg", ".png")):
        return jsonify({"error": "Only JPEG and PNG images are accepted"}), 400
    image_file.seek(0, 2)
    size = image_file.tell()
    image_file.seek(0)
    if size > 20 * 1024 * 1024:
        return jsonify({"error": "Image must be under 20MB"}), 400
    lat = request.form.get("lat", type=float)
    lng = request.form.get("lng", type=float)
    accuracy = request.form.get("accuracy", type=float)
    note = (request.form.get("note") or "")[:200]
    if lat is None or lng is None:
        return jsonify({"error": "lat and lng are required"}), 400
    if not (-90 <= lat <= 90) or not (-180 <= lng <= 180):
        return jsonify({"error": "lat must be in [-90, 90], lng in [-180, 180]"}), 400
    raw_captured = request.form.get("captured_at")
    if raw_captured:
        captured_at = _normalise_captured_at(raw_captured)
        if captured_at is None:
            return jsonify({"error": "invalid_captured_at"}), 400
    else:
        captured_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    tag = request.form.get("tag") or None
    if tag is not None and tag not in FIELD_IMAGE_TAGS:
        return jsonify({"error": "invalid_tag"}), 400
    client_id = request.form.get("client_id") or None
    if client_id is not None:
        client_id = client_id.strip().lower()
        if not _UUID4_RE.match(client_id):
            return jsonify({"error": "invalid_client_id"}), 400
    req_parcel_id = request.form.get("parcel_id") or None
    if req_parcel_id is not None and not _AGRI_PARCEL_URN_RE.match(req_parcel_id):
        return jsonify({"error": "invalid_parcel_id"}), 400

    from ngsi_headers import inject_fiware_headers as _canonical_headers

    ORION_LD_URL = os.getenv("ORION_URL", "http://orion-service:1026")
    read_headers = _canonical_headers({"Accept": "application/json"}, tenant)

    def _orion_get(entity_id):
        """GET one entity: (status, json|None). Raises on transport errors."""
        r = requests.get(
            f"{ORION_LD_URL}/ngsi-ld/v1/entities/{entity_id}",
            headers=read_headers,
            timeout=8,
        )
        return r.status_code, (r.json() if r.status_code == 200 else None)

    now = datetime.now(timezone.utc)
    ts = now.strftime("%Y%m%dT%H%M%S")
    ext = "jpg" if filename.lower().endswith((".jpg", ".jpeg")) else "png"
    if client_id:
        entity_id = f"urn:ngsi-ld:AgriParcelRecord:{tenant}:{client_id}"
        minio_key = f"field-images/{tenant}/{client_id}.{ext}"
    else:
        uuid_str = str(uuid.uuid4())[:8]
        entity_id = f"urn:ngsi-ld:AgriParcelRecord:photo-{ts}-{uuid_str}"
        minio_key = f"field-images/{tenant}/{ts}_{uuid_str}.{ext}"
    # Relative URL: consumers (web viewer, mobile) prepend their own API base
    # (VITE_API_URL / EXPO_PUBLIC_API_URL), per platform convention. Avoids
    # hardcoding the production domain in source.
    image_url = f"/api/field-images/{minio_key}"

    MINIO_ENDPOINT = os.getenv("MINIO_ENDPOINT", "minio-service:9000")
    bucket = "nekazari-frontend"
    try:
        s3 = boto3.client(
            "s3",
            endpoint_url=f"http://{MINIO_ENDPOINT}",
            aws_access_key_id=os.getenv("MINIO_ACCESS_KEY", ""),
            aws_secret_access_key=os.getenv("MINIO_SECRET_KEY", ""),
            config=boto3.session.Config(signature_version="s3v4"),
            region_name="us-east-1",
        )
    except Exception as e:
        logger.error(f"MinIO client init failed: {e}")
        return jsonify({"error": "Image storage unavailable"}), 502

    try:
        # Idempotency: the ENTITY decides, but only if its object is still in
        # storage (entity without object = a write whose cleanup raced; the
        # retry must restore the object and re-upsert).
        if client_id:
            status, existing = _orion_get(entity_id)
            if status == 200 and _s3_object_exists(s3, bucket, minio_key):
                return jsonify(
                    {
                        "success": True,
                        "image_url": (existing.get("imageUrl") or {}).get("value")
                        or image_url,
                        "entity_id": entity_id,
                        "parcel_id": (existing.get("hasAgriParcel") or {}).get(
                            "object"
                        ),
                        "duplicate": True,
                    }
                ), 200
            if status not in (200, 404):
                logger.error("Orion duplicate check returned %s", status)
                return jsonify({"error": "record_not_saved"}), 502
        # An explicit parcel (user-confirmed) wins over point-in-polygon.
        if req_parcel_id:
            status, _ = _orion_get(req_parcel_id)
            if status == 404:
                return jsonify({"error": "parcel_not_found"}), 404
            if status != 200:
                logger.error("Orion parcel check returned %s", status)
                return jsonify({"error": "record_not_saved"}), 502
            parcel_id = req_parcel_id
        else:
            parcel_id = None
    except Exception as e:
        logger.error("Orion pre-check failed: %s", e)
        return jsonify({"error": "record_not_saved"}), 502
    if not req_parcel_id:
        parcel_id = resolve_parcel_for_point(tenant, lng, lat, accuracy)

    existed = False
    try:
        if client_id:
            existed = _s3_object_exists(s3, bucket, minio_key)
        s3.put_object(
            Bucket=bucket,
            Key=minio_key,
            Body=image_file.read(),
            ContentType="image/jpeg" if ext == "jpg" else "image/png",
        )
    except Exception as e:
        logger.error(f"MinIO upload failed: {e}")
        return jsonify({"error": "Image storage unavailable"}), 502

    ngsi_entity = {
        "id": entity_id,
        "type": "AgriParcelRecord",
        "imageUrl": {"type": "Property", "value": image_url},
        "location": {
            "type": "GeoProperty",
            "value": {"type": "Point", "coordinates": [lng, lat]},
        },
        "dateObserved": {"type": "Property", "value": captured_at},
        "belongsTo": {
            "type": "Relationship",
            "object": f"urn:ngsi-ld:Tenant:{tenant}",
        },
    }
    if parcel_id:
        ngsi_entity["hasAgriParcel"] = {"type": "Relationship", "object": parcel_id}
    if note:
        ngsi_entity["note"] = {"type": "Property", "value": note}
    if accuracy is not None:
        ngsi_entity["accuracy"] = {"type": "Property", "value": accuracy}
    if tag:
        ngsi_entity["category"] = {"type": "Property", "value": tag}
    ctx_url = os.getenv(
        "CONTEXT_URL", "http://api-gateway-service:5000/ngsi-ld-context.json"
    )
    ngsi_entity["@context"] = [ctx_url]
    # Use the canonical header builder with has_context_in_body=True. The
    # request-aware gateway wrapper would mis-detect this multipart upload
    # request as non-JSON and force Content-Type application/json + Link,
    # which combined with the body @context makes Orion-LD reject the entity.
    ngsi_headers = _canonical_headers({}, tenant=tenant, has_context_in_body=True)
    saved = False
    write_outcome_unknown = False
    try:
        if client_id:
            ngsi_resp = requests.post(
                f"{ORION_LD_URL}/ngsi-ld/v1/entityOperations/upsert?options=update",
                json=[ngsi_entity],
                headers=ngsi_headers,
                timeout=10,
            )
        else:
            ngsi_resp = requests.post(
                f"{ORION_LD_URL}/ngsi-ld/v1/entities",
                json=ngsi_entity,
                headers=ngsi_headers,
                timeout=10,
            )
        saved = ngsi_resp.status_code in _ORION_WRITE_OK
        if not saved:
            logger.error(
                "Orion rejected field image record: %s %s",
                ngsi_resp.status_code,
                (ngsi_resp.text or "")[:200],
            )
    except Exception as e:
        # Timeout/transport error: Orion may have committed. Keep the object,
        # a retry finds the entity and (if needed) restores the object.
        write_outcome_unknown = True
        logger.error("NGSI-LD observation creation failed: %s", e)
    if not saved:
        if not existed and not write_outcome_unknown:
            try:
                s3.delete_object(Bucket=bucket, Key=minio_key)
            except Exception as e:
                logger.warning("Orphan image cleanup failed: %s", e)
        return jsonify({"error": "record_not_saved"}), 502
    return jsonify(
        {
            "success": True,
            "image_url": image_url,
            "entity_id": entity_id,
            "parcel_id": parcel_id,
            "duplicate": False,
        }
    ), 200


@app.route("/api/field-images/<path:key>", methods=["GET", "OPTIONS"])
@cross_origin(origins=_cors_origins, supports_credentials=True)
def field_image_read(key):
    """Authenticated, tenant-scoped read proxy for field images in MinIO."""
    if request.method == "OPTIONS":
        return "", 204
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid token"}), 401
    tenant = extract_tenant_id(payload)
    if not tenant:
        return jsonify({"error": "Tenant not present in token"}), 401
    # Keys are field-images/<tenant>/<file>; enforce ownership.
    parts = key.split("/")
    if len(parts) < 3 or parts[0] != "field-images" or parts[1] != tenant:
        return jsonify({"error": "Forbidden"}), 403
    MINIO_ENDPOINT = os.getenv("MINIO_ENDPOINT", "minio-service:9000")
    try:
        s3 = boto3.client(
            "s3",
            endpoint_url=f"http://{MINIO_ENDPOINT}",
            aws_access_key_id=os.getenv("MINIO_ACCESS_KEY", ""),
            aws_secret_access_key=os.getenv("MINIO_SECRET_KEY", ""),
            config=boto3.session.Config(signature_version="s3v4"),
            region_name="us-east-1",
        )
        obj = s3.get_object(Bucket="nekazari-frontend", Key=key)
    except Exception as e:
        logger.warning("Field image read failed: %s", e)
        return jsonify({"error": "Image not found"}), 404
    content_type = obj.get("ContentType", "image/jpeg")
    data = obj["Body"].read()
    resp = make_response(data)
    resp.headers["Content-Type"] = content_type
    resp.headers["Cache-Control"] = "private, max-age=86400"
    return resp


@app.route("/api/push/register", methods=["POST", "OPTIONS"])
@cross_origin(origins=_cors_origins, supports_credentials=True)
def proxy_push_register():
    """Proxy device token registration to push-notification-service."""
    if request.method == "OPTIONS":
        return "", 204
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid token"}), 401
    tenant = extract_tenant_id(payload)
    if not tenant:
        return jsonify({"error": "Tenant not present in token"}), 401
    user_id = payload.get("sub")
    if not user_id:
        return jsonify({"error": "Subject not present in token"}), 401
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "JSON object body required"}), 400
    # Identity comes from the validated token, never from the client body:
    # otherwise a user could register a device under someone else's account
    # and receive their notifications.
    body["user_id"] = user_id
    body["tenant_id"] = tenant
    target_url = "http://push-notification-service:5000/register"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    try:
        response = requests.post(target_url, headers=headers, json=body, timeout=10)
        return safe_proxy_response(response)
    except requests.exceptions.RequestException as e:
        logger.error(f"Error proxying push register: {e}")
        return jsonify({"error": "Internal service connection error"}), 502


@app.route(
    "/api/tenant/<path:subpath>",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
@cross_origin(origins=_cors_origins, supports_credentials=True)
def proxy_tenant_requests(subpath):
    """Proxy tenant requests to tenant-user-api or tenant-webhook"""
    if request.method == "OPTIONS":
        return "", 204

    # Validate JWT token from header or cookie
    token = get_request_token()
    if not token:
        logger.warning(f"Missing or invalid authorization for /api/tenant/{subpath}")
        return jsonify({"error": "Missing or invalid authorization header"}), 401

    # check_suspension=False: the explicit TENANT_SUSPENDED answer below must
    # reach the client instead of a generic 401.
    payload = validate_jwt_token(token, check_suspension=False)
    if not payload:
        logger.warning(f"Token validation failed for /api/tenant/{subpath}")
        return jsonify({"error": "Invalid or expired token"}), 401

    # Suspension check: block requests from suspended tenants
    tenant = extract_tenant_id(payload)
    if tenant and tenant != "platform" and _is_tenant_suspended(tenant):
        return jsonify(
            {
                "error": "TENANT_SUSPENDED",
                "message": "Tu cuenta ha sido suspendida. Contacta con el administrador de la plataforma.",
            }
        ), 403

    # Route logic:
    # 1. tenant/users -> tenant-user-api-service
    # 2. Everything else -> tenant-webhook-service
    if subpath.startswith("users") or subpath.startswith("profile"):
        target_url = f"{TENANT_USER_API_URL}/api/tenant/{subpath}"
    else:
        target_url = f"{TENANT_WEBHOOK_URL}/api/tenant/{subpath}"

    # Forward request
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": request.content_type or "application/json",
    }

    # Forward query parameters
    params = dict(request.args)

    try:
        if request.method == "GET":
            response = requests.get(
                target_url, headers=headers, params=params, timeout=10
            )
        elif request.method == "POST":
            response = requests.post(
                target_url,
                headers=headers,
                params=params,
                json=request.get_json(silent=True),
                timeout=10,
            )
        elif request.method == "PUT":
            response = requests.put(
                target_url,
                headers=headers,
                params=params,
                json=request.get_json(silent=True),
                timeout=10,
            )
        elif request.method == "PATCH":
            response = requests.patch(
                target_url,
                headers=headers,
                params=params,
                json=request.get_json(silent=True),
                timeout=10,
            )
        elif request.method == "DELETE":
            response = requests.delete(
                target_url, headers=headers, params=params, timeout=10
            )
        else:
            return jsonify({"error": f"Method {request.method} not supported"}), 405

        return (response.content, response.status_code, response.headers.items())

    except Exception as e:
        logger.error(f"Error proxying tenant request to {target_url}: {e}")
        return jsonify({"error": "Failed to connect to internal service"}), 502


@app.route("/api/terms/<language>", methods=["GET", "OPTIONS"])
def public_terms_proxy(language):
    """Public endpoint for terms & conditions (used during registration)."""
    if request.method == "OPTIONS":
        return "", 204
    target_url = f"{ENTITY_MANAGER_URL}/api/admin/terms/{language}"
    try:
        resp = requests.get(target_url, timeout=10)
        return (resp.content, resp.status_code, dict(resp.headers))
    except Exception as e:
        logger.error(f"Error proxying public terms: {e}")
        return jsonify({"content": "", "last_updated": None, "language": language}), 200


@app.route("/api/public/platform-settings", methods=["GET", "OPTIONS"])
def public_platform_settings_proxy():
    """Public endpoint for non-sensitive platform settings used before login."""
    if request.method == "OPTIONS":
        return "", 204
    target_url = f"{ENTITY_MANAGER_URL}/api/public/platform-settings"
    try:
        resp = requests.get(target_url, timeout=10)
        return jsonify(resp.json()), resp.status_code
    except Exception as e:
        logger.error(f"Error proxying public platform settings: {e}")
        return jsonify({"landing_mode": "standard"}), 200


@app.route(
    "/api/admin/<path:subpath>",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
def proxy_admin_requests(subpath):
    """Proxy administrative requests using a deterministic routing map."""
    if request.method == "OPTIONS":
        return "", 204

    # 1. Enforcement: Only admins can access these routes
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401

    if not has_role("PlatformAdmin", payload):
        logger.warning(
            f"Unauthorized admin access attempt by {payload.get('preferred_username')} on /api/admin/{subpath}"
        )
        return jsonify({"error": "PlatformAdmin access required"}), 403

    # 2. Deterministic Routing Map
    # Hostnames match internal Kubernetes service names
    ADMIN_ROUTE_MAP = {
        # ENTITY-MANAGER: Core entity metadata, logs, and assets
        "audit-logs": ENTITY_MANAGER_URL,
        "terms": ENTITY_MANAGER_URL,
        "platform-settings": ENTITY_MANAGER_URL,
        "tenant-usage": ENTITY_MANAGER_URL,
        "assets": ENTITY_MANAGER_URL,
        "parcels": ENTITY_MANAGER_URL,
        # TENANT-WEBHOOK: Marketplace, Tenants, Activations, Limits, and Codes
        "tenants": TENANT_WEBHOOK_URL,
        "activations": TENANT_WEBHOOK_URL,
        "tenant-limits": TENANT_WEBHOOK_URL,
        "api-keys": TENANT_WEBHOOK_URL,
        "users": TENANT_WEBHOOK_URL,
        "platform-credentials": TENANT_WEBHOOK_URL,
    }

    path_parts = subpath.split("/")
    route_key = path_parts[0]

    # Special cases: sub-resource routing within tenants/*
    if route_key == "tenants" and len(path_parts) > 2:
        sub_resource = path_parts[2]
        if sub_resource == "purge":
            target_base_url = (
                TENANT_WEBHOOK_URL  # Moved from entity-manager (was broken)
            )
        elif sub_resource == "inventory":
            target_base_url = ENTITY_MANAGER_URL  # Read-only aggregation
        elif sub_resource == "suspend":
            target_base_url = TENANT_WEBHOOK_URL
        elif sub_resource == "restore":
            target_base_url = TENANT_WEBHOOK_URL
        else:
            target_base_url = TENANT_WEBHOOK_URL  # Default for tenants/* sub-routes
    else:
        target_base_url = ADMIN_ROUTE_MAP.get(route_key)

    # Special case: user tenant reassignment
    if route_key == "users" and len(path_parts) > 2 and path_parts[2] == "tenant":
        target_base_url = TENANT_WEBHOOK_URL

    if not target_base_url:
        logger.error(f"Unmapped admin route: /api/admin/{subpath}")
        return jsonify({"error": f"Admin route /{route_key} is not configured"}), 404

    target_url = f"{target_base_url}/api/admin/{subpath}"

    tenant = extract_tenant_id(payload)

    try:
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": request.content_type or "application/json",
            "X-Tenant-ID": tenant,
        }

        signature = generate_hmac_signature(token, tenant)
        if signature:
            headers["X-Auth-Signature"] = signature

        method = request.method
        params = dict(request.args)
        json_data = (
            request.get_json(silent=True)
            if method in ["POST", "PUT", "PATCH"]
            else None
        )

        # Long-running admin operations need a generous timeout because they
        # orchestrate Kubernetes script execution (create-tenant.sh: kubectl
        # apply + namespace + RBAC + ResourceQuota + NetworkPolicy + waits)
        # which routinely takes 60-180 s. Default stays 30 s for fast ops
        # like listing/updating.
        SLOW_ADMIN_OPS = {
            ("tenants", "POST"),  # create_tenant_directly
            ("tenants", "DELETE"),  # legacy delete (now goes through suspend+purge)
        }
        if (route_key, method) in SLOW_ADMIN_OPS or (
            route_key == "tenants"
            and len(path_parts) > 2
            and path_parts[2] in {"purge", "suspend", "restore"}
        ):
            proxy_timeout = 300
        else:
            proxy_timeout = 30

        response = requests.request(
            method=method,
            url=target_url,
            headers=headers,
            params=params,
            json=json_data,
            timeout=proxy_timeout,
        )

        return (response.content, response.status_code, response.headers.items())

    except Exception as e:
        logger.error(f"Error proxying admin request to {target_url}: {e}")
        return jsonify({"error": "Internal service connection error"}), 502


@app.route(
    "/api/weather/<path:subpath>",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
def proxy_weather_requests(subpath):
    """Proxy weather service requests to entity-manager"""
    logger.info(f"Weather request received: {request.method} /api/weather/{subpath}")
    # Handle CORS preflight
    if request.method == "OPTIONS":
        response = make_response()
        cors_origin = get_cors_origin()
        if cors_origin:
            response.headers["Access-Control-Allow-Origin"] = cors_origin
            response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers["Access-Control-Allow-Methods"] = (
            "GET, POST, PUT, PATCH, DELETE, OPTIONS"
        )
        response.headers["Access-Control-Allow-Headers"] = (
            "Authorization, Content-Type, X-Tenant-ID, X-Module-Id, Cookie"
        )
        response.headers["Access-Control-Max-Age"] = "3600"
        response.headers["Vary"] = "Origin"
        return response, 200

    # Validate JWT token (optional for some endpoints like municipalities/search)
    token = get_request_token()
    payload = None
    tenant = None

    if token:
        payload = validate_jwt_token(token)
        if payload:
            tenant = extract_tenant_id(payload)
            logger.info(f"Token validated for /api/weather/{subpath}, tenant: {tenant}")
        else:
            logger.warning(
                f"Token validation failed for /api/weather/{subpath}, but continuing (endpoint may allow unauthenticated)"
            )
    else:
        logger.info(
            f"No authorization header for /api/weather/{subpath}, continuing (endpoint may allow unauthenticated)"
        )

    # For municipalities/search, allow unauthenticated requests (entity-manager will handle auth)
    # For other endpoints, require authentication
    if subpath != "municipalities/search" and not payload:
        logger.warning(
            f"Missing or invalid authorization header for /api/weather/{subpath}"
        )
        return jsonify({"error": "Missing or invalid authorization header"}), 401

    # The tenant comes only from the validated token; a client header is never
    # trusted, because the gateway signs whatever tenant it forwards.
    if not tenant:
        if subpath != "municipalities/search":
            logger.warning(f"Token without tenant refused on /api/weather/{subpath}")
            return jsonify({"error": "Tenant not present in token"}), 403
        # municipalities/search serves shared data: answer it as anonymous,
        # rate-limited per client address, never in a real tenant's bucket.
        tenant = None
        token = None

    # Rate limit
    if not rate_limit(tenant or f"anonymous:{request.remote_addr or 'unknown'}"):
        logger.warning(
            f"Rate limit exceeded for tenant {tenant} on /api/weather/{subpath}"
        )
        return jsonify({"error": "Rate limit exceeded"}), 429

    logger.info(
        f"Weather request to /api/weather/{subpath} for tenant {tenant} - forwarding to entity-manager"
    )

    try:
        # Build target URL
        target_url = f"{WEATHER_API_URL}/api/weather/{subpath}"

        # Prepare headers for entity-manager
        headers = {"Content-Type": request.content_type or "application/json"}
        if tenant:
            headers["X-Tenant-ID"] = tenant
        # Only add Authorization header if we have a valid token
        if token:
            headers["Authorization"] = f"Bearer {token}"

        # Sign only a tenant taken from a token; anonymous calls go unsigned.
        if token and KEYCLOAK_AUTH_AVAILABLE:
            try:
                signature = generate_hmac_signature(token, tenant)
                if signature:
                    headers["X-Auth-Signature"] = signature
            except Exception as e:
                logger.warning(f"Failed to generate HMAC signature: {e}")

        # Forward query params
        params = dict(request.args)

        # Forward request body for POST/PUT/PATCH
        json_data = None
        if request.method in ["POST", "PUT", "PATCH"] and request.is_json:
            json_data = request.get_json(silent=True)
        elif request.data:
            json_data = request.get_json(silent=True)

        # Forward request to entity-manager
        if request.method == "GET":
            response = requests.get(
                target_url, headers=headers, params=params, timeout=30
            )
        elif request.method == "POST":
            response = requests.post(
                target_url, headers=headers, json=json_data, params=params, timeout=30
            )
        elif request.method == "PUT":
            response = requests.put(
                target_url, headers=headers, json=json_data, params=params, timeout=30
            )
        elif request.method == "PATCH":
            response = requests.patch(
                target_url, headers=headers, json=json_data, params=params, timeout=30
            )
        elif request.method == "DELETE":
            response = requests.delete(
                target_url, headers=headers, params=params, timeout=30
            )
        else:
            return jsonify({"error": "Method not allowed"}), 405

        # Return response from entity-manager
        response_headers = dict(response.headers)
        # Remove content-encoding if present to avoid double encoding
        response_headers.pop("Content-Encoding", None)
        response_headers.pop("Transfer-Encoding", None)

        # Ensure CORS headers are present in the response
        cors_origin = get_cors_origin()
        if cors_origin:
            response_headers["Access-Control-Allow-Origin"] = cors_origin
            response_headers["Access-Control-Allow-Credentials"] = "true"
            response_headers["Access-Control-Allow-Headers"] = (
                "Authorization, Content-Type, X-Tenant-ID"
            )
            response_headers["Vary"] = "Origin"

        return make_response((response.text, response.status_code, response_headers))

    except requests.exceptions.Timeout:
        logger.error(f"Timeout connecting to entity-manager for /api/weather/{subpath}")
        return jsonify({"error": "Entity manager service timeout"}), 504
    except requests.exceptions.RequestException as e:
        logger.error(f"Error proxying request to entity-manager: {e}")
        return jsonify({"error": "Failed to connect to entity-manager service"}), 502
    except Exception as e:
        logger.error(f"Error in proxy_weather_requests: {e}")
        return jsonify({"error": "Internal server error"}), 500


# /oauth/callback is PUBLIC: JD redirects the browser here — NO user JWT,
# NO X-Tenant-ID, NO valid HMAC signature. Forward WITHOUT a signature;
# the module recovers the tenant from the signed OAuth `state`.
@app.route("/api/jd/oauth/callback", methods=["GET", "OPTIONS"])
def proxy_jd_callback():
    if request.method == "OPTIONS":
        response = make_response()
        cors_origin = get_cors_origin()
        if cors_origin:
            response.headers["Access-Control-Allow-Origin"] = cors_origin
            response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = (
            "Authorization, Content-Type, X-Tenant-ID, Cookie"
        )
        response.headers["Access-Control-Max-Age"] = "3600"
        response.headers["Vary"] = "Origin"
        return response, 200
    return _forward_jd(inject_signature=False)


# User-initiated JD routes carry X-Tenant-ID + Authorization → HMAC-signed.
@app.route("/api/jd/oauth/start", methods=["GET", "OPTIONS"])
@app.route("/api/jd/machines", methods=["GET", "OPTIONS"])
@app.route("/api/jd/status", methods=["GET", "OPTIONS"])
def proxy_jd_connect():
    if request.method == "OPTIONS":
        response = make_response()
        cors_origin = get_cors_origin()
        if cors_origin:
            response.headers["Access-Control-Allow-Origin"] = cors_origin
            response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = (
            "Authorization, Content-Type, X-Tenant-ID, Cookie"
        )
        response.headers["Access-Control-Max-Age"] = "3600"
        response.headers["Vary"] = "Origin"
        return response, 200
    return _forward_jd(inject_signature=True)


def _forward_jd(inject_signature: bool):
    """Forward /api/jd/* to nkz-module-jd-connect backend."""
    tenant = ""
    payload = None
    token = get_request_token()

    if inject_signature:
        if not token:
            return jsonify({"error": "Missing or invalid authorization"}), 401
        payload = validate_jwt_token(token)
        if not payload:
            return jsonify({"error": "Invalid or expired token"}), 401
        # The tenant comes only from the token: the gateway signs it below.
        tenant = extract_tenant_id(payload)
        if not tenant:
            logger.warning(f"Token without tenant refused on {request.path}")
            return jsonify({"error": "Tenant not present in token"}), 403
        if not rate_limit(tenant):
            return jsonify({"error": "Rate limit exceeded"}), 429

    headers = {"Content-Type": request.content_type or "application/json"}
    if inject_signature:
        # Identity comes from the validated token, never from client headers.
        headers["X-Tenant-ID"] = tenant
        headers["X-User-ID"] = str(payload.get("sub") or "")
        headers["Authorization"] = f"Bearer {token}"
    # The public OAuth callback forwards no client identity: the module takes
    # the tenant from the signed OAuth state only.
    if inject_signature and KEYCLOAK_AUTH_AVAILABLE:
        try:
            signature = generate_hmac_signature(token, tenant)
            if signature:
                headers["X-Auth-Signature"] = signature
        except Exception as e:
            logger.warning(f"Failed to generate HMAC signature for JD proxy: {e}")

    target_url = f"{JD_CONNECT_URL}{request.path}"
    try:
        response = requests.request(
            method=request.method,
            url=target_url,
            headers=headers,
            params=dict(request.args),
            timeout=30,
        )
        # Never reflect upstream HTML — CodeQL py/reflective-xss (canonical helper).
        cors_origin = get_cors_origin()
        extra_headers: dict[str, str] = {}
        if cors_origin:
            extra_headers["Access-Control-Allow-Origin"] = cors_origin
            extra_headers["Access-Control-Allow-Credentials"] = "true"
            extra_headers["Vary"] = "Origin"
        return safe_json_proxy_response(response, extra_headers)
    except requests.exceptions.Timeout:
        logger.error(f"Timeout connecting to jd-connect for {request.path}")
        return jsonify({"error": "JD connect service timeout"}), 504
    except requests.exceptions.RequestException as e:
        logger.error(f"Error proxying JD request: {e}")
        return jsonify({"error": "Failed to connect to jd-connect service"}), 502


@app.route(
    "/api/modules/<path:subpath>",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
def proxy_modules_requests(subpath):
    """Proxy modules requests to entity-manager"""
    logger.info(f"Modules request received: {request.method} /api/modules/{subpath}")
    # Handle CORS preflight
    if request.method == "OPTIONS":
        response = make_response()
        cors_origin = get_cors_origin()
        if cors_origin:
            response.headers["Access-Control-Allow-Origin"] = cors_origin
            response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers["Access-Control-Allow-Methods"] = (
            "GET, POST, PUT, PATCH, DELETE, OPTIONS"
        )
        response.headers["Access-Control-Allow-Headers"] = (
            "Authorization, Content-Type, X-Tenant-ID, X-Module-Id, Cookie, X-Gestor-Target-Tenant"
        )
        response.headers["Access-Control-Max-Age"] = "3600"
        response.headers["Vary"] = "Origin"
        return response, 200

    # Validate JWT token
    token = get_request_token()
    if not token:
        logger.warning(f"Missing or invalid authorization for /api/modules/{subpath}")
        return jsonify({"error": "Missing or invalid authorization"}), 401

    payload = validate_jwt_token(token)
    if not payload:
        logger.warning(f"Token validation failed for /api/modules/{subpath}")
        return jsonify({"error": "Invalid or expired token"}), 401

    # Extract tenant
    tenant = extract_tenant_id(payload)
    if not tenant:
        logger.warning(f"No tenant found in token for /api/modules/{subpath}")
        return jsonify({"error": "Tenant not present in token"}), 401

    # Rate limit
    if not rate_limit(tenant):
        logger.warning(
            f"Rate limit exceeded for tenant {tenant} on /api/modules/{subpath}"
        )
        return jsonify({"error": "Rate limit exceeded"}), 429

    logger.info(
        f"Modules request to /api/modules/{subpath} for tenant {tenant} - forwarding to entity-manager"
    )

    try:
        # Build target URL
        target_url = f"{ENTITY_MANAGER_URL}/api/modules/{subpath}"

        # Prepare headers
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": request.content_type or "application/json",
            "X-Tenant-ID": tenant,
        }

        # Forward gestor target tenant header for cross-tenant CUE access
        gestor_target = request.headers.get("X-Gestor-Target-Tenant")
        if gestor_target:
            headers["X-Gestor-Target-Tenant"] = gestor_target

        # Add HMAC signature if available
        if KEYCLOAK_AUTH_AVAILABLE:
            try:
                signature = generate_hmac_signature(token, tenant)
                if signature:
                    headers["X-Auth-Signature"] = signature
            except Exception as e:
                logger.warning(f"Failed to generate HMAC signature: {e}")

        # Forward query params
        params = dict(request.args)

        # Forward request body
        json_data = None
        if request.method in ["POST", "PUT", "PATCH"] and request.is_json:
            json_data = request.get_json(silent=True)
        elif request.data:
            json_data = request.get_json(silent=True)

        # Forward request to entity-manager
        if request.method == "GET":
            response = requests.get(
                target_url, headers=headers, params=params, timeout=30
            )
        elif request.method == "POST":
            response = requests.post(
                target_url, headers=headers, json=json_data, params=params, timeout=30
            )
        elif request.method == "PUT":
            response = requests.put(
                target_url, headers=headers, json=json_data, params=params, timeout=30
            )
        elif request.method == "PATCH":
            response = requests.patch(
                target_url, headers=headers, json=json_data, params=params, timeout=30
            )
        elif request.method == "DELETE":
            response = requests.delete(
                target_url, headers=headers, params=params, timeout=30
            )
        else:
            return jsonify({"error": "Method not allowed"}), 405

        # Return response
        response_headers = dict(response.headers)
        response_headers.pop("Content-Encoding", None)
        response_headers.pop("Transfer-Encoding", None)

        # Ensure CORS headers
        cors_origin = get_cors_origin()
        if cors_origin:
            response_headers["Access-Control-Allow-Origin"] = cors_origin
            response_headers["Access-Control-Allow-Credentials"] = "true"
            response_headers["Access-Control-Allow-Headers"] = (
                "Authorization, Content-Type, X-Tenant-ID"
            )
            response_headers["Vary"] = "Origin"

        return make_response((response.text, response.status_code, response_headers))

    except requests.exceptions.Timeout:
        logger.error(f"Timeout connecting to entity-manager for /api/modules/{subpath}")
        return jsonify({"error": "Entity manager service timeout"}), 504
    except requests.exceptions.RequestException as e:
        logger.error(f"Error proxying request to entity-manager: {e}")
        return jsonify({"error": "Failed to connect to entity-manager service"}), 502
    except Exception as e:
        logger.error(f"Error in proxy_modules_requests: {e}")
        return jsonify({"error": "Internal server error"}), 500


@app.route("/api/v1/profiles", methods=["GET"])
def list_profiles():
    """List all processing profiles."""
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401

    # Only admins can access profiles
    if not has_role("PlatformAdmin", payload) and not has_role("TenantAdmin", payload):
        return jsonify({"error": "Admin access required"}), 403

    try:
        # POSTGRES_URL inherited from global
        if not POSTGRES_URL:
            logger.error("POSTGRES_URL not configured")
            return jsonify({"error": "Database not configured"}), 500

        try:
            conn = psycopg2.connect(POSTGRES_URL)
        except Exception as conn_err:
            logger.error(f"Failed to connect to database: {conn_err}")
            return jsonify({"error": "Database connection failed"}), 500

        cur = conn.cursor(cursor_factory=RealDictCursor)

        device_type = request.args.get("device_type")
        # Only a PlatformAdmin may pick the tenant; everyone else is scoped
        # to the tenant in their token below.
        tenant_id = (
            request.args.get("tenant_id") if has_role("PlatformAdmin", payload) else None
        )

        query = """
            SELECT id::text, device_type, device_id, tenant_id::text,
                   name, description, config, priority, is_active,
                   created_at, updated_at
            FROM processing_profiles
            WHERE 1=1
        """
        params = []

        if device_type:
            query += " AND device_type = %s"
            params.append(device_type)

        if tenant_id:
            query += " AND (tenant_id = %s::uuid OR tenant_id IS NULL)"
            params.append(tenant_id)

        # If no tenant_id provided and user is not PlatformAdmin, filter by their tenant
        # Note: tenant_id in processing_profiles is UUID, but extract_tenant_id may return a string
        # For non-PlatformAdmin users, we only show profiles with their tenant_id or NULL (global profiles)
        if not tenant_id and not has_role("PlatformAdmin", payload):
            user_tenant_id = extract_tenant_id(payload)
            if user_tenant_id:
                # Try to convert to UUID if it's a valid UUID string, otherwise skip tenant filtering
                try:
                    import uuid

                    # Validate if it's a UUID format
                    uuid.UUID(user_tenant_id)
                    query += " AND (tenant_id = %s::uuid OR tenant_id IS NULL)"
                    params.append(user_tenant_id)
                except (ValueError, AttributeError):
                    # If tenant_id is not a valid UUID (e.g., "platform"), only show global profiles
                    query += " AND tenant_id IS NULL"

        query += " ORDER BY device_type, priority DESC"

        cur.execute(query, params)
        profiles = [dict(row) for row in cur.fetchall()]
        cur.close()
        conn.close()

        # Convert datetime to string for JSON
        for p in profiles:
            if p.get("created_at"):
                p["created_at"] = p["created_at"].isoformat()
            if p.get("updated_at"):
                p["updated_at"] = p["updated_at"].isoformat()

        return jsonify({"profiles": profiles}), 200

    except Exception as e:
        logger.error(f"Error listing profiles: {e}")
        import traceback

        logger.error(traceback.format_exc())
        return internal_error(e, "gateway_profiles_list")


def _profile_tenant_uuid(payload) -> str | None:
    """The caller's own tenant as a processing-profile key, or None.

    processing_profiles.tenant_id is a UUID; a tenant id that is not one has
    no tenant-scoped profiles.
    """
    import uuid

    tenant = extract_tenant_id(payload)
    try:
        return str(uuid.UUID(tenant)) if tenant else None
    except (ValueError, AttributeError, TypeError):
        return None


@app.route("/api/v1/profiles", methods=["POST"])
def create_profile():
    """Create a new processing profile."""
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401

    if not has_role("PlatformAdmin", payload) and not has_role("TenantAdmin", payload):
        return jsonify({"error": "Admin access required"}), 403

    try:
        import psycopg2
        from psycopg2.extras import RealDictCursor

        data = request.json
        required = ["device_type", "name", "config"]
        for field in required:
            if field not in data:
                return jsonify({"error": f"Missing required field: {field}"}), 400

        # Only a PlatformAdmin may choose the tenant or create a global
        # (tenant-less) profile; anyone else creates for their own tenant.
        if has_role("PlatformAdmin", payload):
            profile_tenant = data.get("tenant_id")
        else:
            profile_tenant = _profile_tenant_uuid(payload)
            if not profile_tenant:
                return jsonify({"error": "Tenant-scoped profiles are not available"}), 403

        # Use global POSTGRES_URL
        conn = psycopg2.connect(POSTGRES_URL)
        cur = conn.cursor(cursor_factory=RealDictCursor)

        cur.execute(
            """
            INSERT INTO processing_profiles (
                device_type, device_id, tenant_id, name, description,
                config, priority, is_active
            )
            VALUES (%s, %s, %s::uuid, %s, %s, %s::jsonb, %s, %s)
            RETURNING id::text
        """,
            (
                data["device_type"],
                data.get("device_id"),
                profile_tenant,
                data["name"],
                data.get("description"),
                json.dumps(data["config"]),
                data.get("priority", 0),
                data.get("is_active", True),
            ),
        )

        profile_id = cur.fetchone()["id"]
        conn.commit()
        cur.close()
        conn.close()

        return jsonify({"id": profile_id, "message": "Profile created"}), 201

    except Exception as e:
        logger.error(f"Error creating profile: {e}")
        return jsonify({"error": "Internal server error"}), 500


@app.route("/api/v1/profiles/<profile_id>", methods=["PUT"])
def update_profile(profile_id):
    """Update a processing profile."""
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401

    if not has_role("PlatformAdmin", payload) and not has_role("TenantAdmin", payload):
        return jsonify({"error": "Admin access required"}), 403

    try:
        import psycopg2
        from psycopg2.extras import RealDictCursor

        data = request.json
        # Use global POSTGRES_URL
        conn = psycopg2.connect(POSTGRES_URL)
        cur = conn.cursor(cursor_factory=RealDictCursor)

        updates = []
        values = []

        if "name" in data:
            updates.append("name = %s")
            values.append(data["name"])
        if "description" in data:
            updates.append("description = %s")
            values.append(data["description"])
        if "config" in data:
            updates.append("config = %s::jsonb")
            values.append(json.dumps(data["config"]))
        if "priority" in data:
            updates.append("priority = %s")
            values.append(data["priority"])
        if "is_active" in data:
            updates.append("is_active = %s")
            values.append(data["is_active"])

        if not updates:
            return jsonify({"error": "No fields to update"}), 400

        updates.append("updated_at = NOW()")
        values.append(profile_id)
        where = "id = %s::uuid"
        # A non-PlatformAdmin may change only its own tenant's profiles, never
        # global ones (tenant_id IS NULL) or another tenant's.
        if not has_role("PlatformAdmin", payload):
            own = _profile_tenant_uuid(payload)
            if not own:
                return jsonify({"error": "Profile not found"}), 404
            where += " AND tenant_id = %s::uuid"
            values.append(own)

        query = f"""
            UPDATE processing_profiles
            SET {", ".join(updates)}
            WHERE {where}
            RETURNING id::text
        """

        cur.execute(query, values)
        if not cur.fetchone():
            return jsonify({"error": "Profile not found"}), 404

        conn.commit()
        cur.close()
        conn.close()

        return jsonify({"message": "Profile updated"}), 200

    except Exception as e:
        logger.error(f"Error updating profile: {e}")
        return jsonify({"error": "Internal server error"}), 500


@app.route("/api/v1/profiles/<profile_id>", methods=["DELETE"])
def delete_profile(profile_id):
    """Delete a processing profile."""
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401

    if not has_role("PlatformAdmin", payload):
        return jsonify({"error": "PlatformAdmin access required"}), 403

    try:
        import psycopg2

        # Use global POSTGRES_URL
        conn = psycopg2.connect(POSTGRES_URL)
        cur = conn.cursor()

        cur.execute(
            """
            DELETE FROM processing_profiles
            WHERE id = %s::uuid
            RETURNING id
        """,
            (profile_id,),
        )

        if not cur.fetchone():
            return jsonify({"error": "Profile not found"}), 404

        conn.commit()
        cur.close()
        conn.close()

        return "", 204

    except Exception as e:
        logger.error(f"Error deleting profile: {e}")
        return jsonify({"error": "Internal server error"}), 500


@app.route("/api/v1/profiles/stats", methods=["GET"])
def get_telemetry_stats():
    """Get telemetry statistics including storage savings."""
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401

    try:
        # POSTGRES_URL inherited from global
        if not POSTGRES_URL:
            logger.error("POSTGRES_URL not configured")
            return jsonify({"error": "Database not configured"}), 500

        try:
            conn = psycopg2.connect(POSTGRES_URL)
        except Exception as conn_err:
            logger.error(f"Failed to connect to database: {conn_err}")
            return jsonify({"error": "Database connection failed"}), 500

        cur = conn.cursor(cursor_factory=RealDictCursor)

        hours = int(request.args.get("hours", 24))
        tenant_id = extract_tenant_id(payload)

        query = """
            SELECT 
                COUNT(*) as persisted,
                entity_type as device_type
            FROM telemetry_events
            WHERE observed_at > NOW() - INTERVAL '%s hours'
        """
        params = [hours]

        if tenant_id and not has_role("PlatformAdmin", payload):
            query += " AND tenant_id = %s"
            params.append(tenant_id)

        query += " GROUP BY entity_type"

        cur.execute(query, params)
        rows = cur.fetchall()

        total_persisted = sum(row["persisted"] for row in rows)
        by_type = {
            row["device_type"] or "unknown": {"persisted": row["persisted"]}
            for row in rows
        }

        # Estimate received (from profiles throttle settings)
        # Rough estimate: 2.5x multiplier for throttled data
        estimated_received = int(total_persisted * 2.5)
        savings = (
            (estimated_received - total_persisted) / max(estimated_received, 1)
        ) * 100

        cur.close()
        conn.close()

        return jsonify(
            {
                "total_received": estimated_received,
                "total_persisted": total_persisted,
                "storage_savings_percent": round(savings, 1),
                "by_device_type": by_type,
                "period_hours": hours,
            }
        ), 200

    except Exception as e:
        logger.error(f"Error getting telemetry stats: {e}")
        import traceback

        logger.error(traceback.format_exc())
        return internal_error(e, "gateway_profiles_list")


@app.route("/api/v1/profiles/device-types", methods=["GET"])
def list_device_types():
    """List unique device types that have profiles."""
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401

    try:
        # POSTGRES_URL inherited from global
        if not POSTGRES_URL:
            logger.error("POSTGRES_URL not configured")
            return jsonify({"error": "Database not configured"}), 500

        try:
            conn = psycopg2.connect(POSTGRES_URL)
        except Exception as conn_err:
            logger.error(f"Failed to connect to database: {conn_err}")
            return jsonify({"error": "Database connection failed"}), 500

        cur = conn.cursor()

        cur.execute("""
            SELECT DISTINCT device_type 
            FROM processing_profiles 
            ORDER BY device_type
        """)

        types = [row[0] for row in cur.fetchall()]
        cur.close()
        conn.close()

        return jsonify({"device_types": types}), 200

    except Exception as e:
        logger.error(f"Error listing device types: {e}")
        import traceback

        logger.error(traceback.format_exc())
        return internal_error(e, "gateway_profiles_list")


def _collect_jwt_roles(payload: dict) -> list[str]:
    realm_roles = payload.get("realm_access", {}).get("roles", []) or []
    resource_roles = []
    for resource in payload.get("resource_access", {}).values():
        if isinstance(resource, dict) and "roles" in resource:
            resource_roles.extend(resource["roles"])
    return list(set(realm_roles + resource_roles + payload.get("roles", [])))


def _build_authenticated_proxy_headers(token: str, payload: dict, tenant: str) -> dict:
    headers = {
        "X-Tenant-ID": tenant,
        "X-User-ID": payload.get("sub", ""),
        "X-User-Roles": ",".join(_collect_jwt_roles(payload)),
        "Authorization": f"Bearer {token}",
    }
    signature = generate_hmac_signature(token, tenant)
    if signature:
        headers["X-Auth-Signature"] = signature
    if request.headers.get("Content-Type"):
        headers["Content-Type"] = request.headers.get("Content-Type")
    for hdr in ("X-Dadis-Api-Url", "X-Dadis-Api-Token"):
        if request.headers.get(hdr):
            headers[hdr] = request.headers[hdr]
    return headers


def _proxy_authenticated_request(target_url: str, *, requires_auth: bool = True):
    """Forward request to target_url with generic_proxy auth semantics."""
    token = get_request_token()
    payload = None
    tenant = None

    if requires_auth:
        if not token:
            return jsonify({"error": "Missing or invalid authorization"}), 401
        payload = validate_jwt_token(token)
        if not payload:
            return jsonify({"error": "Invalid or expired token"}), 401
        tenant = extract_tenant_id(payload)
        if not tenant:
            return jsonify({"error": "Tenant not present in token"}), 401
        if not rate_limit(tenant):
            return jsonify({"error": "Rate limit exceeded"}), 429
        if has_role("role_pro_expired", payload) and request.method in [
            "POST",
            "PUT",
            "PATCH",
            "DELETE",
        ]:
            logger.warning(
                "Blocked mutation request to %s for user with role_pro_expired",
                target_url,
            )
            return jsonify(
                {"error": "Subscription expired. Read-only mode active."}
            ), 403
        headers = _build_authenticated_proxy_headers(token, payload, tenant)
    else:
        headers = {}
        if token:
            payload = validate_jwt_token(token)
            if payload:
                tenant = extract_tenant_id(payload)
                if tenant and rate_limit(tenant):
                    headers = _build_authenticated_proxy_headers(
                        token, payload, tenant
                    )
        for hdr in ("Content-Type", "Accept"):
            val = request.headers.get(hdr)
            if val:
                headers[hdr] = val

    try:
        resp = requests.request(
            method=request.method,
            url=target_url,
            headers=headers,
            params=request.args,
            data=request.get_data(),
            cookies=_cookies_for_upstream(),
            allow_redirects=False,
            timeout=PROXY_TIMEOUT,
        )
        return safe_json_proxy_response(resp)
    except Exception as e:
        logger.error(f"Proxy error to {target_url}: {e}")
        return internal_error(
            e, "gateway_proxy", status=502, user_message="Gateway proxy error"
        )


def generic_proxy(target_url, path):
    """Generic proxy handler with auth and tenant isolation"""
    return _proxy_authenticated_request(
        f"{target_url}/{path}", requires_auth=True
    )


def _match_module_route(path: str, routes: dict) -> tuple[dict | None, str]:
    """Longest-prefix match against marketplace route registry."""
    match: dict | None = None
    matched_prefix = ""
    for prefix, cfg in sorted(routes.items(), key=lambda x: -len(x[0])):
        normalized = prefix.rstrip("/")
        if path == normalized or path.startswith(normalized + "/"):
            match = cfg
            matched_prefix = normalized
            break
    return match, matched_prefix


def _build_module_proxy_url(path: str, matched_prefix: str, match: dict) -> str:
    """Build backend URL using api_prefix strip + backend_mount."""
    backend = match["backend_service"].rstrip("/")
    backend_mount = (match.get("backend_mount") or matched_prefix).rstrip("/")
    remainder = path[len(matched_prefix) :] if matched_prefix else path
    strip = (match.get("strip_remainder_prefix") or "").strip()
    if strip:
        strip_norm = strip if strip.startswith("/") else f"/{strip}"
        if remainder == strip_norm:
            remainder = ""
        elif remainder.startswith(strip_norm + "/"):
            remainder = remainder[len(strip_norm) :]
    if remainder and not remainder.startswith("/"):
        remainder = f"/{remainder}"
    return f"{backend}{backend_mount}{remainder or ''}"


@app.route("/api/vegetation/tiles/<path:path>", methods=["GET"])
def vegetation_tiles_proxy(path):
    """Public proxy for vegetation raster tiles.

    Tile URLs contain a job UUID which acts as an unguessable access token.
    Cesium's UrlTemplateImageryProvider does not send httpOnly cookies,
    so these requests must bypass JWT auth.
    """
    url = f"{VEGETATION_API_URL}/api/vegetation/tiles/{path}"
    try:
        resp = requests.request(
            method="GET",
            url=url,
            params=request.args,
            allow_redirects=False,
            timeout=30,
        )
        response_headers = dict(resp.headers)
        response_headers["Cache-Control"] = "public, max-age=3600"
        return make_response(resp.content, resp.status_code, response_headers)
    except Exception as e:
        logger.error(f"Tile proxy error to {url}: {e}")
        return jsonify({"error": "Gateway proxy error"}), 502


@app.route("/api/weather-map/tiles/<path:path>", methods=["GET"])
def weather_map_tiles_proxy(path):
    """Public proxy for weather-map raster tiles.

    Tile URLs carry a short-lived HMAC token validated by the backend, because
    Cesium's UrlTemplateImageryProvider sends no cookies/headers. Same reason as
    the vegetation tiles proxy — these requests must bypass JWT auth.
    """
    url = f"{WEATHER_MAP_API_URL}/api/weather-map/tiles/{path}"
    try:
        resp = requests.request(
            method="GET",
            url=url,
            params=request.args,
            allow_redirects=False,
            timeout=30,
        )
        # Backend already sets Cache-Control (5 days) on tiles; the helper
        # forwards upstream headers and never leaks a 5xx body.
        return safe_proxy_response(resp)
    except Exception as e:
        logger.error(f"Weather-map tile proxy error to {url}: {e}")
        return jsonify({"error": "Gateway proxy error"}), 502


@app.route("/api/vegetation/config", methods=["GET", "PUT", "DELETE"])
def vegetation_config_proxy():
    """Proxy BYOK Copernicus config CRUD to the vegetation-prime backend.

    Auth + HMAC forwarding via `_proxy_authenticated_request` (same helper
    used by intelligence_proxy/bioorchestrator_proxy/risk_proxy and
    auto_proxy_module) — Authorization, X-Tenant-ID, X-User-ID and
    X-Auth-Signature are all forwarded; vegetation's require_auth needs
    X-User-ID in addition to X-Tenant-ID.
    """
    return _proxy_authenticated_request(f"{VEGETATION_API_URL}/api/vegetation/config")


@app.route("/api/vegetation/config/credentials-status", methods=["GET"])
def vegetation_config_credentials_status_proxy():
    """Proxy Copernicus credentials-status check to the vegetation-prime backend."""
    return _proxy_authenticated_request(
        f"{VEGETATION_API_URL}/api/vegetation/config/credentials-status"
    )


@app.route("/api/vegetation/config/usage", methods=["GET"])
def vegetation_config_usage_proxy():
    """Proxy BYOK satellite-computation usage/quota to the vegetation-prime backend."""
    return _proxy_authenticated_request(f"{VEGETATION_API_URL}/api/vegetation/config/usage")


@app.route(
    "/api/intelligence/<path:path>",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
)
def intelligence_proxy(path):
    return generic_proxy(INTELLIGENCE_API_URL, f"api/intelligence/{path}")


@app.route(
    "/api/bioorchestrator/<path:path>",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
)
def bioorchestrator_proxy(path):
    return generic_proxy(BIOORCHESTRATOR_API_URL, path)


# Agent module management API and mobile turns: link-tokens, links, the tenant
# LLM config, its usage and the mobile turn routes only. Deliberately NOT a
# catch-all: the module's Telegram webhook (/api/agent/webhook/telegram)
# has its own dedicated Ingress that bypasses the gateway entirely (the
# messaging platform cannot authenticate through it), so it must stay
# unreachable via these routes.
@app.route("/api/agent/link-tokens", methods=["POST"])
def agent_link_tokens_proxy():
    """Proxy link-token issuance to the agent module backend."""
    return _proxy_authenticated_request(f"{AGENT_API_URL}/api/agent/link-tokens")


@app.route("/api/agent/links", methods=["GET"])
def agent_links_proxy():
    """Proxy listing of linked messaging channels to the agent module backend."""
    return _proxy_authenticated_request(f"{AGENT_API_URL}/api/agent/links")


@app.route("/api/agent/links/<link_id>", methods=["DELETE"])
def agent_link_delete_proxy(link_id):
    """Proxy unlinking a messaging channel to the agent module backend."""
    return _proxy_authenticated_request(f"{AGENT_API_URL}/api/agent/links/{link_id}")


@app.route("/api/agent/llm-config", methods=["GET", "PUT", "DELETE"])
def agent_llm_config_proxy():
    """Proxy the tenant's LLM provider configuration to the agent module backend."""
    return _proxy_authenticated_request(f"{AGENT_API_URL}/api/agent/llm-config")


@app.route("/api/agent/llm-config/test", methods=["POST"])
def agent_llm_config_test_proxy():
    """Proxy a test call with the tenant's saved LLM configuration."""
    return _proxy_authenticated_request(f"{AGENT_API_URL}/api/agent/llm-config/test")


@app.route("/api/agent/usage", methods=["GET"])
def agent_usage_proxy():
    """Proxy the tenant's assistant usage summary to the agent module backend."""
    return _proxy_authenticated_request(f"{AGENT_API_URL}/api/agent/usage")


@app.route("/api/agent/mobile/turns", methods=["POST"])
def agent_mobile_turns_proxy():
    """Proxy creation of a mobile assistant turn to the agent module backend."""
    return _proxy_authenticated_request(f"{AGENT_API_URL}/api/agent/mobile/turns")


@app.route("/api/agent/mobile/turns/<turn_id>", methods=["GET"])
def agent_mobile_turn_proxy(turn_id):
    """Proxy reading one mobile assistant turn from the agent module backend."""
    return _proxy_authenticated_request(f"{AGENT_API_URL}/api/agent/mobile/turns/{turn_id}")


@app.route("/api/agent/mobile/history", methods=["GET"])
def agent_mobile_history_proxy():
    """Proxy the mobile assistant turn history to the agent module backend."""
    return _proxy_authenticated_request(f"{AGENT_API_URL}/api/agent/mobile/history")


def _n8n_tenant_from_referer(referer: str) -> str:
    """Tenant from the first path segment of the Referer.

    The proxy scheme is <host>/<tenant>/..., so the segment identifies the
    tenant without the host having to be known here -- which is what lets the
    same code serve any installation.
    """
    import re
    from urllib.parse import urlparse

    try:
        path = urlparse(referer or "").path
    except ValueError:
        return ""
    segment = path.lstrip("/").split("/", 1)[0]
    return segment if re.fullmatch(r"[a-z0-9-]{1,63}", segment) else ""


@app.route(
    "/n8n/<tenant_id>",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
    strict_slashes=False,
)
@app.route(
    "/n8n/<tenant_id>/<path:subpath>",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
)
@app.route(
    "/<tenant_id>/<path:subpath>",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
)
@app.route(
    "/<tenant_id>",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
    strict_slashes=False,
)
@app.route(
    "/assets/<path:subpath>",
    methods=["GET", "HEAD", "OPTIONS"],
)
@app.route(
    "/static/<path:subpath>",
    methods=["GET", "HEAD", "OPTIONS"],
)
def n8n_tenant_proxy(tenant_id=None, subpath=""):
    """Proxy per-tenant n8n instances via path-based routing.

    <n8n-host>/<tenant_id>/  ->  http://n8n-<tenant_id>-service:5678/

    n8n uses its own login, so this route is PUBLIC (no JWT required).
    Only n8n's own cookies are forwarded, and its Set-Cookie answers are scoped
    to this tenant's path prefix; the platform session cookie never reaches n8n.
    Rewrites /static/base-path.js to inject correct BASE_PATH for the tenant.
    """
    import re

    # Only serve this on the configured n8n virtual host.
    host = request.headers.get("Host", "").split(":")[0].lower()
    if not N8N_PROXY_HOST or (
        host != N8N_PROXY_HOST and not host.endswith("." + N8N_PROXY_HOST)
    ):
        return jsonify({"error": "Not Found"}), 404

    g.skip_csp = True  # n8n sets its own CSP

    # If this is a root-level /assets/ or /static/ request (from hardcoded JS imports),
    # extract the tenant from the Referer header
    if not tenant_id or tenant_id in ("assets", "static"):
        tenant_id = _n8n_tenant_from_referer(
            request.headers.get("Referer", "")
        ) or N8N_DEFAULT_TENANT
        if not tenant_id:
            # Serving some other tenant's n8n is worse than serving nothing.
            return jsonify({"error": "Not Found"}), 404

    # The tenant is echoed into a Set-Cookie Path, an inline script and rewritten
    # HTML, so it must be a plain DNS-label-like token whatever its source.
    if not re.fullmatch(r"[a-z0-9-]{1,63}", tenant_id):
        return jsonify({"error": "Not Found"}), 404

    safe_tenant = re.sub(r"[^a-z0-9-]", "-", tenant_id.lower()).strip("-")[:63]
    service = f"n8n-{safe_tenant}-service"
    # Reconstruct the full path that n8n expects
    if request.path.startswith("/assets/"):
        target = f"http://{service}:5678/assets/{subpath}"
    elif request.path.startswith("/static/"):
        target = f"http://{service}:5678/static/{subpath}"
    else:
        target = f"http://{service}:5678/{subpath}"

    headers = {}
    for hdr in ("Content-Type", "Accept", "X-N8N-API-KEY"):
        if request.headers.get(hdr):
            headers[hdr] = request.headers[hdr]

    try:
        # Only n8n's own cookies are forwarded, and its Set-Cookie answers are
        # scoped to this tenant's path prefix; the platform session cookie never
        # reaches n8n (it runs tenant-authored code). n8n sets Path=/ on a host
        # shared by every tenant, so unscoped cookies would leak across tenants.
        n8n_cookies = {
            k: v for k, v in request.cookies.items() if k.startswith("n8n-")
        }
        resp = requests.request(
            method=request.method,
            url=target,
            headers=headers,
            params=request.args,
            data=request.get_data(),
            cookies=n8n_cookies,
            allow_redirects=True,
            timeout=60,
        )
        body = resp.content
        resp_headers = {
            k: v for k, v in resp.headers.items() if k.lower() != "set-cookie"
        }
        # urllib3's header dict keeps repeated Set-Cookie values apart; a plain
        # dict of the response headers would collapse them into one.
        raw_getlist = getattr(getattr(getattr(resp, "raw", None), "headers", None), "getlist", None)
        if callable(raw_getlist):
            set_cookies = list(raw_getlist("Set-Cookie"))
        else:
            joined = resp.headers.get("Set-Cookie")
            set_cookies = re.split(r",\s*(?=[^;,\s]+=)", joined) if joined else []
        scoped_path = f"/{tenant_id}/"
        set_cookies = [
            re.sub(
                r"(?i)(;\s*path\s*=\s*)/(?=\s*(?:;|$))",
                lambda m: m.group(1) + scoped_path,
                value,
            )
            for value in set_cookies
        ]
        resp_headers.pop("Content-Encoding", None)
        resp_headers.pop("Transfer-Encoding", None)
        resp_headers.pop("Content-Security-Policy", None)

        # Rewrite base-path.js to inject correct tenant prefix
        if "/static/base-path.js" in target and resp.status_code == 200:
            body = f"window.BASE_PATH = '/{tenant_id}/';\n".encode()
            resp_headers["Content-Type"] = "application/javascript"
            resp_headers["Content-Length"] = str(len(body))
        elif "text/html" in resp_headers.get("Content-Type", ""):
            # Rewrite absolute asset URLs in HTML to include tenant prefix
            html = body.decode("utf-8", errors="replace")
            prefix = f"/{tenant_id}"
            html = html.replace('src="/static/', f'src="{prefix}/static/')
            html = html.replace('src="/assets/', f'src="{prefix}/assets/')
            html = html.replace('href="/static/', f'href="{prefix}/static/')
            html = html.replace('href="/assets/', f'href="{prefix}/assets/')
            html = html.replace('href="/favicon.ico"', f'href="{prefix}/favicon.ico"')
            body = html.encode("utf-8")
            resp_headers["Content-Length"] = str(len(body))
        else:
            resp_headers["Content-Length"] = str(len(body))

        response = make_response(body, resp.status_code, resp_headers)
        for value in set_cookies:
            response.headers.add("Set-Cookie", value)
        return response
    except Exception as e:
        logger.error(f"n8n tenant proxy error to {target}: {e}")
        return internal_error(e, "gateway_n8n_proxy", status=502, user_message="n8n instance unavailable")


@app.route("/", methods=["GET"])
def n8n_landing():
    """Simple landing page for the n8n virtual host root."""
    return jsonify(
        {
            "service": "n8n tenant proxy",
            "usage": "Access your n8n instance at /<tenant-id>/",
            "example": "/<tenant-id>/",
        }
    )


# =============================================================================
# IoT MQTT Provisioning
# =============================================================================
MQTT_CREDENTIALS_URL = os.getenv(
    "MQTT_CREDENTIALS_URL", "http://mqtt-credentials-manager-service:5000"
)


@app.route("/api/iot/provision-mqtt", methods=["POST"])
def provision_mqtt_credentials():
    """Provision MQTT credentials for a newly created IoT device."""
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401
    tenant = extract_tenant_id(payload)
    if not tenant:
        return jsonify({"error": "Tenant not present in token"}), 401

    data = request.get_json(silent=True) or {}
    device_id = data.get("device_id")
    if not device_id:
        return jsonify({"error": "device_id is required"}), 400

    try:
        resp = requests.post(
            f"{MQTT_CREDENTIALS_URL}/api/mqtt/credentials/create",
            json={"tenant_id": tenant, "device_id": device_id},
            headers={"Authorization": f"Bearer {token}"},
            timeout=15,
        )
        return safe_json_proxy_response(resp)
    except Exception as e:
        logger.error(f"MQTT provisioning error: {e}")
        return jsonify({"error": "MQTT provisioning failed"}), 502


# =============================================================================
# SDM Integration Proxy (/api/sdm/*)
# =============================================================================


@app.route(
    "/api/sdm/<path:subpath>",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
)
@cross_origin(origins=_cors_origins, supports_credentials=True)
def proxy_sdm_integration(subpath):
    """Proxy SDM integration requests (device profiles, schemas)."""
    if request.method == "OPTIONS":
        return "", 204

    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401

    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401

    tenant = extract_tenant_id(payload)
    if not tenant:
        return jsonify({"error": "Tenant not present in token"}), 401

    if not rate_limit(tenant):
        return jsonify({"error": "Rate limit exceeded"}), 429

    target_url = f"{SDM_INTEGRATION_URL}/sdm/{subpath}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": request.content_type or "application/json",
        "X-Tenant-ID": tenant,
    }
    signature = generate_hmac_signature(token, tenant)
    if signature:
        headers["X-Auth-Signature"] = signature

    try:
        params = dict(request.args)
        json_data = None
        if request.method in ("POST", "PUT", "PATCH") and request.is_json:
            json_data = request.get_json(silent=True)

        resp = requests.request(
            method=request.method,
            url=target_url,
            headers=headers,
            params=params,
            json=json_data,
            timeout=30,
        )

        if resp.status_code >= 400:
            logger.warning(
                f"SDM integration returned {resp.status_code} for /api/sdm/{subpath}: {resp.text[:200]}"
            )

        return safe_json_proxy_response(resp)

    except requests.exceptions.RequestException as e:
        logger.error(f"Error forwarding SDM integration request: {e}")
        return jsonify({"error": "Internal server error"}), 500


# =============================================================================
# Zulip Communications Proxy
# =============================================================================

# --- Zulip API key cache (Redis) ---
_redis_url_for_zulip = os.getenv("REDIS_URL", "redis://redis-service:6379/4")


def _ensure_zulip_user(user_email: str, full_name: str = ""):
    """Ensure user exists in Zulip. Auto-creates if missing.

    Returns True if user exists (or was created), False on failure.
    """
    if not ZULIP_BOT_EMAIL or not ZULIP_BOT_API_KEY:
        logger.error("ZULIP_BOT_EMAIL/ZULIP_BOT_API_KEY not configured")
        return False

    try:
        zulip_headers = _zulip_host_header()
        # Use /api/v1/users (list all) instead of /api/v1/users/{email}
        # because Zulip's URL routing returns 400 for emails with dots in domain
        resp = requests.get(
            f"{ZULIP_SERVICE_URL}/api/v1/users",
            auth=(ZULIP_BOT_EMAIL, ZULIP_BOT_API_KEY),
            headers=zulip_headers,
            timeout=10,
        )
        resp.raise_for_status()
        members = resp.json().get("members", [])
        existing_user = next((m for m in members if m["email"] == user_email), None)

        if existing_user is None:
            logger.info("Auto-creating Zulip user: %s", user_email)
            import secrets

            create_resp = requests.post(
                f"{ZULIP_SERVICE_URL}/api/v1/users",
                auth=(ZULIP_BOT_EMAIL, ZULIP_BOT_API_KEY),
                headers=zulip_headers,
                data={
                    "email": user_email,
                    "password": secrets.token_urlsafe(32),
                    "full_name": full_name or user_email.split("@")[0],
                },
                timeout=15,
            )
            if create_resp.status_code != 200:
                logger.error(
                    "Failed to auto-create Zulip user %s: %s",
                    user_email,
                    create_resp.text,
                )
                return False
        return True
    except Exception as e:
        logger.error("Zulip user check/create failed for %s: %s", user_email, e)
        return False


def _get_zulip_api_key(user_email: str, full_name: str = ""):
    """Ensure user exists and return bot credentials for proxying.

    In Zulip 9.x, per-user API keys cannot be fetched via admin API.
    We use the bot credentials for all proxy operations instead.
    """
    import redis as redis_lib

    # Check Redis cache to avoid repeated user-list calls
    cache_key = f"zulip:user_exists:{user_email}"
    r = None
    try:
        r = redis_lib.from_url(_redis_url_for_zulip, decode_responses=True)
        cached = r.get(cache_key)
        if cached:
            return ZULIP_BOT_API_KEY
    except Exception:
        logger.warning("Redis unavailable for Zulip cache")
        r = None

    if not _ensure_zulip_user(user_email, full_name):
        return None

    if r:
        try:
            r.setex(cache_key, 86400, "1")
        except Exception:
            pass

    return ZULIP_BOT_API_KEY


def _zulip_proxy_request(user_email, api_key, zulip_path, tenant_id):
    """Proxy a request to Zulip API using bot credentials on behalf of user."""
    url = f"{ZULIP_SERVICE_URL}/api/v1/{zulip_path}"
    try:
        resp = requests.request(
            method=request.method,
            url=url,
            auth=(ZULIP_BOT_EMAIL, ZULIP_BOT_API_KEY),
            params=request.args,
            data=request.get_data(),
            headers={
                "Content-Type": request.headers.get("Content-Type", "application/json"),
                **_zulip_host_header(),
            },
            allow_redirects=False,
            timeout=120,
        )
        return make_response(
            resp.content,
            resp.status_code,
            {
                "Content-Type": resp.headers.get("Content-Type", "application/json"),
            },
        )
    except Exception as e:
        logger.error("Zulip proxy error to %s: %s", url, e)
        return jsonify({"error": "Zulip proxy error"}), 502


def _zulip_auth_and_tenant():
    """Authenticate user and extract tenant for Zulip routes."""
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid or expired token"}), 401
    tenant = extract_tenant_id(payload)
    if not tenant:
        return jsonify({"error": "Tenant not present in token"}), 401
    if not rate_limit(tenant):
        return jsonify({"error": "Rate limit exceeded"}), 429
    email = payload.get("email")
    if not email:
        return jsonify({"error": "Email not present in token"}), 401
    full_name = payload.get("name", payload.get("preferred_username", ""))
    api_key = _get_zulip_api_key(email, full_name)
    if not api_key:
        return jsonify({"error": "Failed to provision Zulip account"}), 502
    return email, api_key, tenant, payload


@app.route("/api/zulip/streams", methods=["GET"])
def zulip_streams():
    result = _zulip_auth_and_tenant()
    if isinstance(result, tuple) and len(result) == 2:
        return result
    email, api_key, tenant, payload = result
    try:
        resp = requests.get(
            f"{ZULIP_SERVICE_URL}/api/v1/streams",
            auth=(ZULIP_BOT_EMAIL, ZULIP_BOT_API_KEY),
            headers=_zulip_host_header(),
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
        tenant_prefix = _tenant_zulip_stream_prefix(tenant)
        filtered = [
            s
            for s in data.get("streams", [])
            if s["name"].startswith(tenant_prefix)
            or s["name"] == "platform-announcements"
        ]
        data["streams"] = filtered
        return jsonify(data), 200
    except Exception as e:
        logger.error("Zulip streams error: %s", e)
        return jsonify({"error": "Failed to fetch streams"}), 502


@app.route("/api/zulip/streams/<int:stream_id>/topics", methods=["GET"])
def zulip_stream_topics(stream_id):
    result = _zulip_auth_and_tenant()
    if isinstance(result, tuple) and len(result) == 2:
        return result
    email, api_key, tenant, payload = result
    return _zulip_proxy_request(email, api_key, f"users/me/{stream_id}/topics", tenant)


@app.route("/api/zulip/messages", methods=["GET"])
def zulip_get_messages():
    result = _zulip_auth_and_tenant()
    if isinstance(result, tuple) and len(result) == 2:
        return result
    email, api_key, tenant, payload = result
    import json as json_mod

    narrow = request.args.get("narrow")
    if narrow:
        try:
            narrow_list = json_mod.loads(narrow)
            for clause in narrow_list:
                if clause.get("operator") == "stream":
                    stream_name = clause.get("operand", "")
                    tenant_prefix = _tenant_zulip_stream_prefix(tenant)
                    if (
                        not stream_name.startswith(tenant_prefix)
                        and stream_name != "platform-announcements"
                    ):
                        return jsonify({"error": "Access denied to stream"}), 403
        except (json_mod.JSONDecodeError, TypeError):
            pass
    return _zulip_proxy_request(email, api_key, "messages", tenant)


@app.route("/api/zulip/messages", methods=["POST"])
def zulip_send_message():
    result = _zulip_auth_and_tenant()
    if isinstance(result, tuple) and len(result) == 2:
        return result
    email, api_key, tenant, payload = result
    data = request.get_json(silent=True) or {}
    msg_type = data.get("type", "")
    if msg_type == "stream":
        stream_name = data.get("to", "")
        tenant_prefix = _tenant_zulip_stream_prefix(tenant)
        if not stream_name.startswith(tenant_prefix):
            return jsonify({"error": "Cannot send to streams outside your tenant"}), 403
    return _zulip_proxy_request(email, api_key, "messages", tenant)


@app.route("/api/zulip/messages/<int:message_id>/reactions", methods=["POST", "DELETE"])
def zulip_reactions(message_id):
    result = _zulip_auth_and_tenant()
    if isinstance(result, tuple) and len(result) == 2:
        return result
    email, api_key, tenant, payload = result
    return _zulip_proxy_request(
        email, api_key, f"messages/{message_id}/reactions", tenant
    )


@app.route("/api/zulip/users/me", methods=["GET"])
def zulip_user_me():
    result = _zulip_auth_and_tenant()
    if isinstance(result, tuple) and len(result) == 2:
        return result
    email, api_key, tenant, payload = result
    return _zulip_proxy_request(email, api_key, "users/me", tenant)


@app.route("/api/zulip/events/register", methods=["POST"])
def zulip_register_events():
    result = _zulip_auth_and_tenant()
    if isinstance(result, tuple) and len(result) == 2:
        return result
    email, api_key, tenant, payload = result
    return _zulip_proxy_request(email, api_key, "register", tenant)


@app.route("/api/zulip/events", methods=["GET", "DELETE"])
def zulip_events():
    result = _zulip_auth_and_tenant()
    if isinstance(result, tuple) and len(result) == 2:
        return result
    email, api_key, tenant, payload = result
    return _zulip_proxy_request(email, api_key, "events", tenant)


@app.route("/api/zulip/provisioning/<path:subpath>", methods=["POST", "DELETE"])
def zulip_provisioning(subpath):
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing authorization"}), 401
    payload = validate_jwt_token(token)
    if not payload:
        return jsonify({"error": "Invalid token"}), 401
    if not has_role("platform_admin", payload):
        return jsonify({"error": "Platform admin role required"}), 403
    provisioner_url = os.getenv(
        "ZULIP_PROVISIONER_URL", "http://zulip-provisioner-service:5000"
    )
    url = f"{provisioner_url}/api/provisioning/{subpath}"
    headers = {
        "Content-Type": request.headers.get("Content-Type", "application/json"),
        "X-Tenant-ID": extract_tenant_id(payload) or "",
    }
    try:
        resp = requests.request(
            method=request.method,
            url=url,
            headers=headers,
            data=request.get_data(),
            timeout=30,
        )
        return make_response(
            resp.content,
            resp.status_code,
            {"Content-Type": resp.headers.get("Content-Type", "application/json")},
        )
    except Exception as e:
        logger.error("Zulip provisioner proxy error: %s", e)
        return jsonify({"error": "Provisioner unavailable"}), 502


@app.route("/api/datahub/export", methods=["POST"])
def proxy_datahub_export():
    """Proxy export requests to DataHub BFF, enforcing PAT scopes upstream."""
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401

    if is_pat_token(token):
        tenant = getattr(g, "pat_tenant_id", None)
        if not tenant:
            return jsonify({"error": "PAT tenant not resolved"}), 401
        gw_jwt = obtain_gateway_service_jwt()
        if not gw_jwt:
            return jsonify({"error": "Service authentication not configured"}), 503
        headers = {
            "Authorization": f"Bearer {gw_jwt}",
            "X-Delegated-Tenant-ID": tenant,
            "X-Tenant-ID": tenant,
            "Content-Type": "application/json",
        }
    else:
        payload = validate_jwt_token(token)
        if not payload:
            return jsonify({"error": "Invalid or expired token"}), 401
        tenant = extract_tenant_id(payload)
        if not tenant:
            return jsonify({"error": "Tenant not present in token"}), 401
        if not rate_limit(tenant):
            return jsonify({"error": "Rate limit exceeded"}), 429
        headers = {
            "Authorization": f"Bearer {token}",
            "X-Tenant-ID": tenant,
            "Content-Type": "application/json",
        }

    try:
        url = f"{DATAHUB_BFF_URL}/api/datahub/export"
        body = (
            getattr(g, "pat_modified_body", None) or request.get_json(silent=True) or {}
        )
        resp = requests.post(url, headers=headers, json=body, timeout=120)
        return safe_json_proxy_response(resp)
    except requests.exceptions.RequestException as e:
        logger.error(f"DataHub export proxy error: {e}")
        return jsonify({"error": "Internal server error"}), 500


@app.route("/api/datahub/timeseries/align", methods=["POST"])
def proxy_datahub_align():
    """Proxy timeseries align requests to DataHub BFF."""
    token = get_request_token()
    if not token:
        return jsonify({"error": "Missing or invalid authorization"}), 401

    if is_pat_token(token):
        tenant = getattr(g, "pat_tenant_id", None)
        if not tenant:
            return jsonify({"error": "PAT tenant not resolved"}), 401
        gw_jwt = obtain_gateway_service_jwt()
        if not gw_jwt:
            return jsonify({"error": "Service authentication not configured"}), 503
        headers = {
            "Authorization": f"Bearer {gw_jwt}",
            "X-Delegated-Tenant-ID": tenant,
            "X-Tenant-ID": tenant,
            "Content-Type": "application/json",
        }
    else:
        payload = validate_jwt_token(token)
        if not payload:
            return jsonify({"error": "Invalid or expired token"}), 401
        tenant = extract_tenant_id(payload)
        if not tenant:
            return jsonify({"error": "Tenant not present in token"}), 401
        if not rate_limit(tenant):
            return jsonify({"error": "Rate limit exceeded"}), 429
        headers = {
            "Authorization": f"Bearer {token}",
            "X-Tenant-ID": tenant,
            "Content-Type": "application/json",
        }

    try:
        url = f"{DATAHUB_BFF_URL}/api/datahub/timeseries/align"
        resp = requests.post(
            url, headers=headers, json=request.get_json(silent=True) or {}, timeout=60
        )
        return safe_json_proxy_response(resp)
    except requests.exceptions.RequestException as e:
        logger.error(f"DataHub align proxy error: {e}")
        return jsonify({"error": "Internal server error"}), 500


# ---------------------------------------------------------------------------
# Internal CI-only endpoints — OIDC-gated, rate-limited
# ---------------------------------------------------------------------------

_INTERNAL_CI_ACTIONS = {"publish", "resolve-url"}
_PUBLISH_RATE_LIMIT = 10  # max publish requests per minute (global, not per-IP)
_publish_requests = deque()


def _check_publish_rate_limit():
    """Simple sliding-window rate limiter for the publish endpoint."""
    now = time.time()
    window = now - 60
    while _publish_requests and _publish_requests[0] < window:
        _publish_requests.popleft()
    if len(_publish_requests) >= _PUBLISH_RATE_LIMIT:
        return False
    _publish_requests.append(now)
    return True


@app.route("/api/internal/modules/<module_id>/<action>", methods=["GET", "POST"])
def internal_module_ci(module_id, action):
    """
    Proxy internal module CI endpoints (publish, resolve-url) to entity-manager.
    POST (publish) requires a valid GitHub Actions OIDC JWT from the repository
    registered as the module's source_repo. The gateway then presents its own
    secret to entity-manager and forwards the validated claims; a secret sent
    by the client is never relayed.
    GET (resolve-url) is public (returns non-sensitive manifest URL).
    """
    if action not in _INTERNAL_CI_ACTIONS:
        return jsonify({"error": "Not found"}), 404

    # POST publish requires GitHub OIDC JWT bound to the module + rate limiting
    oidc_claims = None
    if request.method == "POST" and action == "publish":
        oidc_token = request.headers.get("X-OIDC-Token", "")
        oidc_claims = _validate_oidc_token(oidc_token, module_id)
        if not oidc_claims or not _oidc_repo_owns_module(oidc_claims, module_id):
            return jsonify({"error": "Forbidden"}), 403
        if not _check_publish_rate_limit():
            logger.warning(f"Rate limit exceeded for publish/{module_id}")
            return jsonify({"error": "Too many requests"}), 429

    # Forward to entity-manager with the gateway's own credentials
    target = f"{ENTITY_MANAGER_URL}/api/internal/modules/{module_id}/{action}"
    fwd_headers = {
        "Content-Type": request.headers.get("Content-Type", ""),
    }
    if oidc_claims:
        fwd_headers["X-Internal-Service-Secret"] = _PUBLISH_FORWARD_SECRET
        fwd_headers["X-OIDC-Repository"] = oidc_claims["repository"]
        fwd_headers["X-OIDC-Sha"] = oidc_claims["sha"]
    fiware = request.headers.get("X-FIWARE-Compliant", "")
    if fiware:
        fwd_headers["X-FIWARE-Compliant"] = fiware
    # Strip empty values
    fwd_headers = {k: v for k, v in fwd_headers.items() if v}

    try:
        if request.method == "GET":
            resp = requests.get(
                target, headers=fwd_headers, params=request.args, timeout=30
            )
        else:
            resp = requests.post(
                target,
                headers=fwd_headers,
                data=request.get_data(),
                timeout=60,
            )
        return safe_json_proxy_response(resp)
    except requests.exceptions.RequestException as e:
        logger.error(f"internal CI proxy error for {module_id}/{action}: {e}")
        return jsonify({"error": "Internal server error"}), 500


# ── Auto-Proxy catch-all for dynamic module routing ────────────────────
# Must be LAST so explicit routes take precedence.  Resolves /api/<prefix>/*
# from marketplace_modules.metadata and proxies with HMAC + auth.

@app.route("/api/<path:subpath>", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
def auto_proxy_module(subpath):
    """Auto-proxy unmatched /api/* requests to registered module backends."""
    if request.method == "OPTIONS":
        return "", 204

    routes = _refresh_route_registry()
    path = "/api/" + subpath.rstrip("/")
    match, matched_prefix = _match_module_route(path, routes)
    if not match:
        return jsonify({"error": "Not Found"}), 404

    module_id = match["module_id"]
    target_url = _build_module_proxy_url(path, matched_prefix, match)
    if request.query_string:
        target_url += f"?{request.query_string.decode()}"

    requires_auth = match.get("requires_auth", True)
    start = time.time()
    result = _proxy_authenticated_request(target_url, requires_auth=requires_auth)
    elapsed = (time.time() - start) * 1000
    status_code = result[1] if isinstance(result, tuple) else result.status_code
    logger.info(
        "auto-proxy %s %s → %s [%d] %.0fms",
        request.method,
        path,
        module_id,
        status_code,
        elapsed,
    )
    return result


# Register dynamic module routing blueprint
app.register_blueprint(module_bp)
app.register_blueprint(storage_bp)

if __name__ == "__main__":
    port = int(os.getenv("PORT", 8080))
    debug = LOG_LEVEL == "DEBUG"

    logger.info(f"Starting FIWARE API Gateway on port {port}")
    app.run(host="0.0.0.0", port=port, debug=debug)
