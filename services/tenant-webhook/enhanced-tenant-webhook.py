#!/usr/bin/env python3
# =============================================================================
# Enhanced Tenant Webhook Service - Integration with Activation Codes & WooCommerce
# =============================================================================
# This service handles tenant creation from both Keycloak events and WooCommerce orders
# with activation codes

import hashlib
import hmac
import json
import logging
import os
import threading
import re
import secrets
import signal
import sys
import time
from contextlib import suppress
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import wraps
from typing import Any
from urllib.parse import quote, urlencode
from uuid import UUID

import psycopg2
import pymongo
import requests
from flask import Flask, g, jsonify, make_response, request
from flask_cors import CORS, cross_origin
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from psycopg2 import errors as psycopg2_errors
from psycopg2 import sql
from psycopg2.extras import RealDictCursor
from werkzeug.middleware.proxy_fix import ProxyFix

# Configure logging first
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

# Add common directory to path for imports
# Try multiple paths: relative (dev) and absolute (container)
common_paths = [
    "/app/common",  # Absolute path (container) - CHECK FIRST
    os.path.join(os.path.dirname(__file__), "..", "common"),  # Relative path (dev)
    os.path.join(os.path.dirname(__file__), "common"),  # Same directory
]
common_path_found = None
for common_path in common_paths:
    abs_path = os.path.abspath(common_path)
    if os.path.exists(abs_path) and os.path.isdir(abs_path):
        if abs_path not in sys.path:
            sys.path.insert(0, abs_path)
        common_path_found = abs_path
        logger.info(f"Added common path to sys.path: {abs_path}")
        break

if not common_path_found:
    logger.warning(f"Common directory not found in any of these paths: {common_paths}")

# Canonical tenant_id normalizer (services/common/tenant_utils.py).
# Imported AFTER sys.path is augmented so it works in both container and dev.
from tenant_utils import normalize_tenant_id  # noqa: E402
from hash_utils import api_key_digest  # noqa: E402
from common.internal_auth import internal_service_headers  # noqa: E402
from common.tenant_constants import TENANT_ADMIN_ASSIGNABLE_ROLES  # noqa: E402

try:
    from keycloak_auth import (
        KeycloakAuthError,
        TokenValidationError,
        extract_tenant_id,
        validate_keycloak_token,
    )
    from keycloak_auth import has_role as check_role  # noqa: F401

    KEYCLOAK_AUTH_AVAILABLE = True
    logger.info("Keycloak authentication module loaded successfully")
except ImportError as e:
    logger.error(f"keycloak_auth module not available - authentication will be limited: {e}")
    logger.error(f"Python path: {sys.path}")
    logger.error(f"Common path exists (/app/common): {os.path.exists('/app/common')}")
    if common_path_found:
        logger.error(f"Common path found but import failed: {common_path_found}")
        try:
            if os.path.exists(common_path_found):
                files = os.listdir(common_path_found)
                logger.error(f"Files in {common_path_found}: {files}")
        except Exception as list_err:
            logger.error(f"Could not list files: {list_err}")
    KEYCLOAK_AUTH_AVAILABLE = False
    TokenValidationError = Exception
    KeycloakAuthError = Exception

# Import audit logger
try:
    from audit_logger import audit_log
    AUDIT_AVAILABLE = True
except ImportError:
    logger.warning("audit_logger not available, audit logging disabled")
    AUDIT_AVAILABLE = False
    def audit_log(*args, **kwargs):
        pass

# Import Grafana manager
try:
    from grafana_manager import GrafanaOrganizationManager

    GRAFANA_ENABLED = True
except ImportError:
    logger.warning("Grafana manager not available")
    GRAFANA_ENABLED = False

try:
    from kubernetes import client as k8s_client
    from kubernetes import config as k8s_config
    from kubernetes.client import ApiException

    K8S_ENABLED = True
except ImportError:
    logger.warning("Kubernetes client library not available")
    k8s_client = None  # type: ignore
    k8s_config = None  # type: ignore
    ApiException = Exception  # type: ignore
    K8S_ENABLED = False

app = Flask(__name__)
# Public routes arrive straight from Traefik, which replaces any client-sent
# X-Forwarded-For with the real peer. Trust exactly that one hop so the
# per-IP limits below key on the client, not on the proxy pod shared by all.
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1)

# Rate limiting setup (SOTA Layer 3: Backend Security)
# Using Redis for persistence across pod restarts
redis_host = os.getenv("REDIS_HOST", "redis-service.nekazari.svc.cluster.local:6379")
redis_password = os.getenv("REDIS_PASSWORD")

if redis_password:
    encoded_pass = quote(redis_password, safe="")
    REDIS_URL = f"redis://:{encoded_pass}@{redis_host}/0"
else:
    REDIS_URL = os.getenv("REDIS_URL", f"redis://{redis_host}/0")

# MongoDB configuration for Orion-LD tenant provisioning
MONGODB_HOST = os.getenv("MONGODB_HOST", "mongodb-service")
MONGODB_PORT = int(os.getenv("MONGODB_PORT", "27017"))
MONGODB_USER = os.getenv("MONGODB_USER", "admin")
MONGODB_PASSWORD = os.getenv("MONGODB_PASSWORD", "")
MONGODB_AUTH_SOURCE = os.getenv("MONGODB_AUTH_SOURCE", "admin")
MONGODB_URI = os.getenv(
    "MONGODB_URI",
    f"mongodb://{MONGODB_USER}:{MONGODB_PASSWORD}@{MONGODB_HOST}:{MONGODB_PORT}/?authSource={MONGODB_AUTH_SOURCE}",
)

try:
    limiter = Limiter(
        key_func=get_remote_address,
        app=app,
        storage_uri=REDIS_URL,
        strategy="fixed-window",
        default_limits=["1000 per hour"],
        storage_options={"socket_connect_timeout": 5},
    )
    logger.info(f"Rate limiter initialized with Redis at {redis_host}")
except Exception as e:
    logger.warning(f"Redis unavailable for rate limiting ({e}), using in-memory fallback")
    limiter = Limiter(
        key_func=get_remote_address,
        app=app,
        storage_uri="memory://",
        strategy="fixed-window",
        default_limits=["1000 per hour"],
    )

# Configure CORS — origins configured via CORS_ORIGINS env var (comma-separated)
_cors_origins = [
    o.strip()
    for o in os.getenv("CORS_ORIGINS", "http://localhost:3000,http://localhost:5173").split(",")
    if o.strip()
]  # noqa: E501
CORS(
    app,
    origins=_cors_origins,
    supports_credentials=True,
    allow_headers=["Content-Type", "Authorization", "X-Tenant-ID", "x-tenant-id"],
)  # noqa: E501

# =============================================================================
# Authentication decorators
# =============================================================================


def require_platform_admin(f):  # noqa: C901
    """Decorator to require PlatformAdmin role"""

    @wraps(f)
    def decorated_function(*args, **kwargs):  # noqa: C901
        # Allow OPTIONS requests to pass through WITHOUT authentication
        # Flask-CORS will handle CORS headers automatically
        if request.method == "OPTIONS":
            return make_response("", 200)

        if not KEYCLOAK_AUTH_AVAILABLE:
            # Fallback: allow with webhook secret for backward compatibility
            auth_header = request.headers.get("Authorization")
            if auth_header and auth_header.startswith("Bearer "):
                token = auth_header.replace("Bearer ", "")
                if token == WEBHOOK_SECRET:
                    return f(*args, **kwargs)
            return jsonify({"error": "Authentication required"}), 401

        # Get token from Authorization header
        auth_header = request.headers.get("Authorization")
        if not auth_header or not auth_header.startswith("Bearer "):
            return jsonify({"error": "Missing or invalid authorization header"}), 401

        token = auth_header.split(" ")[1]

        # Validate token
        try:
            payload = validate_keycloak_token(token)
            if not payload:
                return jsonify({"error": "Token validation failed"}), 401

            # Check for PlatformAdmin role - check multiple locations
            roles = payload.get("realm_access", {}).get("roles", []) or []
            # Also check resource_access and root level
            resource_roles = []
            for resource in payload.get("resource_access", {}).values():
                if isinstance(resource, dict) and "roles" in resource:
                    resource_roles.extend(resource["roles"])
            all_roles = list(set(roles + resource_roles + payload.get("roles", [])))

            if "PlatformAdmin" not in all_roles:
                logger.warning(
                    f"User {payload.get('preferred_username')} "
                    f"({payload.get('email')}) attempted admin action "
                    f"without PlatformAdmin role. Available roles: {all_roles}. "
                    f"Request: {request.method} {request.path}"
                )
                return jsonify(
                    {
                        "error": "Insufficient permissions. PlatformAdmin role required.",
                        "available_roles": all_roles,
                        "user": payload.get("preferred_username"),
                    }
                ), 403

            # Store in Flask g for access in route handlers
            g.current_user = payload
            # PlatformAdmin may not have a tenant - that's OK
            tenant_id = extract_tenant_id(payload)
            g.tenant_id = tenant_id  # Can be None for PlatformAdmin
            g.username = payload.get("preferred_username")
            g.email = payload.get("email")
            g.roles = all_roles  # Store all roles for easy access

            # Log for debugging
            is_platform_admin = "PlatformAdmin" in all_roles
            if not tenant_id and is_platform_admin:
                logger.debug(
                    f"PlatformAdmin user {payload.get('preferred_username')} "
                    "working without tenant (expected)"
                )

            return f(*args, **kwargs)

        except TokenValidationError as e:
            logger.warning(f"Token validation error for {request.method} {request.path}: {e}")
            return jsonify(
                {
                    "error": "Token validation failed",
                    "suggestion": (
                        "Your token may have expired. "
                        "Please refresh the page and try again."
                    ),
                }
            ), 401
        except KeycloakAuthError as e:
            logger.error(f"Keycloak auth error for {request.method} {request.path}: {e}")
            return _internal_error(e, "require_keycloak_auth", user_message="Authentication error")
        except Exception as e:
            logger.error(f"Unexpected error in auth decorator: {e}")
            return jsonify({"error": "Internal server error"}), 500

    return decorated_function


def require_keycloak_auth(f):
    """Decorator to require Keycloak authentication (for tenant users)"""

    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not KEYCLOAK_AUTH_AVAILABLE:
            return jsonify({"error": "Keycloak authentication not available"}), 503

        # Get token from Authorization header
        auth_header = request.headers.get("Authorization")
        if not auth_header or not auth_header.startswith("Bearer "):
            return jsonify({"error": "Missing or invalid authorization header"}), 401

        token = auth_header.split(" ")[1]

        # Validate token
        try:
            payload = validate_keycloak_token(token)
            if not payload:
                return jsonify({"error": "Token validation failed"}), 401

            # Store in Flask g for access in route handlers
            g.current_user = payload
            g.tenant_id = extract_tenant_id(payload)
            g.username = payload.get("preferred_username")
            g.email = payload.get("email")
            # Merge roles from all sources (realm, resource, root)
            realm_roles = payload.get("realm_access", {}).get("roles", [])
            resource_roles = [
                r
                for res in payload.get("resource_access", {}).values()
                if isinstance(res, dict)
                for r in res.get("roles", [])
            ]
            g.roles = list(set(realm_roles + resource_roles + payload.get("roles", [])))

            return f(*args, **kwargs)

        except TokenValidationError as e:
            logger.warning(f"Token validation error: {e}")
            return jsonify({"error": "Invalid or expired token"}), 401
        except KeycloakAuthError as e:
            logger.error(f"Keycloak auth error: {e}")
            return jsonify({"error": "Authentication error"}), 401

    return decorated_function


def _verify_internal_pat_secret() -> bool:
    """Layer-7 auth for POST /internal/validate-pat (ADR 003)."""
    expected = (os.getenv("INTERNAL_PAT_VALIDATE_SECRET") or "").strip()
    if not expected:
        return False
    got = (request.headers.get("X-Internal-Secret") or "").strip()
    try:
        return hmac.compare_digest(got.encode("utf-8"), expected.encode("utf-8"))
    except Exception:
        return False


# Canonical tenant_id format used everywhere a tenant_id flows from an
# external payload into a path, shell argument, or DB key. Mirrors the inline
# regex in `internal_update_tenant_license`. 1-64 chars, alphanumerics with
# `-` or `_`, must start with alphanumeric. Anything else is rejected as a
# safety boundary against path/script injection.
TENANT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def _is_valid_tenant_id(tenant_id: Any) -> bool:
    """Validate that a tenant_id received from an untrusted source is safe to
    use as a filesystem path component, subprocess argument, or DB key."""
    return isinstance(tenant_id, str) and bool(TENANT_ID_RE.match(tenant_id))


def _verify_shared_secret(env_var: str, header_name: str) -> tuple[bool, int, str | None]:
    """Constant-time verification of a shared secret carried in a header.

    Returns (ok, status_code, error_message).
    - If the env_var is unset/empty -> fail-closed 503 (endpoint not configured).
    - If the header is missing or does not match -> 401.
    - On match -> 200.
    """
    expected = (os.getenv(env_var) or "").strip()
    if not expected:
        return False, 503, f"{env_var} not configured"
    got = (request.headers.get(header_name) or "").strip()
    try:
        if hmac.compare_digest(got.encode("utf-8"), expected.encode("utf-8")):
            return True, 200, None
    except Exception:
        return False, 401, "Unauthorized"
    return False, 401, "Unauthorized"


def _verify_internal_billing_secret() -> bool:
    """Layer-7 auth for POST /internal/billing/tenants/<id>/license.

    The billing module and the tenant-webhook run in different pods; this
    endpoint is the single integration seam between Stripe lifecycle and the
    licensing fields on the `tenants` table. It is authenticated with a
    shared secret carried in `X-Internal-Secret`; the same secret must be
    configured in the billing backend as `TENANT_WEBHOOK_INTERNAL_SECRET`.
    """
    expected = (os.getenv("INTERNAL_BILLING_SECRET") or "").strip()
    if not expected:
        return False
    got = (request.headers.get("X-Internal-Secret") or "").strip()
    try:
        return hmac.compare_digest(got.encode("utf-8"), expected.encode("utf-8"))
    except Exception:
        return False


def _internal_error(
    exc: BaseException,
    context: str,
    *,
    status: int = 500,
    user_message: str = "Internal server error",
    error_code: str | None = None,
    extra: dict | None = None,
) -> tuple:
    """Sanitized error response that logs the real exception internally.

    Replaces the legacy `return jsonify({"error": str(e)}), 500` pattern,
    which was leaking exception messages, stack-trace fragments, DB driver
    errors, and Keycloak/K8s internals to API clients.

    The exception is logged with full traceback under a short `request_id`
    so support can correlate a client report to a specific log line without
    the response carrying any internal detail.

    Returns a `(response, status)` tuple matching the existing
    `jsonify(...), 500` convention so call sites can stay one-liners.
    """
    request_id = secrets.token_hex(8)
    logger.error(
        f"[{context}] request_id={request_id}: {type(exc).__name__}: {exc}",
        exc_info=True,
    )
    body: dict[str, Any] = {
        "error": user_message,
        "request_id": request_id,
    }
    if error_code:
        body["error_code"] = error_code
    if extra:
        body.update(extra)
    return jsonify(body), status


# Configuration from environment
KEYCLOAK_URL = os.getenv("KEYCLOAK_URL", "http://keycloak-service:8080")
KEYCLOAK_REALM = os.getenv("KEYCLOAK_REALM", "nekazari")
KEYCLOAK_CLIENT_ID = os.getenv("KEYCLOAK_CLIENT_ID", "nekazari-api-gateway")
KEYCLOAK_CLIENT_SECRET = os.getenv("KEYCLOAK_CLIENT_SECRET", "")
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET")
WOOCOMMERCE_WEBHOOK_SECRET = os.getenv("WOOCOMMERCE_WEBHOOK_SECRET", "")
POSTGRES_URL = os.getenv("POSTGRES_URL", "")
TENANT_NAMESPACE_PREFIX = os.getenv("TENANT_NAMESPACE_PREFIX", "nekazari-tenant-")
N8N_NKZ_SERVICE_URL = os.getenv("N8N_NKZ_SERVICE_URL", "http://n8n-nkz-api-service:8000")
K8S_API_TIMEOUT = int(os.getenv("K8S_API_TIMEOUT", "15"))
EMAIL_SERVICE_URL = os.getenv("EMAIL_SERVICE_URL", "http://email-service:5000")


def _email_post(path: str, payload: dict, timeout: int = 10):
    """POST to email-service with the internal service secret header."""
    url = f"{EMAIL_SERVICE_URL}{path}"
    return requests.post(
        url,
        json=payload,
        headers=internal_service_headers("tenant-webhook email"),
        timeout=timeout,
    )


# Seconds before each attempt: a restart of entity-manager fits in them.
DEFAULT_MODULES_DELAYS = (0, 10, 50)


def _install_default_modules_async(tenant_id: str) -> threading.Thread | None:
    """Ask entity-manager for the default modules of a tenant just created.

    Never holds nor fails the signup: an account left without them is offered
    the activation in the portal. Giving up logs DEFAULT_MODULES_NOT_INSTALLED,
    a fixed text to count.
    """
    url = os.getenv("ENTITY_MANAGER_URL", "http://entity-manager-service:5000")

    def _run() -> None:
        reason = ""
        for delay in DEFAULT_MODULES_DELAYS:
            time.sleep(delay)
            try:
                response = requests.post(
                    f"{url}/api/internal/tenants/{tenant_id}/default-modules",
                    headers=internal_service_headers("tenant-webhook default modules"),
                    timeout=30,
                )
                if response.status_code == 200:
                    states = response.json()["modules"]
                    logger.info(f"Default modules for {tenant_id}: {states}")
                    # Not available or beyond the plan: asking again changes nothing.
                    if "skipped" in states.values():
                        logger.error(f"DEFAULT_MODULES_NOT_INSTALLED tenant={tenant_id} last=skipped")
                    return
                reason = f"HTTP {response.status_code}"
            except Exception as e:
                reason = type(e).__name__
        logger.error(f"DEFAULT_MODULES_NOT_INSTALLED tenant={tenant_id} last={reason}")

    thread = threading.Thread(target=_run, name="default-modules", daemon=True)
    try:
        thread.start()
    except RuntimeError as e:  # no thread to be had; the tenant is already committed
        logger.error(f"DEFAULT_MODULES_NOT_INSTALLED tenant={tenant_id} last={type(e).__name__}")
        return None
    return thread


def _send_email_async(path: str, payload: dict, *, purpose: str) -> threading.Thread:
    """Send a transactional email without holding the HTTP response.

    email-service delivers through SMTP synchronously, so a slow relay would
    otherwise keep a registration or activation request open past the
    client's timeout. The outcome is logged under `purpose`; the caller never
    fails because of an email.
    """

    def _run() -> None:
        try:
            resp = _email_post(path, payload, timeout=10)
            if resp.status_code == 200:
                logger.info(f"Email sent ({purpose}) via {path}")
            else:
                logger.warning(f"Email not sent ({purpose}) via {path}: {resp.status_code}")
        except Exception as e:
            logger.error(f"Email error ({purpose}) via {path}: {e}")

    thread = threading.Thread(target=_run, name=f"email-{purpose}", daemon=True)
    thread.start()
    return thread


class TenantExistsError(Exception):
    """The requested tenant id is taken."""


class TenantSuspendedError(Exception):
    """The account belongs to a suspended tenant."""


class AccountExistsError(Exception):
    """The email is already the primary email of a tenant."""


# Ids with a meaning inside the platform; nobody may create a tenant with one.
# "public" is the storage prefix of the platform-wide assets.
RESERVED_TENANT_IDS = frozenset({"platform", "shared", "default", "master", "public"})


@dataclass(frozen=True)
class TenantProvisioning:
    """Outcome of provisioning a tenant's storage. Immutable."""

    tenant_id: str
    orion_db: bool
    api_key: str | None
    errors: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return self.orion_db and self.api_key is not None


# Import config manager for URL construction
try:
    from common.config_manager import ConfigManager

    PLATFORM_EMAIL = ConfigManager.get_platform_email()
    FRONTEND_URL = ConfigManager.get_frontend_url()
    KEYCLOAK_PUBLIC_URL = ConfigManager.get_keycloak_public_url()
    GRAFANA_PUBLIC_URL = ConfigManager.get_grafana_public_url()
except ImportError:
    # Fallback if config_manager not available
    PRODUCTION_DOMAIN = os.getenv("PRODUCTION_DOMAIN", "")
    PLATFORM_EMAIL = os.getenv("ADMIN_EMAIL") or os.getenv("SMTP_FROM_EMAIL", "")
    FRONTEND_URL = os.getenv(
        "FRONTEND_URL", f"https://{PRODUCTION_DOMAIN}" if PRODUCTION_DOMAIN else ""
    ).rstrip("/")  # noqa: E501
    KEYCLOAK_PUBLIC_URL = os.getenv(
        "KEYCLOAK_PUBLIC_URL", f"https://{PRODUCTION_DOMAIN}/auth" if PRODUCTION_DOMAIN else ""
    ).rstrip("/")  # noqa: E501
    GRAFANA_PUBLIC_URL = os.getenv(
        "GRAFANA_PUBLIC_URL", f"https://{PRODUCTION_DOMAIN}/grafana" if PRODUCTION_DOMAIN else ""
    ).rstrip("/")  # noqa: E501
DEFAULT_TENANT_ROLES: list[str] = [
    # Roles should be assigned to specific users, not the entire tenant group
    # 'PlatformAdmin',  # CRITICAL: Do not assign PlatformAdmin to tenant group
    # 'TenantAdmin',    # Assigned to owner directly
    # 'Farmer'          # Assigned to users directly
]


def get_tenant_namespace(tenant_id: str) -> str:
    """Build namespace name for tenant resources

    Args:
        tenant_id: Tenant ID (e.g., 'tenant-test-1' or 'test-1')

    Returns:
        Namespace name with prefix (e.g., 'nekazari-tenant-test-1')
    """
    # Normalize tenant_id: remove any existing 'tenant-' prefix to avoid duplication
    # If tenant_id already starts with 'tenant-', remove it before adding prefix
    normalized_id = tenant_id
    if tenant_id.startswith("nekazari-tenant-"):
        normalized_id = tenant_id[len("nekazari-tenant-") :]
        logger.warning(
            f"Tenant ID '{tenant_id}' already has 'nekazari-tenant-' prefix, "
            f"using '{normalized_id}'"
        )
    elif tenant_id.startswith("nekazari-"):
        normalized_id = tenant_id[len("nekazari-") :]
        logger.warning(
            f"Tenant ID '{tenant_id}' already has 'nekazari-' prefix, using '{normalized_id}'"
        )  # noqa: E501

    return f"{TENANT_NAMESPACE_PREFIX}{normalized_id}"


class EnhancedTenantWebhookService:
    def __init__(self):
        self.keycloak_token = None
        self.token_expires_at = None
        self.k8s_core_v1 = None
        self.k8s_apps_v1 = None
        self.k8s_initialized = False
        self.keycloak_roles_cache: dict[str, dict[str, Any]] = {}
        self.admin_tenant = os.getenv("PLATFORM_ADMIN_TENANT", "platform")

    def get_db_connection(self):
        """Get database connection for activation codes"""
        try:
            return psycopg2.connect(POSTGRES_URL, cursor_factory=RealDictCursor)
        except Exception as e:
            logger.error(f"Database connection error: {e}")
            return None

    # -------------------------------------------------------------------------
    # Tenant helpers
    # -------------------------------------------------------------------------
    def _humanize_tenant_name(self, value: str) -> str:
        """Generate a readable tenant name from a slug or email local part."""
        if not value:
            return "Tenant"
        spaced = re.sub(r"[^a-z0-9]+", " ", value.lower())
        return spaced.title().strip() or "Tenant"

    def ensure_tenant_record(
        self,
        conn,
        email: str,
        plan: str,
        limits: dict[str, Any],
        tenant_name: str | None,
        source: str,
        plan_level: int | None = None,
        *,
        match: str = "email",
        allow_suspended: bool = False,
        commit: bool = True,
    ) -> str | None:
        """
        Ensure there's a tenants table record linked to the given email.

        Returns the resolved tenant_id so activation codes and API keys can
        reference it without guessing from the email elsewhere.

        `match` says what may resolve to an existing tenant. A name never
        does: it is free text and not unique.
          - "email": the tenant whose primary email is `email`, a live one
            first. A suspended one raises TenantSuspendedError unless
            `allow_suspended`.
          - "none": nothing; the id must be free (TenantExistsError).
          - "new_account": like "none", and the email must not be the primary
            email of any tenant (AccountExistsError).
        With `commit=False` the caller ends the transaction.

        A tenant inserted here gets the default modules once committed; with
        `commit=False` the caller asks for them after its own commit.
        """
        if not conn:
            return None

        email_lower = email.lower()
        desired_name = tenant_name or email_lower.split("@")[0]
        try:
            desired_slug = normalize_tenant_id(desired_name)
        except ValueError:
            # Fall back to the email local part if the supplied name has no
            # canonical form (e.g. all-symbols).
            fallback = email_lower.split("@")[0].split(".")[0]
            desired_slug = normalize_tenant_id(fallback)

        # Map plan names to numeric levels if not explicitly provided
        if plan_level is None:
            from common.tier_quotas import plan_level_for
            try:
                plan_level = plan_level_for(plan)
            except KeyError:
                plan_level = 0

        metadata_update = {
            "primary_email": email_lower,
            "activation_source": source,
            "assigned_plan_level": plan_level,
        }

        cursor = conn.cursor()
        try:
            # Work under platform admin context so RLS allows cross-tenant access
            try:
                self._apply_admin_context(conn)
            except Exception as admin_err:
                conn.rollback()
                logger.error(f"Failed to apply admin context: {admin_err}")
                raise

            if match not in ("email", "none", "new_account"):
                raise ValueError(f"unknown match mode: {match!r}")

            # One account at a time: two requests for an email must not both
            # find no tenant and create one each. Released with the transaction.
            cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (email_lower,))

            existing = None
            if match != "none":
                cursor.execute(
                    """
                    SELECT tenant_id, metadata, deleted_at
                    FROM tenants
                    WHERE metadata->>'primary_email' = %s
                    ORDER BY (deleted_at IS NOT NULL), created_at
                    LIMIT 1
                    """,
                    (email_lower,),
                )
                existing = cursor.fetchone()
            if existing:
                if match == "new_account":
                    raise AccountExistsError(email_lower)
                tenant_id = existing["tenant_id"]
                if existing.get("deleted_at") and not allow_suspended:
                    raise TenantSuspendedError(tenant_id)
            metadata_json = json.dumps(metadata_update)

            tenant_display_name = tenant_name or self._humanize_tenant_name(desired_name)

            # Limits live ONLY in the tenants table (single source of truth
            # since migrations 076/095). Compute canonical tier defaults,
            # then apply any explicit overrides the caller passed. Without
            # this, a new tenant falls back to the column DEFAULT
            # (max_users=1) and is silently born with basic-tier limits
            # regardless of its actual plan.
            from common.tier_quotas import limits_columns_for_tier
            limit_columns = limits_columns_for_tier(plan)
            if limits:
                for key, value in limits.items():
                    if key in limit_columns:
                        limit_columns[key] = value

            insert_sql = """
                INSERT INTO tenants (
                    tenant_id,
                    tenant_name,
                    plan_type,
                    plan_level,
                    status,
                    metadata,
                    max_users,
                    max_robots,
                    max_sensors,
                    max_area_hectares,
                    max_parcels,
                    max_entities_total,
                    max_satellite_computations
                )
                VALUES (
                    %s, %s, %s, %s, %s, %s::jsonb,
                    %s, %s, %s, %s, %s, %s, %s
                )
            """
            values = [
                tenant_display_name,
                plan,
                plan_level,
                "active",
                metadata_json,
                limit_columns["max_users"],
                limit_columns["max_robots"],
                limit_columns["max_sensors"],
                limit_columns["max_area_hectares"],
                limit_columns["max_parcels"],
                limit_columns["max_entities_total"],
                limit_columns["max_satellite_computations"],
            ]

            if not existing:
                tenant_id = self._insert_new_tenant(
                    cursor, insert_sql, desired_slug, values,
                    unique_suffix=match == "email",
                    # With "none" the caller is an admin and checked before
                    # creating the storage.
                    check_in_use=match != "none",
                )
                if commit:
                    conn.commit()
                    _install_default_modules_async(tenant_id)
                return tenant_id

            cursor.execute(
                insert_sql
                + """
                ON CONFLICT (tenant_id) DO UPDATE
                SET tenant_name = EXCLUDED.tenant_name,
                    plan_type = EXCLUDED.plan_type,
                    plan_level = EXCLUDED.plan_level,
                    max_users = CASE
                        WHEN tenants.plan_level IS DISTINCT FROM EXCLUDED.plan_level
                        THEN EXCLUDED.max_users ELSE tenants.max_users
                    END,
                    max_robots = CASE
                        WHEN tenants.plan_level IS DISTINCT FROM EXCLUDED.plan_level
                        THEN EXCLUDED.max_robots ELSE tenants.max_robots
                    END,
                    max_sensors = CASE
                        WHEN tenants.plan_level IS DISTINCT FROM EXCLUDED.plan_level
                        THEN EXCLUDED.max_sensors ELSE tenants.max_sensors
                    END,
                    max_area_hectares = CASE
                        WHEN tenants.plan_level IS DISTINCT FROM EXCLUDED.plan_level
                        THEN EXCLUDED.max_area_hectares ELSE tenants.max_area_hectares
                    END,
                    max_parcels = CASE
                        WHEN tenants.plan_level IS DISTINCT FROM EXCLUDED.plan_level
                        THEN EXCLUDED.max_parcels ELSE tenants.max_parcels
                    END,
                    max_entities_total = CASE
                        WHEN tenants.plan_level IS DISTINCT FROM EXCLUDED.plan_level
                        THEN EXCLUDED.max_entities_total ELSE tenants.max_entities_total
                    END,
                    max_satellite_computations = CASE
                        WHEN tenants.plan_level IS DISTINCT FROM EXCLUDED.plan_level
                        THEN EXCLUDED.max_satellite_computations ELSE tenants.max_satellite_computations
                    END,
                    metadata = jsonb_strip_nulls(
                        COALESCE(tenants.metadata, '{}'::jsonb) || %s::jsonb
                    ),
                    status = CASE
                        WHEN tenants.status = 'cancelled' THEN tenants.status
                        ELSE EXCLUDED.status
                    END
                RETURNING tenant_id
                """,
                (tenant_id, *values, metadata_json),
            )
            resolved = cursor.fetchone()
            if commit:
                conn.commit()
            return resolved["tenant_id"] if resolved and "tenant_id" in resolved else tenant_id
        except Exception as exc:
            conn.rollback()
            logger.error(f"Failed to ensure tenant record for {email}: {exc}")
            raise
        finally:
            cursor.close()

    def _insert_new_tenant(
        self, cursor, insert_sql: str, slug: str, values: list, *,
        unique_suffix: bool, check_in_use: bool,
    ) -> str:
        """Insert a tenant that does not exist and return its id.

        Never touches an existing row: when the id is taken, also by a
        concurrent request, it takes the next free one or raises
        TenantExistsError. With `check_in_use`, an id that still has data or
        accounts counts as taken too.
        """
        tenant_id, suffix = slug, 1
        while True:
            cursor.execute("SELECT 1 FROM tenants WHERE tenant_id = %s", (tenant_id,))
            taken = cursor.fetchone() is not None or tenant_id in RESERVED_TENANT_IDS
            if not taken and check_in_use:
                taken = self._tenant_id_in_use(tenant_id)
            if not taken:
                cursor.execute(
                    insert_sql + " ON CONFLICT (tenant_id) DO NOTHING RETURNING tenant_id",
                    (tenant_id, *values),
                )
                if cursor.fetchone():
                    return tenant_id
            if not unique_suffix:
                raise TenantExistsError(tenant_id)
            suffix += 1
            tenant_id = f"{slug}{suffix}"

    def get_latest_activation_for_tenant(self, conn, tenant_id: str) -> dict[str, Any]:
        """Return most recent activation code metadata for the tenant."""
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                SELECT
                    email,
                    code,
                    status,
                    expires_at,
                    created_at,
                    max_users,
                    max_robots,
                    max_sensors
                FROM activation_codes
                WHERE tenant_id = %s
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (tenant_id,),
            )
            record = cursor.fetchone()
            if not record:
                return {}

            if isinstance(record, dict):
                return record

            return {
                "email": record[0],
                "code": record[1],
                "status": record[2],
                "expires_at": record[3],
                "created_at": record[4],
                "max_users": record[5],
                "max_robots": record[6],
                "max_sensors": record[7],
            }
        except Exception as exc:
            logger.error(f"Failed to fetch activation for tenant {tenant_id}: {exc}")
            return {}
        finally:
            cursor.close()

    def _apply_tenant_context(self, conn, tenant_id: str | None) -> None:
        """Apply tenant context for RLS-aware tables."""
        if not conn or not tenant_id:
            return
        cursor = conn.cursor()
        try:
            cursor.execute("SELECT set_current_tenant(%s)", (tenant_id,))
            conn.commit()
        except Exception as exc:
            conn.rollback()
            logger.error(f"Failed to set tenant context ({tenant_id}): {exc}")
            raise
        finally:
            cursor.close()

    def _apply_admin_context(self, conn) -> None:
        """Apply platform admin context to access cross-tenant data."""
        if not conn:
            return
        cursor = conn.cursor()
        try:
            cursor.execute("SELECT set_current_tenant(%s)", (self.admin_tenant,))
            conn.commit()
        except Exception as exc:
            conn.rollback()
            logger.error(f"Failed to set admin context ({self.admin_tenant}): {exc}")
            raise
        finally:
            cursor.close()

    def _get_keycloak_base_url(self) -> str:
        """Get normalized Keycloak base URL (ensures /auth is included for internal URLs)"""
        keycloak_url = KEYCLOAK_URL
        if "keycloak-service" in keycloak_url and "/auth" not in keycloak_url:
            keycloak_url = f"{keycloak_url.rstrip('/')}/auth"
        return keycloak_url

    def _ensure_kubernetes_client(self) -> bool:
        """Initialise Kubernetes CoreV1 client when running inside the cluster"""
        if self.k8s_initialized:
            return self.k8s_core_v1 is not None

        self.k8s_initialized = True

        if not K8S_ENABLED:
            logger.warning(
                "Kubernetes client library not installed, skipping API key secret creation"
            )  # noqa: E501
            return False

        try:
            # Prefer in-cluster configuration, fallback to kubeconfig for local testing
            if os.getenv("KUBERNETES_SERVICE_HOST"):
                k8s_config.load_incluster_config()
            else:
                with suppress(Exception):
                    k8s_config.load_kube_config()
            self.k8s_core_v1 = k8s_client.CoreV1Api()
            self.k8s_apps_v1 = k8s_client.AppsV1Api()
            logger.info("Kubernetes client initialised successfully")
            return True
        except Exception as e:
            logger.error(f"Failed to initialise Kubernetes client: {e}")
            self.k8s_core_v1 = None
            self.k8s_apps_v1 = None
            return False

    def get_keycloak_token(self) -> str | None:
        """Get access token from Keycloak using admin credentials or service account"""
        if self.keycloak_token and self.token_expires_at and time.time() < self.token_expires_at:
            return self.keycloak_token

        try:
            keycloak_url = self._get_keycloak_base_url()

            # Try admin credentials first (if available) - more reliable for admin operations
            KEYCLOAK_ADMIN_USER = os.getenv("KEYCLOAK_ADMIN_USER", "")
            KEYCLOAK_ADMIN_PASSWORD = os.getenv("KEYCLOAK_ADMIN_PASSWORD", "")

            if KEYCLOAK_ADMIN_USER and KEYCLOAK_ADMIN_PASSWORD:
                # Use admin credentials (master realm)
                token_url = f"{keycloak_url}/realms/master/protocol/openid-connect/token"
                # Use urlencode to properly encode special characters in password
                data_dict = {
                    "grant_type": "password",
                    "username": KEYCLOAK_ADMIN_USER,
                    "password": KEYCLOAK_ADMIN_PASSWORD,
                    "client_id": "admin-cli",
                }
                # Encode data as URL-encoded string to handle special characters correctly
                data = urlencode(data_dict)
                logger.debug(f"Requesting admin token from: {token_url}")
            else:
                # Fallback to service account (client credentials)
                token_url = f"{keycloak_url}/realms/{KEYCLOAK_REALM}/protocol/openid-connect/token"

                # Validate client secret is not empty
                if not KEYCLOAK_CLIENT_SECRET:
                    logger.error(
                        "KEYCLOAK_CLIENT_SECRET is empty or not set. Check keycloak-secret secret."
                    )  # noqa: E501
                    return None

                data_dict = {
                    "grant_type": "client_credentials",
                    "client_id": KEYCLOAK_CLIENT_ID,
                    "client_secret": KEYCLOAK_CLIENT_SECRET,
                }
                # Encode data as URL-encoded string to handle special characters correctly
                data = urlencode(data_dict)
                logger.debug(f"Requesting service account token from: {token_url}")
                logger.debug(f"Client ID: {KEYCLOAK_CLIENT_ID}")

            # Use data as string with proper Content-Type header for URL-encoded form data
            headers = {"Content-Type": "application/x-www-form-urlencoded"}
            response = requests.post(token_url, data=data, headers=headers, timeout=10)

            if response.status_code == 401:
                logger.error("Keycloak authentication failed (401). Check credentials.")
                logger.error(f"Response: {response.text}")
                return None

            response.raise_for_status()

            token_data = response.json()
            self.keycloak_token = token_data["access_token"]
            self.token_expires_at = time.time() + token_data["expires_in"] - 60  # 1 minute buffer

            logger.info("Successfully obtained Keycloak token")
            return self.keycloak_token

        except requests.exceptions.RequestException as e:
            logger.error(f"Failed to get Keycloak token (network error): {e}")
            if hasattr(e, "response") and e.response is not None:
                logger.error(f"Response status: {e.response.status_code}")
                logger.error(f"Response text: {e.response.text}")
            return None
        except Exception as e:
            logger.error(f"Failed to get Keycloak token (unexpected error): {e}")
            return None

    def validate_activation_code(self, code: str, email: str) -> dict[str, Any] | None:
        """Validate activation code and return plan information"""
        conn = self.get_db_connection()
        if not conn:
            return None

        try:
            cursor = conn.cursor()

            # Find the code
            cursor.execute(
                """
                SELECT id, code, email, plan, status, max_users, max_robots, max_sensors,
                       expires_at, duration_days, order_id, tenant_id
                FROM activation_codes
                WHERE code = %s AND email = %s
            """,
                (code.upper(), email.lower()),
            )

            code_data = cursor.fetchone()

            if not code_data:
                logger.warning(f"Activation code not found: {code} for {email}")
                return None

            # Check if already used
            if code_data["status"] != "pending":
                logger.warning(f"Activation code already used: {code}")
                return None

            # Check expiration
            if code_data["expires_at"] and code_data["expires_at"] < datetime.utcnow():
                logger.warning(f"Activation code expired: {code}")
                return None

            return {
                "id": code_data["id"],
                "code": code_data["code"],
                "email": code_data["email"],
                "plan": code_data["plan"],
                "max_users": code_data["max_users"],
                "max_robots": code_data["max_robots"],
                "max_sensors": code_data["max_sensors"],
                "expires_at": code_data["expires_at"].isoformat()
                if code_data["expires_at"]
                else None,  # noqa: E501
                "duration_days": code_data["duration_days"],
                "order_id": code_data["order_id"],
                "tenant_id": code_data["tenant_id"],
            }

        except Exception as e:
            logger.error(f"Error validating activation code: {e}")
            return None
        finally:
            cursor.close()
            conn.close()

    def mark_activation_code_used(self, code_id: int, tenant_id: str) -> bool:
        """Mark activation code as used and link to tenant"""
        conn = self.get_db_connection()
        if not conn:
            return False

        try:
            self._apply_tenant_context(conn, tenant_id)
            cursor = conn.cursor()

            # Update activation code status
            cursor.execute(
                """
                UPDATE activation_codes 
                SET status = 'active', activated_at = %s, used_count = used_count + 1
                WHERE id = %s
            """,
                (datetime.utcnow(), code_id),
            )

            # Insert farmer activation record
            cursor.execute(
                """
                INSERT INTO farmer_activations (farmer_id, activation_code_id, activated_at)
                VALUES (
                    (SELECT id FROM farmers WHERE tenant_id = %s LIMIT 1),
                    %s,
                    %s
                )
            """,
                (tenant_id, code_id, datetime.utcnow()),
            )

            conn.commit()
            logger.info(f"Activation code {code_id} marked as used for tenant {tenant_id}")
            return True

        except Exception as e:
            logger.error(f"Error marking activation code as used: {e}")
            conn.rollback()
            return False
        finally:
            cursor.close()
            conn.close()

    def _build_keycloak_user_payload(
        self,
        email: str,
        tenant_id: str,
        plan_info: dict[str, Any],
        first_name: str,
        last_name: str,
        is_owner: bool = False,
    ) -> dict[str, Any]:
        """Build the Keycloak user create/update payload. Pure — no I/O.

        Used for all three call sites in `create_keycloak_user` (reuse
        update, create-new, and search-failed-create) which previously
        inlined this identical dict three times.
        """
        return {
            "username": email,
            "email": email,
            "enabled": True,
            "emailVerified": True,
            "firstName": first_name,
            "lastName": last_name,
            "attributes": {
                "tenant_id": [tenant_id],
                "plan": [plan_info["plan"]],
                "max_users": [str(plan_info["max_users"])],
                "max_robots": [str(plan_info["max_robots"])],
                "max_sensors": [str(plan_info["max_sensors"])],
                "activation_code": [plan_info.get("code", "")],
                "created_by": ["activation_code" if is_owner else "tenant_admin"],
                "is_owner": [str(is_owner).lower()],
            },
        }

    def _recover_user_after_409(
        self,
        search_url: str,
        search_params: dict[str, str],
        headers: dict[str, str],
        post_response_text: str,
        email: str,
    ) -> str:
        """Search for the user a 409 on user creation indicates already
        exists. Shared by the two 409-recovery branches of
        `_create_user_or_recover`'s callers. Raises if the user can't
        be found (mirrors the original inline `raise Exception(...)`).
        """
        logger.warning(f"User creation returned 409 for {email}, searching again...")
        search_response = requests.get(
            search_url, headers=headers, params=search_params, timeout=10
        )  # noqa: E501
        if search_response.status_code == 200:
            existing_users = search_response.json()
            if existing_users and len(existing_users) > 0:
                user_id = existing_users[0]["id"]
                logger.info(f"Found existing user after 409: {user_id}")
                return user_id
            raise Exception(
                f"Failed to create user and user not found: {post_response_text}"
            )  # noqa: E501
        raise Exception(
            f"Failed to create user (409) and search failed: {post_response_text}"
        )  # noqa: E501

    def _create_user_or_recover(
        self,
        post_url: str,
        search_url: str,
        search_params: dict[str, str],
        user_data: dict[str, Any],
        headers: dict[str, str],
        email: str,
    ) -> str:
        """POST a new Keycloak user; on 409, recover the existing user's
        id instead of failing.
        """
        response = requests.post(post_url, json=user_data, headers=headers, timeout=10)
        if response.status_code == 409:
            return self._recover_user_after_409(
                search_url, search_params, headers, response.text, email
            )
        response.raise_for_status()
        return response.headers["Location"].split("/")[-1]

    def _update_existing_keycloak_user(
        self,
        keycloak_url: str,
        user_id: str,
        user_data: dict[str, Any],
        headers: dict[str, str],
        email: str,
    ) -> None:
        """Best-effort PUT to refresh an existing Keycloak user's
        attributes. Must never raise — the call site doesn't catch.
        """
        update_url = f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/users/{user_id}"
        update_response = requests.put(update_url, json=user_data, headers=headers, timeout=10)  # noqa: E501
        if update_response.status_code in (204, 200):
            logger.info(f"Updated existing Keycloak user: {email}")
        else:
            logger.warning(
                f"Failed to update existing user: "
                f"{update_response.status_code} {update_response.text}"
            )

    def _resolve_user_id(
        self,
        keycloak_url: str,
        user_data: dict[str, Any],
        email: str,
        headers: dict[str, str],
    ) -> str:
        """Search for an existing Keycloak user by email; reuse (and
        refresh via PUT) if found, otherwise create via POST (with 409
        recovery). Covers 3 of the 4 branches of the original inline
        logic — the `fail_if_exists` early-return is handled by the
        caller before this runs, since it must not mutate anything.
        """
        search_url = f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/users"
        search_params = {"email": email.lower(), "exact": "true"}
        search_response = requests.get(
            search_url, headers=headers, params=search_params, timeout=10
        )  # noqa: E501

        if search_response.status_code == 200:
            existing_users = search_response.json()
            if existing_users and len(existing_users) > 0:
                user_id = existing_users[0]["id"]
                logger.info(
                    f"User {email} already exists in Keycloak, using existing user: {user_id}"
                )  # noqa: E501
                self._update_existing_keycloak_user(
                    keycloak_url, user_id, user_data, headers, email
                )
                return user_id

        return self._create_user_or_recover(
            search_url, search_url, search_params, user_data, headers, email
        )

    def create_keycloak_user(
        self,
        email: str,
        tenant_id: str,
        plan_info: dict[str, Any],
        password: str | None = None,
        is_owner: bool = False,
        first_name: str = "",
        last_name: str = "",
        fail_if_exists: bool = False,
    ) -> dict[str, Any]:  # noqa: C901, E501
        """Create user in Keycloak with tenant group

        Args:
            email: User email
            tenant_id: Tenant ID
            plan_info: Plan information with limits
            password: User password (optional)
            is_owner: If True, assign TenantAdmin role (first farmer/owner), else Farmer role
            first_name: Explicit first name (if empty, derived from email)
            last_name: Explicit last name (if empty, derived from email)
        """
        token = self.get_keycloak_token()
        if not token:
            return {"success": False, "error": "Failed to get Keycloak admin token"}
        new_user_id = None

        try:
            keycloak_url = self._get_keycloak_base_url()

            # Create user in Keycloak
            user_url = f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/users"
            headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

            # Use explicit names from caller if available, fall back to email-derived
            if not first_name:
                name_parts = email.split("@")[0].split(".")
                first_name = name_parts[0].title() if name_parts else "User"
                last_name = name_parts[1].title() if len(name_parts) > 1 else last_name

            user_data = self._build_keycloak_user_payload(
                email, tenant_id, plan_info, first_name, last_name, is_owner=is_owner
            )

            if fail_if_exists:
                # Check if user already exists before creating/reusing anything —
                # the caller wants a hard conflict, not silent reuse.
                search_url = user_url
                search_params = {"email": email.lower(), "exact": "true"}
                search_response = requests.get(
                    search_url, headers=headers, params=search_params, timeout=10
                )  # noqa: E501
                search_response.raise_for_status()
                conflict = {
                    "success": False,
                    "error": "Email already registered",
                    "conflict": True,
                }
                if search_response.json():
                    logger.warning("Registration aborted: user already exists.")
                    return conflict
                created = requests.post(user_url, json=user_data, headers=headers, timeout=10)
                if created.status_code == 409:
                    return conflict
                created.raise_for_status()
                user_id = new_user_id = created.headers["Location"].split("/")[-1]
            else:
                user_id = self._resolve_user_id(keycloak_url, user_data, email, headers)

            # Ensure tenant group exists and assign roles
            tenant_group_name = tenant_id
            tenant_group_id = self._ensure_tenant_group(headers, tenant_group_name)
            if tenant_group_id:
                self._ensure_group_has_roles(headers, tenant_group_id)
                self._add_user_to_group(headers, user_id, tenant_group_id, email, tenant_group_name)

                # Assign specific role to user (TenantAdmin for owner, Farmer for additional)
                if is_owner:
                    self._assign_role_to_user(headers, user_id, "TenantAdmin")
                    logger.info(f"Assigned TenantAdmin role to owner: {email}")
                else:
                    self._assign_role_to_user(headers, user_id, "Farmer")
                    logger.info(f"Assigned Farmer role to user: {email}")
            elif fail_if_exists:
                raise RuntimeError("tenant group could not be ensured")
            else:
                logger.warning(
                    f"Couldn't ensure tenant group for {tenant_group_name}, "
                    f"user {email} will miss group assignment"
                )

            # Add user to tenant group
            # Set password (use provided password or generate temporary one)
            password_url = (
                f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/users/{user_id}/reset-password"  # noqa: E501
            )
            if password:
                password_data = {
                    "type": "password",
                    "value": password,
                    "temporary": False,  # Use provided password, not temporary
                }
            else:
                password_data = {
                    "type": "password",
                    "value": secrets.token_urlsafe(12),
                    "temporary": True,
                }

            password_response = requests.put(
                password_url, json=password_data, headers=headers, timeout=10
            )
            if fail_if_exists:
                password_response.raise_for_status()
                roles = requests.get(
                    f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/users/{user_id}"
                    "/role-mappings/realm",
                    headers=headers, timeout=10,
                )
                roles.raise_for_status()
                wanted = "TenantAdmin" if is_owner else "Farmer"
                if wanted not in {r.get("name") for r in roles.json()}:
                    raise RuntimeError(f"role {wanted} was not assigned")

            logger.info(f"Successfully created Keycloak user: {email}")
            return {"success": True, "user_id": user_id, "email": email, "tenant_id": tenant_id}

        except Exception as e:
            logger.error(f"Failed to create Keycloak user {email}: {e}")
            if new_user_id:
                _delete_keycloak_user_best_effort(new_user_id, "create_keycloak_user")
            return {"success": False, "error": "User creation failed"}

    def _fetch_realm_roles(self, headers: dict[str, str]) -> dict[str, dict[str, Any]]:
        """Fetch and cache Keycloak realm roles for quick lookup"""
        if self.keycloak_roles_cache:
            return self.keycloak_roles_cache

        keycloak_url = self._get_keycloak_base_url()
        roles_url = f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/roles"

        try:
            response = requests.get(roles_url, headers=headers, timeout=10)
            response.raise_for_status()
            roles = {role["name"]: role for role in response.json()}
            self.keycloak_roles_cache = roles
            return roles
        except Exception as e:
            logger.error(f"Failed to load Keycloak roles: {e}")
            return {}

    def _ensure_tenant_group(self, headers: dict[str, str], tenant_group_name: str) -> str | None:
        """Ensure tenant group exists, create if missing and return group ID"""
        keycloak_url = self._get_keycloak_base_url()
        groups_url = f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/groups"

        try:
            response = requests.get(
                groups_url, headers=headers, params={"search": tenant_group_name}, timeout=10
            )  # noqa: E501
            response.raise_for_status()
            groups = response.json()
            for group in groups:
                if group.get("name") == tenant_group_name:
                    return group.get("id")
        except Exception as e:
            logger.error(f"Failed to search tenant group {tenant_group_name}: {e}")
            return None

        # Create group
        try:
            create_response = requests.post(
                groups_url, headers=headers, json={"name": tenant_group_name}, timeout=10
            )
            create_response.raise_for_status()

            # Fetch again to get ID
            response = requests.get(
                groups_url, headers=headers, params={"search": tenant_group_name}, timeout=10
            )  # noqa: E501
            response.raise_for_status()
            groups = response.json()
            for group in groups:
                if group.get("name") == tenant_group_name:
                    logger.info(f"Created tenant group {tenant_group_name}")
                    return group.get("id")
        except Exception as e:
            logger.error(f"Failed to create tenant group {tenant_group_name}: {e}")

        return None

    def _ensure_group_has_roles(self, headers: dict[str, str], group_id: str) -> None:
        """Ensure tenant group has default roles assigned"""
        keycloak_url = self._get_keycloak_base_url()
        role_map_url = (
            f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/groups/{group_id}/role-mappings/realm"  # noqa: E501
        )

        try:
            current_response = requests.get(role_map_url, headers=headers, timeout=10)
            current_response.raise_for_status()
            current_roles = {role.get("name") for role in current_response.json()}
        except Exception as e:
            logger.error(f"Failed to fetch group role mappings: {e}")
            current_roles = set()

        missing_roles = [role for role in DEFAULT_TENANT_ROLES if role not in current_roles]
        if not missing_roles:
            return

        roles_map = self._fetch_realm_roles(headers)
        roles_payload = []
        for role_name in missing_roles:
            role = roles_map.get(role_name)
            if role:
                roles_payload.append({"id": role["id"], "name": role["name"]})
            else:
                logger.warning(f"Role {role_name} not found in Keycloak realm")

        if not roles_payload:
            return

        try:
            assign_response = requests.post(
                role_map_url, headers=headers, json=roles_payload, timeout=10
            )  # noqa: E501
            assign_response.raise_for_status()
            logger.info(f"Assigned roles {missing_roles} to tenant group")
        except Exception as e:
            logger.error(f"Failed to assign roles {missing_roles} to group {group_id}: {e}")

    def _add_user_to_group(
        self, headers: dict[str, str], user_id: str, group_id: str, email: str, group_name: str
    ) -> None:  # noqa: E501
        """Add Keycloak user to the tenant group"""
        keycloak_url = self._get_keycloak_base_url()
        group_url = (
            f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/users/{user_id}/groups/{group_id}"  # noqa: E501
        )

        try:
            response = requests.put(group_url, headers=headers, timeout=10)
            if response.status_code in (204, 409):
                logger.info(f"User {email} added to tenant group {group_name}")
            else:
                logger.warning(
                    f"Unexpected response adding user {email} to group {group_name}: "
                    f"{response.status_code} {response.text}"
                )
        except Exception as e:
            logger.error(f"Failed to add user {email} to group {group_name}: {e}")

    def _assign_role_to_user(self, headers: dict[str, str], user_id: str, role_name: str) -> bool:
        """Assign a realm role directly to a user"""
        keycloak_url = self._get_keycloak_base_url()
        roles_map = self._fetch_realm_roles(headers)

        role = roles_map.get(role_name)
        if not role:
            logger.warning(f"Role {role_name} not found in Keycloak realm")
            return False

        role_mapping_url = (
            f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/users/{user_id}/role-mappings/realm"  # noqa: E501
        )
        role_payload = [{"id": role["id"], "name": role["name"]}]

        try:
            response = requests.post(
                role_mapping_url, headers=headers, json=role_payload, timeout=10
            )  # noqa: E501
            if response.status_code in (204, 200):
                logger.info(f"Assigned role {role_name} to user {user_id}")
                return True
            else:
                logger.warning(
                    f"Failed to assign role {role_name} to user {user_id}: "
                    f"{response.status_code} {response.text}"
                )
                return False
        except Exception as e:
            logger.error(f"Error assigning role {role_name} to user {user_id}: {e}")
            return False

    def find_keycloak_user_by_email(self, email: str) -> dict[str, Any] | None:
        """Find Keycloak user by email"""
        try:
            token = self.get_keycloak_token()
            if not token:
                return None

            headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

            keycloak_url = self._get_keycloak_base_url()
            # Search user by email
            search_url = f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/users"
            params = {"email": email.lower(), "exact": "true"}

            response = requests.get(search_url, headers=headers, params=params, timeout=10)
            response.raise_for_status()

            users = response.json()
            if users and len(users) > 0:
                return {
                    "success": True,
                    "user_id": users[0]["id"],
                    "email": users[0].get("email"),
                    "username": users[0].get("username"),
                    "firstName": users[0].get("firstName", ""),
                    "lastName": users[0].get("lastName", ""),
                }

            return None

        except Exception as e:
            logger.error(f"Error finding Keycloak user by email {email}: {e}")
            return None

    def _broker_has_data(self, tenant_id: str) -> bool:
        """Whether the broker holds any document under this id. An empty
        database does not count. Raises when it cannot tell."""
        client = pymongo.MongoClient(MONGODB_URI, serverSelectionTimeoutMS=5000)
        try:
            db = client.get_database(f"orion-{normalize_tenant_id(tenant_id)}")
            return any(
                db[name].find_one({}, {"_id": 1}) is not None
                for name in db.list_collection_names()
            )
        finally:
            client.close()

    def _keycloak_has_accounts(self, tenant_id: str) -> bool:
        """Whether any account carries this tenant id, with or without a
        tenant row. Raises when it cannot tell."""
        token = self.get_keycloak_token()
        if not token:
            raise RuntimeError("no Keycloak admin token")
        response = requests.get(
            f"{self._get_keycloak_base_url()}/admin/realms/{KEYCLOAK_REALM}/users",
            headers={"Authorization": f"Bearer {token}"},
            params={"q": f"tenant_id:{tenant_id}", "max": 1000},
            timeout=10,
        )
        response.raise_for_status()
        return any(
            tenant_id in ((user.get("attributes") or {}).get("tenant_id") or [])
            for user in response.json()
        )

    def _tenant_id_in_use(self, tenant_id: str) -> bool:
        """Whether a tenant id with no row is still not free to hand out."""
        return (
            tenant_id in RESERVED_TENANT_IDS
            or self._broker_has_data(tenant_id)
            or self._keycloak_has_accounts(tenant_id)
        )

    def _ensure_orion_tenant_db(self, tenant_id: str) -> bool:
        """Create the Orion-LD MongoDB database for the tenant.

        Orion-LD multi-tenancy requires a dedicated MongoDB database
        (orion-<tenant_id>) with an 'entities' collection to exist before
        any NGSI-LD operation.  Without it every request returns 404
        NonExistingTenant.

        Returns True on success, False on failure (non-fatal — the tenant
        can still log in; Orion-LD access will fail until this is fixed).
        """
        try:
            client = pymongo.MongoClient(MONGODB_URI, serverSelectionTimeoutMS=5000)
            db = client.get_database(f"orion-{normalize_tenant_id(tenant_id)}")
            if "entities" not in db.list_collection_names():
                db.create_collection("entities")
            logger.info(f"Orion-LD database ensured for tenant: {tenant_id}")
            return True
        except Exception as e:
            logger.error(f"Failed to ensure Orion-LD DB for tenant {tenant_id}: {e}")
            return False

    def provision_tenant_core(
        self, tenant_id: str, plan_info: dict[str, Any]
    ) -> TenantProvisioning:
        """Provision what a tenant needs to operate: its Orion-LD database and an API key.

        Idempotent: re-running for an existing tenant keeps the database and
        rotates the API key row in place. Nothing is created in Kubernetes;
        the platform is single-namespace and isolates tenants through Orion-LD
        tenants and row-level security. Each step records its own failure so
        every caller decides what is fatal for its flow.
        """
        errors: list[str] = []
        logger.info(f"Provisioning tenant {tenant_id} (plan: {plan_info.get('plan')})")

        orion_db = self._ensure_orion_tenant_db(tenant_id)
        if not orion_db:
            errors.append("orion-ld database could not be ensured")

        api_key: str | None = None
        try:
            api_key = self.generate_api_key(tenant_id)
        except Exception as e:
            logger.error(f"API key generation raised for {tenant_id}: {e}")
        if api_key is None:
            errors.append("api key could not be stored")

        logger.info(
            f"Tenant {tenant_id} provisioning: orion_db={orion_db} "
            f"api_key={'ok' if api_key else 'failed'}"
        )
        return TenantProvisioning(
            tenant_id=tenant_id, orion_db=orion_db, api_key=api_key, errors=tuple(errors)
        )

    def generate_api_key(self, tenant_id: str) -> str | None:  # noqa: C901
        """Generate an API key for the tenant and store its digest in PostgreSQL.

        Idempotent per tenant: an existing active key row is rotated in place.
        """
        try:
            # Generate a secure API key (32 bytes hex)
            api_key = secrets.token_hex(32)
            api_key_hash = api_key_digest(api_key)

            # 1. Store in PostgreSQL api_keys table
            db_success = False
            if POSTGRES_URL:
                try:
                    conn = psycopg2.connect(POSTGRES_URL, cursor_factory=RealDictCursor)
                    cur = conn.cursor()

                    # Check if API key already exists for this tenant
                    cur.execute(
                        """
                        SELECT id FROM api_keys
                        WHERE tenant_id = %s AND key_type IS DISTINCT FROM 'pat' AND is_active = true
                        LIMIT 1
                    """,
                        (tenant_id,),
                    )
                    existing = cur.fetchone()

                    if existing:
                        # Update existing API key
                        cur.execute(
                            """
                            UPDATE api_keys 
                            SET key_hash = %s, updated_at = NOW()
                            WHERE id = %s
                        """,
                            (api_key_hash, existing["id"]),
                        )
                        logger.info(f"Updated existing API key in database for tenant: {tenant_id}")
                    else:
                        # Create new API key
                        # Check if key_type column exists
                        cur.execute("""
                            SELECT column_name 
                            FROM information_schema.columns 
                            WHERE table_name = 'api_keys' AND column_name = 'key_type'
                        """)
                        has_key_type = cur.fetchone() is not None

                        if has_key_type:
                            cur.execute(
                                """
                                INSERT INTO api_keys
                                    (key_hash, name, description, tenant_id, key_type, is_active)
                                VALUES (%s, %s, %s, %s, 'tenant', true)
                                """,
                                (
                                    api_key_hash,
                                    f"API Key for {tenant_id}",
                                    f"Auto-generated API key for tenant {tenant_id}",
                                    tenant_id,
                                ),
                            )
                        else:
                            # Fallback for older schema without key_type
                            cur.execute(
                                """
                                INSERT INTO api_keys
                                    (key_hash, name, description, tenant_id, is_active)
                                VALUES (%s, %s, %s, %s, true)
                                """,
                                (
                                    api_key_hash,
                                    f"API Key for {tenant_id}",
                                    f"Auto-generated API key for tenant {tenant_id}",
                                    tenant_id,
                                ),
                            )
                        logger.info(f"Created new API key in database for tenant: {tenant_id}")

                    conn.commit()
                    cur.close()
                    conn.close()
                    db_success = True
                except Exception as db_err:
                    logger.error(f"Failed to store API key in database for {tenant_id}: {db_err}")
                    db_success = False

            if db_success:
                logger.info(f"Successfully generated API key for tenant: {tenant_id}")
                return api_key
            logger.error(f"Failed to store API key in database for {tenant_id}")
            return None

        except Exception as e:
            logger.error(f"Error generating API key for {tenant_id}: {e}")
            import traceback

            logger.error(traceback.format_exc())
            return None


# Initialize the service
webhook_service = EnhancedTenantWebhookService()

# Initialize Grafana manager if enabled
grafana_manager = None
if GRAFANA_ENABLED:
    grafana_manager = GrafanaOrganizationManager()


@app.route("/health", methods=["GET"])
@limiter.exempt
def health_check():
    """Health check endpoint"""
    return jsonify(
        {
            "status": "healthy",
            "timestamp": datetime.utcnow().isoformat(),
            "service": "enhanced-tenant-webhook",
        }
    )


def _authenticate_keycloak_webhook():
    """Fail-closed auth check for the Keycloak webhook endpoint.

    Returns None when authenticated, or a (response, status) tuple the
    caller must return immediately otherwise. Without this, an empty
    WEBHOOK_SECRET would let `Bearer ` (or any non-empty token)
    authenticate, opening a tenant-creation surface to the world.
    """
    expected_secret = (WEBHOOK_SECRET or "").strip()
    if not expected_secret:
        logger.error("WEBHOOK_SECRET not configured; refusing keycloak webhook request")
        return jsonify({"error": "Webhook not configured"}), 503

    auth_header = request.headers.get("Authorization") or ""
    if not auth_header.startswith("Bearer "):
        logger.warning("Unauthorized webhook request: missing Bearer token")
        return jsonify({"error": "Unauthorized"}), 401
    provided = auth_header[len("Bearer "):].strip().encode("utf-8")
    if not hmac.compare_digest(provided, expected_secret.encode("utf-8")):
        logger.warning("Unauthorized webhook request: token mismatch")
        return jsonify({"error": "Unauthorized"}), 401
    return None


def _dispatch_keycloak_event(event_type, tenant_id, payload):
    """Route a parsed Keycloak webhook event to its handler."""
    if event_type == "TENANT_CREATED":
        return handle_tenant_created(tenant_id, payload)
    elif event_type == "TENANT_UPDATED":
        return handle_tenant_updated(tenant_id, payload)
    elif event_type == "TENANT_DELETED":
        return handle_tenant_deleted(tenant_id, payload)
    else:
        logger.info(f"Unhandled event type: {event_type}")
        return jsonify({"message": "Event type not handled"}), 200


@app.route("/webhook/keycloak", methods=["POST"])
def keycloak_webhook():
    """Handle Keycloak webhook events"""
    try:
        auth_error = _authenticate_keycloak_webhook()
        if auth_error is not None:
            return auth_error

        # Parse webhook payload
        payload = request.get_json()
        if not payload:
            logger.warning("Empty webhook payload")
            return jsonify({"error": "Empty payload"}), 400

        logger.info(f"Received Keycloak webhook: {json.dumps(payload, indent=2)}")

        # Process different event types
        event_type = payload.get("type")
        tenant_id = payload.get("tenant_id") or payload.get("group_name")

        if not tenant_id:
            logger.warning("No tenant_id found in webhook payload")
            return jsonify({"error": "Missing tenant_id"}), 400

        # Reject malformed tenant_id before it reaches handlers that use it
        # as a path component or subprocess argument.
        if not _is_valid_tenant_id(tenant_id):
            logger.warning(f"Rejected webhook with invalid tenant_id format: {tenant_id!r}")
            return jsonify({"error": "Invalid tenant_id format"}), 400

        return _dispatch_keycloak_event(event_type, tenant_id, payload)

    except Exception as e:
        logger.error(f"Error processing Keycloak webhook: {e}")
        return jsonify({"error": "Internal server error"}), 500


@app.route("/webhook/woocommerce", methods=["POST"])
def woocommerce_webhook():  # noqa: C901
    """Handle WooCommerce order completion and create tenant with activation code"""
    try:
        # Fail-closed when the WooCommerce shared secret is not configured.
        # Previously, an empty WOOCOMMERCE_WEBHOOK_SECRET silently disabled
        # the auth check and accepted any POST, which is a public
        # tenant-creation surface.
        expected_secret = (WOOCOMMERCE_WEBHOOK_SECRET or "").strip()
        if not expected_secret:
            logger.error(
                "WOOCOMMERCE_WEBHOOK_SECRET not configured; "
                "refusing woocommerce webhook request"
            )
            return jsonify({"error": "Webhook not configured"}), 503

        provided = (request.headers.get("X-WooCommerce-Webhook-Secret") or "").strip()
        if not hmac.compare_digest(provided.encode("utf-8"), expected_secret.encode("utf-8")):
            logger.warning("Invalid WooCommerce webhook secret")
            return jsonify({"error": "Invalid webhook secret"}), 401

        # Parse webhook payload
        payload = request.get_json()
        if not payload:
            logger.warning("Empty WooCommerce webhook payload")
            return jsonify({"error": "Empty payload"}), 400

        logger.info(f"Received WooCommerce webhook: {json.dumps(payload, indent=2)}")

        # Extract order information
        order_id = payload.get("id")
        email = payload.get("billing", {}).get("email")
        status = payload.get("status")

        if not email:
            logger.warning("No email found in WooCommerce order")
            return jsonify({"error": "Email not found in order"}), 400

        # Only process completed orders
        if status not in ["completed", "processing"]:
            logger.info(f"Order {order_id} not ready for processing (status: {status})")
            return jsonify({"message": "Order not ready for processing"}), 200

        # Extract product information to determine plan
        line_items = payload.get("line_items", [])
        plan = "basic"  # Default plan

        # Map WooCommerce products to plans
        for item in line_items:
            product_name = item.get("name", "").lower()
            if "premium" in product_name:
                plan = "premium"
            elif "enterprise" in product_name:
                plan = "enterprise"

        # Generate activation code
        activation_code = f"NEK-{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}"  # noqa: E501

        # Plan limits — quotas come from the canonical SSOT
        # (services/common/tier_quotas.py). Activation-code expiration
        # windows are not part of the SSOT and stay tier-mapped here.
        from common.tier_quotas import PLAN_LEVELS, quotas_for_tier

        plan_lower = plan.lower() if plan else "basic"
        if plan_lower not in PLAN_LEVELS:
            logger.warning(
                f"WooCommerce webhook produced unknown plan {plan!r}; falling back to basic"
            )
            plan_lower = "basic"
        plan = plan_lower
        q = quotas_for_tier(plan_lower)
        # Trial duration per tier; not in SSOT because it's an
        # activation-code concept, not a quota.
        duration_days_by_tier = {
            "basic": 30,
            "pro": 45,
            "premium": 30,
            "enterprise": 365,
        }
        limits = {
            "max_users": q["max_users"],
            "max_robots": q["max_robots"],
            "max_sensors": q["max_sensors"],
            "duration": duration_days_by_tier.get(plan_lower, 30),
        }
        expires_at = datetime.utcnow() + timedelta(days=limits["duration"])

        # Store activation code in database
        conn = webhook_service.get_db_connection()
        if not conn:
            return jsonify({"error": "Database error"}), 500

        try:
            tenant_name = payload.get("billing", {}).get("company") or payload.get(
                "billing", {}
            ).get("first_name")  # noqa: E501
            tenant_id = webhook_service.ensure_tenant_record(
                conn=conn,
                email=email,
                plan=plan,
                limits=limits,
                tenant_name=tenant_name,
                source="woocommerce",
                match="email",
                allow_suspended=True,
            )

            cursor = conn.cursor()

            # Insert activation code
            cursor.execute(
                """
                INSERT INTO activation_codes (
                    code, email, plan, status, max_users, max_robots, max_sensors,
                    expires_at, duration_days, generated_by, order_id, tenant_id
                )
                VALUES (%s, %s, %s, 'pending', %s, %s, %s, %s, %s, 'woocommerce', %s, %s)
            """,
                (
                    activation_code,
                    email.lower(),
                    plan,
                    limits["max_users"],
                    limits["max_robots"],
                    limits["max_sensors"],
                    expires_at,
                    limits["duration"],
                    str(order_id),
                    tenant_id,
                ),
            )

            conn.commit()
            logger.info(
                f"WooCommerce: Activation code {activation_code} generated for order {order_id}"
            )  # noqa: E501

            # Send activation email
            try:
                email_response = _email_post(
                    "/send/activation",
                    {
                        "email": email.lower(),
                        "farmer_name": email.split("@")[0],  # Use email prefix as name
                        "activation_code": activation_code,
                    },
                    timeout=10,
                )
                if email_response.status_code == 200:
                    logger.info(f"WooCommerce: Activation email sent to {email}")
                else:
                    logger.error(
                        f"WooCommerce: Failed to send activation email: "
                        f"{email_response.status_code} - {email_response.text}"
                    )
            except requests.exceptions.ConnectionError as e:
                logger.error(
                    f"WooCommerce: Cannot connect to email service at {EMAIL_SERVICE_URL}: {e}"
                )  # noqa: E501
            except requests.exceptions.Timeout as e:
                logger.error(f"WooCommerce: Email service timeout: {e}")
            except Exception as e:
                logger.error(f"WooCommerce: Error sending activation email: {e}")
                import traceback

                logger.error(traceback.format_exc())
            # Don't fail the request if email fails, but log it clearly

            return jsonify(
                {
                    "success": True,
                    "code": activation_code,
                    "email": email,
                    "plan": plan,
                    "tenant_id": tenant_id,
                    "order_id": order_id,
                    "expires_at": expires_at.isoformat(),
                    "limits": limits,
                }
            ), 201

        except Exception as e:
            logger.error(f"Error storing activation code: {e}")
            conn.rollback()
            return jsonify({"error": "Failed to store activation code"}), 500
        finally:
            cursor.close()
            conn.close()

    except Exception as e:
        logger.error(f"Error processing WooCommerce webhook: {e}")
        return jsonify({"error": "Internal server error"}), 500


@app.route("/admin/generate-code", methods=["POST", "OPTIONS"])
@app.route("/api/admin/activations", methods=["POST", "OPTIONS"])
@app.route("/webhook/admin/generate-code", methods=["POST", "OPTIONS"])
@cross_origin(origins=_cors_origins, supports_credentials=True)
@require_platform_admin
def generate_activation_code():  # noqa: C901
    """Generate activation code directly (admin use, without WooCommerce)"""
    try:
        data = request.get_json()
        email = data.get("email")
        plan = data.get("plan", "basic")
        duration_days = data.get("duration_days", 45)
        notes = data.get("notes", "")
        tenant_name = data.get("tenant_name")

        if not email:
            return jsonify({"error": "Email is required"}), 400

        # Validate plan and get canonical quotas
        from common.tier_quotas import PLAN_LEVELS, quotas_for_tier
        plan_lower = plan.lower() if plan else "basic"
        if plan_lower not in PLAN_LEVELS:
            return jsonify({"error": f"Invalid plan: {plan}. Allowed: {list(PLAN_LEVELS)}"}), 400
        q = quotas_for_tier(plan_lower)
        limits = {
            "max_users": q["max_users"],
            "max_robots": q["max_robots"],
            "max_sensors": q["max_sensors"],
            "max_parcels": q["max_parcels"],
            "max_area_hectares": (
                float(q["max_area_hectares"])
                if q["max_area_hectares"] is not None
                else None
            ),
            "max_entities_total": q["max_entities_total"],
        }
        expires_at = datetime.utcnow() + timedelta(days=duration_days)

        # Generate activation code in format NEK-XXXX-XXXX-XXXX
        activation_code = f"NEK-{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}"  # noqa: E501

        # Store activation code in database
        if not POSTGRES_URL:
            logger.error("POSTGRES_URL not configured")
            return jsonify({"error": "Database not configured"}), 500

        conn = webhook_service.get_db_connection()
        if not conn:
            logger.error("Failed to establish database connection")
            return jsonify(
                {"error": "Database connection failed. Please check POSTGRES_URL configuration."}
            ), 500  # noqa: E501

        cursor = None
        try:
            tenant_id = webhook_service.ensure_tenant_record(
                conn=conn,
                email=email,
                plan=plan,
                limits=limits,
                tenant_name=tenant_name,
                source="admin",
                match="email",
                allow_suspended=True,
            )

            cursor = conn.cursor()

            # Insert activation code
            cursor.execute(
                """
                INSERT INTO activation_codes (
                    code, email, plan, status, max_users, max_robots, max_sensors,
                    expires_at, duration_days, generated_by, notes, tenant_id
                )
                VALUES (%s, %s, %s, 'pending', %s, %s, %s, %s, %s, 'admin', %s, %s)
                RETURNING id, code, email, plan, expires_at, tenant_id
            """,
                (
                    activation_code,
                    email.lower(),
                    plan,
                    limits["max_users"],
                    limits["max_robots"],
                    limits["max_sensors"],
                    expires_at,
                    duration_days,
                    notes,
                    tenant_id,
                ),
            )

            code_data = cursor.fetchone()  # noqa: F841
            conn.commit()

            logger.info(f"Admin: Activation code {activation_code} generated for {email}")
            audit_log(
                action='admin.activation_code.create',
                resource_type='activation_code',
                resource_id=activation_code,
                metadata={'email': email, 'plan': plan, 'duration_days': duration_days},
            )

            # Send activation email
            try:
                email_response = _email_post(
                    "/send/activation",
                    {
                        "email": email.lower(),
                        "farmer_name": email.split("@")[0],  # Use email prefix as name
                        "activation_code": activation_code,
                    },
                    timeout=10,
                )
                if email_response.status_code == 200:
                    logger.info(f"Admin: Activation email sent to {email}")
                else:
                    logger.error(
                        f"Admin: Failed to send activation email: "
                        f"{email_response.status_code} - {email_response.text}"
                    )
            except requests.exceptions.ConnectionError as e:
                logger.error(f"Admin: Cannot connect to email service at {EMAIL_SERVICE_URL}: {e}")
            except requests.exceptions.Timeout as e:
                logger.error(f"Admin: Email service timeout: {e}")
            except Exception as e:
                logger.error(f"Admin: Error sending activation email: {e}")
                import traceback

                logger.error(traceback.format_exc())
            # Don't fail the request if email fails, but log it clearly

            response = jsonify(
                {
                    "success": True,
                    "code": activation_code,
                    "email": email,
                    "plan": plan,
                    "tenant_id": tenant_id,
                    "expires_at": expires_at.isoformat(),
                    "limits": limits,
                }
            )
            # Flask-CORS adds headers automatically
            return response, 201

        except psycopg2_errors.UniqueViolation as e:
            logger.error(f"Activation code already exists: {e}")
            if conn:
                conn.rollback()
            return jsonify({"error": "Activation code already exists. Please try again."}), 409
        except psycopg2_errors.ForeignKeyViolation as e:
            logger.error(f"Foreign key violation: {e}")
            if conn:
                conn.rollback()
            return jsonify(
                {"error": "Invalid tenant reference. Please check tenant configuration."}
            ), 400  # noqa: E501
        except Exception as e:
            logger.error(f"Error storing activation code: {e}")
            import traceback

            logger.error(traceback.format_exc())
            if conn:
                conn.rollback()
            return _internal_error(
                e,
                "internal_create_activation_code",
                user_message="Failed to store activation code",
            )
        finally:
            if cursor:
                cursor.close()
            if conn:
                conn.close()

    except Exception as e:
        logger.error(f"Error generating activation code: {e}")
        return jsonify({"error": "Internal server error"}), 500


@app.route("/admin/codes", methods=["GET"])
@app.route("/api/admin/activations", methods=["GET"])
@app.route("/webhook/admin/codes", methods=["GET"])
@require_platform_admin
def list_activation_codes():
    """List activation codes (admin only)"""
    try:
        conn = webhook_service.get_db_connection()
        if not conn:
            return jsonify({"error": "Database connection error"}), 500

        cursor = conn.cursor()

        # Get query params
        status = request.args.get("status", "all")
        limit = request.args.get("limit", 100, type=int)

        query = "SELECT id, code, email, plan, status, expires_at, created_at, max_users, max_robots, max_sensors, tenant_id FROM activation_codes WHERE 1=1"  # noqa: E501
        params = []

        if status != "all":
            query += " AND status = %s"
            params.append(status)

        query += " ORDER BY created_at DESC LIMIT %s"
        params.append(limit)

        cursor.execute(query, params)
        codes = cursor.fetchall()

        cursor.close()
        conn.close()

        codes_list = []
        for code in codes:
            try:
                # Handle both dict (RealDictCursor) and tuple access
                code_id = (
                    code.get("id")
                    if isinstance(code, dict)
                    else (code[0] if len(code) > 0 else None)
                )  # noqa: E501
                code_value = (
                    code.get("code")
                    if isinstance(code, dict)
                    else (code[1] if len(code) > 1 else None)
                )  # noqa: E501
                email = (
                    code.get("email")
                    if isinstance(code, dict)
                    else (code[2] if len(code) > 2 else None)
                )  # noqa: E501
                plan = (
                    code.get("plan")
                    if isinstance(code, dict)
                    else (code[3] if len(code) > 3 else None)
                )  # noqa: E501
                status = (
                    code.get("status")
                    if isinstance(code, dict)
                    else (code[4] if len(code) > 4 else None)
                )  # noqa: E501
                expires_at = (
                    code.get("expires_at")
                    if isinstance(code, dict)
                    else (code[5] if len(code) > 5 else None)
                )  # noqa: E501
                created_at = (
                    code.get("created_at")
                    if isinstance(code, dict)
                    else (code[6] if len(code) > 6 else None)
                )  # noqa: E501
                max_users = (
                    code.get("max_users")
                    if isinstance(code, dict)
                    else (code[7] if len(code) > 7 else None)
                )  # noqa: E501
                max_robots = (
                    code.get("max_robots")
                    if isinstance(code, dict)
                    else (code[8] if len(code) > 8 else None)
                )  # noqa: E501
                max_sensors = (
                    code.get("max_sensors")
                    if isinstance(code, dict)
                    else (code[9] if len(code) > 9 else None)
                )  # noqa: E501
                tenant_id = (
                    code.get("tenant_id")
                    if isinstance(code, dict)
                    else (code[10] if len(code) > 10 else None)
                )  # noqa: E501

                codes_list.append(
                    {
                        "id": code_id,
                        "code": code_value,
                        "email": email,
                        "plan": plan,
                        "status": status,
                        "expires_at": expires_at.isoformat()
                        if expires_at and hasattr(expires_at, "isoformat")
                        else None,  # noqa: E501
                        "created_at": created_at.isoformat()
                        if created_at and hasattr(created_at, "isoformat")
                        else None,  # noqa: E501
                        "tenant_id": tenant_id,
                        "limits": {
                            "max_users": max_users or 0,
                            "max_robots": max_robots or 0,
                            "max_sensors": max_sensors or 0,
                        },
                    }
                )
            except Exception as code_err:
                logger.error(f"Error processing activation code row: {code_err}, row: {code}")
                continue

        return jsonify({"success": True, "codes": codes_list, "count": len(codes_list)}), 200

    except Exception as e:
        logger.error(f"Error listing activation codes: {e}")
        return jsonify({"error": "Internal server error"}), 500


@app.route("/admin/tenant-limits", methods=["GET"])
@app.route("/api/admin/tenant-limits", methods=["GET"])
@app.route("/webhook/admin/tenant-limits", methods=["GET"])
@require_platform_admin
def get_tenant_limits():
    """Get tenant limits from canonical tenants table."""
    try:
        tenant_id = getattr(g, "tenant_id", None) or request.args.get("tenant_id")

        if not tenant_id:
            return jsonify({"error": "tenant_id is required"}), 400

        conn = webhook_service.get_db_connection()
        if not conn:
            return jsonify({"error": "Database connection error"}), 500

        webhook_service._apply_tenant_context(conn, tenant_id)

        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT plan_type, plan_level, max_users, max_robots, max_sensors,
                   max_area_hectares, max_parcels, max_entities_total
            FROM tenants
            WHERE tenant_id = %s
            LIMIT 1
            """,
            (tenant_id,),
        )
        tenant_data = cursor.fetchone()

        cursor.close()
        conn.close()

        if not tenant_data:
            return jsonify({"error": f"Tenant {tenant_id!r} not found"}), 404

        from common.tier_quotas import LEVEL_TO_TIER, limits_camel_for_tier

        plan_type = tenant_data["plan_type"]
        plan_level = tenant_data["plan_level"]
        resolved_plan = plan_type or LEVEL_TO_TIER.get(plan_level, "basic")
        tier_defaults = limits_camel_for_tier(resolved_plan)

        limits = {
            "planType": resolved_plan,
            "planLevel": plan_level,
            "effective": {
                "maxUsers": tenant_data["max_users"],
                "maxRobots": tenant_data["max_robots"],
                "maxSensors": tenant_data["max_sensors"],
                "maxAreaHectares": tenant_data["max_area_hectares"],
                "maxParcels": tenant_data["max_parcels"],
                "maxEntitiesTotal": tenant_data["max_entities_total"],
            },
            "tierDefaults": tier_defaults,
            # Backward compatible top-level fields for existing clients.
            "maxUsers": tenant_data["max_users"],
            "maxRobots": tenant_data["max_robots"],
            "maxSensors": tenant_data["max_sensors"],
            "maxAreaHectares": tenant_data["max_area_hectares"],
            "maxParcels": tenant_data["max_parcels"],
            "maxEntitiesTotal": tenant_data["max_entities_total"],
        }

        return jsonify(limits), 200

    except Exception as e:
        logger.error(f"Error getting tenant limits: {e}")
        return jsonify({"error": "Internal server error"}), 500


@app.route("/admin/tenant-limits", methods=["PATCH"])
@app.route("/api/admin/tenant-limits", methods=["PATCH"])
@app.route("/webhook/admin/tenant-limits", methods=["PATCH"])
@require_platform_admin
def update_tenant_limits():
    """Update tenant limits in canonical tenants table."""
    try:
        data = request.get_json() or {}
        tenant_id = data.get("tenant_id") or request.args.get("tenant_id")

        if not tenant_id:
            return jsonify({"error": "tenant_id is required"}), 400

        conn = webhook_service.get_db_connection()
        if not conn:
            return jsonify({"error": "Database connection error"}), 500

        cursor = conn.cursor()
        updates = []
        params = []
        payload_to_column = {
            "maxUsers": "max_users",
            "maxRobots": "max_robots",
            "maxSensors": "max_sensors",
            "maxAreaHectares": "max_area_hectares",
            "maxParcels": "max_parcels",
            "maxEntitiesTotal": "max_entities_total",
        }

        for payload_key, column_name in payload_to_column.items():
            if payload_key in data:
                updates.append(f"{column_name} = %s")
                params.append(data[payload_key])

        if "planType" in data:
            from common.tier_quotas import PLAN_LEVELS

            new_plan = (data.get("planType") or "").strip().lower()
            if new_plan not in PLAN_LEVELS:
                return jsonify({"error": f"Invalid planType {new_plan!r}"}), 400
            updates.append("plan_type = %s")
            params.append(new_plan)
            updates.append("plan_level = %s")
            params.append(PLAN_LEVELS[new_plan])

        if not updates:
            return jsonify({"error": "No valid limit fields provided"}), 400

        params.append(tenant_id)
        query = (
            f"UPDATE tenants SET {', '.join(updates)}, updated_at = NOW() "
            "WHERE tenant_id = %s"
        )
        cursor.execute(query, params)
        if cursor.rowcount == 0:
            conn.rollback()
            cursor.close()
            conn.close()
            return jsonify({"error": f"Tenant {tenant_id!r} not found"}), 404
        conn.commit()

        cursor.close()
        conn.close()

        return jsonify({"success": True, "message": "Limits updated successfully"}), 200

    except Exception as e:
        logger.error(f"Error updating tenant limits: {e}")
        return jsonify({"error": "Internal server error"}), 500


@app.route("/admin/codes/<int:code_id>", methods=["DELETE"])
@app.route("/webhook/admin/codes/<int:code_id>", methods=["DELETE"])
@app.route("/api/admin/activations/<int:code_id>", methods=["DELETE"])
@require_platform_admin
def revoke_activation_code(code_id):
    """Revoke an activation code (admin only)"""
    try:
        conn = webhook_service.get_db_connection()
        if not conn:
            return jsonify({"error": "Database connection error"}), 500

        cursor = conn.cursor()

        # Update status to 'revoked'
        cursor.execute(
            "UPDATE activation_codes SET status = 'revoked', updated_at = NOW() WHERE id = %s",
            (code_id,),
        )

        if cursor.rowcount == 0:
            conn.close()
            return jsonify({"error": "Code not found"}), 404

        conn.commit()
        cursor.close()
        conn.close()

        logger.info(f"Activation code {code_id} revoked")
        audit_log(
            action='admin.activation_code.revoke',
            resource_type='activation_code',
            resource_id=str(code_id),
        )

        return jsonify({"success": True, "message": "Code revoked successfully"}), 200

    except Exception as e:
        logger.error(f"Error revoking activation code: {e}")
        audit_log(action='admin.activation_code.revoke', resource_type='activation_code',
                  resource_id=str(code_id), success=False, error=str(e))
        return jsonify({"error": "Internal server error"}), 500


from common.tier_quotas import PLAN_LEVELS as _BILLING_PLAN_LEVELS
from common.internal_auth import internal_service_headers

_BILLING_ACTIVE_STATUSES = frozenset({"active", "trialing", "past_due"})
_BILLING_INACTIVE_STATUSES = frozenset({"canceled", "cancelled", "unpaid"})


@app.route(
    "/internal/billing/tenants/expired",
    methods=["GET"],
)
@limiter.exempt
def internal_list_expired_tenants():
    """List tenants that have expired. Only used by the reaper."""
    if not _verify_internal_billing_secret():
        return jsonify({"error": "Unauthorized"}), 401
        
    conn = webhook_service.get_db_connection()
    if not conn:
        return jsonify({"error": "Database error"}), 500
        
    try:
        webhook_service._apply_admin_context(conn)
        cursor = conn.cursor()
        
        # A tenant is expired if its explicitly set expires_at is in the past,
        # OR if it's null, we check the latest activation_code.
        cursor.execute("""
            SELECT t.tenant_id, t.expires_at as t_expires_at, t.status,
                   ac.expires_at as ac_expires_at
            FROM tenants t
            LEFT JOIN farmers f ON t.tenant_id = f.tenant
            LEFT JOIN farmer_activations fa ON f.id = fa.farmer_id
            LEFT JOIN activation_codes ac ON fa.activation_code_id = ac.id
            WHERE t.tenant_id != 'platform'
        """)
        
        expired_tenants = set()
        
        for row in cursor.fetchall():
            tenant_id = row["tenant_id"]
            t_expires = row["t_expires_at"]
            status = row["status"]
            ac_expires = row["ac_expires_at"]
            
            # If status is active but t_expires is null, we assume they are active unless
            # they have an expired activation code.
            # But the most robust way is: if t_expires is present and past -> expired.
            # If t_expires is null, look at ac_expires. If ac_expires is past -> expired.
            # If both are null, it depends on whether we allow forever trials.
            # We assume they don't expire.
            
            is_expired = False
            now = datetime.utcnow()
            
            if t_expires is not None:
                if t_expires < now:
                    is_expired = True
            elif ac_expires is not None:
                if ac_expires < now:
                    is_expired = True
                    
            if is_expired:
                expired_tenants.add(tenant_id)
                
        cursor.close()
        return jsonify({"expired_tenants": list(expired_tenants)})
    except Exception as e:
        logger.error(f"Error listing expired tenants: {e}")
        return jsonify({"error": "Internal server error"}), 500


def _parse_license_expires_at(expires_at_raw):
    """Parse the billing payload's `expires_at` field (ISO8601 or null).

    Returns (parsed_datetime_or_None, None) on success, or
    (None, (response, status)) on validation failure.
    """
    if expires_at_raw is None:
        return None, None
    if not isinstance(expires_at_raw, str):
        return None, (jsonify({"error": "expires_at must be ISO8601 string or null"}), 400)
    try:
        return datetime.fromisoformat(expires_at_raw.replace("Z", "+00:00")), None
    except Exception:
        return None, (jsonify({"error": "Invalid expires_at"}), 400)


def _parse_license_plan_tier(plan_tier_raw):
    """Validate + normalize the billing payload's `plan_tier` field.

    Returns (plan_type, plan_level, None) on success, or
    (None, None, (response, status)) on validation failure.
    """
    if plan_tier_raw is None:
        return None, None, None
    if not isinstance(plan_tier_raw, str):
        return None, None, (jsonify({"error": "plan_tier must be string or null"}), 400)
    plan_type = plan_tier_raw.strip().lower() or None
    if plan_type and plan_type not in _BILLING_PLAN_LEVELS:
        return None, None, (jsonify({"error": f"Invalid plan_tier: {plan_type}"}), 400)
    plan_level = _BILLING_PLAN_LEVELS[plan_type] if plan_type else None
    return plan_type, plan_level, None


def _validate_license_payload(tenant_id, data):
    """Validate + normalize a billing license-update request body.

    Returns (validated, None) on success, or (None, (response,
    status)) on the first validation failure. `validated` carries
    raw_status, desired_status, expires_at, plan_type, plan_level.
    """
    raw_status = (data.get("subscription_status") or "").strip().lower()
    if raw_status not in _BILLING_ACTIVE_STATUSES and raw_status not in _BILLING_INACTIVE_STATUSES:
        return None, (jsonify({"error": "Invalid subscription_status"}), 400)

    expires_at, err = _parse_license_expires_at(data.get("expires_at"))
    if err:
        return None, err

    plan_type, plan_level, err = _parse_license_plan_tier(data.get("plan_tier"))
    if err:
        return None, err

    desired_status = "active" if raw_status in _BILLING_ACTIVE_STATUSES else "cancelled"

    return {
        "raw_status": raw_status,
        "desired_status": desired_status,
        "expires_at": expires_at,
        "plan_type": plan_type,
        "plan_level": plan_level,
    }, None


def _build_license_update_sql(validated, tenant_id):
    """Build the parameterized UPDATE for a license change.

    plan_type/plan_level columns are only appended when provided,
    mirroring the original conditional column list.
    """
    updates: list[str] = ["expires_at = %s", "status = %s", "updated_at = NOW()"]
    params: list[Any] = [validated["expires_at"], validated["desired_status"]]
    if validated["plan_type"] is not None:
        updates.append("plan_type = %s")
        params.append(validated["plan_type"])
    if validated["plan_level"] is not None:
        updates.append("plan_level = %s")
        params.append(validated["plan_level"])
    params.append(tenant_id)

    sql = (
        f"UPDATE tenants SET {', '.join(updates)} WHERE tenant_id = %s "
        "RETURNING tenant_id, expires_at, status, plan_type, plan_level"
    )
    return sql, params


def _normalize_license_row(row):
    """Bridge dict-cursor and tuple-cursor result shapes into one dict."""
    if isinstance(row, dict):
        return row
    if row is None:
        return {}
    return {
        "tenant_id": row[0],
        "expires_at": row[1],
        "status": row[2],
        "plan_type": row[3],
        "plan_level": row[4],
    }


def _serialize_license_row(result_row):
    """Build the JSON-friendly license response body."""
    return {
        "tenant_id": result_row.get("tenant_id"),
        "expires_at": (
            result_row["expires_at"].isoformat()
            if isinstance(result_row.get("expires_at"), datetime)
            else result_row.get("expires_at")
        ),
        "status": result_row.get("status"),
        "plan_type": result_row.get("plan_type"),
        "plan_level": result_row.get("plan_level"),
    }


def _persist_license_update(conn, tenant_id, sql, params, validated):
    """Execute the license UPDATE, audit-log it, and build the response.

    Returns (response, status). A missing tenant returns 404 without
    committing anything.
    """
    webhook_service._apply_admin_context(conn)
    cursor = conn.cursor()
    cursor.execute(
        "SELECT tenant_id FROM tenants WHERE tenant_id = %s",
        (tenant_id,),
    )
    if not cursor.fetchone():
        cursor.close()
        return jsonify({"error": "Tenant not found"}), 404

    cursor.execute(sql, params)
    row = cursor.fetchone()
    conn.commit()
    cursor.close()

    audit_log(
        action="billing.tenant.license.update",
        resource_type="tenant",
        resource_id=tenant_id,
        metadata={
            "subscription_status": validated["raw_status"],
            "expires_at": (
                validated["expires_at"].isoformat() if validated["expires_at"] else None
            ),
            "plan_tier": validated["plan_type"],
        },
    )

    result_row = _normalize_license_row(row)
    return jsonify(_serialize_license_row(result_row)), 200


@app.route(
    "/internal/billing/tenants/<tenant_id>/license",
    methods=["POST"],
)
@limiter.exempt
def internal_update_tenant_license(tenant_id):
    """Apply a billing-driven license update to the tenants table.

    This is the single integration seam between the billing module and the
    `admin_platform.tenants` licensing fields. The billing module calls this
    on Stripe lifecycle events (invoice.paid, subscription.updated, …) with
    the canonical `current_period_end` so that the dashboard banner and the
    reaper read a consistent expiration.

    Payload:
        {
          "expires_at":          ISO8601 or null,
          "plan_tier":           "pro" | "enterprise" | null,
          "subscription_status": "active" | "trialing" | "past_due" |
                                 "canceled" | "unpaid"
        }
    """
    if not _verify_internal_billing_secret():
        return jsonify({"error": "Unauthorized"}), 401
    if not POSTGRES_URL:
        return jsonify({"error": "Database not configured"}), 500
    if not tenant_id or not re.match(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$", tenant_id):
        return jsonify({"error": "Invalid tenant_id"}), 400
    if tenant_id.lower() == "platform":
        return jsonify({"error": "platform tenant is not billable"}), 400

    data = request.get_json(silent=True) or {}
    validated, err = _validate_license_payload(tenant_id, data)
    if err:
        return err

    sql, params = _build_license_update_sql(validated, tenant_id)

    conn = webhook_service.get_db_connection()
    if not conn:
        return jsonify({"error": "Database connection error"}), 500
    try:
        return _persist_license_update(conn, tenant_id, sql, params, validated)

    except Exception as exc:
        logger.error(f"internal_update_tenant_license({tenant_id}): {exc}")
        try:
            conn.rollback()
        except Exception as e:
            logger.warning(f"Keycloak user operation failed: {e}")
        audit_log(
            action="billing.tenant.license.update",
            resource_type="tenant",
            resource_id=tenant_id,
            success=False,
            error=str(exc),
        )
        return jsonify({"error": "Internal error"}), 500
    finally:
        if conn:
            conn.close()


@app.route("/internal/validate-pat", methods=["POST"])
@limiter.exempt
def internal_validate_pat():
    """
    Internal-only PAT validation (hash in JSON body). ADR 003.
    Returns tenant_id, scopes, expires_at on success.
    """
    if not _verify_internal_pat_secret():
        return jsonify({"error": "Unauthorized"}), 401
    if not POSTGRES_URL:
        return jsonify({"error": "Database not configured"}), 500
    data = request.get_json(silent=True) or {}
    token_hash = data.get("token_hash")
    if (
        not token_hash
        or not isinstance(token_hash, str)
        or len(token_hash) != 64
        or not re.match(r"^[a-f0-9]{64}$", token_hash)
    ):
        return jsonify({"error": "Invalid token_hash"}), 400

    conn = webhook_service.get_db_connection()
    if not conn:
        return jsonify({"error": "Database connection error"}), 500
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT k.tenant_id, k.is_active, k.scopes, k.expires_at
            FROM api_keys k
            LEFT JOIN tenants t ON t.tenant_id = k.tenant_id
            WHERE k.key_hash = %s
              AND k.key_type = 'pat'
              AND t.deleted_at IS NULL
            LIMIT 1
            """,
            (token_hash,),
        )
        row = cur.fetchone()
        cur.close()
        conn.close()

        if not row:
            return jsonify({"valid": False}), 200

        # Handle both dict cursor and tuple cursor
        if hasattr(row, "keys"):
            tid = row["tenant_id"]
            ok = row["is_active"]
            scopes = row.get("scopes") or []
            expires_at = row.get("expires_at")
        else:
            tid = row[0]
            ok = row[1]
            scopes = row[2] or []
            expires_at = row[3]

        if not ok:
            return jsonify({"valid": False}), 200

        # Check expiry
        if expires_at:
            from datetime import timezone
            now = datetime.now(timezone.utc)
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=timezone.utc)
            if expires_at < now:
                return jsonify({"valid": False, "error": "expired"}), 200

        return jsonify({
            "valid": True,
            "tenant_id": tid,
            "scopes": list(scopes) if scopes else [],
            "expires_at": expires_at.isoformat() if expires_at else None,
        }), 200
    except Exception as e:
        logger.error("internal_validate_pat: %s", e)
        if conn:
            conn.close()
        return jsonify({"error": "Internal error"}), 500


# Roles that may list, create and revoke the tenant's personal access tokens.
PAT_MANAGER_ROLES = frozenset({"TenantAdmin", "PlatformAdmin"})


def _may_manage_pats() -> bool:
    return any(role in PAT_MANAGER_ROLES for role in (getattr(g, "roles", None) or []))


def _account_is_active(user_sub: str) -> bool:
    """Whether the identity service still holds user_sub as an enabled account.

    Raises when the identity service cannot be read.
    """
    token = webhook_service.get_keycloak_token()
    if not token:
        raise RuntimeError("no admin token")
    resp = requests.get(
        f"{webhook_service._get_keycloak_base_url()}/admin/realms/{KEYCLOAK_REALM}/users/{user_sub}",
        headers={"Authorization": f"Bearer {token}"},
        # Short, so a slow identity service fails the request before the gateway gives up.
        timeout=(3, 4),
    )
    if resp.status_code == 404:
        return False
    if resp.status_code != 200:
        raise RuntimeError(f"user lookup returned {resp.status_code}")
    return resp.json().get("enabled") is True


def _revoke_user_pats(cursor, user_sub: str) -> int:
    """Deactivate the personal access tokens a user created; returns how many.

    The caller commits. Tokens without a recorded creator are not matched.
    """
    cursor.execute(
        "UPDATE api_keys SET is_active = false, updated_at = CURRENT_TIMESTAMP "
        "WHERE key_type = 'pat' AND is_active = true AND created_by_sub = %s",
        (user_sub,),
    )
    count = cursor.rowcount
    return count if isinstance(count, int) and count > 0 else 0


@app.route("/api/tenant/api-keys", methods=["GET"])
@require_keycloak_auth
def list_tenant_personal_access_tokens():
    """List PAT metadata for the JWT tenant (no raw secrets). ADR 003."""
    tenant_id = g.tenant_id
    if not tenant_id:
        return jsonify({"error": "Tenant context required"}), 403
    if not _may_manage_pats():
        return jsonify({"error": "Insufficient permissions"}), 403
    if not POSTGRES_URL:
        return jsonify({"error": "Database not configured"}), 500
    conn = webhook_service.get_db_connection()
    if not conn:
        return jsonify({"error": "Database connection error"}), 500
    try:
        webhook_service._apply_tenant_context(conn, tenant_id)
        cur = conn.cursor()
        cur.execute(
            """
            SELECT id, name, description, is_active, created_at, expires_at,
                   created_by_sub, scopes
            FROM api_keys
            WHERE key_type = 'pat' AND tenant_id = %s
            ORDER BY created_at DESC
            """,
            (tenant_id,),
        )
        rows = cur.fetchall()
        cur.close()
        conn.close()
        out = []
        for row in rows:
            out.append(
                {
                    "id": str(row["id"]),
                    "name": row.get("name") or "",
                    "description": row.get("description") or "",
                    "is_active": bool(row.get("is_active")),
                    "created_at": row["created_at"].isoformat()
                    if row.get("created_at")
                    else None,
                    "expires_at": row["expires_at"].isoformat()
                    if row.get("expires_at")
                    else None,
                    "created_by_sub": row.get("created_by_sub"),
                    "scopes": list(row.get("scopes") or []),
                }
            )
        return jsonify(out), 200
    except Exception as e:
        logger.error("list_tenant_personal_access_tokens: %s", e)
        if conn:
            conn.close()
        return _internal_error(
            e,
            "list_tenant_personal_access_tokens",
            user_message="Failed to list personal access tokens",
        )


VALID_PAT_SCOPES = {"timeseries", "entities", "export", "telemetry"}


@app.route("/api/tenant/api-keys", methods=["POST"])
@require_keycloak_auth
def create_tenant_personal_access_token():
    """Create PAT; raw token returned once. Tenant from JWT only. ADR 003."""
    tenant_id = g.tenant_id
    if not tenant_id:
        return jsonify({"error": "Tenant context required"}), 403
    if not _may_manage_pats():
        return jsonify({"error": "Insufficient permissions"}), 403
    if not POSTGRES_URL:
        return jsonify({"error": "Database not configured"}), 500
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "Personal access token").strip()[:200]
    description = (data.get("description") or "").strip()[:2000] or None

    # Validate scopes
    scopes = data.get("scopes")
    if scopes is None:
        scopes = []
    if not isinstance(scopes, list) or not all(isinstance(s, str) for s in scopes):
        return jsonify({"error": "scopes must be an array of strings"}), 400
    invalid = [s for s in scopes if s not in VALID_PAT_SCOPES]
    if invalid:
        return jsonify({
            "error": f"Invalid scope(s): {', '.join(invalid)}",
            "valid_scopes": sorted(VALID_PAT_SCOPES),
        }), 400

    # Parse expires_at
    expires_at = None
    if data.get("expires_at"):
        try:
            expires_at = datetime.fromisoformat(
                str(data["expires_at"]).replace("Z", "+00:00")
            )
        except ValueError:
            return jsonify({"error": "Invalid expires_at format"}), 400
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= datetime.now(timezone.utc):
            return jsonify({"error": "expires_at must be in the future"}), 400

    raw_token = f"nkz_pat_{secrets.token_urlsafe(32)}"
    key_hash = api_key_digest(raw_token)
    creator_sub = (g.current_user or {}).get("sub")
    # A token is created only for an enabled account with a recorded subject.
    if not creator_sub:
        return jsonify({"error": "Insufficient permissions"}), 403
    try:
        if not _account_is_active(creator_sub):
            return jsonify({"error": "Insufficient permissions"}), 403
    except Exception as e:
        logger.error("Checking the token creator's account failed: %s", e)
        return jsonify({"error": "Could not verify the account"}), 502

    conn = webhook_service.get_db_connection()
    if not conn:
        return jsonify({"error": "Database connection error"}), 500
    try:
        webhook_service._apply_tenant_context(conn, tenant_id)
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO api_keys (
                key_hash, name, description, tenant_id, key_type,
                is_active, expires_at, created_by_sub, scopes
            )
            VALUES (%s, %s, %s, %s, 'pat', true, %s, %s, %s::jsonb)
            RETURNING id, created_at
            """,
            (key_hash, name, description, tenant_id, expires_at, creator_sub, json.dumps(scopes)),
        )
        ins = cur.fetchone()
        conn.commit()
        cur.close()
        conn.close()
        return jsonify(
            {
                "id": str(ins["id"]),
                "token": raw_token,
                "name": name,
                "scopes": scopes,
                "expires_at": expires_at.isoformat() if expires_at else None,
                "created_at": ins["created_at"].isoformat()
                if ins.get("created_at")
                else None,
                "warning": "Save this token now. It cannot be shown again.",
            }
        ), 201
    except Exception as e:
        logger.error("create_tenant_personal_access_token: %s", e)
        if conn:
            conn.rollback()
            conn.close()
        return _internal_error(
            e,
            "create_tenant_personal_access_token",
            user_message="Failed to create personal access token",
        )


@app.route("/api/tenant/api-keys/<key_id>", methods=["DELETE"])
@require_keycloak_auth
def revoke_tenant_personal_access_token(key_id: str):
    """Deactivate a PAT for the JWT tenant. ADR 003."""
    tenant_id = g.tenant_id
    if not tenant_id:
        return jsonify({"error": "Tenant context required"}), 403
    if not _may_manage_pats():
        return jsonify({"error": "Insufficient permissions"}), 403
    try:
        UUID(key_id)
    except ValueError:
        return jsonify({"error": "Invalid id"}), 400
    if not POSTGRES_URL:
        return jsonify({"error": "Database not configured"}), 500
    conn = webhook_service.get_db_connection()
    if not conn:
        return jsonify({"error": "Database connection error"}), 500
    try:
        webhook_service._apply_tenant_context(conn, tenant_id)
        cur = conn.cursor()
        cur.execute(
            """
            UPDATE api_keys SET is_active = false, updated_at = CURRENT_TIMESTAMP
            WHERE id = %s::uuid AND tenant_id = %s AND key_type = 'pat'
            RETURNING id
            """,
            (key_id, tenant_id),
        )
        row = cur.fetchone()
        conn.commit()
        cur.close()
        conn.close()
        if not row:
            return jsonify({"error": "Not found"}), 404
        return jsonify({"success": True}), 200
    except Exception as e:
        logger.error("revoke_tenant_personal_access_token: %s", e)
        if conn:
            conn.rollback()
            conn.close()
        return _internal_error(
            e,
            "revoke_tenant_personal_access_token",
            user_message="Failed to revoke personal access token",
        )


@app.route("/admin/api-keys", methods=["GET"])
@app.route("/api/admin/api-keys", methods=["GET"])
@app.route("/api-keys", methods=["GET"])  # For ingress prefix removal
@require_platform_admin
def list_api_keys():
    """List all API keys (admin use)"""
    if not POSTGRES_URL:
        return jsonify({"error": "Database not configured"}), 500

    try:
        conn = webhook_service.get_db_connection()
        if not conn:
            return jsonify({"error": "Database connection error"}), 500

        try:
            webhook_service._apply_admin_context(conn)
            cursor = conn.cursor()
            cursor.execute("""
                SELECT id, tenant_id, name, description, is_active, created_at, updated_at 
                FROM api_keys 
                ORDER BY tenant_id, created_at DESC
            """)

            rows = cursor.fetchall()
            cursor.close()

            keys = []
            for row in rows:
                # RealDictCursor returns dict-like objects, but also works with tuple access
                # Support both access methods for compatibility
                try:
                    if isinstance(row, dict) or hasattr(row, "__getitem__"):
                        # Try dict access first (RealDictCursor)
                        row_id = row.get("id") if isinstance(row, dict) else row["id"]
                        tenant = (
                            row.get("tenant_id")
                            if isinstance(row, dict)
                            else row.get("tenant") or row["tenant_id"]
                        )  # noqa: E501
                        name = row.get("name") if isinstance(row, dict) else row["name"]
                        description = (
                            row.get("description")
                            if isinstance(row, dict)
                            else row.get("description")
                        )  # noqa: E501
                        is_active = (
                            row.get("is_active") if isinstance(row, dict) else row["is_active"]
                        )  # noqa: E501
                        created_at = (
                            row.get("created_at")
                            if isinstance(row, dict)
                            else row.get("created_at")
                        )  # noqa: E501
                        updated_at = (
                            row.get("updated_at")
                            if isinstance(row, dict)
                            else row.get("updated_at")
                        )  # noqa: E501
                    else:
                        # Fallback to tuple access
                        row_id = row[0]
                        tenant = row[1]
                        name = row[2]
                        description = row[3]
                        is_active = row[4]
                        created_at = row[5]
                        updated_at = row[6]
                except (IndexError, KeyError, TypeError) as e:
                    logger.error(f"Error parsing row: {e}, row type: {type(row)}, row: {row}")
                    continue

                keys.append(
                    {
                        "id": str(row_id) if row_id else None,
                        "tenant": tenant,
                        "name": name or "",
                        "description": description or "",
                        "is_active": bool(is_active) if is_active is not None else True,
                        "created_at": created_at.isoformat() if created_at else None,
                        "updated_at": updated_at.isoformat() if updated_at else None,
                    }
                )

            # Return as array directly for frontend compatibility
            return jsonify(keys), 200
        finally:
            if conn:
                conn.close()
    except Exception as e:
        logger.error(f"Error listing API keys: {e}")
        return _internal_error(e, "list_api_keys", user_message="Failed to list API keys")


@app.route("/admin/api-keys", methods=["POST"])
@app.route("/api/admin/api-keys", methods=["POST"])
@app.route("/api-keys", methods=["POST"])  # For ingress prefix removal
@require_platform_admin
def create_api_key():
    """Create new API key for tenant (admin use)"""
    if not POSTGRES_URL:
        return jsonify({"error": "Database not configured"}), 500

    data = request.get_json()
    if not data or "tenant" not in data:
        return jsonify({"error": "Missing tenant"}), 400

    tenant = data["tenant"].lower().strip()
    if not tenant:
        return jsonify({"error": "Invalid tenant"}), 400

    # Generate new API key (32 bytes hex)
    new_api_key = secrets.token_hex(32)
    api_key_hash = api_key_digest(new_api_key)

    name = data.get("name", f"API Key for {tenant}")
    description = data.get("description", f"Generated API key for tenant {tenant}")

    try:
        conn = webhook_service.get_db_connection()
        if not conn:
            return jsonify({"error": "Database connection error"}), 500

        try:
            webhook_service._apply_admin_context(conn)
            cursor = conn.cursor()
            cursor.execute("SELECT tenant_id FROM tenants WHERE tenant_id = %s LIMIT 1", (tenant,))
            tenant_exists = cursor.fetchone()
            if not tenant_exists:
                cursor.close()
                conn.close()
                return jsonify({"error": f"Tenant '{tenant}' not found"}), 404

            cursor.execute(
                """
                INSERT INTO api_keys (key_hash, name, description, tenant_id, is_active) 
                VALUES (%s, %s, %s, %s, true)
                RETURNING id, tenant_id, name, is_active, created_at, updated_at
            """,
                (api_key_hash, name, description, tenant),
            )

            result = cursor.fetchone()
            conn.commit()
            cursor.close()

            return jsonify(
                {
                    "id": str(result[0]),
                    "tenant": result[1],
                    "name": result[2],
                    "api_key": new_api_key,  # Full key ONLY returned on creation
                    "is_active": result[3],
                    "created_at": result[4].isoformat() if result[4] else None,
                    "updated_at": result[5].isoformat() if result[5] else None,
                    "warning": "Save this API key securely. It cannot be retrieved later.",
                }
            ), 201
        finally:
            if conn:
                conn.close()

    except Exception as e:
        logger.error(f"Error creating API key: {e}")
        return _internal_error(e, "create_api_key", user_message="Failed to create API key")


@app.route("/api/admin/tenants/<tenant_id>", methods=["PATCH"])
@require_platform_admin
def update_tenant_info(tenant_id):
    """Update tenant info (name, metadata, plan, status, expiration)"""
    try:
        data = request.get_json()
        tenant_name = data.get("tenant_name")
        metadata = data.get("metadata")
        plan_type = data.get("plan_type")
        status = data.get("status")
        expires_at = data.get("expires_at")

        if not any([tenant_name, metadata is not None, plan_type, status, expires_at]):
            return jsonify({"error": "No data to update"}), 400

        conn = webhook_service.get_db_connection()
        if not conn:
            return jsonify({"error": "Database connection error"}), 500

        cursor = conn.cursor()

        updates = []
        params = []

        if tenant_name:
            updates.append("tenant_name = %s")
            params.append(tenant_name)

        if metadata is not None:
            updates.append("metadata = metadata || %s::jsonb")
            params.append(json.dumps(metadata))

        if plan_type:
            from common.tier_quotas import PLAN_LEVELS, limits_columns_for_tier

            normalized_plan = (plan_type or "").strip().lower()
            if normalized_plan not in PLAN_LEVELS:
                return jsonify({"error": f"Invalid plan: {plan_type}. Allowed: {list(PLAN_LEVELS)}"}), 400

            updates.append("plan_type = %s")
            params.append(normalized_plan)
            updates.append("plan_level = %s")
            params.append(PLAN_LEVELS[normalized_plan])

            # Design decision: on plan change, reset limits to plan defaults.
            defaults = limits_columns_for_tier(normalized_plan)
            for column, value in defaults.items():
                updates.append(f"{column} = %s")
                params.append(value)

        if status:
            if status not in ("active", "suspended", "inactive"):
                return jsonify({"error": f"Invalid status: {status}. Allowed: active, suspended, inactive"}), 400
            updates.append("status = %s")
            params.append(status)

        if expires_at:
            updates.append("expires_at = %s")
            params.append(expires_at)

        params.append(tenant_id)

        query = (
            f"UPDATE tenants SET {', '.join(updates)}, "
            "updated_at = CURRENT_TIMESTAMP WHERE tenant_id = %s"
        )

        cursor.execute(query, params)
        if cursor.rowcount == 0:
            conn.rollback()
            cursor.close()
            conn.close()
            return jsonify({"error": f"Tenant {tenant_id!r} not found"}), 404
        conn.commit()

        cursor.close()
        conn.close()

        return jsonify({"success": True, "message": "Tenant updated successfully"}), 200

    except Exception as e:
        logger.error(f"Error updating tenant info: {e}")
        return _internal_error(e, "update_tenant_info", user_message="Failed to update tenant info")


def _resolve_tenant_expires(
    tenant_id: str | None,
    row: dict,
    activation_expires,
) -> tuple[str | None, int | None]:
    """Compute (expires_at_iso, days_remaining) for the admin tenant listing.

    Precedence:
      1. The 'platform' tenant is internal administration with no consumer
         plan lifecycle — always returns (None, None) regardless of
         row/activation values.
      2. If row['expires_at'] is set (canonical, written by the Stripe
         billing webhook into tenants.expires_at), use it. Activation
         expiry is ignored — see CLAUDE.md "tenants.expires_at is the
         canonical license window".
      3. Otherwise fall back to the activation code's expires_at.
      4. If both are null, returns (None, None).

    When the resolved value is a datetime, days_remaining is clamped to
    a non-negative integer. When it is a bare string (legacy/serialized
    data), days_remaining is None — we don't try to parse it here.
    """
    if (tenant_id or "").lower() == "platform":
        return None, None

    if "expires_at" in row and row["expires_at"] is not None:
        tenant_expires = row["expires_at"]
    else:
        tenant_expires = activation_expires

    if isinstance(tenant_expires, datetime):
        delta = tenant_expires - datetime.utcnow()
        return tenant_expires.isoformat(), max(delta.days, 0)
    if tenant_expires:
        return str(tenant_expires), None
    return None, None


def _compute_tenant_plan_window(
    tenant_id: str,
    row: dict,
    activation: dict | None,
) -> dict:
    """Shared plan + license window for one tenant.

    Used by both the PlatformAdmin tenant listing (list_tenants) and the
    tenant-scoped /api/tenant/plan endpoint so the two can never drift.
    Expiry precedence lives in _resolve_tenant_expires: tenants.expires_at
    (canonical, written by the Stripe billing webhook) wins; the latest
    activation code's expiry is the fallback.
    """
    activation = activation or {}
    expires_at_iso, days_remaining = _resolve_tenant_expires(
        tenant_id, row, activation.get("expires_at")
    )
    return {
        "plan": row.get("plan_type") or "basic",
        "plan_level": row.get("plan_level"),
        "status": row.get("status") or "active",
        "expires_at": expires_at_iso,
        "days_remaining": days_remaining,
    }


def _load_tenant_plan_row(conn, tenant_id: str) -> dict | None:
    """Load the plan-window columns for a single tenant (None if missing)."""
    cursor = conn.cursor()
    try:
        cursor.execute(
            """
            SELECT tenant_name, plan_type, plan_level, status, expires_at
            FROM tenants
            WHERE tenant_id = %s
            """,
            (tenant_id,),
        )
        row = cursor.fetchone()
        return dict(row) if isinstance(row, dict) else None
    finally:
        cursor.close()


@app.route("/api/admin/tenants", methods=["GET"])
@app.route("/tenants", methods=["GET"])  # For ingress prefix removal
@require_platform_admin
def list_tenants():
    """List all tenants with expiration info (admin use)"""
    if not POSTGRES_URL:
        return jsonify({"error": "Database not configured"}), 500

    try:
        conn = webhook_service.get_db_connection()
        if not conn:
            return jsonify({"error": "Database connection error"}), 500

        try:
            webhook_service._apply_admin_context(conn)
            cursor = conn.cursor()
            cursor.execute("""
                SELECT
                    t.tenant_id,
                    t.tenant_name,
                    COALESCE(t.metadata->>'primary_email', '') AS tenant_email,
                    t.plan_type,
                    t.status,
                    t.created_at,
                    t.updated_at,
                    t.expires_at,
                    t.deleted_at
                FROM tenants t
                ORDER BY t.created_at DESC NULLS LAST, t.tenant_id ASC
            """)
            tenants_rows = cursor.fetchall()
            cursor.close()

            tenants = []
            for row in tenants_rows:
                if not isinstance(row, dict):
                    logger.warning(f"Unexpected row format when listing tenants: {row}")
                    continue

                tenant_id = row.get("tenant_id")
                if not tenant_id:
                    continue

                activation = webhook_service.get_latest_activation_for_tenant(conn, tenant_id)
                activation_email = (
                    activation.get("email") if activation else row.get("tenant_email")
                )  # noqa: E501

                plan_window = _compute_tenant_plan_window(tenant_id, row, activation)

                tenants.append(
                    {
                        "id": tenant_id,
                        "tenant": tenant_id,
                        "tenant_id": tenant_id,
                        "email": activation_email,
                        "name": row.get("tenant_name"),
                        "plan": plan_window["plan"],
                        "status": plan_window["status"],
                        "created_at": row.get("created_at").isoformat()
                        if row.get("created_at")
                        else None,  # noqa: E501
                        "updated_at": row.get("updated_at").isoformat()
                        if row.get("updated_at")
                        else None,  # noqa: E501
                        "expires_at": plan_window["expires_at"],
                        "days_remaining": plan_window["days_remaining"],
                        "deleted_at": row.get("deleted_at").isoformat()
                        if row.get("deleted_at")
                        else None,  # noqa: E501
                        "max_users": activation.get("max_users") if activation else None,
                        "max_robots": activation.get("max_robots") if activation else None,
                        "max_sensors": activation.get("max_sensors") if activation else None,
                        "activation": activation,
                    }
                )

            return jsonify({"tenants": tenants}), 200
        finally:
            if conn:
                conn.close()
    except Exception as e:
        logger.error(f"Error listing tenants: {e}")
        return _internal_error(e, "list_tenants", user_message="Failed to list tenants")


@app.route("/api/tenant/plan", methods=["GET"])
@require_keycloak_auth
def get_tenant_plan():
    """Plan and license window for the JWT's own tenant (ADR 003 pattern).

    Read by the host dashboard's plan-expiry banner for regular users —
    /api/admin/tenants is PlatformAdmin-only. The tenant is taken from the
    JWT (g.tenant_id), never from client input, so a member can only ever
    see their own tenant's window. The 'platform' tenant returns null
    expiry fields (no consumer plan lifecycle). Suspended tenants are
    rejected by the gateway before this handler runs.
    """
    tenant_id = g.tenant_id
    if not tenant_id:
        return jsonify({"error": "Tenant context required"}), 403
    if not POSTGRES_URL:
        return jsonify({"error": "Database not configured"}), 500
    conn = webhook_service.get_db_connection()
    if not conn:
        return jsonify({"error": "Database connection error"}), 500
    try:
        webhook_service._apply_tenant_context(conn, tenant_id)
        row = _load_tenant_plan_row(conn, tenant_id)
        if row is None:
            return jsonify({"error": "Tenant not found"}), 404
        activation = webhook_service.get_latest_activation_for_tenant(conn, tenant_id)
        payload = {"tenant": tenant_id}
        payload.update(_compute_tenant_plan_window(tenant_id, row, activation))
        return jsonify(payload), 200
    except Exception as e:
        logger.error(f"Error loading tenant plan: {e}")
        return _internal_error(
            e, "get_tenant_plan", user_message="Failed to load tenant plan"
        )
    finally:
        if conn:
            conn.close()


@app.route("/api/admin/tenants", methods=["POST"])
@require_platform_admin
def create_tenant_directly():
    """Create a tenant directly without activation code (PlatformAdmin only).

    Creation order:
      1. Validate input.
      2. Normalize tenant_id (canonical).
      3. Reject duplicates (DB lookup).
      4. Provision tenant storage: Orion-LD MongoDB database + API key
         (runs first so a failure leaves nothing half-baked).
      5. Create Postgres tenant record + tier_quotas row.
      6. Create Keycloak owner user.
    A failure stops the flow and destroys nothing.
    """
    data = request.get_json(silent=True) or {}
    tenant_name_raw = (data.get("tenant_name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    plan = (data.get("plan") or "basic").lower()
    password = data.get("password")

    if not tenant_name_raw:
        return jsonify({"error": "tenant_name is required",
                        "error_code": "MISSING_TENANT_NAME"}), 400
    if not email:
        return jsonify({"error": "email is required",
                        "error_code": "MISSING_EMAIL"}), 400

    # --- 2. Normalize ----------------------------------------------------
    try:
        tenant_id = normalize_tenant_id(tenant_name_raw)
    except ValueError as e:
        return jsonify({"error": str(e),
                        "error_code": "INVALID_TENANT_NAME"}), 400

    # --- 3. Validate plan against canonical SSOT -------------------------
    from common.tier_quotas import PLAN_LEVELS, quotas_for_tier
    if plan not in PLAN_LEVELS:
        return jsonify({
            "error": f"Invalid plan: {plan}. Allowed: {sorted(PLAN_LEVELS)}",
            "error_code": "INVALID_PLAN",
        }), 400
    q = quotas_for_tier(plan)
    plan_info = {
        "plan": plan,
        "max_users": q["max_users"],
        "max_robots": q["max_robots"],
        "max_sensors": q["max_sensors"],
        "code": "ADMIN_CREATED",
    }

    # --- 3b. Duplicate check (nothing is provisioned without it) ---------
    dup_conn = webhook_service.get_db_connection()
    if not dup_conn:
        return jsonify({"error": "Database unavailable",
                        "error_code": "DB_UNAVAILABLE"}), 503
    try:
        cur = dup_conn.cursor()
        cur.execute("SELECT 1 FROM tenants WHERE tenant_id = %s", (tenant_id,))
        duplicate = cur.fetchone() is not None
        cur.close()
    except Exception as e:
        return _internal_error(
            e, "create_tenant_directly.duplicate_check", status=503,
            user_message="Database unavailable", error_code="DB_UNAVAILABLE",
        )
    finally:
        dup_conn.close()
    if duplicate:
        return jsonify({
            "error": f"Tenant {tenant_id!r} already exists",
            "error_code": "TENANT_EXISTS",
        }), 409

    try:
        in_use = (tenant_id in RESERVED_TENANT_IDS
                  or webhook_service._broker_has_data(tenant_id))
    except Exception as e:
        return _internal_error(
            e, "create_tenant_directly.in_use", status=503,
            user_message="Tenant storage unavailable", error_code="STORAGE_UNAVAILABLE",
        )
    if in_use:
        return jsonify({
            "error": f"Tenant {tenant_id!r} is reserved or still has data",
            "error_code": "TENANT_EXISTS",
        }), 409

    # --- 4. Tenant storage: Orion-LD Mongo database + API key -----------
    # The same provisioning step serves the activation-code and self-service
    # flows. A failure drops nothing: another request may own the database,
    # and an empty one left behind is reused by the next creation.
    logger.info(f"Creating tenant {tenant_id} directly by admin")
    provisioning = webhook_service.provision_tenant_core(tenant_id, plan_info)
    if not provisioning.orion_db:
        return _internal_error(
            RuntimeError("; ".join(provisioning.errors)), "create_tenant_directly.provision",
            user_message="Failed to provision tenant storage",
            error_code="PROVISION_FAILED",
        )
    api_key = provisioning.api_key
    if api_key is None:
        return _internal_error(
            RuntimeError("; ".join(provisioning.errors)), "create_tenant_directly.api_key",
            user_message="Failed to generate API key",
            error_code="API_KEY_FAILED",
        )

    # --- 5. Postgres tenant record --------------------------------------
    conn = webhook_service.get_db_connection()
    if not conn:
        return jsonify({"error": "Database unavailable",
                        "error_code": "DB_UNAVAILABLE"}), 503
    try:
        webhook_service.ensure_tenant_record(
            conn, email, plan,
            {"max_users": plan_info["max_users"],
             "max_robots": plan_info["max_robots"],
             "max_sensors": plan_info["max_sensors"]},
            tenant_id,  # tenant_name is the canonical id; humanize on read
            "admin",
            match="none",
        )
    except TenantExistsError:
        return jsonify({
            "error": f"Tenant {tenant_id!r} already exists",
            "error_code": "TENANT_EXISTS",
        }), 409
    except Exception as e:
        return _internal_error(
            e, "create_tenant_directly.db",
            user_message="Failed to persist tenant record",
            error_code="DB_PROVISION_FAILED",
        )
    finally:
        conn.close()

    # --- 6. Keycloak owner user (best-effort; logged as warning) --------
    user_result = webhook_service.create_keycloak_user(
        email, tenant_id, plan_info, password, is_owner=True
    )
    if not user_result.get("success"):
        logger.warning(
            f"Tenant {tenant_id} created but Keycloak user failed: "
            f"{user_result.get('error')}"
        )

    audit_log(
        action="admin.tenant.create",
        resource_type="tenant",
        resource_id=tenant_id,
        metadata={"plan": plan, "email": email,
                  "user_created": bool(user_result and user_result.get("success"))},
    )

    return jsonify({
        "success": True,
        "tenant_id": tenant_id,
        "tenant_name": tenant_id,
        "namespace": get_tenant_namespace(tenant_id),
        "api_key": api_key,
        "user_created": user_result.get("success") if user_result else False,
        "user_id": user_result.get("user_id") if user_result else None,
    }), 201


# === Purge System Configuration ===
PURGE_PHASES = [
    "precheck",
    "cut_access",
    "subscriptions",
    "ngsi_ld_data",
    "relational_data",
    "storage",
    "infrastructure",
    "close",
]
PURGE_SYSTEM_TIMEOUT = 30


def _purge_phase_precheck(tenant_id: str) -> dict:
    """Phase 0: Verify tenant exists, is suspended, caller is PlatformAdmin."""
    conn = webhook_service.get_db_connection()
    if not conn:
        return {"ok": False, "error": "Database connection failed"}
    try:
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        cursor.execute("SELECT tenant_id, deleted_at FROM tenants WHERE tenant_id = %s", (tenant_id,))
        row = cursor.fetchone()
        cursor.close()
        if not row:
            return {"ok": False, "error": "Tenant not found"}
        if not row.get('deleted_at'):
            return {"ok": False, "error": "Tenant must be suspended before hard purge. Use /suspend first."}
        return {"ok": True}
    finally:
        conn.close()


def _purge_phase_cut_access(tenant_id: str) -> dict:
    """Phase 1: Delete Keycloak users + group, force logout."""
    token = webhook_service.get_keycloak_token()
    if not token:
        return {"ok": False, "error": "Cannot get Keycloak token"}
    headers = {"Authorization": f"Bearer {token}"}
    keycloak_url = webhook_service._get_keycloak_base_url()
    users_url = f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/users"
    deleted_users = 0

    resp = requests.get(users_url, headers=headers, params={"max": 1000}, timeout=10)
    if resp.status_code == 200:
        for user in resp.json():
            user_tid = (user.get("attributes") or {}).get("tenant_id", [])
            if isinstance(user_tid, list) and tenant_id in user_tid:
                r = requests.delete(f"{users_url}/{user['id']}", headers=headers, timeout=10)
                if r.status_code in [200, 204]:
                    deleted_users += 1

    groups_url = f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/groups"
    resp = requests.get(groups_url, headers=headers, params={"search": tenant_id}, timeout=10)
    if resp.status_code == 200:
        for group in resp.json():
            if group.get("name") == tenant_id:
                requests.delete(f"{groups_url}/{group['id']}", headers=headers, timeout=10)

    return {"ok": True, "deleted_users": deleted_users}


def _purge_phase_subscriptions(tenant_id: str) -> dict:
    """Phase 2: Cancel Stripe subscription, deprovision n8n."""
    messages = []
    try:
        import stripe
        stripe.api_key = os.getenv("STRIPE_SECRET_KEY", "")
        if stripe.api_key:
            subs = stripe.Subscription.list(limit=10, metadata={"tenant_id": tenant_id})
            for sub in subs.auto_paging_iter():
                stripe.Subscription.cancel(sub.id)
                messages.append(f"Stripe sub {sub.id} cancelled")
    except Exception as e:
        messages.append(f"Stripe: {str(e)}")

    n8n_url = os.getenv("N8N_PROVISIONER_URL", "")
    if n8n_url:
        try:
            r = requests.delete(f"{n8n_url}/api/instances/{tenant_id}", timeout=PURGE_SYSTEM_TIMEOUT)
            messages.append(f"n8n: status={r.status_code}")
        except Exception as e:
            messages.append(f"n8n: {str(e)}")

    return {"ok": True, "messages": messages}


def _purge_phase_ngsi_ld(tenant_id: str) -> dict:
    """Phase 3: Delete all Orion-LD entities using SyncOrionClient (NGSI-LD compliant),
    then subscriptions, then verify count=0 before optionally dropping MongoDB."""
    from nkz_platform_sdk import SyncOrionClient

    client = SyncOrionClient(
        tenant_id=tenant_id,
        timeout=float(PURGE_SYSTEM_TIMEOUT),
    )
    deleted_entities = 0
    deleted_subs = 0

    # Dynamic type discovery
    try:
        types = client.query_types()
    except Exception as e:
        logger.warning(f"Purge: failed to list types for {tenant_id}: {e}")
        types = []

    for etype in types:
        try:
            entities = client.query_entities(type=etype, limit=1000)
        except Exception as e:
            logger.warning(f"Purge: failed to list entities of type {etype}: {e}")
            continue
        for entity in entities:
            eid = entity.get("id", "")
            if eid:
                try:
                    client.delete_entity(eid)
                    deleted_entities += 1
                except Exception as e:
                    logger.warning(f"Purge: failed to delete entity {eid}: {e}")

    # Delete subscriptions
    try:
        subs = client.query_subscriptions()
    except Exception as e:
        logger.warning(f"Purge: failed to list subscriptions: {e}")
        subs = []
    for sub in subs:
        sid = sub.get("id", "")
        if sid:
            try:
                client.delete_subscription(sid)
                deleted_subs += 1
            except Exception as e:
                logger.warning(f"Purge: failed to delete subscription {sid}: {e}")

    # Verify count = 0 before MongoDB drop
    remaining = -1
    try:
        remaining_entities = client.query_entities(limit=1)
        remaining = len(remaining_entities)
    except Exception as e:
        logger.warning(f"Purge: failed to verify entity count for {tenant_id}: {e}")
        remaining = -1

    mongo_dropped = False
    if remaining == 0:
        try:
            mongo_uri = os.getenv("ORION_MONGO_URI", "mongodb://mongodb-service:27017")
            from pymongo import MongoClient
            mongo = MongoClient(mongo_uri, serverSelectionTimeoutMS=10000)
            db_name = f"orion-{normalize_tenant_id(tenant_id)}"
            if db_name in mongo.list_database_names():
                mongo.drop_database(db_name)
                mongo_dropped = True
                logger.info(f"Purge: dropped MongoDB database {db_name} for {tenant_id}")
        except Exception as e:
            logger.warning(f"Purge: MongoDB drop failed for {tenant_id}: {e}")
    elif remaining > 0:
        logger.error(
            f"Purge: SKIPPED MongoDB drop for {tenant_id} — "
            f"{remaining} entities still present in Orion-LD"
        )

    client.close()
    return {
        "ok": True,
        "deleted_entities": deleted_entities,
        "deleted_subscriptions": deleted_subs,
        "remaining_entities": remaining,
        "mongo_dropped": mongo_dropped,
    }


def _purge_phase_relational(tenant_id: str) -> dict:
    """Phase 4: DELETE from ALL PostgreSQL tables with tenant_id column (dynamic discovery) + tenant record."""
    conn = webhook_service.get_db_connection()
    if not conn:
        return {"ok": False, "error": "Database connection failed"}
    tables_cleaned = 0
    try:
        cursor = conn.cursor()
        webhook_service._apply_admin_context(conn)

        # Dynamic discovery of all tables with a tenant_id column — fixes old hardcoded 6-table approach
        cursor.execute("""
            SELECT table_schema, table_name
            FROM information_schema.columns
            WHERE column_name = 'tenant_id' AND table_schema = 'public'
            ORDER BY table_name
        """)
        for schema, table in cursor.fetchall():
            try:
                cursor.execute(
                    sql.SQL("DELETE FROM {}.{} WHERE tenant_id = %s").format(
                        sql.Identifier(schema), sql.Identifier(table)
                    ),
                    (tenant_id,),
                )
                tables_cleaned += 1
            except Exception as e:
                logger.warning(f"SQL purge failed for table {schema}.{table}: {e}")

        cursor.execute("DELETE FROM tenants WHERE tenant_id = %s", (tenant_id,))
        conn.commit()
        cursor.close()
    finally:
        conn.close()

    return {"ok": True, "tables_cleaned": tables_cleaned}


def _purge_phase_storage(tenant_id: str) -> dict:
    """Phase 5: MinIO buckets and Neo4j subgraph."""
    messages = []
    # MinIO
    try:
        from minio import Minio
        minio_client = Minio(
            os.getenv("MINIO_ENDPOINT", "minio-service:9000"),
            access_key=os.getenv("MINIO_ACCESS_KEY", ""),
            secret_key=os.getenv("MINIO_SECRET_KEY", ""),
            secure=False,
        )
        buckets = minio_client.list_buckets()
        for bucket in buckets:
            if tenant_id in bucket.name:
                objects = minio_client.list_objects(bucket.name, recursive=True)
                for obj in objects:
                    minio_client.remove_object(bucket.name, obj.object_name)
                minio_client.remove_bucket(bucket.name)
                messages.append(f"MinIO bucket {bucket.name} removed")
    except Exception as e:
        messages.append(f"MinIO: {str(e)}")

    # Neo4j
    neo4j_url = os.getenv("NEO4J_URL", "")
    if neo4j_url:
        try:
            requests.delete(
                f"{neo4j_url}/db/neo4j/tx/commit",
                json={"statements": [{"statement": f"MATCH (n) WHERE n.tenant_id = '{tenant_id}' DETACH DELETE n"}]},
                auth=(os.getenv("NEO4J_USER", ""), os.getenv("NEO4J_PASSWORD", "")),
                timeout=PURGE_SYSTEM_TIMEOUT,
            )
            messages.append("Neo4j subgraph deleted")
        except Exception as e:
            messages.append(f"Neo4j: {str(e)}")

    return {"ok": True, "messages": messages}


def _purge_phase_infrastructure(tenant_id: str) -> dict:
    """Phase 6: IoT, DataHub, Odoo, VPN, K8s namespace cascading delete."""
    namespace = get_tenant_namespace(tenant_id)
    messages = []

    # Helper to clean tenant-scoped tables
    def _clean_tables(table_names):
        conn = webhook_service.get_db_connection()
        if conn:
            try:
                cursor = conn.cursor()
                webhook_service._apply_admin_context(conn)
                for t in table_names:
                    try:
                        cursor.execute(f'DELETE FROM "{t}" WHERE tenant_id = %s', (tenant_id,))
                    except Exception as e:
                        logger.warning(f"Odoo deactivation failed: {e}")
                conn.commit()
                cursor.close()
            finally:
                conn.close()

    _clean_tables(["api_keys", "provisioned_devices", "sensor_profiles"])
    messages.append("IoT: API keys and devices revoked")

    _clean_tables(["external_api_credentials", "oauth_access_tokens", "webhook_entity"])
    messages.append("DataHub: PAT tokens and connections removed")

    _clean_tables(["odoo_entity_mappings", "odoo_sync_status", "odoo_tenant_info"])
    messages.append("Odoo: mappings and sync state removed")

    # VPN (Headscale)
    headscale_url = os.getenv("HEADSCALE_URL", "")
    headscale_key = os.getenv("HEADSCALE_API_KEY", "")
    if headscale_url and headscale_key:
        try:
            headers = {"Authorization": f"Bearer {headscale_key}"}
            r = requests.get(f"{headscale_url}/api/v1/node", headers=headers, timeout=10)
            if r.status_code == 200:
                for node in r.json().get("nodes", []):
                    if node.get("givenName", "").startswith(tenant_id):
                        requests.delete(f"{headscale_url}/api/v1/node/{node['id']}", headers=headers, timeout=10)
            messages.append("VPN: nodes removed")
        except Exception as e:
            messages.append(f"Headscale: {str(e)}")

    # K8s namespace (cascading)
    try:
        from kubernetes import client, config
        try:
            config.load_incluster_config()
        except Exception:
            config.load_kube_config()
        v1 = client.CoreV1Api()
        v1.delete_namespace(name=namespace, body=client.V1DeleteOptions())
        messages.append(f"K8s namespace {namespace} deleted")
    except Exception as e:
        if "NotFound" in str(e) or "not found" in str(e):
            messages.append(f"K8s namespace {namespace} already gone")
        else:
            messages.append(f"K8s: {str(e)}")

    return {"ok": True, "messages": messages}


def _purge_phase_close(tenant_id: str) -> dict:
    """Phase 7: Final audit log and email confirmation to the admin."""
    audit_log(
        action='admin.tenant.purge',
        resource_type='tenant',
        resource_id=tenant_id,
        metadata={'timestamp': datetime.utcnow().isoformat()},
    )

    # Attempt to send email confirmation to the admin
    try:
        current_user = g.get('current_user', {})
        admin_email = current_user.get('email', '') if isinstance(current_user, dict) else ''
        if admin_email:
            resp = _email_post(
                "/send/notification",
                {
                    "email": admin_email,
                    "farmer_name": current_user.get('preferred_username') or admin_email.split("@")[0],
                    "notification_type": f"Tenant {tenant_id} purged",
                    "message": f"Hard purge of tenant '{tenant_id}' completed at {datetime.utcnow().isoformat()}Z. All data has been permanently deleted.",
                },
                timeout=10,
            )
            if resp.status_code != 200:
                logger.warning(f"Purge confirmation email for {tenant_id} failed: {resp.status_code}")
    except Exception as e:
        logger.debug(f"Non-critical infra operation failed for {tenant_id}: {e}")

    return {"ok": True}


@app.route("/api/admin/tenants/<tenant_id>/purge", methods=["DELETE"])
@require_platform_admin
def admin_hard_purge_tenant(tenant_id: str):
    """Disabled: answers 409 and runs nothing."""
    logger.warning(f"Tenant purge requested for {tenant_id!r}: disabled")
    return jsonify({
        "error": "TENANT_PURGE_DISABLED",
        "message": "Tenant purge is disabled.",
    }), 409


# =============================================================================
# Internal Inventory Endpoints
# =============================================================================


@app.route("/internal/inventory/keycloak/<tenant_id>", methods=["GET"])
def internal_inventory_keycloak(tenant_id: str):
    """Internal: count Keycloak users and check group for a tenant."""
    token = webhook_service.get_keycloak_token()
    if not token:
        return jsonify({"status": "error", "error": "Cannot get Keycloak token"}), 500

    keycloak_url = webhook_service._get_keycloak_base_url()
    headers = {"Authorization": f"Bearer {token}"}
    users_url = f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/users"

    user_count = 0
    resp = requests.get(users_url, headers=headers, params={"max": 1000}, timeout=10)
    if resp.status_code == 200:
        for user in resp.json():
            user_tid = (user.get("attributes") or {}).get("tenant_id", [])
            if isinstance(user_tid, list) and tenant_id in user_tid:
                user_count += 1

    group_exists = False
    groups_url = f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/groups"
    resp = requests.get(groups_url, headers=headers, params={"search": tenant_id}, timeout=10)
    if resp.status_code == 200:
        group_exists = any(g.get("name") == tenant_id for g in resp.json())

    return jsonify({
        "status": "found" if user_count > 0 or group_exists else "not_found",
        "summary": {"users": user_count, "group": tenant_id if group_exists else None},
    })


@app.route("/internal/inventory/kubernetes/<tenant_id>", methods=["GET"])
def internal_inventory_kubernetes(tenant_id: str):
    """Internal: check K8s namespace and count resources."""
    namespace = get_tenant_namespace(tenant_id)
    try:
        from kubernetes import client, config
        try:
            config.load_incluster_config()
        except Exception:
            config.load_kube_config()
        v1 = client.CoreV1Api()
        apps_v1 = client.AppsV1Api()

        v1.read_namespace(name=namespace)
        deployments = apps_v1.list_namespaced_deployment(namespace=namespace).items
        statefulsets = apps_v1.list_namespaced_stateful_set(namespace=namespace).items

        return jsonify({
            "status": "found",
            "summary": {
                "namespace": namespace,
                "deployments": len(deployments),
                "statefulsets": len(statefulsets),
            },
        })
    except Exception as e:
        if "NotFound" in str(e) or "not found" in str(e):
            return jsonify({"status": "not_found", "summary": {}})
        return _internal_error(e, "admin_tenant_resources")


def _tenant_plan_info(tenant_id: str) -> dict[str, Any]:
    """Build the plan_info dict create_keycloak_user expects, from the
    tenant's DB record. These become informational Keycloak attributes
    only — enforcement always reads the tenants table."""
    fallback = {
        "plan": "basic",
        "max_users": None,
        "max_robots": None,
        "max_sensors": None,
        "code": "ADMIN_CREATED",
    }
    conn = webhook_service.get_db_connection()
    if not conn:
        return fallback
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT plan_type, max_users, max_robots, max_sensors "
            "FROM tenants WHERE tenant_id = %s",
            (tenant_id,),
        )
        row = cur.fetchone()
        cur.close()
        if not row:
            return fallback
        return {
            "plan": row.get("plan_type") or "basic",
            "max_users": row.get("max_users"),
            "max_robots": row.get("max_robots"),
            "max_sensors": row.get("max_sensors"),
            "code": "ADMIN_CREATED",
        }
    except Exception as exc:
        logger.warning(f"Failed to read plan info for tenant {tenant_id}: {exc}")
        return fallback
    finally:
        conn.close()


@app.route("/api/admin/tenants/<tenant_id>/users", methods=["POST"])
@require_platform_admin
def assign_user_to_tenant(tenant_id: str):
    """Assign an existing user to a tenant, or create + assign when a
    password is supplied (PlatformAdmin only)."""
    try:
        data = request.get_json() or {}
        user_email = (data.get("email") or "").strip().lower()
        password = data.get("password")
        first_name = (data.get("firstName") or data.get("first_name") or "").strip()
        last_name = (data.get("lastName") or data.get("last_name") or "").strip()

        # The create modal sends `roles` (list); the assign modal sends a
        # single `role`. Accept both, defaulting to Farmer.
        roles = data.get("roles")
        if isinstance(roles, list) and roles:
            requested_roles = [str(r) for r in roles]
        else:
            requested_roles = [data.get("role") or "Farmer"]

        if not user_email:
            return jsonify({"error": "email is required"}), 400

        # Find user in Keycloak
        keycloak_user = webhook_service.find_keycloak_user_by_email(user_email)

        if not keycloak_user or not keycloak_user.get("success"):
            # The user does not exist yet. Only the create flow supplies a
            # password; the assign-only flow cannot invent credentials.
            if not password:
                return jsonify({"error": "User not found in Keycloak"}), 404

            result = webhook_service.create_keycloak_user(
                user_email,
                tenant_id,
                _tenant_plan_info(tenant_id),
                password,
                is_owner=False,
                first_name=first_name,
                last_name=last_name,
            )
            if not result.get("success"):
                return _internal_error(
                    RuntimeError(result.get("error")),
                    "assign_user_to_tenant.create",
                    status=502,
                    user_message="Failed to create user",
                    error_code="IDENTITY_FAILED",
                )
            user_id = result.get("user_id")
        else:
            user_id = keycloak_user.get("user_id")

        # Get Keycloak token
        token = webhook_service.get_keycloak_token()
        if not token:
            return jsonify({"error": "Failed to get admin token"}), 500

        keycloak_url = webhook_service._get_keycloak_base_url()
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

        # Ensure tenant group exists
        tenant_group_id = webhook_service._ensure_tenant_group(headers, tenant_id)
        if not tenant_group_id:
            return jsonify({"error": "Failed to create tenant group"}), 500

        # Add user to group
        webhook_service._add_user_to_group(headers, user_id, tenant_group_id, user_email, tenant_id)

        # Assign requested role(s)
        for role in requested_roles:
            webhook_service._assign_role_to_user(headers, user_id, role)

        # Update user attributes with tenant_id.
        # Keycloak 26 PUT /users/{id} validates the whole UserRepresentation
        # against the realm User Profile — if we send only {"attributes": ...}
        # it rejects with 400 error-user-attribute-required (email missing).
        # Fix: GET the user, merge tenant_id into existing attributes, PUT the
        # full object back. ALSO check the status code — the previous
        # fire-and-forget swallowed the 400 silently and the UI reported
        # success while the attribute stayed stale.
        update_url = f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/users/{user_id}"
        get_resp = requests.get(update_url, headers=headers, timeout=10)
        if get_resp.status_code != 200:
            logger.error(
                f"Failed to GET user {user_id} from Keycloak: "
                f"{get_resp.status_code} {get_resp.text[:200]}"
            )
            return jsonify({"error": "Failed to read user from Keycloak",
                            "kc_status": get_resp.status_code}), 502
        user_obj = get_resp.json()
        attrs = dict(user_obj.get("attributes") or {})
        previous = (attrs.get("tenant_id") or [""])[0]
        attrs["tenant_id"] = [tenant_id]
        user_obj["attributes"] = attrs
        reopened = previous != tenant_id and _closed_by_suspension(previous, user_id)
        if reopened:
            user_obj["enabled"] = True
        put_resp = requests.put(update_url, json=user_obj, headers=headers, timeout=10)
        if put_resp.status_code not in (200, 204):
            return _internal_error(
                RuntimeError(
                    f"Failed to PUT tenant_id attribute on user {user_id}: "
                    f"{put_resp.status_code} {put_resp.text[:200]}"
                ),
                "assign_user_to_tenant.update",
                status=502,
                user_message="Failed to update user tenant_id attribute",
                error_code="IDENTITY_UPDATE_FAILED",
                extra={"kc_status": put_resp.status_code},
            )
        if reopened:
            _forget_suspended_account(previous, user_id)

        return jsonify(
            {
                "success": True,
                "message": f"User {user_email} assigned to tenant {tenant_id}",
                "user_id": user_id,
                "tenant_id": tenant_id,
            }
        ), 200

    except Exception as e:
        logger.error(f"Error assigning user to tenant: {e}")
        return _internal_error(e, "assign_user_to_tenant", user_message="Failed to assign user")


class _SuspensionBusy(Exception):
    """Another suspend or restore of the tenant is still running."""


@contextmanager
def _suspension_lock(tenant_id: str):
    """One suspend or restore per tenant at a time, held to the last account.

    A session lock: it goes away with the connection if the worker dies.
    """
    conn = webhook_service.get_db_connection()
    if not conn:
        raise RuntimeError("database unavailable")
    try:
        conn.autocommit = True
        cursor = conn.cursor()
        cursor.execute(
            "SELECT pg_try_advisory_lock(hashtext(%s)) AS locked", (f"suspension:{tenant_id}",)
        )
        if not cursor.fetchone()["locked"]:
            raise _SuspensionBusy(tenant_id)
        yield
    finally:
        conn.close()


def _closed_by_suspension(tenant_id: str, user_id: str) -> bool:
    """Whether the suspension of `tenant_id` is what closed this login, so
    moving the user to another tenant has to open it."""
    return bool(tenant_id) and user_id in _load_suspended_accounts(tenant_id)


def _forget_suspended_account(tenant_id: str, user_id: str) -> None:
    """Take a user who has moved off the list. Called once the move is saved;
    a leftover is harmless: restoring skips who is in another tenant."""
    try:
        ids = [i for i in _load_suspended_accounts(tenant_id) if i != user_id]
        _save_suspended_accounts(tenant_id, ids)
    except Exception as e:
        logger.error(f"Account list not updated for {tenant_id} user {user_id}: {e}")


def _load_suspended_accounts(tenant_id: str) -> list[str]:
    """Keycloak ids disabled by the suspension and not yet enabled again."""
    conn = webhook_service.get_db_connection()
    if not conn:
        raise RuntimeError("database unavailable")
    try:
        webhook_service._apply_admin_context(conn)
        cursor = conn.cursor()
        cursor.execute(
            "SELECT metadata->'suspended_accounts' AS ids FROM tenants WHERE tenant_id = %s",
            (tenant_id,),
        )
        row = cursor.fetchone()
        cursor.close()
        return list((row or {}).get("ids") or [])
    finally:
        conn.close()


def _save_suspended_accounts(tenant_id: str, ids: list[str]) -> None:
    conn = webhook_service.get_db_connection()
    if not conn:
        raise RuntimeError("database unavailable")
    try:
        webhook_service._apply_admin_context(conn)
        cursor = conn.cursor()
        if ids:
            cursor.execute(
                """
                UPDATE tenants SET metadata = COALESCE(metadata, '{}'::jsonb)
                    || jsonb_build_object('suspended_accounts', %s::jsonb)
                WHERE tenant_id = %s
                """,
                (json.dumps(ids), tenant_id),
            )
        else:
            cursor.execute(
                "UPDATE tenants SET metadata = metadata - 'suspended_accounts'"
                " WHERE tenant_id = %s",
                (tenant_id,),
            )
        conn.commit()
        cursor.close()
    finally:
        conn.close()


def _keycloak_pages(url: str, headers: dict[str, str], params: dict | None = None):
    first, size = 0, 100
    while True:
        response = requests.get(
            url, headers=headers, params={**(params or {}), "first": first, "max": size}, timeout=10
        )
        response.raise_for_status()
        page = response.json()
        yield from page
        if len(page) < size:
            return
        first += size


SUSPENSION_BUDGET_S = 150  # the worker is killed at 300 s


def _is_platform_admin(realm: str, headers: dict[str, str], user_id: str) -> bool:
    """Effective roles: direct, composite or through a group."""
    response = requests.get(
        f"{realm}/users/{user_id}/role-mappings/realm/composite", headers=headers, timeout=10
    )
    response.raise_for_status()
    return any(role.get("name") == "PlatformAdmin" for role in response.json())


def _set_tenant_accounts(tenant_id: str, enabled: bool, caller_id: str | None = None) -> str:
    """Disable the tenant's logins (suspend) or enable those it disabled
    (restore). "ok" or "failed"; never raises. Runs under _suspension_lock.

    The gateway refuses a suspended tenant, but not every entry goes through
    it. Who will be disabled is saved before anybody is, and leaves the list
    only when enabled again, so restoring opens exactly those and never an
    account its admin had closed. Platform admins and the caller are left
    alone. What fails stays listed: suspending and restoring again retries it.
    """
    realm = f"{webhook_service._get_keycloak_base_url()}/admin/realms/{KEYCLOAK_REALM}"
    started = time.monotonic()
    token = {"at": 0.0, "headers": {}}

    def headers() -> dict[str, str]:
        # The admin token is short-lived; a long list outlives it.
        if not token["headers"] or time.monotonic() - token["at"] > 30:
            value = webhook_service.get_keycloak_token()
            if not value:
                raise RuntimeError("no Keycloak admin token")
            token.update(at=time.monotonic(), headers={"Authorization": f"Bearer {value}"})
        return token["headers"]

    try:
        pending = _load_suspended_accounts(tenant_id)
        targets = list(pending)
        if not enabled:
            targets = [
                u["id"]
                for u in _keycloak_pages(
                    f"{realm}/users", headers(), {"q": f"tenant_id:{tenant_id}"}
                )
                if tenant_id in ((u.get("attributes") or {}).get("tenant_id") or [])
                and u.get("enabled")
                and u["id"] != caller_id
                and not _is_platform_admin(realm, headers(), u["id"])
            ]
            pending = pending + [i for i in targets if i not in pending]
            _save_suspended_accounts(tenant_id, pending)
    except Exception as e:
        logger.error(f"Account change failed for {tenant_id} (enabled={enabled}): {e}")
        return "failed"

    failed = False
    for user_id in targets:
        if time.monotonic() - started > SUSPENSION_BUDGET_S:
            logger.error(f"Account change for {tenant_id} ran out of time")
            return "failed"
        try:
            response = requests.get(f"{realm}/users/{user_id}", headers=headers(), timeout=10)
            if response.status_code != 404:
                response.raise_for_status()
                account = response.json()
                if tenant_id in ((account.get("attributes") or {}).get("tenant_id") or []):
                    account["enabled"] = enabled
                    requests.put(
                        f"{realm}/users/{user_id}", headers=headers(), json=account, timeout=10
                    ).raise_for_status()
                    if not enabled:
                        requests.post(
                            f"{realm}/users/{user_id}/logout", headers=headers(), timeout=10
                        )
            if enabled:
                pending.remove(user_id)
                _save_suspended_accounts(tenant_id, pending)
        except Exception as e:
            logger.error(f"Account change failed for {tenant_id} user {user_id}: {e}")
            failed = True
    return "failed" if failed else "ok"


def _set_tenant_ingestion(tenant_id: str, enabled: bool) -> str:
    """Open or close the tenant's MQTT accounts. "ok" or "failed"; never raises:
    the suspension itself does not depend on the broker."""
    url = os.getenv("ENTITY_MANAGER_URL", "http://entity-manager-service:5000")
    try:
        response = requests.post(
            f"{url}/api/internal/tenants/{tenant_id}/ingestion",
            json={"enabled": enabled},
            headers=internal_service_headers("tenant-webhook ingestion"),
            timeout=100,
        )
        if response.status_code == 200:
            return "ok"
        logger.error(
            f"Ingestion change failed for {tenant_id} (enabled={enabled}): "
            f"HTTP {response.status_code}"
        )
    except Exception as e:
        logger.error(f"Ingestion change failed for {tenant_id} (enabled={enabled}): {e}")
    return "failed"


@app.route("/api/admin/tenants/<tenant_id>/suspend", methods=["POST"])
@require_platform_admin
def suspend_tenant(tenant_id: str):
    """Soft-delete: suspend the tenant, close its logins and MQTT accounts."""
    try:
        with _suspension_lock(tenant_id):
            return _suspend_tenant(tenant_id)
    except _SuspensionBusy:
        return jsonify({'error': 'A suspension change is still running. Try again shortly.',
                        'error_code': 'SUSPENSION_BUSY'}), 409
    except Exception as e:
        return _internal_error(e, "suspend_tenant", user_message="Failed to suspend tenant")


def _suspend_tenant(tenant_id: str):
    """Soft-delete: mark tenant as suspended, force logout all users."""
    if tenant_id == 'platform':
        return jsonify({'error': 'The platform tenant cannot be suspended.'}), 400

    try:
        data = request.get_json(silent=True) or {}
        deleted_by = data.get('deleted_by') or g.get('current_user', {}).get('preferred_username', 'unknown')
        deletion_notes = data.get('deletion_notes', '')

        conn = webhook_service.get_db_connection()
        if not conn:
            return jsonify({'error': 'Database connection failed'}), 500

        try:
            webhook_service._apply_admin_context(conn)
            cursor = conn.cursor()

            cursor.execute("SELECT tenant_id, deleted_at FROM tenants WHERE tenant_id = %s", (tenant_id,))
            tenant = cursor.fetchone()
            if not tenant:
                return jsonify({'error': 'Tenant not found'}), 404
            if tenant.get('deleted_at'):
                return jsonify({'error': 'Tenant is already suspended'}), 409

            # Prevent PlatformAdmin from suspending their own tenant
            if getattr(g, 'tenant_id', None) == tenant_id:
                return jsonify({
                    'error': 'Cannot suspend your own tenant. Reassign yourself to another tenant first.'
                }), 403

            cursor.execute(
                """UPDATE tenants SET deleted_at = NOW(), deleted_by = %s,
                   deletion_notes = %s, updated_at = NOW()
                   WHERE tenant_id = %s""",
                (deleted_by, deletion_notes, tenant_id)
            )
            conn.commit()
            cursor.close()
        finally:
            conn.close()

        # Invalidate api-gateway suspension cache
        try:
            gateway_url = os.getenv("API_GATEWAY_URL", "http://api-gateway-service:5000")
            requests.post(
                f"{gateway_url}/internal/cache/invalidate",
                json={"key": f"suspended:{tenant_id}"},
                headers=internal_service_headers("tenant-webhook suspension cache"),
                timeout=5,
            )
        except Exception as e:
            logger.warning(f"Redis cache clear failed for suspension key {tenant_id}: {e}")

        audit_log(
            action='admin.tenant.suspend',
            resource_type='tenant',
            resource_id=tenant_id,
            metadata={'deleted_by': deleted_by, 'notes': deletion_notes},
        )

        ingestion = _set_tenant_ingestion(tenant_id, False)
        accounts = _set_tenant_accounts(tenant_id, False, g.get('current_user', {}).get('sub'))

        return jsonify({
            'success': True,
            'message': f'Tenant {tenant_id} suspended. Users cannot log in.',
            'accounts': accounts,
            'ingestion': ingestion,
        }), 200

    except Exception as e:
        logger.error(f"Error suspending tenant {tenant_id}: {e}")
        return _internal_error(e, "suspend_tenant", user_message="Failed to suspend tenant")


@app.route("/api/admin/tenants/<tenant_id>/restore", methods=["POST"])
@require_platform_admin
def restore_tenant(tenant_id: str):
    """Reverse a suspension."""
    try:
        with _suspension_lock(tenant_id):
            return _restore_tenant(tenant_id)
    except _SuspensionBusy:
        return jsonify({'error': 'A suspension change is still running. Try again shortly.',
                        'error_code': 'SUSPENSION_BUSY'}), 409
    except Exception as e:
        return _internal_error(e, "restore_tenant", user_message="Failed to restore tenant")


def _restore_tenant(tenant_id: str):
    """Reverse soft-delete: reactivate a suspended tenant."""
    try:
        conn = webhook_service.get_db_connection()
        if not conn:
            return jsonify({'error': 'Database connection failed'}), 500

        try:
            webhook_service._apply_admin_context(conn)
            cursor = conn.cursor()

            cursor.execute("SELECT tenant_id, deleted_at FROM tenants WHERE tenant_id = %s", (tenant_id,))
            tenant = cursor.fetchone()
            if not tenant:
                return jsonify({'error': 'Tenant not found'}), 404
            if not tenant.get('deleted_at'):
                return jsonify({'error': 'Tenant is not suspended'}), 409

            cursor.execute(
                """UPDATE tenants SET deleted_at = NULL, deleted_by = NULL,
                   purge_scheduled = NULL, deletion_notes = NULL, updated_at = NOW()
                   WHERE tenant_id = %s""",
                (tenant_id,)
            )
            conn.commit()
            cursor.close()
        finally:
            conn.close()

        # Invalidate api-gateway suspension cache
        try:
            gateway_url = os.getenv("API_GATEWAY_URL", "http://api-gateway-service:5000")
            requests.post(
                f"{gateway_url}/internal/cache/invalidate",
                json={"key": f"suspended:{tenant_id}"},
                headers=internal_service_headers("tenant-webhook unsuspension cache"),
                timeout=5,
            )
        except Exception as e:
            logger.warning(f"Redis cache clear failed for unsuspension key {tenant_id}: {e}")

        audit_log(
            action='admin.tenant.restore',
            resource_type='tenant',
            resource_id=tenant_id,
        )

        ingestion = _set_tenant_ingestion(tenant_id, True)
        accounts = _set_tenant_accounts(tenant_id, True)

        return jsonify({
            'success': True,
            'message': f'Tenant {tenant_id} restored. Users can log in again.',
            'accounts': accounts,
            'ingestion': ingestion,
        }), 200

    except Exception as e:
        logger.error(f"Error restoring tenant {tenant_id}: {e}")
        return _internal_error(e, "suspend_tenant", user_message="Failed to suspend tenant")


def _tenant_attr(attributes, key):
    """Read first string value from Keycloak user attribute (list or str)."""
    if not attributes:
        return None
    raw = attributes.get(key)
    if isinstance(raw, list) and len(raw) > 0:
        return raw[0]
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    return None


# Cache for realm roles (short TTL since roles rarely change)
_realm_roles_cache: dict = {}
_realm_roles_cache_ts: float = 0.0
_REALM_ROLES_TTL = 120  # seconds


def _fetch_all_realm_roles(headers: dict, keycloak_url: str) -> dict:
    """Fetch ALL realm roles from Keycloak in ONE call.

    Returns {role_name: role_repr} dict. Cached for _REALM_ROLES_TTL seconds.
    """
    global _realm_roles_cache, _realm_roles_cache_ts
    now = time.time()
    if _realm_roles_cache and (now - _realm_roles_cache_ts) < _REALM_ROLES_TTL:
        return _realm_roles_cache

    roles_url = f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/roles"
    resp = requests.get(roles_url, headers=headers, timeout=10)
    if resp.status_code != 200:
        logger.warning(f"Failed to fetch realm roles: {resp.status_code}")
        return {}
    roles_list = resp.json()
    result = {r["name"]: r for r in roles_list if isinstance(r, dict) and "name" in r}
    _realm_roles_cache = result
    _realm_roles_cache_ts = now
    return result


def _get_user_effective_roles(
    headers: dict, keycloak_url: str, user_id: str, _all_roles: dict = None
) -> list:
    """Get user's composite roles in ONE call.

    Uses Keycloak composite role-mappings endpoint for resolved roles.
    Falls back to direct role-mappings on failure.
    """
    try:
        composite_url = (
            f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}"
            f"/users/{user_id}/role-mappings/realm/composite"
        )
        resp = requests.get(composite_url, headers=headers, timeout=5)
        if resp.status_code == 200:
            mappings = resp.json()
            if isinstance(mappings, list):
                return [r.get("name") for r in mappings if r.get("name")]
        # Fallback: direct role-mappings endpoint
        direct_url = (
            f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}"
            f"/users/{user_id}/role-mappings/realm"
        )
        resp2 = requests.get(direct_url, headers=headers, timeout=5)
        if resp2.status_code == 200:
            data = resp2.json()
            if isinstance(data, list):
                return [r.get("name") for r in data if r.get("name")]
            elif isinstance(data, dict):
                return [r.get("name") for r in data.get("mappings", [])]
    except Exception as e:
        logger.warning(f"Failed to get roles for user {user_id}: {e}")
    return []


@app.route("/api/admin/users", methods=["GET"])
@require_platform_admin
def list_all_users():  # noqa: C901
    """List users from Keycloak with pagination (PlatformAdmin only).

    Query: first (offset, default 0), max (page size, default 100, cap 200),
    search (optional Keycloak user search string),
    tenant_id (optional, server-side filter via Keycloak attribute search).
    """
    try:
        token = webhook_service.get_keycloak_token()
        if not token:
            return jsonify({"error": "Failed to get admin token"}), 500

        keycloak_url = webhook_service._get_keycloak_base_url()
        headers = {"Authorization": f"Bearer {token}"}

        users_url = f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/users"

        first = request.args.get("first", default=0, type=int)
        max_users = request.args.get("max", default=100, type=int)
        search = (request.args.get("search") or "").strip()
        filter_tenant = (request.args.get("tenant_id") or "").strip()
        if first < 0:
            first = 0
        max_users = min(max(max_users, 1), 200)

        params = {"first": first, "max": max_users}
        if search:
            params["search"] = search
        # Server-side tenant filter via Keycloak attribute search
        if filter_tenant:
            params["q"] = f"tenant_id:{filter_tenant}"

        response = requests.get(users_url, headers=headers, params=params, timeout=30)

        if response.status_code != 200:
            logger.error(
                f"Failed to get users from Keycloak: {response.status_code} - {response.text}"
            )  # noqa: E501
            return jsonify(
                {"error": f"Failed to get users from Keycloak: {response.status_code}"}
            ), 500  # noqa: E501

        all_users = response.json()
        if not isinstance(all_users, list):
            all_users = []

        # Pre-fetch all realm roles ONCE to avoid per-user calls
        _all_roles = _fetch_all_realm_roles(headers, keycloak_url)

        users = []

        # Process users — single call per user for composite roles (was N+2)
        for user in all_users:
            try:
                attributes = user.get("attributes", {}) or {}
                tenant_id = _tenant_attr(attributes, "tenant_id")
                if not tenant_id:
                    tenant_id = _tenant_attr(attributes, "tenant")

                # Get composite roles in ONE call (was: groups + roles = 2 calls)
                roles = _get_user_effective_roles(
                    headers, keycloak_url, user["id"], _all_roles
                )
                # Groups omitted — roles are the source of truth for RBAC

                kc_id = user.get("id")
                users.append(
                    {
                        "id": kc_id,
                        "keycloak_user_id": kc_id,
                        "email": user.get("email"),
                        "username": user.get("username"),
                        "firstName": user.get("firstName"),
                        "lastName": user.get("lastName"),
                        "enabled": user.get("enabled", True),
                        "tenant_id": tenant_id,
                        "groups": [],
                        "roles": roles,
                        "createdTimestamp": user.get("createdTimestamp"),
                    }
                )
            except Exception as user_err:
                logger.error(
                    f"Error processing user {user.get('email', user.get('id'))}: {user_err}"
                )  # noqa: E501
                # Continue with next user instead of failing completely
                continue

        has_more = len(all_users) == max_users

        # After building the users list, detect orphans
        conn = webhook_service.get_db_connection()
        valid_tenant_ids = set()
        if conn:
            try:
                cursor = conn.cursor()
                cursor.execute("SELECT tenant_id FROM tenants")
                valid_tenant_ids = {r['tenant_id'] for r in cursor.fetchall()}
                cursor.close()
            finally:
                conn.close()

        for user_entry in users:
            tid = user_entry.get("tenant_id", "")
            if tid and tid not in valid_tenant_ids:
                user_entry["orphan"] = True
                user_entry["orphan_reason"] = f"Tenant '{tid}' no longer exists"
            else:
                user_entry["orphan"] = False

        return jsonify(
            {
                "success": True,
                "users": users,
                # Page size (not realm total). Deprecated for new clients; use pagination.
                "total": len(users),
                "pagination": {
                    "first": first,
                    "max": max_users,
                    "returned": len(users),
                    "has_more": has_more,
                },
            }
        ), 200

    except Exception as e:
        logger.error(f"Error listing users: {e}")
        return _internal_error(e, "list_users_admin", user_message="Failed to list users")


@app.route("/api/admin/users/<user_id>", methods=["DELETE"])
@require_platform_admin
def delete_user_directly(user_id: str):
    """Delete a user from Keycloak (PlatformAdmin only)"""
    try:
        token = webhook_service.get_keycloak_token()
        if not token:
            return jsonify({"error": "Failed to get admin token"}), 500

        keycloak_url = webhook_service._get_keycloak_base_url()
        headers = {"Authorization": f"Bearer {token}"}

        # Get user info first
        user_url = f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/users/{user_id}"
        user_response = requests.get(user_url, headers=headers, timeout=10)
        if user_response.status_code != 200:
            return jsonify({"error": "User not found"}), 404

        user_email = user_response.json().get("email")

        # Revoke the user's personal access tokens first: if this fails, the
        # user is not deleted.
        conn = webhook_service.get_db_connection()
        if not conn:
            return jsonify({"error": "Database connection error"}), 500
        try:
            cursor = conn.cursor()
            revoked = _revoke_user_pats(cursor, user_id)
            conn.commit()
            cursor.close()
        except Exception as e:
            conn.rollback()
            logger.error("Revoking access tokens before user deletion failed: %s", e)
            return jsonify({"error": "Failed to revoke the user's access tokens"}), 500
        finally:
            conn.close()
        logger.info("Revoked %d personal access tokens of a deleted user", revoked)

        # Delete from Keycloak
        delete_response = requests.delete(user_url, headers=headers, timeout=10)
        if delete_response.status_code not in [200, 204]:
            return jsonify({"error": "Failed to delete user from Keycloak"}), 500

        # Delete from database if exists
        if user_email:
            conn = webhook_service.get_db_connection()
            if conn:
                try:
                    cursor = conn.cursor()
                    cursor.execute("DELETE FROM farmers WHERE email = %s", (user_email.lower(),))
                    conn.commit()
                    cursor.close()
                except Exception as db_err:
                    logger.warning(f"Failed to delete user from database: {db_err}")
                finally:
                    conn.close()

        # After successful Keycloak deletion, clean up related PostgreSQL data
        conn = webhook_service.get_db_connection()
        if conn:
            try:
                cursor = conn.cursor()
                webhook_service._apply_admin_context(conn)
                cleanup_tables = [
                    "user_favorites", "user_api_keys", "user_push_tokens",
                    "oauth_access_tokens", "oauth_refresh_tokens", "oauth_user_consents",
                ]
                for table in cleanup_tables:
                    try:
                        cursor.execute(f"DELETE FROM {table} WHERE user_id = %s", (user_id,))
                    except Exception as e:
                        logger.warning(f"Keycloak role update failed: {e}")
                conn.commit()
                cursor.close()
            except Exception as e:
                logger.warning(f"Failed to clean up user data for {user_id}: {e}")
            finally:
                conn.close()

        logger.info(f"User {user_email} deleted by admin")
        audit_log(
            action='admin.user.delete',
            resource_type='user',
            resource_id=user_id,
            metadata={'email': user_email},
        )

        return jsonify({"success": True, "message": f"User {user_email} deleted successfully"}), 200

    except Exception as e:
        logger.error(f"Error deleting user: {e}")
        audit_log(action='admin.user.delete', resource_type='user',
                  resource_id=user_id, success=False, error=str(e))
        return _internal_error(e, "delete_user_admin", user_message="Failed to delete user")


def _parse_roles_payload(data):
    """Validate the PUT .../roles request body.

    Returns (roles, None) on success or (None, (response, status)) on
    validation failure.
    """
    if not data or "roles" not in data:
        return None, (jsonify({"error": "roles array is required"}), 400)

    new_roles = data.get("roles", [])
    if not isinstance(new_roles, list):
        return None, (jsonify({"error": "roles must be an array"}), 400)

    return new_roles, None


def _clear_user_realm_roles(keycloak_url, user_id, headers):
    """Best-effort clear of a user's current realm role-mappings.

    Failures are silently swallowed — the caller is about to assign a
    fresh set of roles anyway.
    """
    current_roles_url = (
        f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}"
        f"/users/{user_id}/role-mappings/realm"
    )
    current_response = requests.get(
        current_roles_url, headers=headers, timeout=10
    )
    current_roles = []
    if current_response.status_code == 200:
        current_roles = current_response.json()

    if current_roles:
        requests.delete(
            current_roles_url,
            headers=headers,
            json=current_roles,
            timeout=10,
        )


def _assign_realm_roles_to_user(keycloak_url, user_id, roles, headers):
    """Assign each requested realm role to the user.

    Returns the list of role names that were successfully assigned;
    the caller surfaces this so clients can detect partial
    application.
    """
    assigned = []
    for role_name in roles:
        role_url = (
            f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}"
            f"/roles/{role_name}"
        )
        role_response = requests.get(role_url, headers=headers, timeout=10)
        if role_response.status_code == 200:
            role_data = role_response.json()
            mapping_url = (
                f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}"
                f"/users/{user_id}/role-mappings/realm"
            )
            assign_resp = requests.post(
                mapping_url,
                headers=headers,
                json=[role_data],
                timeout=10,
            )
            if assign_resp.status_code in [200, 204]:
                assigned.append(role_name)
    return assigned


@app.route("/api/admin/users/<user_id>/roles", methods=["PUT"])
@require_platform_admin
def update_user_roles(user_id: str):
    """Update roles for a user (PlatformAdmin only).

    Body: {"roles": ["Farmer", "TenantAdmin", ...]}

    PlatformAdmin can assign any realm role including PlatformAdmin,
    TenantAdmin, GestorCUE, TechnicalConsultant, and Farmer.
    """
    try:
        data = request.get_json()
        new_roles, err = _parse_roles_payload(data)
        if err:
            return err

        token = webhook_service.get_keycloak_token()
        if not token:
            return jsonify({"error": "Failed to get admin token"}), 500

        keycloak_url = webhook_service._get_keycloak_base_url()
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

        # Verify user exists
        user_url = f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/users/{user_id}"
        user_response = requests.get(user_url, headers=headers, timeout=10)
        if user_response.status_code != 200:
            return jsonify({"error": "User not found"}), 404

        user_email = user_response.json().get("email")

        # Fetch available realm roles to validate requested roles
        roles_url = f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/roles"
        roles_response = requests.get(roles_url, headers=headers, timeout=10)
        if roles_response.status_code != 200:
            return jsonify({"error": "Failed to fetch available roles"}), 500

        available_roles = {r["name"] for r in roles_response.json()}
        invalid = [r for r in new_roles if r not in available_roles]
        if invalid:
            return jsonify({
                "error": f"Unknown roles: {', '.join(invalid)}",
                "available_roles": sorted(available_roles),
            }), 400

        # Remove all current realm roles
        _clear_user_realm_roles(keycloak_url, user_id, headers)

        # Assign new roles
        assigned = _assign_realm_roles_to_user(
            keycloak_url, user_id, new_roles, headers
        )

        logger.info(
            f"Roles updated for user {user_email}: {assigned}"
        )
        audit_log(
            action='admin.user.roles_update',
            resource_type='user',
            resource_id=user_id,
            metadata={'email': user_email, 'roles': assigned},
        )

        return jsonify({
            "success": True,
            "user_id": user_id,
            "roles": assigned,
        }), 200

    except Exception as e:
        logger.error(f"Error updating user roles: {e}")
        audit_log(action='admin.user.roles_update', resource_type='user',
                  resource_id=user_id, success=False, error=str(e))
        return _internal_error(e, "update_user_roles", user_message="Failed to update roles")


@app.route("/api/admin/users/<user_id>/tenant", methods=["PUT"])
@require_platform_admin
def reassign_user_tenant(user_id: str):
    """Reassign a user to a different tenant (PlatformAdmin only)."""
    data = request.get_json(silent=True) or {}
    new_tenant_id = (data.get("tenant_id") or "").strip()

    if not new_tenant_id:
        return jsonify({"error": "tenant_id is required"}), 400

    # Verify destination tenant exists and is active
    conn = webhook_service.get_db_connection()
    if conn:
        try:
            cursor = conn.cursor(cursor_factory=RealDictCursor)
            cursor.execute(
                "SELECT tenant_id, deleted_at FROM tenants WHERE tenant_id = %s",
                (new_tenant_id,)
            )
            dest = cursor.fetchone()
            cursor.close()
            if not dest:
                return jsonify({"error": "Destination tenant not found"}), 404
            if dest.get("deleted_at"):
                return jsonify({"error": "Destination tenant is suspended. Restore it first."}), 400
        finally:
            conn.close()
    else:
        return jsonify({"error": "Database connection failed"}), 500

    token = webhook_service.get_keycloak_token()
    if not token:
        return jsonify({"error": "Cannot get Keycloak token"}), 500

    keycloak_url = webhook_service._get_keycloak_base_url()
    headers = {"Authorization": f"Bearer {token}"}
    users_url = f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/users"

    # Get current user attributes
    resp = requests.get(f"{users_url}/{user_id}", headers=headers, timeout=10)
    if resp.status_code != 200:
        return jsonify({"error": "User not found in Keycloak"}), 404

    # Mutate attributes in-place on the FULL user object, then PUT the
    # whole object back. Keycloak 26 validates the UserRepresentation
    # against the realm User Profile and rejects PUTs that don't carry
    # the required top-level fields (email) — sending only
    # {"attributes": ...} returns 400 error-user-attribute-required.
    user = resp.json()
    attributes = dict(user.get("attributes") or {})
    old_tenant = (attributes.get("tenant_id", []) or [""])[0]
    attributes["tenant_id"] = [new_tenant_id]
    user["attributes"] = attributes
    reopened = old_tenant != new_tenant_id and _closed_by_suspension(old_tenant, user_id)
    if reopened:
        user["enabled"] = True

    update_resp = requests.put(
        f"{users_url}/{user_id}",
        headers={**headers, "Content-Type": "application/json"},
        json=user,
        timeout=10,
    )

    if update_resp.status_code not in [200, 204]:
        return jsonify({"error": f"Failed to update user: {update_resp.status_code}"}), 500
    if reopened:
        _forget_suspended_account(old_tenant, user_id)

    audit_log(
        action='admin.user.reassign_tenant',
        resource_type='user',
        resource_id=user_id,
        metadata={'previous_tenant': old_tenant, 'new_tenant': new_tenant_id},
    )

    return jsonify({
        "success": True,
        "message": f"User reassigned to tenant {new_tenant_id}",
    }), 200


@app.route("/api/admin/users/orphans", methods=["GET"])
@require_platform_admin
def list_orphan_users():
    """List users whose tenant_id points to a non-existent tenant."""
    token = webhook_service.get_keycloak_token()
    if not token:
        return jsonify({"error": "Cannot get Keycloak token"}), 500

    keycloak_url = webhook_service._get_keycloak_base_url()
    headers = {"Authorization": f"Bearer {token}"}
    users_url = f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/users"

    resp = requests.get(users_url, headers=headers, params={"max": 1000}, timeout=10)
    if resp.status_code != 200:
        return jsonify({"error": "Failed to fetch users"}), 500

    conn = webhook_service.get_db_connection()
    valid_tenant_ids = set()
    if conn:
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT tenant_id FROM tenants")
            valid_tenant_ids = {r['tenant_id'] for r in cursor.fetchall()}
            cursor.close()
        finally:
            conn.close()

    orphans = []
    for user in resp.json():
        tid_list = (user.get("attributes") or {}).get("tenant_id", [])
        tid = tid_list[0] if isinstance(tid_list, list) and tid_list else ""
        if tid and tid not in valid_tenant_ids:
            orphans.append({
                "user_id": user.get("id"),
                "username": user.get("username"),
                "email": user.get("email"),
                "tenant_id": tid,
                "enabled": user.get("enabled", True),
            })

    return jsonify({"orphans": orphans, "count": len(orphans)}), 200


@app.route("/forgot-password", methods=["POST"])
@limiter.limit("5 per hour;20 per day")
def forgot_password():
    """Handle password reset request for tenants"""
    try:
        data = request.get_json()
        email = data.get("email")

        if not email:
            return jsonify({"error": "Email is required"}), 400

        # Find user in Keycloak
        user_info = webhook_service.find_keycloak_user_by_email(email.lower())
        if not user_info:
            # Don't reveal if user exists or not (security best practice)
            logger.warning(f"Password reset requested for non-existent email: {email}")
            return jsonify(
                {
                    "success": True,
                    "message": "If the email exists, a password reset link has been sent",
                }
            ), 200

        # Generate password reset token via Keycloak
        token = webhook_service.get_keycloak_token()
        if not token:
            return jsonify({"error": "Failed to get admin token"}), 500

        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

        # Send password reset email via Keycloak
        # Keycloak will handle sending the email if SMTP is configured
        keycloak_url = webhook_service._get_keycloak_base_url()
        reset_url = f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/users/{user_info['user_id']}/execute-actions-email"  # noqa: E501
        actions = ["UPDATE_PASSWORD"]

        response = requests.put(
            reset_url,
            json=actions,
            headers=headers,
            params={"lifespan": 3600},  # 1 hour
            timeout=10,
        )

        if response.status_code == 204:
            logger.info(f"Password reset email sent via Keycloak to {email}")

            # Also send custom email using email-service for consistency
            try:
                # Generate a reset link that Keycloak will accept
                # Keycloak generates its own token, but we can provide a generic reset URL
                reset_link = f"{KEYCLOAK_PUBLIC_URL}/realms/{KEYCLOAK_REALM}/login-actions/reset-credentials?client_id=nekazari-frontend"  # noqa: E501

                email_response = _email_post(
                    "/send/password-reset",
                    {
                        "email": email.lower(),
                        "farmer_name": (
                            f"{user_info.get('firstName', '')} "
                            f"{user_info.get('lastName', '')}"
                        ).strip() or email.split("@")[0],
                        # Placeholder; Keycloak handles the actual reset token.
                        "reset_token": "KEYCLOAK_RESET",
                        "reset_url": reset_link,
                    },
                    timeout=10,
                )

                if email_response.status_code == 200:
                    logger.info(f"Custom password reset email sent to {email}")
            except Exception as e:
                logger.warning(f"Failed to send custom password reset email: {e}")

            return jsonify(
                {"success": True, "message": "Password reset email sent successfully"}
            ), 200
        else:
            logger.error(
                f"Keycloak password reset failed: {response.status_code} - {response.text}"
            )  # noqa: E501
            return jsonify({"error": "Failed to send password reset email"}), 500

    except Exception as e:
        logger.error(f"Error in forgot_password endpoint: {e}")
        return jsonify({"error": "Internal server error"}), 500


def _text_fields(payload: Any, names: tuple[str, ...]) -> dict[str, str]:
    """The named fields of a JSON object that are non-blank strings, stripped
    (passwords untouched). Anything else in the body is ignored."""
    if not isinstance(payload, dict):
        return {}
    return {
        n: payload[n] if n == "password" else payload[n].strip()
        for n in names
        if isinstance(payload.get(n), str) and payload[n].strip()
    }


def _resolve_activation_tenant(plan_info: dict[str, Any], email: str, tenant_name: str):
    """Return (tenant_id, None), or (None, response) when activation must stop.

    A code issued for a tenant activates that tenant and no other. A code that
    carries none gets its own record here, before any storage exists.
    """
    unavailable = (jsonify({"error": "Database unavailable",
                            "error_code": "DB_UNAVAILABLE"}), 503)
    conn = webhook_service.get_db_connection()
    if not conn:
        return None, unavailable
    try:
        tenant_id = plan_info.get("tenant_id")
        if not tenant_id:
            tenant_id = webhook_service.ensure_tenant_record(
                conn,
                email,
                plan_info["plan"],
                {
                    "max_users": plan_info["max_users"],
                    "max_robots": plan_info["max_robots"],
                    "max_sensors": plan_info["max_sensors"],
                },
                tenant_name,
                "activation_code",
                match="email",
            )
            return tenant_id, None

        webhook_service._apply_admin_context(conn)
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT tenant_id, deleted_at, metadata->>'primary_email' AS primary_email
            FROM tenants WHERE tenant_id = %s
            """,
            (tenant_id,),
        )
        row = cursor.fetchone()
        if not row or row["deleted_at"] or row["primary_email"] != email.lower():
            cursor.close()
            logger.warning(f"Activation refused: tenant {tenant_id!r} is not available")
            return None, (jsonify({"error": "Tenant not available",
                                   "error_code": "TENANT_UNAVAILABLE"}), 409)
        cursor.execute(
            "UPDATE tenants SET tenant_name = %s, updated_at = NOW() WHERE tenant_id = %s",
            (tenant_name, tenant_id),
        )
        conn.commit()
        cursor.close()
        return tenant_id, None
    except TenantSuspendedError:
        return None, (jsonify({"error": "Tenant not available",
                               "error_code": "TENANT_UNAVAILABLE"}), 409)
    except Exception as e:
        logger.error(f"Activation could not resolve its tenant: {e}")
        return None, unavailable
    finally:
        conn.close()


@app.route("/activate", methods=["POST"])
@app.route("/webhook/activate", methods=["POST"])
@limiter.limit("10 per hour")
def activate_tenant():  # noqa: C901
    """Activate tenant using activation code"""
    try:
        data = _text_fields(
            request.get_json(silent=True),
            ("code", "email", "password", "tenant_name", "first_name", "firstName",
             "last_name", "lastName"),
        )
        code = data.get("code")
        email = data.get("email")
        password = data.get("password")

        if not code or not email:
            return jsonify({"error": "Code and email are required"}), 400

        if not password:
            return jsonify({"error": "Password is required"}), 400

        tenant_name = data.get("tenant_name") or email.split("@")[0]

        # Validate activation code
        plan_info = webhook_service.validate_activation_code(code, email)
        if not plan_info:
            return jsonify({"error": "Invalid or expired activation code"}), 400

        # The code decides the tenant; the typed name is only a display name.
        tenant_id, error = _resolve_activation_tenant(plan_info, email, tenant_name)
        if error:
            return error

        # Provision tenant storage (CRITICAL - must succeed)
        logger.info(f"Provisioning tenant storage for: {tenant_id}")
        provisioning = webhook_service.provision_tenant_core(tenant_id, plan_info)
        if not provisioning.orion_db:
            e = RuntimeError("; ".join(provisioning.errors) or "unknown error")
            error_reason = f"Failed to provision tenant storage: {e}"
            logger.error(f"❌ CRITICAL: {error_reason}")

            # Send notification email about failure
            try:
                _email_post(
                    "/send/activation-failure",
                    {
                        "user_email": email.lower(),
                        "tenant_name": tenant_name,
                        "activation_code": code,
                        "error_reason": error_reason,
                        "platform_email": PLATFORM_EMAIL,
                    },
                    timeout=10,
                )
            except Exception as email_err:
                logger.error(f"Failed to send failure notification email: {email_err}")

            # Rollback: mark activation code as unused
            try:
                conn = webhook_service.get_db_connection()
                if conn:
                    cursor = conn.cursor()
                    cursor.execute(
                        """
                        UPDATE activation_codes
                           SET status = 'pending',
                               activated_at = NULL,
                               used_count = GREATEST(used_count - 1, 0)
                         WHERE code = %s
                        """,
                        (code,),
                    )
                    conn.commit()
                    cursor.close()
                    conn.close()
            except Exception as rollback_error:
                logger.error(f"Failed to rollback activation code: {rollback_error}")
            return _internal_error(
                e,
                "activate_tenant_infrastructure",
                user_message="Failed to create tenant infrastructure",
                error_code="PROVISION_FAILED",
            )

        api_key = provisioning.api_key
        if not api_key:
            logger.warning(f"API key not generated for tenant: {tenant_id} - continuing anyway")

        # Create first farmer (owner) in database
        farmer_id = None
        try:
            conn = webhook_service.get_db_connection()
            if conn:
                cursor = conn.cursor()
                # Check if farmer already exists
                cursor.execute("SELECT id FROM farmers WHERE email = %s", (email.lower(),))
                existing_farmer = cursor.fetchone()

                if not existing_farmer:
                    # Create first farmer (owner) with tenant_id
                    # Note: farmers table has username, not farm_name
                    username = tenant_name.split()[0] if tenant_name else email.split("@")[0]
                    cursor.execute(
                        """
                        INSERT INTO farmers (
                            email, username, password_hash, first_name, last_name, 
                            tenant_id, is_active, created_at
                        )
                        VALUES (
                            %s, %s, crypt(%s, gen_salt('bf')), %s, %s, %s, true, %s
                        )
                        RETURNING id
                    """,
                        (
                            email.lower(),
                            username,
                            password,
                            tenant_name.split()[0] if tenant_name else email.split("@")[0],
                            " ".join(tenant_name.split()[1:])
                            if tenant_name and len(tenant_name.split()) > 1
                            else "",  # noqa: E501
                            tenant_id,
                            datetime.utcnow(),
                        ),
                    )
                    farmer_result = cursor.fetchone()
                    if farmer_result:
                        farmer_id = farmer_result["id"]
                        conn.commit()
                        logger.info(
                            f"Created first farmer (owner) in database: "
                            f"{farmer_id} for tenant: {tenant_id}"
                        )
                    else:
                        conn.rollback()
                else:
                    farmer_id = existing_farmer["id"]
                    logger.info(f"Farmer already exists: {farmer_id}")
                cursor.close()
                conn.close()
        except Exception as e:
            logger.error(f"Failed to create first farmer in database: {e}")
            if conn:
                conn.rollback()
                conn.close()

        # Create Keycloak user (CRITICAL - this must succeed)
        # Assign TenantAdmin role to first farmer (owner)
        user_result = webhook_service.create_keycloak_user(
            email, tenant_id, plan_info, password, is_owner=True,
            first_name=data.get("first_name") or data.get("firstName") or "",
            last_name=data.get("last_name") or data.get("lastName") or "",
        )  # noqa: E501
        user_success = (
            user_result.get("success", False) if isinstance(user_result, dict) else user_result
        )  # noqa: E501
        if not user_success:
            error_reason = f"Failed to create Keycloak user: {user_result.get('error', 'Unknown error') if isinstance(user_result, dict) else 'Unknown error'}"  # noqa: E501
            logger.error(f"Failed to create Keycloak user for tenant: {tenant_id}")

            # Send notification email about failure
            try:
                _email_post(
                    "/send/activation-failure",
                    {
                        "user_email": email.lower(),
                        "tenant_name": tenant_name,
                        "activation_code": code,
                        "error_reason": error_reason,
                        "platform_email": PLATFORM_EMAIL,
                    },
                    timeout=10,
                )
            except Exception as email_err:
                logger.error(f"Failed to send failure notification email: {email_err}")

            return _internal_error(
                RuntimeError(error_reason),
                "activate_tenant_identity",
                user_message="Failed to create user account",
                error_code="IDENTITY_FAILED",
            )

        # Create Grafana organization and dashboard for tenant
        grafana_success = False
        if grafana_manager:
            try:
                # Map role based on plan
                grafana_role = "Viewer"  # Default
                if plan_info["plan"] == "enterprise":
                    grafana_role = "Admin"
                elif plan_info["plan"] == "premium":
                    grafana_role = "Editor"

                grafana_result = grafana_manager.setup_tenant_grafana(
                    tenant_id=tenant_id,
                    tenant_name=tenant_name,
                    user_email=email,
                    user_role=grafana_role,
                )
                grafana_success = grafana_result.get("success", False)
                logger.info(f"Grafana setup for tenant {tenant_id}: {grafana_result}")
            except Exception as e:
                logger.error(f"Failed to setup Grafana for tenant {tenant_id}: {e}")
                grafana_success = False

        # Mark activation code as used
        code_success = webhook_service.mark_activation_code_used(plan_info["id"], tenant_id)
        if not code_success:
            logger.warning(f"Failed to mark activation code as used for tenant: {tenant_id}")

        # Welcome email to the user and notification to the platform admin,
        # delivered without holding the response.
        if user_success and api_key:
            _send_email_async(
                "/send/welcome",
                {
                    "email": email.lower(),
                    "farmer_name": tenant_name or email.split("@")[0],
                    "farm_name": tenant_name,
                    "tenant_id": tenant_id,
                },
                purpose="welcome",
            )
        if user_success:
            _send_email_async(
                "/email/support-welcome",
                {"email": email.lower()},
                purpose="support-welcome",
            )
        _send_email_async(
            "/email/activation-success",
            {
                "user_email": email.lower(),
                "tenant_id": tenant_id,
                "tenant_name": tenant_name,
                "plan": plan_info["plan"],
                "activation_code": code,
                "platform_email": PLATFORM_EMAIL,
                "tenant_admin_email": email.lower(),  # the first user is the tenant admin
            },
            purpose="activation-success",
        )

        logger.info(f"Successfully activated tenant: {tenant_id} with code: {code}")
        audit_log(
            action='tenant.activate',
            resource_type='tenant',
            resource_id=tenant_id,
            metadata={'plan': plan_info['plan'], 'activation_code': code,
                      'user_created': user_success, 'grafana': grafana_success},
        )

        return jsonify(
            {
                "success": True,
                "tenant_id": tenant_id,
                "api_key": api_key,
                "plan": plan_info["plan"],
                "limits": {
                    "max_users": plan_info["max_users"],
                    "max_robots": plan_info["max_robots"],
                    "max_sensors": plan_info["max_sensors"],
                },
                "expires_at": plan_info["expires_at"],
                "ros2_configured": False,  # ROS2 is now optional and activated later
                "keycloak_user_created": user_success,
                "grafana_configured": grafana_success,
                "grafana_url": GRAFANA_PUBLIC_URL if grafana_success else None,
            }
        ), 200

    except Exception as e:
        logger.error(f"Error activating tenant: {e}")
        audit_log(action='tenant.activate', resource_type='tenant',
                  success=False, error=str(e))
        return jsonify({"error": "Failed to activate tenant"}), 500


def handle_tenant_created(tenant_id: str, payload: dict[str, Any]) -> tuple:
    """Handle tenant creation event (legacy Keycloak direct creation)"""
    try:
        logger.info(f"Processing tenant creation for: {tenant_id}")

        # For direct Keycloak creation, use basic plan
        plan_info = {
            "plan": "basic",
            "max_users": 1,
            "max_robots": 3,
            "max_sensors": 10,
            "code": "KEYCLOAK-DIRECT",
        }

        provisioning = webhook_service.provision_tenant_core(tenant_id, plan_info)
        if not provisioning.orion_db:
            logger.error(f"Failed to provision tenant storage for: {tenant_id}")
            return jsonify({"error": "Failed to provision tenant storage"}), 500
        api_key = provisioning.api_key
        if not api_key:
            logger.warning(f"Failed to generate API key for: {tenant_id}")

        # Create Grafana organization for tenant
        grafana_success = False
        if grafana_manager:
            try:
                grafana_result = grafana_manager.setup_tenant_grafana(
                    tenant_id=tenant_id,
                    tenant_name=tenant_id.replace("tenant-", "").replace("-", " ").title(),
                    user_email=None,  # No user email in direct Keycloak creation
                    user_role="Admin",
                )
                grafana_success = grafana_result.get("success", False)
            except Exception as e:
                logger.error(f"Failed to setup Grafana for tenant {tenant_id}: {e}")

        logger.info(f"Successfully processed tenant creation for: {tenant_id}")
        return jsonify(
            {
                "message": "Tenant created successfully",
                "tenant_id": tenant_id,
                "api_key": api_key,
                "grafana_configured": grafana_success,
            }
        ), 200

    except Exception as e:
        logger.error(f"Error handling tenant creation for {tenant_id}: {e}")
        return jsonify({"error": "Failed to process tenant creation"}), 500


def handle_tenant_updated(tenant_id: str, payload: dict[str, Any]) -> tuple:
    """Handle tenant update event"""
    logger.info(f"Processing tenant update for: {tenant_id}")
    # TODO: Implement tenant update logic
    return jsonify({"message": "Tenant update processed"}), 200


@app.route("/api/tenant/services/ros2/status", methods=["GET"])
@require_keycloak_auth
def get_ros2_status():
    """Get ROS2 service status for a tenant"""
    try:
        tenant_id = g.tenant_id
        if not tenant_id:
            return jsonify({"error": "Tenant ID not found"}), 400

        namespace = get_tenant_namespace(tenant_id)

        # Check if ROS2 resources exist
        ros2_bridge_exists = False
        ros2_config_exists = False

        if webhook_service.k8s_core_v1 and webhook_service.k8s_apps_v1:
            try:
                # Check for ROS2 bridge deployment
                deployments = webhook_service.k8s_apps_v1.list_namespaced_deployment(
                    namespace=namespace, label_selector=f"app=ros2-bridge,tenant-id={tenant_id}"
                )
                ros2_bridge_exists = len(deployments.items) > 0

                # Check for ROS2 config
                configmaps = webhook_service.k8s_core_v1.list_namespaced_config_map(
                    namespace=namespace, label_selector=f"tenant-id={tenant_id},app=ros2-config"
                )
                ros2_config_exists = len(configmaps.items) > 0
            except Exception as k8s_err:
                logger.warning(f"Error checking ROS2 status: {k8s_err}")

        is_active = ros2_bridge_exists and ros2_config_exists

        return jsonify(
            {
                "active": is_active,
                "ros2_bridge": ros2_bridge_exists,
                "ros2_config": ros2_config_exists,
                "tenant_id": tenant_id,
            }
        ), 200

    except Exception as e:
        logger.error(f"Error getting ROS2 status: {e}")
        return _internal_error(e, "get_ros2_status", user_message="Failed to get ROS2 status")


@app.route("/api/tenant/services/vpn/activate", methods=["POST"])
@require_keycloak_auth
def activate_vpn_service():
    """Activate VPN service for a tenant (called from Settings panel)"""
    try:
        tenant_id = g.tenant_id
        if not tenant_id:
            return jsonify({"error": "Tenant ID not found"}), 400

        logger.info(f"Activating VPN service for tenant: {tenant_id}")

        namespace = get_tenant_namespace(tenant_id)

        # Calculate VPN IP based on tenant ID
        tenant_num = tenant_id.replace("tenant", "").replace("tenant-", "")
        try:
            tenant_num_int = int(tenant_num) if tenant_num.isdigit() else hash(tenant_id) % 100
        except:  # noqa: E722
            tenant_num_int = hash(tenant_id) % 100

        vpn_ip = f"10.8.0.{10 + (tenant_num_int % 240)}"  # Range 10-250

        # Create VPN ConfigMap for the tenant
        if webhook_service.k8s_core_v1:
            try:
                # Check if ConfigMap already exists
                try:
                    existing_configmap = webhook_service.k8s_core_v1.read_namespaced_config_map(  # noqa: F841
                        name=f"{tenant_id}-vpn-config",
                        namespace=namespace,
                        _request_timeout=K8S_API_TIMEOUT,
                    )
                    logger.info(f"VPN ConfigMap already exists for tenant {tenant_id}")
                    return jsonify(
                        {
                            "success": True,
                            "message": "VPN service is already activated for this tenant.",
                            "tenant_id": tenant_id,
                            "vpn_ip": vpn_ip,
                            "vpn_config_endpoint": "/entity-manager/api/vpn/generate-client-config",
                        }
                    ), 200
                except ApiException as e:
                    if e.status != 404:
                        raise

                # Create new ConfigMap
                configmap_body = k8s_client.V1ConfigMap(
                    metadata=k8s_client.V1ObjectMeta(
                        name=f"{tenant_id}-vpn-config",
                        namespace=namespace,
                        labels={"tenant-id": tenant_id, "app": "vpn-config", "component": "vpn"},
                    ),
                    data={
                        "tenant-id": tenant_id,
                        "vpn-ip": vpn_ip,
                        "ros-namespace": f"/{tenant_id}",
                        "mqtt-topic-prefix": f"{tenant_id}/",
                        "status": "active",
                        "activated-at": datetime.utcnow().isoformat() + "Z",
                    },
                )

                webhook_service.k8s_core_v1.create_namespaced_config_map(
                    namespace=namespace, body=configmap_body, _request_timeout=K8S_API_TIMEOUT
                )

                logger.info(f"VPN ConfigMap created successfully for tenant {tenant_id}")

                return jsonify(
                    {
                        "success": True,
                        "message": "VPN service activated successfully. You can now generate client configurations.",  # noqa: E501
                        "tenant_id": tenant_id,
                        "vpn_ip": vpn_ip,
                        "vpn_config_endpoint": "/entity-manager/api/vpn/generate-client-config",
                    }
                ), 200

            except ApiException as k8s_err:
                return _internal_error(
                    k8s_err,
                    "activate_vpn_service.config",
                    user_message="Failed to create VPN configuration",
                    error_code="VPN_CONFIG_FAILED",
                )
        else:
            # Fallback if Kubernetes client is not available
            logger.warning("Kubernetes client not available, VPN activation skipped")
            return jsonify(
                {
                    "success": True,
                    "message": "VPN service is ready. Use the VPN control panel to generate client configurations.",  # noqa: E501
                    "tenant_id": tenant_id,
                    "vpn_config_endpoint": "/entity-manager/api/vpn/generate-client-config",
                    "warning": "Kubernetes client not available - configuration not persisted",
                }
            ), 200

    except Exception as e:
        logger.error(f"Error activating VPN service: {e}")
        import traceback

        logger.error(traceback.format_exc())
        return _internal_error(e, "activate_vpn_service", user_message="Failed to activate VPN service")  # noqa: E501


@app.route("/api/tenant/services/vpn/status", methods=["GET"])
@require_keycloak_auth
def get_vpn_status():
    """Get VPN service status for a tenant"""
    try:
        tenant_id = g.tenant_id
        if not tenant_id:
            return jsonify({"error": "Tenant ID not found"}), 400

        namespace = get_tenant_namespace(tenant_id)

        # Check if VPN config exists
        vpn_config_exists = False

        if webhook_service.k8s_core_v1:
            try:
                configmaps = webhook_service.k8s_core_v1.list_namespaced_config_map(
                    namespace=namespace, label_selector=f"tenant-id={tenant_id},app=vpn-config"
                )
                vpn_config_exists = len(configmaps.items) > 0
            except Exception as k8s_err:
                logger.warning(f"Error checking VPN status: {k8s_err}")

        # VPN server is always running (shared infrastructure)
        # This checks if tenant has VPN config and if it's active
        active = False
        vpn_ip = None

        if vpn_config_exists and webhook_service.k8s_core_v1:
            try:
                configmap = webhook_service.k8s_core_v1.read_namespaced_config_map(
                    name=f"{tenant_id}-vpn-config",
                    namespace=namespace,
                    _request_timeout=K8S_API_TIMEOUT,
                )
                active = configmap.data.get("status") == "active" if configmap.data else False
                vpn_ip = configmap.data.get("vpn-ip") if configmap.data else None
            except ApiException:
                pass

        return jsonify(
            {
                "active": active and vpn_config_exists,
                "vpn_server_available": True,
                "tenant_config_exists": vpn_config_exists,
                "vpn_configured": vpn_config_exists,
                "tenant_id": tenant_id,
                "vpn_ip": vpn_ip,
            }
        ), 200

    except Exception as e:
        logger.error(f"Error getting VPN status: {e}")
        return _internal_error(e, "get_vpn_status", user_message="Failed to get VPN status")


# =============================================================================
# Tenant User Management Endpoints
# =============================================================================


@app.route("/api/tenant/users/invite", methods=["POST"])
@require_keycloak_auth
def invite_user_to_tenant():  # noqa: C901
    """Invite a new user to the tenant (only TenantAdmin can invite)"""
    try:
        tenant_id = g.tenant_id
        user_email = g.email
        user_roles = g.roles

        # Check if user is TenantAdmin
        if "TenantAdmin" not in user_roles:
            return jsonify({"error": "Only TenantAdmin can invite users to the tenant"}), 403

        data = request.get_json()
        if not data:
            return jsonify({"error": "Request body is required"}), 400

        invitee_email = data.get("email", "").lower().strip()
        role = data.get("role", "Farmer")
        first_name = data.get("first_name", "")  # noqa: F841
        last_name = data.get("last_name", "")  # noqa: F841

        if not invitee_email:
            return jsonify({"error": "Email is required"}), 400

        # Validate role
        valid_roles = ["Farmer", "TechnicalConsultant", "GestorCUE", "TenantAdmin", "PlatformAdmin"]
        if role not in valid_roles:
            return jsonify(
                {"error": f"Invalid role. Must be one of: {', '.join(valid_roles)}"}
            ), 400  # noqa: E501

        if role not in TENANT_ADMIN_ASSIGNABLE_ROLES and "PlatformAdmin" not in user_roles:
            return jsonify({"error": "Insufficient permissions"}), 403

        # Check tenant limits
        conn = webhook_service.get_db_connection()
        cursor = conn.cursor()

        # Get tenant info
        cursor.execute(
            """
            SELECT max_users, plan_type FROM tenants WHERE tenant_id = %s
        """,
            (tenant_id,),
        )
        tenant_info = cursor.fetchone()

        if not tenant_info:
            cursor.close()
            conn.close()
            return jsonify({"error": "Tenant not found"}), 404

        max_users, plan_type = tenant_info

        # Count current users in tenant
        cursor.execute(
            """
            SELECT COUNT(*) FROM farmers WHERE tenant_id = %s
        """,
            (tenant_id,),
        )
        current_users = cursor.fetchone()[0]

        if current_users >= max_users:
            cursor.close()
            conn.close()
            return jsonify(
                {
                    "error": f"Tenant has reached maximum users limit ({max_users})",
                    "current_users": current_users,
                    "max_users": max_users,
                }
            ), 400

        # Check if user already exists in tenant
        cursor.execute(
            """
            SELECT id FROM farmers WHERE tenant_id = %s AND email = %s
        """,
            (tenant_id, invitee_email),
        )
        existing_user = cursor.fetchone()

        if existing_user:
            cursor.close()
            conn.close()
            return jsonify({"error": "User already exists in this tenant"}), 400

        # Check if there's already a pending invitation
        cursor.execute(
            """
            SELECT id FROM tenant_invitations 
            WHERE tenant_id = %s AND email = %s AND status = 'pending'
        """,
            (tenant_id, invitee_email),
        )
        existing_invitation = cursor.fetchone()

        if existing_invitation:
            cursor.close()
            conn.close()
            return jsonify({"error": "Pending invitation already exists for this email"}), 400

        # Generate invitation code
        cursor.execute("SELECT generate_invitation_code()")
        invitation_code = cursor.fetchone()[0]

        # Set expiration (7 days from now)
        expires_at = datetime.utcnow() + timedelta(days=7)

        # Create invitation
        cursor.execute(
            """
            INSERT INTO tenant_invitations 
            (tenant_id, email, invitation_code, role, invited_by, status, expires_at)
            VALUES (%s, %s, %s, %s, %s, 'pending', %s)
            RETURNING id
        """,
            (tenant_id, invitee_email, invitation_code, role, user_email, expires_at),
        )

        invitation_id = cursor.fetchone()[0]  # noqa: F841
        conn.commit()

        # Get inviter name from Keycloak
        inviter_name = user_email.split("@")[0]
        keycloak_user = webhook_service.find_keycloak_user_by_email(user_email)
        if keycloak_user and keycloak_user.get("success"):
            kc_first = keycloak_user.get("firstName", "")
            kc_last = keycloak_user.get("lastName", "")
            if kc_first or kc_last:
                inviter_name = f"{kc_first} {kc_last}".strip()

        # Send invitation email
        try:
            invitation_url = f"{FRONTEND_URL}/accept-invitation?code={invitation_code}"

            email_response = _email_post(
                "/send/invitation",
                {
                    "email": invitee_email,
                    "inviter_name": inviter_name,
                    "tenant_name": tenant_id,
                    "role": role,
                    "invitation_code": invitation_code,
                    "invitation_url": invitation_url,
                    "expires_at": expires_at.isoformat(),
                },
                timeout=10,
            )

            if email_response.status_code == 200:
                logger.info(f"Invitation email sent to {invitee_email}")
            else:
                logger.warning(f"Failed to send invitation email: {email_response.status_code}")
        except Exception as e:
            logger.error(f"Error sending invitation email: {e}")
            # Don't fail the request if email fails

        cursor.close()
        conn.close()

        return jsonify(
            {
                "success": True,
                "message": f"Invitation sent to {invitee_email}",
                "invitation_code": invitation_code,
                "expires_at": expires_at.isoformat(),
            }
        ), 201

    except Exception as e:
        logger.error(f"Error inviting user: {e}")
        return _internal_error(e, "invite_user", user_message="Failed to invite user")


@app.route("/api/tenant/users", methods=["GET"])
@require_keycloak_auth
def list_tenant_users():
    """List all users in the tenant"""
    try:
        tenant_id = g.tenant_id

        conn = webhook_service.get_db_connection()
        cursor = conn.cursor()

        # Get users from farmers table
        cursor.execute(
            """
            SELECT id, email, first_name, last_name, is_active, created_at
            FROM farmers
            WHERE tenant_id = %s
            ORDER BY created_at DESC
        """,
            (tenant_id,),
        )

        users = []
        for row in cursor.fetchall():
            user_id, email, first_name, last_name, is_active, created_at = row

            # Get user role from Keycloak
            keycloak_user = webhook_service.find_keycloak_user_by_email(email)
            roles = []
            if keycloak_user and keycloak_user.get("success"):
                # Get user roles from Keycloak
                token = webhook_service.get_keycloak_token()
                if token:
                    keycloak_url = webhook_service._get_keycloak_base_url()
                    headers = {"Authorization": f"Bearer {token}"}
                    try:
                        user_id_kc = keycloak_user.get("user_id")
                        roles_response = requests.get(
                            f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/users/{user_id_kc}/role-mappings/realm",
                            headers=headers,
                            timeout=10,
                        )
                        if roles_response.status_code == 200:
                            roles_data = roles_response.json()
                            roles = [r.get("name") for r in roles_data.get("mappings", [])]
                    except Exception as e:
                        logger.warning(f"Error getting roles for {email}: {e}")

            users.append(
                {
                    "id": str(user_id),
                    "email": email,
                    "first_name": first_name or "",
                    "last_name": last_name or "",
                    "is_active": is_active,
                    "roles": roles,
                    "created_at": created_at.isoformat() if created_at else None,
                }
            )

        cursor.close()
        conn.close()

        return jsonify({"success": True, "users": users, "total": len(users)}), 200

    except Exception as e:
        logger.error(f"Error listing users: {e}")
        return _internal_error(e, "list_users_tenant", user_message="Failed to list users")


def _delete_keycloak_user_best_effort(user_id: str, context: str) -> None:
    """Best-effort compensation: delete an orphan Keycloak user.

    Used when Keycloak user creation succeeded but a subsequent step
    (DB INSERT, UPDATE, commit) failed. Failures here are logged but never
    raised; the orphan must be cleaned up by an operator if compensation
    itself fails.
    """
    try:
        token = webhook_service.get_keycloak_token()
        if not token:
            logger.error(
                f"[{context}] Cannot compensate orphan Keycloak user {user_id}: "
                "no admin token available"
            )
            return
        keycloak_url = webhook_service._get_keycloak_base_url()
        resp = requests.delete(
            f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/users/{user_id}",
            headers={"Authorization": f"Bearer {token}"},
            timeout=10,
        )
        if resp.status_code in (200, 204, 404):
            logger.info(
                f"[{context}] Compensated orphan Keycloak user {user_id} "
                f"(status {resp.status_code})"
            )
        else:
            logger.error(
                f"[{context}] Failed to compensate orphan Keycloak user "
                f"{user_id}: {resp.status_code} {resp.text}"
            )
    except Exception as exc:
        logger.error(
            f"[{context}] Exception compensating orphan Keycloak user "
            f"{user_id}: {exc}"
        )


@app.route("/api/tenant/users/accept-invitation", methods=["POST"])
@limiter.limit("10 per hour")
def accept_invitation():  # noqa: C901
    """Accept an invitation and create user account.

    Ordering is Keycloak-first: all DB validations are read-only until we
    have a confirmed Keycloak user. Only then do we INSERT into farmers and
    UPDATE the invitation row in a single committed transaction. If any
    write step fails after the Keycloak user was created, we rollback the
    DB transaction AND issue a best-effort DELETE on the orphan Keycloak
    user so the same invitation code can be retried cleanly.
    """
    conn = None
    cursor = None
    # When non-None at the time an exception is raised, identifies a Keycloak
    # user we created in this request that needs compensation.
    orphan_kc_user_id: str | None = None
    try:
        data = request.get_json()
        if not data:
            return jsonify({"error": "Request body is required"}), 400

        invitation_code = data.get("code", "").strip().upper()
        password = data.get("password", "")
        first_name = data.get("first_name", "")
        last_name = data.get("last_name", "")

        if not invitation_code:
            return jsonify({"error": "Invitation code is required"}), 400

        if not password or len(password) < 8:
            return jsonify({"error": "Password is required and must be at least 8 characters"}), 400

        conn = webhook_service.get_db_connection()
        if not conn:
            return jsonify({"error": "Database unavailable"}), 500
        cursor = conn.cursor()

        # ---- Read-only validations (no side effects yet) ------------------
        cursor.execute(
            """
            SELECT id, tenant_id, email, role, invited_by, status, expires_at
            FROM tenant_invitations
            WHERE invitation_code = %s
            """,
            (invitation_code,),
        )
        invitation = cursor.fetchone()
        if not invitation:
            return jsonify({"error": "Invalid invitation code"}), 404

        inv_id, tenant_id, email, role, invited_by, status, expires_at = invitation

        if status != "pending":
            return jsonify({"error": f"Invitation is {status}"}), 400

        # The expired-invitation flag is the one safe write before we have a
        # KC user: it commits a status change on a row we already determined
        # cannot be accepted, with no other side effects.
        if expires_at and expires_at < datetime.utcnow():
            cursor.execute(
                "UPDATE tenant_invitations SET status = 'expired' WHERE id = %s",
                (inv_id,),
            )
            conn.commit()
            return jsonify({"error": "Invitation has expired"}), 400

        cursor.execute("SELECT id FROM farmers WHERE email = %s", (email,))
        if cursor.fetchone():
            return jsonify({"error": "User already exists"}), 400

        cursor.execute(
            "SELECT tenant_name, plan_type, max_users FROM tenants WHERE tenant_id = %s",
            (tenant_id,),
        )
        tenant_info = cursor.fetchone()
        if not tenant_info:
            return jsonify({"error": "Tenant not found"}), 404
        tenant_name, plan_type, max_users = tenant_info

        cursor.execute(
            "SELECT COUNT(*) FROM farmers WHERE tenant_id = %s",
            (tenant_id,),
        )
        current_users = cursor.fetchone()[0]
        if current_users >= max_users:
            return jsonify(
                {"error": f"Tenant has reached maximum users limit ({max_users})"}
            ), 400

        # ---- Keycloak-first: create identity before any DB write ----------
        plan_info = {
            "plan": plan_type,
            "max_users": max_users,
            "max_robots": 3,
            "max_sensors": 10,
        }
        keycloak_result = webhook_service.create_keycloak_user(
            email=email,
            tenant_id=tenant_id,
            plan_info=plan_info,
            password=password,
            is_owner=False,
        )
        if not keycloak_result.get("success"):
            # No DB writes in this transaction yet; finally-block will close
            # the connection cleanly without needing a rollback.
            return _internal_error(
                RuntimeError(keycloak_result.get("error")),
                "accept_invitation.identity",
                user_message="Failed to create user account",
                error_code="IDENTITY_FAILED",
            )
        orphan_kc_user_id = keycloak_result.get("user_id")

        # Assign role best-effort. Failure here does not invalidate the
        # account: the user is still in the tenant group with the
        # group-level roles assigned by `create_keycloak_user`.
        if orphan_kc_user_id:
            role_assigned = webhook_service._assign_role_to_user(
                {"Authorization": f"Bearer {webhook_service.get_keycloak_token()}"},
                orphan_kc_user_id,
                role,
            )
            if not role_assigned:
                logger.warning(
                    f"Failed to assign role {role} to Keycloak user "
                    f"{orphan_kc_user_id}; user is created but may need manual fix"
                )

        # ---- DB writes in a single transaction ----------------------------
        import bcrypt

        password_hash = bcrypt.hashpw(
            password.encode("utf-8"), bcrypt.gensalt()
        ).decode("utf-8")

        cursor.execute(
            """
            INSERT INTO farmers (
                tenant_id, email, password_hash, first_name, last_name,
                is_active, is_verified
            )
            VALUES (%s, %s, %s, %s, %s, true, true)
            RETURNING id
            """,
            (tenant_id, email, password_hash, first_name, last_name),
        )
        cursor.fetchone()  # consume RETURNING id

        cursor.execute(
            """
            UPDATE tenant_invitations
            SET status = 'accepted', accepted_at = %s
            WHERE id = %s
            """,
            (datetime.utcnow(), inv_id),
        )

        conn.commit()
        # Past this point the Keycloak user is no longer orphan; clear the
        # compensation flag so the except/finally blocks don't undo a
        # successful registration.
        orphan_kc_user_id = None

        logger.info(f"User {email} accepted invitation and joined tenant {tenant_id}")

        return jsonify(
            {
                "success": True,
                "message": "Account created successfully",
                "tenant_id": tenant_id,
                "email": email,
            }
        ), 201

    except Exception as e:
        logger.exception(f"Error accepting invitation: {e}")
        # Rollback any DB writes that may have run in the open transaction.
        if conn is not None:
            try:
                conn.rollback()
            except Exception as rb_err:
                logger.error(f"accept_invitation: rollback failed: {rb_err}")
        # Compensate the Keycloak side if we created a user that did not
        # complete its DB counterpart.
        if orphan_kc_user_id:
            _delete_keycloak_user_best_effort(orphan_kc_user_id, "accept_invitation")
        return _internal_error(e, "accept_invitation", user_message="Failed to accept invitation")
    finally:
        # Cursor and connection cleanup is unconditional. Each close is
        # guarded so a failure on one does not skip the other.
        if cursor is not None:
            try:
                cursor.close()
            except Exception as e:
                logger.warning(f"Activation code insert failed: {e}")
        if conn is not None:
            try:
                conn.close()
            except Exception as e:
                logger.warning(f"Activation code update failed: {e}")


@app.route("/api/tenant/users/<user_id>", methods=["DELETE"])
@require_keycloak_auth
def delete_tenant_user(user_id: str):
    """Delete a user from the tenant (only TenantAdmin)"""
    try:
        tenant_id = g.tenant_id
        user_roles = g.roles

        # Check if user is TenantAdmin
        if "TenantAdmin" not in user_roles:
            return jsonify({"error": "Only TenantAdmin can delete users"}), 403

        conn = webhook_service.get_db_connection()
        cursor = conn.cursor()

        # Get user info
        cursor.execute(
            """
            SELECT id, email FROM farmers WHERE id = %s AND tenant_id = %s
        """,
            (user_id, tenant_id),
        )

        user_info = cursor.fetchone()

        if not user_info:
            cursor.close()
            conn.close()
            return jsonify({"error": "User not found in tenant"}), 404

        farmer_id, email = user_info

        # Don't allow deleting yourself
        if email.lower() == g.email.lower():
            cursor.close()
            conn.close()
            return jsonify({"error": "Cannot delete your own account"}), 400

        # Delete from Keycloak
        keycloak_user = webhook_service.find_keycloak_user_by_email(email)
        if keycloak_user and keycloak_user.get("success"):
            token = webhook_service.get_keycloak_token()
            if token:
                keycloak_url = webhook_service._get_keycloak_base_url()
                headers = {"Authorization": f"Bearer {token}"}
                try:
                    user_id_kc = keycloak_user.get("user_id")
                    delete_response = requests.delete(
                        f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/users/{user_id_kc}",
                        headers=headers,
                        timeout=10,
                    )
                    if delete_response.status_code in [200, 204]:
                        logger.info(f"Deleted user {email} from Keycloak")
                except Exception as e:
                    logger.warning(f"Error deleting user from Keycloak: {e}")

        # Delete from farmers table
        cursor.execute("DELETE FROM farmers WHERE id = %s", (farmer_id,))
        conn.commit()

        cursor.close()
        conn.close()

        logger.info(f"User {email} deleted from tenant {tenant_id}")
        audit_log(
            action='tenant.user.delete',
            resource_type='user',
            resource_id=str(farmer_id),
            metadata={'email': email, 'tenant_id': tenant_id},
        )

        return jsonify({"success": True, "message": f"User {email} deleted from tenant"}), 200

    except Exception as e:
        logger.error(f"Error deleting user: {e}")
        audit_log(action='tenant.user.delete', resource_type='user',
                  resource_id=user_id, success=False, error=str(e))
        return _internal_error(e, "delete_user_tenant", user_message="Failed to delete user")



def _tenant_id_available(tenant_id: str) -> bool:
    """Whether a new account may take this id. Raises when it cannot tell."""
    conn = webhook_service.get_db_connection()
    if not conn:
        raise RuntimeError("database unavailable")
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT tenant_id FROM tenants WHERE tenant_id = %s", (tenant_id,))
        exists = cursor.fetchone() is not None
        cursor.close()
    finally:
        conn.close()
    return not exists and not webhook_service._tenant_id_in_use(tenant_id)


@app.route("/webhook/register/check-tenant", methods=["POST"])
@cross_origin(origins=_cors_origins, supports_credentials=True)
@limiter.limit("30 per minute")
def check_tenant_availability():
    """Check if a tenant name is available (async validation for registration wizard)."""
    try:
        data = request.get_json()
        name = (data.get("name") or "").strip()

        if not name:
            return jsonify({"available": False, "error": "Name is required"}), 400

        try:
            tenant_id = normalize_tenant_id(name)
        except ValueError as e:
            return jsonify({"available": False, "error": str(e)}), 400

        try:
            available = _tenant_id_available(tenant_id)
        except Exception as e:
            logger.error(f"Error checking tenant existence: {e}")
            return jsonify({"error": "Service unavailable"}), 503

        return jsonify({
            "available": available,
            "normalized": tenant_id,
            "tenant_id": tenant_id,
        })
    except Exception as e:
        logger.error(f"Error in check_tenant_availability: {e}")
        return jsonify({"error": "Internal server error"}), 500


@app.route("/webhook/register/request-otp", methods=["POST"])
@cross_origin(origins=_cors_origins, supports_credentials=True)
@limiter.limit("5 per hour")
def request_registration_otp():
    """
    Step 1 of Identity-First Provisioning: Request OTP.
    Validates email and sends a 6-digit OTP via email.
    """
    try:
        data = request.get_json()
        email = data.get("email")
        language = data.get("language")

        if not email or not isinstance(email, str) or '@' not in email:
            return jsonify({"error": "Valid email is required"}), 400

        email = email.lower().strip()

        # 1. Check if user already exists in Keycloak (anti-enumeration check)
        token = webhook_service.get_keycloak_token()
        if token:
            keycloak_url = webhook_service._get_keycloak_base_url()
            search_url = f"{keycloak_url}/admin/realms/{KEYCLOAK_REALM}/users"
            headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
            search_response = requests.get(
                search_url, 
                headers=headers, 
                params={"email": email, "exact": "true"}, 
                timeout=10
            )
            
            if search_response.status_code == 200:
                existing_users = search_response.json()
                if existing_users and len(existing_users) > 0:
                    logger.info(f"OTP request for existing user {email}. Faking success.")
                    # Best-effort: let the existing owner know someone tried to
                    # register with their email. Must never affect the
                    # anti-enumeration response below (same status/body either way).
                    try:
                        _email_post(
                            "/email/account-exists",
                            {"email": email, "language": language},
                            timeout=10
                        )
                    except Exception as notify_err:
                        logger.warning(f"Failed to notify existing user {email} of registration attempt: {notify_err}")
                    # Return 200 OK to prevent email enumeration, but don't send OTP
                    return jsonify(
                        {"success": True, "message": "If the email is valid, you will receive a code."}
                    ), 200

        # 2. Generate secure 6-digit OTP
        otp = f"{secrets.randbelow(1000000):06d}"
        
        # 3. Store OTP in Redis with 15-min TTL
        import redis
        redis_client = redis.Redis.from_url(REDIS_URL, decode_responses=True)
        redis_key = f"registro:otp:{email}"
        redis_client.setex(redis_key, 900, otp)  # 900 seconds = 15 minutes
        redis_client.delete(f"registro:otp-tries:{email}")
        
        # 4. Call email-service to send the OTP
        email_payload = {
            "email": email,
            "otp": otp,
            "language": language
        }

        email_resp = _email_post(
            "/email/verification-otp",
            email_payload,
            timeout=10
        )

        if email_resp.status_code == 200:
            logger.info(f"OTP generated and email requested for {email}")
            return jsonify(
                {"success": True, "message": "If the email is valid, you will receive a code."}
            ), 200
        else:
            logger.error(f"Email service failed to send OTP to {email}: {email_resp.text}")
            return jsonify({"error": "Failed to send verification email"}), 500
            
    except Exception as e:
        logger.error(f"Error in request_registration_otp endpoint: {e}")
        return jsonify({"error": "Internal server error"}), 500

@app.route("/webhook/register", methods=["POST"])
@cross_origin(origins=_cors_origins, supports_credentials=True)
@limiter.limit("3 per hour")
def register_tenant():
    """
    Public registration endpoint (Identity-First Provisioning).
    Creates a Keycloak user, a Tenant record, and an initial welcome parcel.
    """
    try:
        data = _text_fields(
            request.get_json(silent=True),
            ("email", "organization_name", "password", "plan", "otp", "first_name",
             "firstName", "last_name", "lastName"),
        )
        email = data.get("email")
        organization_name = data.get("organization_name")
        password = data.get("password")
        plan_lower = data.get("plan", "pro").lower()  # pro: 45-day trial
        otp = data.get("otp")

        if not all([email, organization_name, password, otp]):
            return jsonify(
                {"error": "Email, organization name, password, and OTP are required"}
            ), 400

        email = email.lower()

        if plan_lower not in ("pro", "premium", "enterprise"):
            return jsonify({
                "error": (
                    "Public registration restricted to pro/premium/enterprise. "
                    "Basic requires NEK invitation code."
                )
            }), 400
        try:
            wanted_id = normalize_tenant_id(organization_name)
        except ValueError as e:
            return jsonify({"error": str(e), "error_code": "INVALID_TENANT_NAME"}), 400
        # Before the code is spent; the insert below decides.
        try:
            if not _tenant_id_available(wanted_id):
                return jsonify({"error": "Organization name already registered",
                                "error_code": "TENANT_EXISTS"}), 409
        except Exception as e:
            return _internal_error(
                e, "register_tenant.availability", status=503,
                user_message="Service unavailable", error_code="UNAVAILABLE",
            )

        # 0. Verify the OTP. Five wrong codes burn it, and only the request
        # that deletes it goes on, so a double submit registers once.
        import redis
        redis_client = redis.Redis.from_url(REDIS_URL, decode_responses=True)
        redis_key = f"registro:otp:{email}"
        tries_key = f"registro:otp-tries:{email}"
        stored_otp = redis_client.get(redis_key)
        if not stored_otp:
            return jsonify({"error": "Invalid or expired verification code."}), 401
        if not hmac.compare_digest(stored_otp.encode(), otp.encode()):
            tries = redis_client.incr(tries_key)
            redis_client.expire(tries_key, 900)
            if int(tries) >= 5:
                redis_client.delete(redis_key, tries_key)
            return jsonify({"error": "Invalid or expired verification code."}), 401
        if redis_client.delete(redis_key) != 1:
            return jsonify({"error": "Invalid or expired verification code."}), 401
        redis_client.delete(tries_key)

        # 1. The tenant row and the account are created together: the row is
        # committed only once the account exists.
        conn = webhook_service.get_db_connection()
        if not conn:
            return jsonify({"error": "Database unavailable"}), 500

        # 2. Setup initial limits from canonical tier quotas
        from common.tier_quotas import quotas_for_tier
        q = quotas_for_tier(plan_lower)
        limits = {
            "max_users": q["max_users"],
            "max_robots": q["max_robots"],
            "max_sensors": q["max_sensors"],
            "max_parcels": q["max_parcels"],
            "max_area_hectares": (
                float(q["max_area_hectares"])
                if q["max_area_hectares"] is not None
                else None
            ),
            "max_entities_total": q["max_entities_total"],
            "duration": 45,
        }

        try:
            # 3. Provision Tenant in DB
            tenant_id = webhook_service.ensure_tenant_record(
                conn=conn,
                email=email,
                plan=plan_lower,
                limits=limits,
                tenant_name=organization_name,
                source="self-service-onboarding",
                match="new_account",
                commit=False,
            )

            # 4. Create User in Keycloak
            # We map plan info for Keycloak attributes
            plan_info = {
                "plan": plan_lower,
                "max_users": limits["max_users"],
                "max_robots": limits["max_robots"],
                "max_sensors": limits["max_sensors"],
                "code": f"TRIAL-{secrets.token_hex(4).upper()}",
            }

            kc_result = webhook_service.create_keycloak_user(
                email=email,
                tenant_id=tenant_id,
                plan_info=plan_info,
                password=password,
                is_owner=True,
                first_name=data.get("first_name") or data.get("firstName") or "",
                last_name=data.get("last_name") or data.get("lastName") or "",
                fail_if_exists=True,
            )

            if not kc_result.get("success"):
                conn.rollback()
                if kc_result.get("conflict"):
                    return jsonify({"error": "El email ya está registrado",
                                    "error_code": "EMAIL_EXISTS"}), 409
                return jsonify({"error": "Identity creation failed"}), 500

            try:
                conn.commit()
            except Exception:
                _delete_keycloak_user_best_effort(kc_result["user_id"], "register_tenant")
                raise
            _install_default_modules_async(tenant_id)

            # 5. Tenant storage: Orion-LD database + API key. The user can
            #    already log in, so a failure is logged for the platform admin
            #    to re-provision instead of blocking the registration.
            provisioning = webhook_service.provision_tenant_core(tenant_id, plan_info)
            if not provisioning.ok:
                logger.error(
                    f"Tenant {tenant_id} provisioned with errors: "
                    f"{'; '.join(provisioning.errors)}"
                )
            api_key = provisioning.api_key

            # 6. Welcome email and admin notification, without holding the response
            if api_key:
                _send_email_async(
                    "/send/welcome",
                    {
                        "email": email.lower(),
                        "farmer_name": (
                            data.get("first_name")
                            or data.get("firstName")
                            or email.split("@")[0]
                        ),
                        "farm_name": organization_name,
                        "tenant_id": tenant_id,
                    },
                    purpose="welcome",
                )
            _send_email_async(
                "/email/support-welcome",
                {"email": email.lower()},
                purpose="support-welcome",
            )
            _send_email_async(
                "/email/activation-success",
                {
                    "user_email": email.lower(),
                    "tenant_id": tenant_id,
                    "tenant_name": organization_name,
                    "plan": plan_lower,
                    "activation_code": plan_info.get(
                        "code", f"TRIAL-{secrets.token_hex(4).upper()}"
                    ),
                    "platform_email": PLATFORM_EMAIL,
                    "tenant_admin_email": email.lower(),
                },
                purpose="activation-success",
            )

            logger.info(f"Onboarding successful: Tenant {tenant_id} created for {email}")

            return jsonify(
                {
                    "success": True,
                    "tenant_id": tenant_id,
                    "message": "Account created successfully. You can now log in.",
                }
            ), 201

        except AccountExistsError:
            conn.rollback()
            return jsonify({"error": "El email ya está registrado",
                            "error_code": "EMAIL_EXISTS"}), 409
        except TenantExistsError:
            conn.rollback()
            return jsonify({"error": "Organization name already registered",
                            "error_code": "TENANT_EXISTS"}), 409
        except Exception as e:
            conn.rollback()
            logger.error(f"Onboarding failed for {email}: {str(e)}")
            return _internal_error(e, "register_tenant.provision", user_message="Provisioning failed")  # noqa: E501
        finally:
            conn.close()

    except Exception as e:
        logger.error(f"Error in registration endpoint: {e}")
        return jsonify({"error": "Internal server error"}), 500


def handle_tenant_deleted(tenant_id: str, payload: dict[str, Any]) -> tuple:
    """Handle tenant deletion event"""
    try:
        # Defence in depth: even though `keycloak_webhook` now validates the
        # tenant_id, this helper is still a public entry point in module scope.
        if not _is_valid_tenant_id(tenant_id):
            logger.warning(f"Refusing tenant deletion with invalid tenant_id: {tenant_id!r}")
            return jsonify({"error": "Invalid tenant_id format"}), 400

        # Tenants own no cluster resources any more, so there is nothing to
        # remove here. Tenant data in PostgreSQL and Orion-LD is handled by
        # the platform-admin deletion flow, not by this identity event.
        logger.info(f"Tenant deletion acknowledged for: {tenant_id}")
        return jsonify({"message": "Tenant deletion processed"}), 200

    except Exception as e:
        logger.error(f"Error handling tenant deletion for {tenant_id}: {e}")
        return jsonify({"error": "Failed to process tenant deletion"}), 500


# =============================================================================
# n8n Provisioning — Internal endpoints called by billing module
# =============================================================================
# The billing module forwards n8n-related Stripe events here.
# These call the n8n-nkz backend internal endpoints for provisioning lifecycle.


@app.route(
    "/internal/billing/tenants/<tenant_id>/n8n/provision",
    methods=["POST"],
)
@limiter.exempt
def internal_n8n_provision(tenant_id):
    """Forward Stripe checkout.session.completed -> n8n-nkz provision."""
    if not _verify_internal_billing_secret():
        return jsonify({"error": "Unauthorized"}), 401

    if not tenant_id or not re.match(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$", tenant_id):
        return jsonify({"error": "Invalid tenant_id"}), 400

    data = request.get_json(silent=True) or {}
    stripe_sub_id = data.get("stripe_subscription_id")

    try:
        resp = requests.post(
            f"{N8N_NKZ_SERVICE_URL}/internal/n8n/provision",
            json={
                "tenant_id": tenant_id,
                "stripe_subscription_id": stripe_sub_id,
            },
            headers={
                "X-Internal-Billing-Secret": (os.getenv("INTERNAL_BILLING_SECRET") or ""),
                "Content-Type": "application/json",
            },
            timeout=120,
        )
        if resp.status_code >= 400:
            logger.error(f"n8n provision failed for {tenant_id}: {resp.status_code} {resp.text}")
            return jsonify({"error": f"n8n provision failed: {resp.text}"}), 502
        return jsonify(resp.json()), resp.status_code
    except Exception as e:
        logger.error(f"n8n provision error for {tenant_id}: {e}")
        return _internal_error(e, "n8n_provision", status=502, user_message="n8n provision failed")


@app.route(
    "/internal/billing/tenants/<tenant_id>/n8n/suspension-event",
    methods=["POST"],
)
@limiter.exempt
def internal_n8n_suspension_event(tenant_id):
    """Forward Stripe payment lifecycle events -> n8n-nkz suspension handler."""
    if not _verify_internal_billing_secret():
        return jsonify({"error": "Unauthorized"}), 401

    if not tenant_id or not re.match(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$", tenant_id):
        return jsonify({"error": "Invalid tenant_id"}), 400

    data = request.get_json(silent=True) or {}
    event = data.get("event", "")

    if event not in ("suspend", "reactivate", "grace_period"):
        return jsonify({"error": f"Invalid event: {event}"}), 400

    try:
        resp = requests.post(
            f"{N8N_NKZ_SERVICE_URL}/internal/n8n/suspension-event",
            json={
                "tenant_id": tenant_id,
                "event": event,
            },
            headers={
                "X-Internal-Billing-Secret": (os.getenv("INTERNAL_BILLING_SECRET") or ""),
                "Content-Type": "application/json",
            },
            timeout=30,
        )
        if resp.status_code >= 400:
            logger.error(
                f"n8n suspension event failed for {tenant_id}: "
                f"{resp.status_code} {resp.text}"
            )
            return jsonify({"error": f"n8n event failed: {resp.text}"}), 502
        return jsonify(resp.json()), resp.status_code
    except Exception as e:
        logger.error(f"n8n suspension event error for {tenant_id}: {e}")
        return _internal_error(e, "n8n_provision", status=502, user_message="n8n provision failed")


def _migrate_001_scopes_column(conn):
    """Add scopes column to api_keys if it doesn't exist (jsonb for compatibility)."""
    cur = conn.cursor()
    cur.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'api_keys' AND column_name = 'scopes'
            ) THEN
                ALTER TABLE api_keys ADD COLUMN scopes JSONB NOT NULL DEFAULT '[]';
            END IF;
        END $$;
    """)
    cur.execute("""
        UPDATE api_keys
        SET scopes = '["timeseries"]'::jsonb
        WHERE key_type = 'pat' AND (scopes IS NULL OR scopes = '[]' OR scopes = '{}');
    """)
    conn.commit()
    cur.close()


if __name__ == "__main__":
    logger.info("Starting Enhanced Tenant Webhook Service")
    logger.info(f"Keycloak URL: {KEYCLOAK_URL}")
    logger.info(f"Keycloak Realm: {KEYCLOAK_REALM}")
    logger.info(
        f"WooCommerce Integration: {'Enabled' if WOOCOMMERCE_WEBHOOK_SECRET else 'Disabled'}"
    )  # noqa: E501

    # Run startup migrations
    if POSTGRES_URL:
        try:
            conn = psycopg2.connect(POSTGRES_URL, cursor_factory=RealDictCursor)
            _migrate_001_scopes_column(conn)
            conn.close()
            logger.info("Startup migrations completed successfully")
        except Exception as e:
            logger.error(f"Startup migration failed: {e}")
    else:
        logger.warning("POSTGRES_URL not configured, skipping startup migrations")

    # Graceful shutdown on rolling deploys (SIGTERM) / Ctrl-C (SIGINT)
    def _graceful_shutdown(signum, frame):
        logger.info(f"Received signal {signum}, shutting down tenant-webhook")
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, _graceful_shutdown)
    signal.signal(signal.SIGINT, _graceful_shutdown)

    # Run the Flask app
    app.run(
        host="0.0.0.0",
        port=int(os.getenv("PORT", 8080)),
        debug=os.getenv("DEBUG", "false").lower() == "true",
    )
