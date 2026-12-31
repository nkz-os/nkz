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
same code, unless the code expired or was superseded meanwhile (a new code, an unpair or a revoke
expires a consumed code). If even that fails, the code stays used and the installer creates a fresh one: no
step ever leaves the logger without a way to pair again. A datalogger revoked while pairing
runs, or whose code was expired in place before step 4 (see `_still_consumed`), is refused without
giving the code back.

Bounded in time, so the answer comes before the gateway and the logger give up (see
PAIR_DEADLINE_S). Until the rotation of step 3 the redemption can stop cleanly: too little time left
or a busy logger row answers 503 `pairing_busy` and the code is usable again. After it, the last
step gets the rest of the deadline. 503 is only answered when the code really was given back;
otherwise the answer is `pairing_failed` and the installer asks for a new code. The clock starts
when the request reaches this service: time queued before that is not seen here, so a redemption
that waited too long can still complete after the gateway gave up, with the new password lost.
The next code does not force a new password in that case (the pairing landed after the rotation):
the installer has to ask for one.

Every failure of a code, whatever the reason, is the same `pairing_failed`. A database error is
never turned into that answer: it propagates and the route answers 5xx.

A declaration (`save_declaration`) is admin metadata in PostgreSQL only: nothing is written to the
context broker. A sensor or output that left the declaration is marked `declared = false`, and deleted
(`_prune_and_mark`) only when it never carried anything: not placed, not assigned, never routed. For a
logger in `platform` state it is followed by `link_routing.rebuild` (also after a same-hash resend,
so a build that failed is retried by the logger's next resend); a `declared_only` logger gets no
document until `activate`.

Nothing here logs a code, a credential, a hash or a password.
"""
import hmac
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Optional

from psycopg2 import errors as pg_errors
from psycopg2.extras import Json, RealDictCursor

import dataloggers
import deployments
import link_auth
import link_db
import link_proposals
import link_routing
import link_wire
from dataloggers import ApiError
from db_helper import get_db_connection_with_tenant

logger = logging.getLogger(__name__)

_MAX_FIELD = 128

# One absolute deadline for the redemption, counted from the moment it reaches this service, so it
# answers before the gateway and the logger give up (30 s each). The rotation of step 3 is the point
# of no return: before it the redemption stops with the code unused (503 `pairing_busy`); after it the
# last step gets whatever time is left. What the rotation can take: the tenant's advisory lock and the
# logger row (LOCK_WAIT_S each) and one broker command (connect, subscribe and response, 5 s each).
# Not bounded here: the database connection itself, name resolution, and time spent queued before the
# request reaches this service.
PAIR_DEADLINE_S = 25.0
LOCK_WAIT_S = 2.0
BROKER_COMMAND_S = 15.0
STORE_NEEDS_S = 2.0
ROTATE_NEEDS_S = 2 * LOCK_WAIT_S + BROKER_COMMAND_S
CONSUME_NEEDS_S = ROTATE_NEEDS_S + STORE_NEEDS_S  # a code that issues a new password
KEEP_NEEDS_S = LOCK_WAIT_S + STORE_NEEDS_S  # a code that keeps it: no rotation
GIVE_BACK_LOCK_S = 5.0
_clock = time.monotonic
# A consumed code stays this redemption's code for this long after its natural end, so a slow
# redemption that consumed it in its last seconds is not refused by the clock. Larger than the worst
# case above. The same grace in `_expire_consumed_codes` keeps a new code, an unpair or a revoke
# after the natural end able to stop it.
EXPIRY_GRACE_S = 120


def _pairing_failed() -> ApiError:
    return ApiError(401, "pairing_failed")


def _busy(step: str) -> ApiError:
    """503: the redemption stopped before it could be finished in time; the code is unused, so the
    logger retries with the same one."""
    return ApiError(503, "pairing_busy", step)


def _lock_timeout(cur, seconds: float) -> None:
    """In the caller's transaction: no lock wait (row or advisory) lasts longer than `seconds`."""
    cur.execute("SELECT set_config('lock_timeout', %s, true)", (_ms(seconds),))


def _ms(seconds: float) -> str:
    return f"{max(int(seconds * 1000), 1)}ms"


def _left(started: float) -> float:
    return PAIR_DEADLINE_S - (_clock() - started)


def _uuid(value) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, AttributeError, TypeError):
        raise ApiError(404, "Datalogger not found")


def _datalogger(cur, tenant: str, dl_id: str) -> Optional[dict]:
    """The datalogger row, locked. `FOR NO KEY UPDATE`: no key column changes here, and the foreign-key
    checks of the link tables (`FOR KEY SHARE` on this row) do not wait for it."""
    cur.execute("SELECT id, mqtt_username, status FROM iot_dataloggers "
                "WHERE id = %s AND tenant_id = %s FOR NO KEY UPDATE", (dl_id, tenant))
    return cur.fetchone()


def _has_devices(cur, tenant: str, dl_id: str) -> bool:
    cur.execute("SELECT device_urn FROM iot_datalogger_devices "
                "WHERE tenant_id = %s AND datalogger_id = %s", (tenant, dl_id))
    return bool(cur.fetchall())


# -- installer side ---------------------------------------------------------

@dataloggers.in_step("db", "Database error")
def create_pairing_code(tenant: str, dl_id: str, issue_mqtt_password: Optional[bool], user: str) -> dict:
    """A new one-time code; every earlier code of the logger stops working.

    Unused codes are deleted; a consumed code that has not expired yet (a redemption may still be
    in flight) is expired in place, so a later `_give_back` cannot bring it back.

    The default is to issue a new MQTT password when the logger publishes nothing yet, and to
    keep the current one otherwise. A logger that was revoked always gets a new password
    (`mqtt_password_reissue_required`, set by `drop_credential(revoked=True)`): the old one
    may be in unknown hands. So does a logger whose broker password changed after its last pairing
    (`_rotated_since_paired`): a redemption that rotated and was then refused, or a rotation from the
    screen, may have left the logger with a password the broker no longer takes. A plain loss of the
    credential does not force it.
    """
    dl_id = _uuid(dl_id)
    code, code_hash = link_auth.new_pairing_code()
    with link_db.refusing_after(get_db_connection_with_tenant(tenant)) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        dataloggers.require_active_tenant(cur, tenant)
        row = _datalogger(cur, tenant, dl_id)
        if not row:
            raise ApiError(404, "Datalogger not found")
        if row["status"] != "active":
            raise ApiError(409, "Datalogger is revoked")
        cur.execute("SELECT mqtt_password_reissue_required, paired_at FROM iot_datalogger_links "
                    "WHERE datalogger_id = %s AND tenant_id = %s", (dl_id, tenant))
        link = cur.fetchone()
        cur.execute("SELECT credentials_rotated_at FROM iot_dataloggers WHERE id = %s AND tenant_id = %s",
                    (dl_id, tenant))
        rotated_at = cur.fetchone()["credentials_rotated_at"]
        forced = bool(link and link["mqtt_password_reissue_required"]) or _rotated_since_paired(rotated_at, link)
        default = not _has_devices(cur, tenant, dl_id)
        issue = True if forced else (default if issue_mqtt_password is None else bool(issue_mqtt_password))
        cur.execute("DELETE FROM iot_datalogger_pairing_codes "
                    "WHERE datalogger_id = %s AND tenant_id = %s AND used_at IS NULL", (dl_id, tenant))
        _expire_consumed_codes(cur, tenant, dl_id)
        cur.execute("INSERT INTO iot_datalogger_pairing_codes "
                    "(datalogger_id, tenant_id, code_hash, issue_mqtt_password, created_by, expires_at) "
                    "VALUES (%s, %s, %s, %s, %s, now() + make_interval(secs => %s)) RETURNING expires_at",
                    (dl_id, tenant, code_hash, issue, user, link_auth.PAIRING_TTL_S))
        expires_at = cur.fetchone()["expires_at"]
        conn.commit()
    return {"code": code, "expiresAt": expires_at.isoformat(),
            "issueMqttPassword": issue, "defaultIssueMqttPassword": default}


def _rotated_since_paired(rotated_at, link: Optional[dict]) -> bool:
    """The broker password changed after the last pairing landed, or on a logger never paired."""
    if rotated_at is None:
        return False
    paired_at = link.get("paired_at") if link else None
    return paired_at is None or rotated_at > paired_at


def _expire_consumed_codes(cur, tenant: str, dl_id: str) -> None:
    """In the caller's transaction: consumed codes of the logger that are still within their
    lifetime, or ended less than EXPIRY_GRACE_S ago, expire now (a code past its natural end gets a
    new `expires_at`, so `_still_consumed` no longer matches it). The row stays as the trace of a
    redemption."""
    cur.execute("UPDATE iot_datalogger_pairing_codes SET expires_at = now() "
                "WHERE datalogger_id = %s AND tenant_id = %s AND used_at IS NOT NULL "
                "AND expires_at > now() - make_interval(secs => %s)", (dl_id, tenant, EXPIRY_GRACE_S))


def drop_credential(cur, tenant: str, dl_id: str, revoked: bool = False) -> None:
    """In the caller's transaction: the logger's credential and its codes are gone.

    Unused codes are deleted; consumed codes still within their lifetime expire now.

    With `revoked`, a paired logger (a link row exists) is also marked so that its next pairing
    issues a new MQTT password. The caller commits or rolls back with its own change.
    """
    cur.execute("DELETE FROM iot_datalogger_credentials WHERE datalogger_id = %s AND tenant_id = %s",
                (dl_id, tenant))
    cur.execute("DELETE FROM iot_datalogger_pairing_codes "
                "WHERE datalogger_id = %s AND tenant_id = %s AND used_at IS NULL", (dl_id, tenant))
    _expire_consumed_codes(cur, tenant, dl_id)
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


def _give_back(tenant: str, code_id: str, dl_id: str, step: str, lock_s: float = GIVE_BACK_LOCK_S) -> bool:
    """Make the code usable again after a later step failed; never raises.

    Serialised with the expiry: the transaction first takes the logger row lock that
    `create_pairing_code`, `drop_credential` and the last redemption step take (same statement,
    `_datalogger`), so it never interleaves with their two-statement expiry. Lock order everywhere:
    logger row, then code rows. Only a code that has not expired by the wall clock
    (`clock_timestamp()`, not the transaction start) is re-opened: a newer code, an unpair or a
    revoke expires the consumed one meanwhile, and it must stay dead. True when a row was re-opened.
    """
    try:
        with get_db_connection_with_tenant(tenant) as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            _lock_timeout(cur, lock_s)
            reopened = False
            if _datalogger(cur, tenant, dl_id):
                cur.execute("UPDATE iot_datalogger_pairing_codes SET used_at = NULL "
                            "WHERE id = %s AND tenant_id = %s AND expires_at > clock_timestamp()",
                            (code_id, tenant))
                reopened = cur.rowcount == 1
            conn.commit()
    except Exception as exc:
        logger.critical("pairing aborted, code NOT given back: datalogger=%s step=%s error=%s",
                        dl_id, step, type(exc).__name__)
        return False
    if reopened:
        logger.warning("pairing aborted, code given back: datalogger=%s step=%s", dl_id, step)
    else:
        logger.warning("pairing aborted, code not given back (expired or superseded): datalogger=%s step=%s",
                       dl_id, step)
    return reopened


def _still_consumed(cur, tenant: str, code_id: str, expires_at) -> bool:
    """Under the logger row lock: the code is still this redemption's consumed code (same
    `expires_at` as when it was read) and ended less than EXPIRY_GRACE_S ago by the wall clock."""
    cur.execute("SELECT 1 FROM iot_datalogger_pairing_codes WHERE id = %s AND tenant_id = %s "
                "AND used_at IS NOT NULL AND expires_at = %s "
                "AND expires_at > clock_timestamp() - make_interval(secs => %s)",
                (code_id, tenant, expires_at, EXPIRY_GRACE_S))
    return cur.fetchone() is not None


def _consume(tenant: str, code_id: str, dl_id: str, mqtt_username, lock_s: float) -> tuple:
    """Step 2, one transaction: (logger row, issue a new password?) once the code is this
    redemption's. Lock waits end after `lock_s` (`LockNotAvailable`, nothing changed)."""
    with link_db.refusing_after(get_db_connection_with_tenant(tenant)) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        _lock_timeout(cur, lock_s)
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
    return dl, issue


def _busy_unless_spent(code_hash: str, dl_id: str, why: str) -> ApiError:
    """Stopped before this redemption used the code: «retry with the same code» only while the code is
    still usable. Another redemption of the same code may have used it meanwhile (one that commits
    right after this read is not seen)."""
    again = link_auth.lookup_by_hash("iot_datalogger_pairing_codes", "code_hash", code_hash)
    if not again or again.get("used_at") is not None or not _unexpired(again.get("expires_at")):
        logger.warning("pairing refused, the code is no longer usable: datalogger=%s step=%s", dl_id, why)
        return _pairing_failed()
    return _busy(why)


def _give_back_lock(started: float) -> float:
    return max(min(GIVE_BACK_LOCK_S, _left(started)), 1.0)


def _stopped(tenant: str, code_id: str, dl_id: str, at: str, why: str, started: float) -> ApiError:
    """The redemption stops at `at`: 503 «retry with the same code» only when the code is usable
    again; when it could not be given back, the same refusal as any spent code (a new code)."""
    if _give_back(tenant, code_id, dl_id, at, _give_back_lock(started)):
        return _busy(why)
    return _pairing_failed()


def redeem_pairing_code(code_text, install_id, mqtt_username, software) -> dict:
    started = _clock()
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
    code_expires_at = row["expires_at"]

    # Read-only preconditions, before the code is touched.
    endpoint = dataloggers.mqtt_endpoint_for_devices()
    if not endpoint.get("configured"):
        raise ApiError(502, "MQTT endpoint not configured", "mqtt_endpoint")
    apikey = dataloggers.get_apikey(tenant)

    # Step 2: consume the code, only when the rest still fits in the deadline.
    needs = CONSUME_NEEDS_S if row.get("issue_mqtt_password") else KEEP_NEEDS_S
    left = _left(started)
    if left - needs < 0.1:
        logger.warning("pairing stopped before the code was used, too little time left: datalogger=%s", dl_id)
        raise _busy_unless_spent(code_hash, dl_id, "deadline")
    try:
        dl, issue = _consume(tenant, code_id, dl_id, mqtt_username, min(LOCK_WAIT_S, left - needs))
    except pg_errors.LockNotAvailable:
        logger.warning("pairing stopped before the code was used, datalogger row busy: datalogger=%s", dl_id)
        raise _busy_unless_spent(code_hash, dl_id, "lock") from None
    username = dl["mqtt_username"]

    # Step 3: a new MQTT password, only by the winner; the point of no return. It starts only when
    # it and the last step still fit. A broker that lost the account is not repaired here (four more
    # broker commands): the code is given back and the screen's rotation rebuilds the account.
    password = None
    if issue:
        lock_s = min(LOCK_WAIT_S, (_left(started) - BROKER_COMMAND_S - STORE_NEEDS_S) / 2)
        if lock_s < 0.1:
            raise _stopped(tenant, code_id, dl_id, "rotate", "deadline", started)
        try:
            password = dataloggers.rotate_datalogger(tenant, dl_id, lock_timeout=_ms(lock_s),
                                                     rebuild_missing_account=False)["password"]
        except ApiError as exc:
            if exc.status == 503 and exc.step == "lock":
                raise _stopped(tenant, code_id, dl_id, "rotate", "lock", started) from None
            _give_back(tenant, code_id, dl_id, "rotate", _give_back_lock(started))
            raise
        except Exception:
            _give_back(tenant, code_id, dl_id, "rotate", _give_back_lock(started))
            raise

    # Step 4: credential and link, with whatever time is left (two lock waits at most: the logger
    # row and the link row).
    credential, credential_hash = link_auth.new_credential()
    refused = False
    try:
        with get_db_connection_with_tenant(tenant) as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            _lock_timeout(cur, max(_left(started) / 2, 0.5))
            current = _datalogger(cur, tenant, dl_id)
            if not current or current["status"] != "active":
                conn.rollback()
                refused = True
            elif not _still_consumed(cur, tenant, code_id, code_expires_at):
                # Expired in place (a newer code, an unpair, a revoke and enable) or by the clock
                # since step 2: nothing is stored and the code is not given back.
                conn.rollback()
                refused = True
                logger.warning("pairing refused, code expired before the last step: datalogger=%s step=store",
                               dl_id)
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
    except pg_errors.LockNotAvailable:
        raise _stopped(tenant, code_id, dl_id, "store", "lock", started) from None
    except Exception:
        _give_back(tenant, code_id, dl_id, "store", _give_back_lock(started))
        raise
    if refused:
        raise _pairing_failed()
    return {"dataloggerId": dl_id, "credential": credential, "apikey": apikey,
            "mqtt": {"host": endpoint["host"], "port": endpoint["port"],
                     "username": username, "password": password},
            "routingState": routing_state}


# -- declaration ------------------------------------------------------------

def _text_or_none(value) -> bool:
    return value is None or isinstance(value, str)


def _check_shapes(doc: dict) -> None:
    """The column types the wire validation leaves open; a wrong one is an invalid declaration."""
    for sensor in doc["sensors"]:
        ok = (isinstance(sensor["name"], str) and sensor["name"] != ""
              and _text_or_none(sensor["description"])
              and isinstance(sensor["active"], bool) and isinstance(sensor["readOnly"], bool)
              and (sensor["pollSeconds"] is None or (isinstance(sensor["pollSeconds"], (int, float))
                                                     and not isinstance(sensor["pollSeconds"], bool)))
              and isinstance(sensor["maker"], (dict, type(None)))
              and isinstance(sensor["legacy"], dict) and _text_or_none(sensor["legacy"].get("externalId")))
        for out in sensor["outputs"] if isinstance(sensor["outputs"], list) else []:
            ok = ok and (isinstance(out["name"], str) and out["name"] != "" and _text_or_none(out["unit"])
                         and isinstance(out["legacy"], dict) and _text_or_none(out["legacy"].get("key")))
        if not ok:
            raise link_wire.WireError("invalid")


@dataloggers.in_step("db", "Database error")
def record_declaration_error(identity: link_auth.LinkIdentity, reason: str) -> None:
    """Keep the reason the last declaration was refused; the stored declaration stays as it was."""
    with get_db_connection_with_tenant(identity.tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("UPDATE iot_datalogger_links SET declaration_error = %s, last_seen_at = now() "
                    "WHERE datalogger_id = %s AND tenant_id = %s",
                    (reason, identity.datalogger_id, identity.tenant))
        conn.commit()


def save_declaration(identity: link_auth.LinkIdentity, doc: dict, raw_size: int) -> str:
    """Store a declaration and return its hash.

    A document that breaks a wire rule is recorded as `declaration_error` and the `WireError` is
    raised again; the previous declaration stays. Otherwise, in one transaction holding the link
    row `FOR UPDATE`: the same hash only refreshes `last_seen_at`; a new one upserts the sensors and
    outputs, marks the missing ones `declared = false` (deleting those that never carried anything, see
    `_prune_and_mark`), and binds a sensor to
    the Device of a legacy `externalId` linked to THIS datalogger.
    """
    try:
        if raw_size > link_wire.MAX_DECLARATION_BYTES:
            raise link_wire.WireError("too_large")
        link_wire.validate_declaration(doc)
        _check_shapes(doc)
    except link_wire.WireError as exc:
        record_declaration_error(identity, exc.reason)
        raise
    digest = link_wire.canonical_hash(doc)
    _store_declaration(identity, doc, digest)
    link_routing.rebuild(identity.tenant, identity.datalogger_id, "datalogger")   # no-op unless `platform`
    return digest


def _bind_legacy(cur, tenant: str, dl: str, sensor_uid: str, legacy, state: str, devices: dict,
                 taken: set) -> bool:
    """A `pending` sensor whose legacy externalId is a Device linked to THIS datalogger becomes `connected`.

    One sensor per externalId: `taken` holds the ones already bound and grows here. True when it bound.
    """
    if state == "pending" and legacy in devices and legacy not in taken:
        cur.execute("UPDATE iot_datalogger_declared_sensors SET state = 'connected', "
                    "external_id = %s, device_urn = %s "
                    "WHERE datalogger_id = %s AND tenant_id = %s AND sensor_uid = %s",
                    (legacy, devices[legacy], dl, tenant, sensor_uid))
        taken.add(legacy)
        return True
    return False


def recognise_legacy(cur, tenant: str, dl: str, declaration: dict) -> None:
    """Bind the declared sensors to Devices linked to the logger since the declaration was stored.

    In the caller's transaction, in the declaration's order, by the same rule as `save_declaration`.
    """
    cur.execute("SELECT sensor_uid, state, declared, external_id FROM iot_datalogger_declared_sensors "
                "WHERE datalogger_id = %s AND tenant_id = %s", (dl, tenant))
    known = {r["sensor_uid"]: r for r in cur.fetchall()}
    cur.execute("SELECT device_urn, external_id FROM iot_datalogger_devices "
                "WHERE tenant_id = %s AND datalogger_id = %s", (tenant, dl))
    devices = {r["external_id"]: r["device_urn"] for r in cur.fetchall()}
    taken = {r["external_id"] for r in known.values() if r["external_id"]}
    for sensor in declaration["sensors"]:
        row = known.get(sensor["sensorUid"])
        if row is not None and row["declared"]:
            _bind_legacy(cur, tenant, dl, sensor["sensorUid"], sensor["legacy"].get("externalId"),
                         row["state"], devices, taken)


def _link_outputs(cur, tenant: str, codes: set) -> dict:
    """{profile code: set of output uids assigned in its `metadata.linkOutputs`} for the tenant's profiles."""
    if not codes:
        return {}
    cur.execute("SELECT code, mapping, metadata FROM sensor_profiles WHERE code = ANY(%s) AND tenant_id = %s",
                (sorted(codes), tenant))
    return {r["code"]: set(((r["metadata"] or {}).get("linkOutputs") or {}))
            for r in cur.fetchall()}


def _prune_and_mark(cur, tenant: str, dl: str, known_sensors: dict, known_outputs: dict, seen_sensors: set,
                    seen_outputs: set, bound_now: set, routed: set) -> tuple:
    """What left the declaration: rows that never carried anything are deleted, all others marked `declared = false`.

    Deleted, in the caller's transaction and with this logger's tenant in every statement: a sensor
    that is `pending` with no device, external id or profile and none of whose outputs was ever routed
    (with its outputs); an output of a still-declared sensor that was never routed and is not
    assigned. "Assigned" is `metadata.linkOutputs` of the sensor's instance profile; a sensor whose
    instance profile cannot be read keeps its outputs. A sensor without an instance profile (pending, or
    bound to a Device that existed before pairing) loses an output that was never routed: it carries
    nothing but declaration text, and a re-declared one comes back as a new row bound by its legacy key.
    Everything else (placed, assigned or ever routed) is kept as before.
    Returns (sensors deleted, outputs deleted).
    """
    gone_sensors = deleted_outputs = 0
    pruned = set()
    for uid, row in known_sensors.items():
        if uid in seen_sensors:
            continue
        outputs = [k for k in known_outputs if k[0] == uid]
        removed = False
        if row["state"] == "pending" and not (row["device_urn"] or row["external_id"] or row["profile_code"]) \
                and not any(ouid in routed for _, ouid in outputs):
            # The sensor first, guarded again in SQL: a placement reserved after the snapshot makes it
            # match nothing, and then the outputs stay.
            cur.execute("DELETE FROM iot_datalogger_declared_sensors WHERE datalogger_id = %s AND tenant_id = %s "
                        "AND sensor_uid = %s AND state = 'pending' AND device_urn IS NULL "
                        "AND external_id IS NULL AND profile_code IS NULL RETURNING sensor_uid", (dl, tenant, uid))
            removed = cur.fetchone() is not None
        if removed:
            for _, ouid in outputs:
                cur.execute("DELETE FROM iot_datalogger_declared_outputs WHERE datalogger_id = %s "
                            "AND tenant_id = %s AND sensor_uid = %s AND output_uid = %s", (dl, tenant, uid, ouid))
                deleted_outputs += 1
            pruned.add(uid)
            gone_sensors += 1
        elif row["declared"]:
            cur.execute("UPDATE iot_datalogger_declared_sensors SET declared = false "
                        "WHERE datalogger_id = %s AND tenant_id = %s AND sensor_uid = %s", (dl, tenant, uid))
    leaving = [(k, row) for k, row in known_outputs.items() if k not in seen_outputs and k[0] not in pruned]
    codes = {known_sensors[k[0]]["profile_code"] for k, _ in leaving
             if k[0] in seen_sensors and k[0] in known_sensors and known_sensors[k[0]]["profile_code"]
             and k[1] not in routed}
    assigned = _link_outputs(cur, tenant, codes)
    for (suid, ouid), row in leaving:
        sensor = known_sensors.get(suid)
        deletable = suid in seen_sensors and sensor is not None and ouid not in routed \
            and suid not in bound_now
        if deletable and sensor["profile_code"]:
            deletable = sensor["profile_code"] in assigned and ouid not in assigned[sensor["profile_code"]]
        if deletable:
            cur.execute("DELETE FROM iot_datalogger_declared_outputs WHERE datalogger_id = %s "
                        "AND tenant_id = %s AND sensor_uid = %s AND output_uid = %s", (dl, tenant, suid, ouid))
            deleted_outputs += 1
        elif row["declared"]:
            cur.execute("UPDATE iot_datalogger_declared_outputs SET declared = false, "
                        "duplicate_name = false WHERE datalogger_id = %s AND tenant_id = %s "
                        "AND sensor_uid = %s AND output_uid = %s", (dl, tenant, suid, ouid))
    return gone_sensors, deleted_outputs


@dataloggers.in_step("db", "Database error")
def _store_declaration(identity: link_auth.LinkIdentity, doc: dict, digest: str) -> None:
    tenant, dl = identity.tenant, identity.datalogger_id
    with link_db.refusing_after(get_db_connection_with_tenant(tenant)) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT declaration_hash, declaration_error FROM iot_datalogger_links "
                    "WHERE datalogger_id = %s AND tenant_id = %s FOR UPDATE", (dl, tenant))
        link = cur.fetchone()
        if not link:
            conn.rollback()
            raise ApiError(409, "not_paired")
        if link["declaration_hash"] == digest:
            cur.execute("UPDATE iot_datalogger_links SET last_seen_at = now(), declaration_error = NULL "
                        "WHERE datalogger_id = %s AND tenant_id = %s", (dl, tenant))
            conn.commit()
            return
        cur.execute("SELECT sensor_uid, state, declared, external_id, device_urn, profile_code "
                    "FROM iot_datalogger_declared_sensors WHERE datalogger_id = %s AND tenant_id = %s", (dl, tenant))
        known_sensors = {r["sensor_uid"]: r for r in cur.fetchall()}
        cur.execute("SELECT sensor_uid, output_uid, declared FROM iot_datalogger_declared_outputs "
                    "WHERE datalogger_id = %s AND tenant_id = %s", (dl, tenant))
        known_outputs = {(r["sensor_uid"], r["output_uid"]): r for r in cur.fetchall()}
        cur.execute("SELECT device_urn, external_id FROM iot_datalogger_devices "
                    "WHERE tenant_id = %s AND datalogger_id = %s", (tenant, dl))
        devices = {r["external_id"]: r["device_urn"] for r in cur.fetchall()}
        taken = {r["external_id"] for r in known_sensors.values() if r["external_id"]}

        cur.execute("SELECT output_uid FROM iot_datalogger_routed_outputs "
                    "WHERE datalogger_id = %s AND tenant_id = %s", (dl, tenant))
        routed = {r["output_uid"] for r in cur.fetchall()}

        seen_sensors, seen_outputs, bound_now = set(), set(), set()
        for sensor in doc["sensors"]:
            uid = sensor["sensorUid"]
            seen_sensors.add(uid)
            legacy = sensor["legacy"].get("externalId")
            fields = (sensor["name"], sensor["description"], sensor["active"], sensor["readOnly"],
                      sensor["pollSeconds"], None if sensor["maker"] is None else Json(sensor["maker"]), legacy)
            old = known_sensors.get(uid)
            if old is None:
                cur.execute("INSERT INTO iot_datalogger_declared_sensors (datalogger_id, tenant_id, "
                            "sensor_uid, name, description, active, read_only, poll_seconds, maker, "
                            "legacy_external_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                            (dl, tenant, uid) + fields)
            else:
                resumed = "" if old["declared"] else ", resumed_at = now()"
                cur.execute("UPDATE iot_datalogger_declared_sensors SET name = %s, description = %s, "
                            "active = %s, read_only = %s, poll_seconds = %s, maker = %s, "
                            "legacy_external_id = %s, declared = true, last_seen_at = now()" + resumed +
                            " WHERE datalogger_id = %s AND tenant_id = %s AND sensor_uid = %s",
                            fields + (dl, tenant, uid))
            if _bind_legacy(cur, tenant, dl, uid, legacy, old["state"] if old else "pending", devices, taken):
                bound_now.add(uid)
            names = [o["name"] for o in sensor["outputs"]]
            for out in sensor["outputs"]:
                ouid = out["outputUid"]
                seen_outputs.add((uid, ouid))
                values = (out["name"], out["unit"], out["valueType"], out["legacy"].get("key"),
                          names.count(out["name"]) > 1)
                if (uid, ouid) in known_outputs:
                    cur.execute("UPDATE iot_datalogger_declared_outputs SET name = %s, unit = %s, "
                                "value_type = %s, legacy_key = %s, duplicate_name = %s, declared = true, "
                                "last_seen_at = now() WHERE datalogger_id = %s AND tenant_id = %s "
                                "AND sensor_uid = %s AND output_uid = %s", values + (dl, tenant, uid, ouid))
                else:
                    cur.execute("INSERT INTO iot_datalogger_declared_outputs (datalogger_id, tenant_id, "
                                "sensor_uid, output_uid, name, unit, value_type, legacy_key, duplicate_name) "
                                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)", (dl, tenant, uid, ouid) + values)
        pruned = _prune_and_mark(cur, tenant, dl, known_sensors, known_outputs, seen_sensors, seen_outputs,
                                 bound_now, routed)
        if pruned:
            logger.info("declaration pruned: datalogger=%s sensors=%d outputs=%d", dl, *pruned)
        cur.execute("UPDATE iot_datalogger_links SET declaration = %s, declaration_hash = %s, "
                    "declaration_received_at = now(), declaration_error = NULL, last_seen_at = now() "
                    "WHERE datalogger_id = %s AND tenant_id = %s", (Json(doc), digest, dl, tenant))
        conn.commit()


# -- routing ----------------------------------------------------------------

def activate(tenant: str, dl_id: str, user: str) -> dict:
    """`declared_only` -> `platform`, then the first routing document; again on a `platform` logger it only rebuilds.

    One transaction holds the link row: the flip, the recognition of Devices linked since the last
    declaration (`recognise_legacy`) and the build. A failure of the build leaves `declared_only`.
    """
    dl_id = dataloggers.require_usable_datalogger(tenant, dl_id)["id"]

    def flip(cur, link, codes) -> None:
        if link is None:
            raise ApiError(409, "not_paired")
        if link["routing_state"] != "platform":
            cur.execute("UPDATE iot_datalogger_links SET routing_state = 'platform' "
                        "WHERE datalogger_id = %s AND tenant_id = %s", (dl_id, tenant))
        if link["declaration"]:
            recognise_legacy(cur, tenant, dl_id, link["declaration"])

    document = link_routing.rebuild(tenant, dl_id, user, before=flip)
    logger.info("routing activated: datalogger=%s", dl_id)
    return {"routingState": "platform", "routingVersion": document["version"] if document else 0}


@dataloggers.in_step("db", "Database error")
def routing_poll(identity: link_auth.LinkIdentity, version: Optional[int], doc_hash: Optional[str],
                 declaration_hash: Optional[str]) -> dict:
    """The wire `routing` answer; one read and one `last_seen_at` update, no build and no broker call.

    Order: `resend_declaration` (stored hash missing or different), `none` (`declared_only`, or no
    document yet), `unchanged` (version AND hash match), else the document.
    """
    tenant, dl = identity.tenant, identity.datalogger_id
    with link_db.refusing_after(get_db_connection_with_tenant(tenant)) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT routing_state, declaration_hash, routing_version, routing_hash, routing_document "
                    "FROM iot_datalogger_links WHERE datalogger_id = %s AND tenant_id = %s", (dl, tenant))
        link = cur.fetchone()
        if not link:
            conn.rollback()
            raise ApiError(409, "not_paired")
        cur.execute("UPDATE iot_datalogger_links SET last_seen_at = now() "
                    "WHERE datalogger_id = %s AND tenant_id = %s", (dl, tenant))
        conn.commit()
    stored = link["declaration_hash"]
    if stored is None or declaration_hash != stored:
        return {"status": "resend_declaration"}
    if link["routing_state"] != "platform" or link["routing_document"] is None:
        return {"status": "none"}
    if version == link["routing_version"] and doc_hash == link["routing_hash"]:
        return {"status": "unchanged"}
    return {"status": "document", "hash": link["routing_hash"], "document": link["routing_document"]}


@dataloggers.in_step("db", "Database error")
def record_applied(identity: link_auth.LinkIdentity, report: dict) -> None:
    """Store what the logger said about a routing document.

    Only a report naming the CURRENT version and hash marks it applied or rejected. Any other is
    kept as `applied_report` for the screen, unless the report already kept is the current one's.
    """
    report = link_routing.checked_report(report)
    tenant, dl = identity.tenant, identity.datalogger_id
    with link_db.refusing_after(get_db_connection_with_tenant(tenant)) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT routing_version, routing_hash, applied_report FROM iot_datalogger_links "
                    "WHERE datalogger_id = %s AND tenant_id = %s FOR UPDATE", (dl, tenant))
        link = cur.fetchone()
        if not link:
            conn.rollback()
            raise ApiError(409, "not_paired")
        current = link["routing_hash"] is not None and report["version"] == link["routing_version"] \
            and report["hash"] == link["routing_hash"]
        kept = link["applied_report"]
        kept_is_current = isinstance(kept, dict) and link["routing_hash"] is not None \
            and kept.get("hash") == link["routing_hash"] and kept.get("version") == link["routing_version"]
        if current:
            cur.execute("UPDATE iot_datalogger_links SET applied_version = %s, applied_hash = %s, "
                        "applied_result = %s, applied_report = %s, applied_at = now(), last_seen_at = now() "
                        "WHERE datalogger_id = %s AND tenant_id = %s",
                        (report["version"], report["hash"], report["result"], Json(report), dl, tenant))
        elif kept_is_current:
            cur.execute("UPDATE iot_datalogger_links SET last_seen_at = now() "
                        "WHERE datalogger_id = %s AND tenant_id = %s", (dl, tenant))
        else:
            cur.execute("UPDATE iot_datalogger_links SET applied_report = %s, last_seen_at = now() "
                        "WHERE datalogger_id = %s AND tenant_id = %s", (Json(report), dl, tenant))
        conn.commit()
    logger.info("routing report: datalogger=%s result=%s current=%s", dl, report["result"], current)


def stop_output(tenant: str, dl_id: str, output_uid: str, user: str) -> None:
    """Tell the logger to stop publishing an output, even one the platform never routed.

    One transaction holding the link row: if the output has an entry in the document built now
    (`link_routing.has_entry`) the answer is 409 `output_is_assigned` and nothing is written (the
    assignment is removed through the outputs route); otherwise the output is recorded as stopped and
    the document rebuilt, so it is in `removed` from then on. A failure of the build stores nothing.
    """
    dl_id = _uuid(dl_id)
    if not link_wire._is_uuid(output_uid):      # a typo would stay in `removed` forever
        raise ApiError(400, "invalid output")

    def record(cur, link, codes) -> None:
        cur.execute("SELECT id FROM iot_dataloggers WHERE id = %s AND tenant_id = %s", (dl_id, tenant))
        if not cur.fetchone():
            raise ApiError(404, "Datalogger not found")
        if link and link["declaration"] and link_routing.has_entry(cur, tenant, dl_id, output_uid, codes):
            raise ApiError(409, "output_is_assigned")
        cur.execute("INSERT INTO iot_datalogger_routed_outputs (datalogger_id, tenant_id, output_uid, "
                    "stopped_at, stopped_by) VALUES (%s, %s, %s, now(), %s) "
                    "ON CONFLICT (datalogger_id, output_uid) DO UPDATE SET stopped_at = now(), "
                    "stopped_by = EXCLUDED.stopped_by", (dl_id, tenant, output_uid, user))

    link_routing.rebuild(tenant, dl_id, user, before=record)


@dataloggers.in_step("db", "Database error")
def unpair(tenant: str, dl_id: str) -> None:
    """Remove the logger's credential and unused codes; the declaration, sensors and history stay.

    Not a revoke: `mqtt_password_reissue_required` is left as it is.
    """
    dl_id = _uuid(dl_id)
    with link_db.refusing_after(get_db_connection_with_tenant(tenant)) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        if not _datalogger(cur, tenant, dl_id):
            conn.rollback()
            raise ApiError(404, "Datalogger not found")
        drop_credential(cur, tenant, dl_id, revoked=False)
        conn.commit()
    logger.info("datalogger unpaired: datalogger=%s", dl_id)


# -- status -----------------------------------------------------------------

def _iso(value):
    return value.isoformat() if isinstance(value, datetime) else value


def _problem(out: dict, assignable: bool, unit_problem: Optional[str]) -> Optional[str]:
    """duplicate_name, then unit_unknown, then no_parameter, then unit_mismatch.

    `no_parameter`: no offered parameter accepts the output. Having no proposal is not a problem, a
    person chooses the parameter.
    """
    if out["duplicate_name"]:
        return "duplicate_name"
    if unit_problem == "unit_unknown":
        return "unit_unknown"
    if not assignable:
        return "no_parameter"
    return unit_problem


def _observation(deployment: Optional[dict]) -> Optional[dict]:
    """The medium a placed sensor measures; null when it is not placed. An empty context: none was declared."""
    if deployment is None:
        return None
    return {"observationContext": deployment["observationContext"] or {},
            "channelOverrides": deployment["channelOverrides"] or {}}


def _assigned(profile: Optional[dict], sensor: dict, out: dict) -> Optional[dict]:
    """What the sensor's profile publishes for an output: the matching function of the routing document.

    An instance profile answers from `metadata.linkOutputs`, a legacy sensor's from the output's
    `legacy.key`.
    """
    measurement = link_routing.match_measurement(profile, out["output_uid"], out.get("legacy_key"),
                                                 bool(sensor.get("profile_code")))
    if measurement is None:
        return None
    return {"sdmAttribute": measurement.get("sdmAttribute"), "statistics": list(measurement.get("statistics") or [])}


def _legacy_profiles(tenant: str, sensors: list) -> tuple:
    """({sensor_uid: profile}, unavailable) for the connected legacy sensors.

    Any failure of the broker read (status, timeout, connection) gives ({}, True) and one warning
    with the exception type only; a Device the broker did not describe also counts as unavailable.
    """
    legacy = [s for s in sensors if s["state"] == "connected" and not s["profile_code"] and s["device_urn"]]
    if not legacy:
        return {}, False
    try:
        codes = link_routing.device_profile_codes(tenant, [s["device_urn"] for s in legacy])
        by_code = {code: dataloggers.read_profile(tenant, code) for code in sorted({c for c in codes.values() if c})}
    except Exception as exc:
        logger.warning("link status: legacy profiles not read: error=%s", type(exc).__name__)
        return {}, True
    found = {s["sensor_uid"]: by_code.get(codes.get(s["device_urn"])) for s in legacy}
    return found, not all(found.values())


def _assigned_problem(tenant: str, attribute, unit, records: dict) -> Optional[str]:
    """The unit check of the declared unit against the assigned parameter; null when there is nothing to check.

    An attribute outside the catalogue read for the candidates (`records`) is looked up on its own
    (`observation_catalogue.get_property`, one read of `observation_properties` for the tenant); a failure
    of that read is `None`, logged by exception type only, and never fails the status.
    """
    if not isinstance(attribute, str) or not attribute:
        return None
    try:
        if attribute in records:
            return link_proposals.check_unit(tenant, attribute, unit, records)
        return link_proposals.check_unit(tenant, attribute, unit)
    except Exception as exc:
        logger.warning("link status: assigned unit not checked: error=%s", type(exc).__name__)
        return None


def _window(profile: Optional[dict]) -> Optional[int]:
    value = ((profile or {}).get("mapping") or {}).get("windowSeconds")
    return value if isinstance(value, int) and not isinstance(value, bool) else None


@dataloggers.in_step("db", "Database error")
def link_status(tenant: str, dl_id: str) -> dict:
    """What the link screen renders for one datalogger of `tenant`; never a secret or a hash."""
    dl_id = _uuid(dl_id)
    with link_db.refusing_after(get_db_connection_with_tenant(tenant)) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT id FROM iot_dataloggers WHERE id = %s AND tenant_id = %s", (dl_id, tenant))
        if not cur.fetchone():
            raise ApiError(404, "Datalogger not found")
        cur.execute("SELECT routing_state, last_seen_at, software, declaration_received_at, "
                    "declaration_error, routing_version, applied_version, applied_result, applied_at, "
                    "applied_report, routing_stale FROM iot_datalogger_links WHERE datalogger_id = %s AND tenant_id = %s",
                    (dl_id, tenant))
        link = cur.fetchone()
        cur.execute("SELECT datalogger_id FROM iot_datalogger_credentials "
                    "WHERE datalogger_id = %s AND tenant_id = %s", (dl_id, tenant))
        paired = cur.fetchone() is not None       # the link row outlives an unpair or a revoke
        cur.execute("SELECT sensor_uid, name, description, state, declared, active, read_only, resumed_at, "
                    "external_id, device_urn, profile_code, device_update_pending FROM iot_datalogger_declared_sensors "
                    "WHERE datalogger_id = %s AND tenant_id = %s", (dl_id, tenant))
        sensors = sorted(cur.fetchall(), key=lambda r: (r["name"], r["sensor_uid"]))
        cur.execute("SELECT sensor_uid, output_uid, name, unit, value_type, legacy_key, declared, "
                    "duplicate_name FROM iot_datalogger_declared_outputs WHERE datalogger_id = %s AND tenant_id = %s",
                    (dl_id, tenant))
        outputs = sorted(cur.fetchall(), key=lambda r: (r["name"], r["output_uid"]))
        codes = sorted({s["profile_code"] for s in sensors if s["profile_code"]})
        profiles = {}
        if codes:
            cur.execute("SELECT code, mapping, metadata FROM sensor_profiles "
                        "WHERE code = ANY(%s) AND tenant_id = %s", (codes, tenant))
            profiles = {r["code"]: r for r in cur.fetchall()}
        conn.rollback()

    legacy_profiles, assigned_unavailable = _legacy_profiles(tenant, sensors)
    records = link_proposals.catalogue(tenant)
    placed = deployments.current_by_device(tenant, [s["device_urn"] for s in sensors if s["device_urn"]])
    by_sensor = {}
    for out in outputs:
        by_sensor.setdefault(out["sensor_uid"], []).append(out)
    rendered = []
    for sensor in sensors:
        items = []
        for out in by_sensor.get(sensor["sensor_uid"], []):
            unit_problem = "unit_unknown" if link_proposals.unit_unknown(out["unit"]) else None
            proposal = None if out["duplicate_name"] else link_proposals.propose(
                tenant, out["name"], out["unit"], records)
            if proposal is not None and unit_problem is None:
                unit_problem = link_proposals.check_unit(tenant, proposal["sdmAttribute"], out["unit"], records)
            problem = _problem(out, proposal is not None or link_proposals.assignable(tenant, out["unit"], records),
                               unit_problem)
            if problem in ("duplicate_name", "no_parameter"):
                proposal = None
            assigned = _assigned(profiles.get(sensor["profile_code"]) if sensor["profile_code"]
                                 else legacy_profiles.get(sensor["sensor_uid"]), sensor, out)
            assigned_attribute = (assigned or {}).get("sdmAttribute")
            # The unit as declared NOW against the parameter it is assigned to; the routing is not touched.
            assigned_problem = _assigned_problem(tenant, assigned_attribute, out["unit"], records)
            items.append({"outputUid": out["output_uid"], "name": out["name"], "unit": out["unit"],
                          "valueType": out["value_type"], "declared": out["declared"],
                          "duplicateName": out["duplicate_name"], "proposal": proposal, "problem": problem,
                          "unitStatistic": link_proposals.unit_statistic(out["unit"]),
                          "assigned": assigned, "assignedProblem": assigned_problem})
        rendered.append({"sensorUid": sensor["sensor_uid"], "name": sensor["name"],
                         "description": sensor["description"], "state": sensor["state"],
                         "declared": sensor["declared"], "active": sensor["active"],
                         "readOnly": sensor["read_only"], "resumedAt": _iso(sensor["resumed_at"]),
                         "externalId": sensor["external_id"], "deviceUrn": sensor["device_urn"],
                         "deviceUpdatePending": bool(sensor.get("device_update_pending")),
                         "adoptPending": bool(sensor.get("device_update_pending")) and bool(sensor["profile_code"])
                         and bool(((profiles.get(sensor["profile_code"]) or {}).get("metadata") or {})
                                  .get(dataloggers.ADOPT_IN_PROGRESS)),
                         "windowSeconds": _window(profiles.get(sensor["profile_code"]))
                         if sensor["profile_code"] else None,
                         "outputsEditable": sensor["state"] == "connected" and bool(sensor["profile_code"])
                         and bool(sensor["device_urn"]),
                         "observation": _observation(placed.get(sensor["device_urn"])),
                         "outputs": items})
    link = link or {}
    return {"paired": paired, "assignedUnavailable": assigned_unavailable, "routingState": link.get("routing_state"),
            "routingStale": bool(link.get("routing_stale")) and link.get("routing_state") == "platform",
            "lastSeenAt": _iso(link.get("last_seen_at")), "software": link.get("software"),
            "declaration": {"receivedAt": _iso(link.get("declaration_received_at")),
                            "error": link.get("declaration_error")},
            "routing": {"version": link.get("routing_version"),
                        "appliedVersion": link.get("applied_version"),
                        "appliedResult": link.get("applied_result"),
                        "appliedAt": _iso(link.get("applied_at")), "report": link.get("applied_report")},
            "parameters": link_proposals.parameters(tenant, records), "sensors": rendered}
