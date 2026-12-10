"""Datalogger link: secrets and the two gates (internal secret, logger credential).

A pairing code and a logger credential are random secrets; only their sha256 hash is
stored. `lookup_by_hash` is the only place that reads a row before the tenant is known,
through the hash-lookup row-level-security policy of migration 125; the tenant of a
logger always comes from the credential row, never from a request header.

Nothing here logs a code, a credential or a hash.
"""
import hashlib
import hmac
import logging
import os
import secrets
from dataclasses import dataclass
from typing import Optional

from flask import request
from psycopg2.extras import RealDictCursor

from dataloggers import ApiError
from db_helper import get_db_connection_simple, get_db_connection_with_tenant, return_db_connection

logger = logging.getLogger(__name__)

CREDENTIAL_HEADER = "X-Datalogger-Credential"
CREDENTIAL_PREFIX = "nkz_dl_"
PAIRING_TTL_S = 900

_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford base32: no I, L, O, U
_CODE_PREFIX = "NKZ"
_CODE_LEN = 16
_MAX_CREDENTIAL_LEN = 256

# The only two lookups allowed; whole statements, so nothing from a caller reaches the SQL.
_LOOKUPS = {
    ("iot_datalogger_credentials", "credential_hash"):
        "SELECT * FROM iot_datalogger_credentials WHERE credential_hash = %s",
    ("iot_datalogger_pairing_codes", "code_hash"):
        "SELECT * FROM iot_datalogger_pairing_codes WHERE code_hash = %s",
}


@dataclass(frozen=True)
class LinkIdentity:
    datalogger_id: str
    tenant: str


def hash_secret(normalised: str) -> str:
    return hashlib.sha256(normalised.encode("utf-8")).hexdigest()


def new_pairing_code() -> tuple:
    """(`NKZ-XXXX-XXXX-XXXX-XXXX`, hash of the 16 normalised characters): 80 random bits."""
    number = int.from_bytes(secrets.token_bytes(10), "big")
    body = "".join(_ALPHABET[(number >> (5 * i)) & 31] for i in reversed(range(_CODE_LEN)))
    code = _CODE_PREFIX + "".join("-" + body[i:i + 4] for i in range(0, _CODE_LEN, 4))
    return code, hash_secret(body)


def normalise_pairing_code(text) -> Optional[str]:
    """The 16 code characters of what a person typed, or None when it cannot be a code."""
    if not isinstance(text, str) or len(text) > 64:
        return None
    compact = "".join(text.upper().replace("-", " ").split())
    if len(compact) == len(_CODE_PREFIX) + _CODE_LEN and compact.startswith(_CODE_PREFIX):
        compact = compact[len(_CODE_PREFIX):]
    if len(compact) != _CODE_LEN or any(c not in _ALPHABET for c in compact):
        return None
    return compact


def new_credential() -> tuple:
    raw = CREDENTIAL_PREFIX + secrets.token_urlsafe(32)
    return raw, hash_secret(raw)


def lookup_by_hash(table: str, column: str, value_hash: str) -> Optional[dict]:
    """The single row of `table` whose `column` equals `value_hash`, found without a tenant.

    One transaction on a pooled connection: the tenant setting is blanked and the lookup hash
    set, both transaction-local; then the row is read and the transaction rolled back, so no
    setting survives on the pooled connection. `table`/`column` must be one of two known pairs.
    """
    sql = _LOOKUPS.get((table, column))
    if sql is None:
        raise ValueError("lookup not allowed")
    conn = get_db_connection_simple()
    if conn is None:
        raise RuntimeError("Database connection pool not available")
    try:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT set_config('app.current_tenant', %s, true)", ("",))
        cur.execute("SELECT set_config('app.datalogger_lookup_hash', %s, true)", (value_hash,))
        cur.execute(sql, (value_hash,))
        row = cur.fetchone()
        return dict(row) if row else None
    finally:
        try:
            conn.rollback()
        finally:
            return_db_connection(conn)


def resolve_credential(raw) -> Optional[LinkIdentity]:
    """The datalogger a credential belongs to, or None (unknown, malformed, revoked).

    The tenant is the one stored on the credential row; no request header is read.
    """
    if not isinstance(raw, str) or not raw.startswith(CREDENTIAL_PREFIX) \
            or len(raw) > _MAX_CREDENTIAL_LEN:
        return None
    value_hash = hash_secret(raw)
    row = lookup_by_hash("iot_datalogger_credentials", "credential_hash", value_hash)
    if not row:
        return None
    stored = row.get("credential_hash")
    if not isinstance(stored, str) or not hmac.compare_digest(stored.encode(), value_hash.encode()):
        return None
    tenant, dl_id = row.get("tenant_id"), str(row.get("datalogger_id"))
    if not tenant:
        return None
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT status FROM iot_dataloggers WHERE id = %s AND tenant_id = %s",
                    (dl_id, tenant))
        found = cur.fetchone()
        conn.rollback()
    if not found or found["status"] != "active":
        return None
    return LinkIdentity(dl_id, tenant)


def require_gateway() -> None:
    """Only the gateway may call the link routes: `X-Internal-Service-Secret` must match.

    A missing or wrong secret is a fault between two services, not a verdict on the logger's
    credential: it answers `503 {"error": "gateway_auth"}` and logs one ERROR line (whether the
    expected secret is configured and whether a header came; never a value).
    """
    expected = os.getenv("INTERNAL_SERVICE_SECRET", "")
    provided = request.headers.get("X-Internal-Service-Secret", "")
    if not expected or not hmac.compare_digest(provided.encode(), expected.encode()):
        logger.error("internal secret check failed: expected_configured=%s header_presented=%s",
                     bool(expected), bool(provided))
        raise ApiError(503, "gateway_auth")
