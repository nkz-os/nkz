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

A declaration (`save_declaration`) is admin metadata in PostgreSQL only: nothing is written to the
context broker and no row is ever deleted because a sensor or output left the declaration.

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
import link_proposals
import link_wire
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
    outputs, marks the missing ones `declared = false` (never deleting them), and binds a sensor to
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
    return digest


@dataloggers.in_step("db", "Database error")
def _store_declaration(identity: link_auth.LinkIdentity, doc: dict, digest: str) -> None:
    tenant, dl = identity.tenant, identity.datalogger_id
    with get_db_connection_with_tenant(tenant) as conn:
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
        cur.execute("SELECT sensor_uid, state, declared, external_id FROM iot_datalogger_declared_sensors "
                    "WHERE datalogger_id = %s AND tenant_id = %s", (dl, tenant))
        known_sensors = {r["sensor_uid"]: r for r in cur.fetchall()}
        cur.execute("SELECT sensor_uid, output_uid, declared FROM iot_datalogger_declared_outputs "
                    "WHERE datalogger_id = %s AND tenant_id = %s", (dl, tenant))
        known_outputs = {(r["sensor_uid"], r["output_uid"]): r for r in cur.fetchall()}
        cur.execute("SELECT device_urn, external_id FROM iot_datalogger_devices "
                    "WHERE tenant_id = %s AND datalogger_id = %s", (tenant, dl))
        devices = {r["external_id"]: r["device_urn"] for r in cur.fetchall()}
        taken = {r["external_id"] for r in known_sensors.values() if r["external_id"]}

        seen_sensors, seen_outputs = set(), set()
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
            state = old["state"] if old else "pending"
            if state == "pending" and legacy in devices and legacy not in taken:
                cur.execute("UPDATE iot_datalogger_declared_sensors SET state = 'connected', "
                            "external_id = %s, device_urn = %s "
                            "WHERE datalogger_id = %s AND tenant_id = %s AND sensor_uid = %s",
                            (legacy, devices[legacy], dl, tenant, uid))
                taken.add(legacy)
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
        for uid, row in known_sensors.items():
            if uid not in seen_sensors and row["declared"]:
                cur.execute("UPDATE iot_datalogger_declared_sensors SET declared = false "
                            "WHERE datalogger_id = %s AND tenant_id = %s AND sensor_uid = %s",
                            (dl, tenant, uid))
        for (suid, ouid), row in known_outputs.items():
            if (suid, ouid) not in seen_outputs and row["declared"]:
                cur.execute("UPDATE iot_datalogger_declared_outputs SET declared = false, "
                            "duplicate_name = false WHERE datalogger_id = %s AND tenant_id = %s "
                            "AND sensor_uid = %s AND output_uid = %s", (dl, tenant, suid, ouid))
        cur.execute("UPDATE iot_datalogger_links SET declaration = %s, declaration_hash = %s, "
                    "declaration_received_at = now(), declaration_error = NULL, last_seen_at = now() "
                    "WHERE datalogger_id = %s AND tenant_id = %s", (Json(doc), digest, dl, tenant))
        conn.commit()


# -- status -----------------------------------------------------------------

def _iso(value):
    return value.isoformat() if isinstance(value, datetime) else value


def _problem(out: dict, proposal, unit_problem: Optional[str]) -> Optional[str]:
    """duplicate_name, then unit_unknown, then no_parameter, then unit_mismatch."""
    if out["duplicate_name"]:
        return "duplicate_name"
    if unit_problem == "unit_unknown":
        return "unit_unknown"
    if proposal is None:
        return "no_parameter"
    return unit_problem


def _assigned(profiles: dict, sensor: dict, output_uid: str) -> Optional[dict]:
    """What a connected sensor's instance profile publishes for an output, from `metadata.linkOutputs`."""
    profile = profiles.get(sensor.get("profile_code"))
    if not profile:
        return None
    attribute = ((profile.get("metadata") or {}).get("linkOutputs") or {}).get(output_uid)
    if not attribute:
        return None
    for m in (profile.get("mapping") or {}).get("measurements") or []:
        if isinstance(m, dict) and m.get("sdmAttribute") == attribute:
            return {"sdmAttribute": attribute, "statistics": list(m.get("statistics") or [])}
    return None


@dataloggers.in_step("db", "Database error")
def link_status(tenant: str, dl_id: str) -> dict:
    """What the link screen renders for one datalogger of `tenant`; never a secret or a hash."""
    dl_id = _uuid(dl_id)
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT id FROM iot_dataloggers WHERE id = %s AND tenant_id = %s", (dl_id, tenant))
        if not cur.fetchone():
            raise ApiError(404, "Datalogger not found")
        cur.execute("SELECT routing_state, last_seen_at, software, declaration_received_at, "
                    "declaration_error, routing_version, applied_version, applied_result, applied_at, "
                    "applied_report FROM iot_datalogger_links WHERE datalogger_id = %s AND tenant_id = %s",
                    (dl_id, tenant))
        link = cur.fetchone()
        cur.execute("SELECT sensor_uid, name, description, state, declared, active, read_only, resumed_at, "
                    "external_id, device_urn, profile_code FROM iot_datalogger_declared_sensors "
                    "WHERE datalogger_id = %s AND tenant_id = %s", (dl_id, tenant))
        sensors = sorted(cur.fetchall(), key=lambda r: (r["name"], r["sensor_uid"]))
        cur.execute("SELECT sensor_uid, output_uid, name, unit, value_type, declared, duplicate_name "
                    "FROM iot_datalogger_declared_outputs WHERE datalogger_id = %s AND tenant_id = %s",
                    (dl_id, tenant))
        outputs = sorted(cur.fetchall(), key=lambda r: (r["name"], r["output_uid"]))
        codes = sorted({s["profile_code"] for s in sensors if s["profile_code"]})
        profiles = {}
        if codes:
            cur.execute("SELECT code, mapping, metadata FROM sensor_profiles "
                        "WHERE code = ANY(%s) AND tenant_id = %s", (codes, tenant))
            profiles = {r["code"]: r for r in cur.fetchall()}
        conn.rollback()

    records = link_proposals.catalogue(tenant)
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
            problem = _problem(out, proposal, unit_problem)
            if problem in ("duplicate_name", "no_parameter"):
                proposal = None
            items.append({"outputUid": out["output_uid"], "name": out["name"], "unit": out["unit"],
                          "valueType": out["value_type"], "declared": out["declared"],
                          "duplicateName": out["duplicate_name"], "proposal": proposal, "problem": problem,
                          "assigned": _assigned(profiles, sensor, out["output_uid"])})
        rendered.append({"sensorUid": sensor["sensor_uid"], "name": sensor["name"],
                         "description": sensor["description"], "state": sensor["state"],
                         "declared": sensor["declared"], "active": sensor["active"],
                         "readOnly": sensor["read_only"], "resumedAt": _iso(sensor["resumed_at"]),
                         "externalId": sensor["external_id"], "deviceUrn": sensor["device_urn"],
                         "outputs": items})
    link = link or {}
    return {"paired": bool(link), "routingState": link.get("routing_state"),
            "lastSeenAt": _iso(link.get("last_seen_at")), "software": link.get("software"),
            "declaration": {"receivedAt": _iso(link.get("declaration_received_at")),
                            "error": link.get("declaration_error")},
            "routing": {"version": link.get("routing_version"),
                        "appliedVersion": link.get("applied_version"),
                        "appliedResult": link.get("applied_result"),
                        "appliedAt": _iso(link.get("applied_at")), "report": link.get("applied_report")},
            "parameters": link_proposals.parameters(tenant, records), "sensors": rendered}
