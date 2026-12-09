"""Datalogger link: pairing codes and the credential issued when one is redeemed.

An installer asks for a one-time code (`create_pairing_code`); the logger redeems it through the
gateway (`redeem_pairing_code`) and receives its credential, the tenant apikey, the broker
endpoint and, only when the code says so, a new MQTT password.

Redemption order, and what a failure leaves behind:

  1. validate the input, look the code up by hash, read the apikey and the broker endpoint
     (read-only: a failure here changes nothing);
  2. in one transaction on the code's tenant: lock the datalogger, consume the code with a
     single `UPDATE ... WHERE used_at IS NULL AND expires_at > now() RETURNING` (zero rows means
     somebody else won), then refuse the "keep password" case when the logger names another
     MQTT user: 409 and a rollback, so the code stays valid;
  3. only the winner issues a new MQTT password (`dataloggers.rotate_datalogger`);
  4. in one transaction: store the credential hash and the link row.

A failure in 3 or 4 gives the code back (`used_at = NULL`), so the logger asks again with the
same code. If even that fails, the code stays used and the installer creates a fresh one: no
step ever leaves the logger without a way to pair again. A datalogger revoked while pairing
runs is the one case that does not give the code back.

Every failure of a code, whatever the reason, is the same `pairing_failed`. A database error is
never turned into that answer: it propagates and the route answers 5xx.

Nothing here logs a code, a credential, a hash or a password.
"""
import hmac
import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

from psycopg2.extras import Json, RealDictCursor

import dataloggers
import link_auth
from dataloggers import ApiError
from db_helper import get_db_connection_with_tenant

logger = logging.getLogger(__name__)

_MAX_FIELD = 128


def _pairing_failed() -> ApiError:
    return ApiError(401, "pairing_failed")


def _uuid(value) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, AttributeError, TypeError):
        raise ApiError(404, "Datalogger not found")


def _datalogger(cur, tenant: str, dl_id: str) -> Optional[dict]:
    cur.execute("SELECT id, mqtt_username, status FROM iot_dataloggers "
                "WHERE id = %s AND tenant_id = %s FOR UPDATE", (dl_id, tenant))
    return cur.fetchone()


def _has_devices(cur, tenant: str, dl_id: str) -> bool:
    cur.execute("SELECT device_urn FROM iot_datalogger_devices "
                "WHERE tenant_id = %s AND datalogger_id = %s", (tenant, dl_id))
    return bool(cur.fetchall())


# -- installer side ---------------------------------------------------------

@dataloggers.in_step("db", "Database error")
def create_pairing_code(tenant: str, dl_id: str, issue_mqtt_password: Optional[bool], user: str) -> dict:
    """A new one-time code; earlier unused codes of the logger stop working.

    The default is to issue a new MQTT password when the logger publishes nothing yet, and to
    keep the current one otherwise. A logger that was revoked always gets a new password
    (`mqtt_password_reissue_required`, set by `drop_credential(revoked=True)`): the old one
    may be in unknown hands. A plain loss of the credential does not force it.
    """
    dl_id = _uuid(dl_id)
    code, code_hash = link_auth.new_pairing_code()
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        dataloggers.require_active_tenant(cur, tenant)
        row = _datalogger(cur, tenant, dl_id)
        if not row:
            raise ApiError(404, "Datalogger not found")
        if row["status"] != "active":
            raise ApiError(409, "Datalogger is revoked")
        cur.execute("SELECT mqtt_password_reissue_required FROM iot_datalogger_links "
                    "WHERE datalogger_id = %s AND tenant_id = %s", (dl_id, tenant))
        link = cur.fetchone()
        forced = bool(link and link["mqtt_password_reissue_required"])
        default = not _has_devices(cur, tenant, dl_id)
        issue = True if forced else (default if issue_mqtt_password is None else bool(issue_mqtt_password))
        cur.execute("DELETE FROM iot_datalogger_pairing_codes "
                    "WHERE datalogger_id = %s AND tenant_id = %s AND used_at IS NULL", (dl_id, tenant))
        cur.execute("INSERT INTO iot_datalogger_pairing_codes "
                    "(datalogger_id, tenant_id, code_hash, issue_mqtt_password, created_by, expires_at) "
                    "VALUES (%s, %s, %s, %s, %s, now() + make_interval(secs => %s)) RETURNING expires_at",
                    (dl_id, tenant, code_hash, issue, user, link_auth.PAIRING_TTL_S))
        expires_at = cur.fetchone()["expires_at"]
        conn.commit()
    return {"code": code, "expiresAt": expires_at.isoformat(),
            "issueMqttPassword": issue, "defaultIssueMqttPassword": default}


def drop_credential(cur, tenant: str, dl_id: str, revoked: bool = False) -> None:
    """In the caller's transaction: the logger's credential and its unused codes are gone.

    With `revoked`, a paired logger (a link row exists) is also marked so that its next pairing
    issues a new MQTT password. The caller commits or rolls back with its own change.
    """
    cur.execute("DELETE FROM iot_datalogger_credentials WHERE datalogger_id = %s AND tenant_id = %s",
                (dl_id, tenant))
    cur.execute("DELETE FROM iot_datalogger_pairing_codes "
                "WHERE datalogger_id = %s AND tenant_id = %s AND used_at IS NULL", (dl_id, tenant))
    if revoked:
        cur.execute("UPDATE iot_datalogger_links SET mqtt_password_reissue_required = true "
                    "WHERE datalogger_id = %s AND tenant_id = %s", (dl_id, tenant))


# -- logger side ------------------------------------------------------------

def _checked_request(code_text, install_id, mqtt_username, software):
    """(normalised code, install id, mqtt username or None, software) or None when malformed."""
    normalised = link_auth.normalise_pairing_code(code_text)
    if normalised is None:
        return None
    if not isinstance(install_id, str) or not install_id or len(install_id) > _MAX_FIELD:
        return None
    if mqtt_username is not None and (not isinstance(mqtt_username, str) or len(mqtt_username) > _MAX_FIELD):
        return None
    if not isinstance(software, dict):
        return None
    name, version = software.get("name"), software.get("version")
    if not all(isinstance(v, str) and 0 < len(v) <= _MAX_FIELD for v in (name, version)):
        return None
    return normalised, install_id, mqtt_username, {"name": name, "version": version}


def _unexpired(value) -> bool:
    if not isinstance(value, datetime):
        return False
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value > datetime.now(timezone.utc)


def _give_back(tenant: str, code_id: str, dl_id: str, step: str) -> None:
    """Make the code usable again after a later step failed; never raises."""
    try:
        with get_db_connection_with_tenant(tenant) as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute("UPDATE iot_datalogger_pairing_codes SET used_at = NULL "
                        "WHERE id = %s AND tenant_id = %s", (code_id, tenant))
            conn.commit()
        logger.warning("pairing aborted, code given back: datalogger=%s step=%s", dl_id, step)
    except Exception as exc:
        logger.critical("pairing aborted, code NOT given back: datalogger=%s step=%s error=%s",
                        dl_id, step, type(exc).__name__)


def redeem_pairing_code(code_text, install_id, mqtt_username, software) -> dict:
    request = _checked_request(code_text, install_id, mqtt_username, software)
    if request is None:
        raise _pairing_failed()
    normalised, install_id, mqtt_username, software = request
    code_hash = link_auth.hash_secret(normalised)

    row = link_auth.lookup_by_hash("iot_datalogger_pairing_codes", "code_hash", code_hash)
    if not row:
        raise _pairing_failed()
    stored = row.get("code_hash")
    if not isinstance(stored, str) or not hmac.compare_digest(stored.encode(), code_hash.encode()):
        raise _pairing_failed()
    tenant = row.get("tenant_id")
    if not isinstance(tenant, str) or not tenant or row.get("used_at") is not None \
            or not _unexpired(row.get("expires_at")):
        raise _pairing_failed()
    code_id, dl_id = str(row["id"]), str(row["datalogger_id"])

    # Read-only preconditions, before the code is touched.
    endpoint = dataloggers.mqtt_endpoint_for_devices()
    if not endpoint.get("configured"):
        raise ApiError(502, "MQTT endpoint not configured", "mqtt_endpoint")
    apikey = dataloggers.get_apikey(tenant)

    # Step 2: consume the code.
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        dl = _datalogger(cur, tenant, dl_id)
        if not dl or dl["status"] != "active":
            conn.rollback()
            raise _pairing_failed()
        cur.execute("UPDATE iot_datalogger_pairing_codes SET used_at = now() "
                    "WHERE id = %s AND tenant_id = %s AND used_at IS NULL AND expires_at > now() "
                    "RETURNING issue_mqtt_password", (code_id, tenant))
        won = cur.fetchone()
        if not won:
            conn.rollback()
            raise _pairing_failed()
        issue = bool(won["issue_mqtt_password"])
        if not issue and mqtt_username != dl["mqtt_username"]:
            conn.rollback()  # undoes the consumption: a valid code, the wrong logger
            raise ApiError(409, "mqtt_username_mismatch")
        conn.commit()
    username = dl["mqtt_username"]

    # Step 3: a new MQTT password, only by the winner.
    password = None
    if issue:
        try:
            password = dataloggers.rotate_datalogger(tenant, dl_id)["password"]
        except Exception:
            _give_back(tenant, code_id, dl_id, "rotate")
            raise

    # Step 4: credential and link.
    credential, credential_hash = link_auth.new_credential()
    revoked = False
    try:
        with get_db_connection_with_tenant(tenant) as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            current = _datalogger(cur, tenant, dl_id)
            if not current or current["status"] != "active":
                conn.rollback()
                revoked = True
            else:
                state = "declared_only" if _has_devices(cur, tenant, dl_id) else "platform"
                cur.execute("INSERT INTO iot_datalogger_credentials (datalogger_id, tenant_id, credential_hash) "
                            "VALUES (%s, %s, %s) ON CONFLICT (datalogger_id) DO UPDATE "
                            "SET credential_hash = EXCLUDED.credential_hash, issued_at = now()",
                            (dl_id, tenant, credential_hash))
                cur.execute("INSERT INTO iot_datalogger_links "
                            "(datalogger_id, tenant_id, install_id, software, routing_state) "
                            "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (datalogger_id) DO UPDATE "
                            "SET install_id = EXCLUDED.install_id, software = EXCLUDED.software, "
                            "paired_at = now(), mqtt_password_reissue_required = "
                            "iot_datalogger_links.mqtt_password_reissue_required AND NOT %s "
                            "RETURNING routing_state",
                            (dl_id, tenant, install_id, Json(software), state, issue))
                routing_state = cur.fetchone()["routing_state"]
                conn.commit()
    except Exception:
        _give_back(tenant, code_id, dl_id, "store")
        raise
    if revoked:
        raise _pairing_failed()
    return {"dataloggerId": dl_id, "credential": credential, "apikey": apikey,
            "mqtt": {"host": endpoint["host"], "port": endpoint["port"],
                     "username": username, "password": password},
            "routingState": routing_state}
