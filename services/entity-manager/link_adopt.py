"""Datalogger link: convert a sensor recognised from before pairing to a profile of its own.

A sensor of a paired logger that was registered before pairing is recognised by its `legacy.externalId`
(`link_store._bind_legacy`): `connected`, with its Device, and no `profile_code`; its Device keeps the
SHARED profile it was registered with, and the routing document matches each output by its
`legacy.key`. Converting it gives the Device an instance profile, like the sensors the link places
(`link_confirm`), so that an edit of the shared profile no longer reaches it.

The conversion never changes what the logger publishes: the instance profile is a copy of the shared
one whose `metadata.linkOutputs` names, for each stored output of the sensor (declared now or not), the
measurement the legacy rule matches with its stored `legacy.key`. Before anything is written the entries
the routing document would carry for the sensor are computed both ways (`link_routing.sensor_entries`),
for the declared outputs and for every stored one (an output that comes back to the declaration); if
they differ in any output, key, statistics or window the answer is 409 `adopt_would_change_routing`
and nothing is written. After the conversion the instance profile is the truth, as for a placed
sensor: a later change of an output's `legacy.key` no longer moves it, and a new output is mapped
through `change_outputs`.

Order of `adopt_sensor`, under the placement lock of the sensor (`link_confirm._placement_lock`,
non-blocking: 409 `placement_in_progress`), the shared writer-move lock
(`dataloggers.profile_change_lock`) and the Device's own profile lock (`dataloggers.device_profile_lock`,
non-blocking: 409 `device_profile`; `change_device_profile` takes it too, so the profile of a Device
recognised from before pairing cannot change during its conversion), and what a failure leaves behind:

  1. read and check (nothing written on a refusal): the logger is in `platform` state, the sensor is
     `connected` with its Device (declared now or not: one that left the declaration is not routed
     now, and its stored outputs are mapped for when it comes back), the Device is linked to THIS logger, the broker names its profile and
     that profile is a shared one, the instance code is a valid DeviceModel id, and the routing entries
     come out the same;
  2. one transaction: the link row is locked (the declaration PUT takes the same lock) and the sensor
     row and its outputs are read again, 409 `sensor_changed` if anything moved since step 1; then the
     instance profile (`inst-<externalId>`, copy of the shared one) and its history row, and on the
     sensor row `profile_code` with `device_update_pending = true`. From here no routing document is
     built for the logger until step 4 clears the flag: the logger is told nothing new meanwhile;
  3. the Device goes to the instance profile (`dataloggers.adopt_device_profile`: its DeviceModel, the
     IoT Agent attributes, then the profile on the entity; the agent attributes are put back if the
     last write fails). On a failure, when the broker shows the Device still on the shared profile,
     step 2 is undone (the instance DeviceModel stays: it is idempotent and reused) and the routing is
     not held; otherwise the sensor stays pending and the same call again resumes here;
  4. clear the flag once the Device is confirmed on it, then rebuild the routing document. The answer
     says whether the rebuilt entries of the sensor are the ones it had (`routingUnchanged`).

A sensor already converted (its `profile_code` is the instance profile of its Device, no update is
pending and the broker shows the Device on it; otherwise 409 `device_profile_mismatch`) answers
`already_adopted` and writes nothing, so `adopt_all` can be repeated. `adopt_all`
converts the connected sensors of the logger one after another; a failure of one is reported in its
result and neither undoes the others nor stops the rest.

Every conversion is logged once with tenant, datalogger, sensor, the profile codes and the result.
"""
import logging
from contextlib import ExitStack
from typing import Optional

from psycopg2.extras import Json, RealDictCursor

import dataloggers
import device_models
import link_confirm
import link_routing
from dataloggers import ApiError, get_db_connection_with_tenant

logger = logging.getLogger(__name__)

ADOPTED = "adopted"
ALREADY = "already_adopted"
FAILED = "failed"
PENDING = "pending"     # «todos»: another operation (an outputs change) is pending on the sensor

# The profile columns copied from the shared profile (name and maker included): the DeviceModel of the
# instance profile says what the shared one said.
_COPIED = ("name", "sdm_device_category", "manufacturer_name", "brand_name", "model_name")


def instance_code(external_id: str) -> str:
    return f"inst-{external_id}"


def _result(sensor_uid: str, outcome: str, urn: Optional[str], from_code: Optional[str],
            to_code: Optional[str], unchanged: Optional[bool] = None, routing_error: Optional[dict] = None) -> dict:
    out = {"sensorUid": sensor_uid, "result": outcome, "entityId": urn,
           "profileFrom": from_code, "profileTo": to_code}
    if unchanged is not None:
        out["routingUnchanged"] = unchanged
    if routing_error is not None:
        out["routingError"] = routing_error
    return out


def _log(tenant: str, dl_id: str, sensor_uid: str, from_code, to_code, outcome: str, step=None) -> None:
    level = logging.INFO if outcome in (ADOPTED, ALREADY) else logging.WARNING
    logger.log(level, "datalogger sensor conversion: tenant=%s datalogger=%s sensor=%s from=%s to=%s "
               "result=%s step=%s", tenant, dl_id, sensor_uid, from_code, to_code, outcome, step)


# -- reads -----------------------------------------------------------------

@dataloggers.in_step("db", "Database error")
def _outputs(tenant: str, dl_id: str, sensor_uid: str, declared_only: bool = True) -> list:
    """The outputs of the sensor with their `legacy_key` (the rows `link_routing.build` reads); with
    `declared_only=False` also those that left the declaration (they keep their last `legacy_key`)."""
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        rows = _sensor_outputs(cur, tenant, dl_id, sensor_uid)
        conn.rollback()
    return [r for r in rows if r["declared"] or not declared_only]


def _sensor_outputs(cur, tenant: str, dl_id: str, sensor_uid: str) -> list:
    cur.execute("SELECT sensor_uid, output_uid, legacy_key, declared FROM iot_datalogger_declared_outputs "
                "WHERE datalogger_id = %s AND tenant_id = %s", (dl_id, tenant))
    return sorted((dict(r) for r in cur.fetchall() if r["sensor_uid"] == sensor_uid), key=lambda r: r["output_uid"])


@dataloggers.in_step("db", "Database error")
def _pending(tenant: str, dl_id: str, sensor_uid: str) -> bool:
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT sensor_uid, device_update_pending FROM iot_datalogger_declared_sensors "
                    "WHERE datalogger_id = %s AND tenant_id = %s AND device_update_pending", (dl_id, tenant))
        flagged = {r["sensor_uid"] for r in cur.fetchall() if r.get("device_update_pending")}
        conn.rollback()
    return sensor_uid in flagged


def _broker_code(tenant: str, urn: str) -> str:
    try:
        code = link_routing.device_profile_codes(tenant, [urn]).get(urn)
    except ApiError:
        raise
    except Exception as exc:
        logger.error("conversion: the broker cannot be read for the device profile: %s", type(exc).__name__)
        raise ApiError(502, "Device profile unavailable", "routing") from None
    if not code:
        raise ApiError(502, "Device profile unavailable", "routing")
    return code


def _link_outputs(shared: dict, outputs: list) -> dict:
    """{output uid: sdmAttribute} of the measurement the legacy rule matches, for EVERY stored output of
    the sensor, declared now or not: an output that comes back to the declaration is routed as the
    legacy rule would have routed it. Two outputs on one measurement both name it; `sensor_entries`
    lets the first (by uid) claim it either way, so the same output wins.

    A measurement matched by key that has no `sdmAttribute` cannot be named: its output is left out,
    and the comparison in `_plan` refuses the conversion.
    """
    mapping = {}
    for out in outputs:
        m = link_routing.match_measurement(shared, out["output_uid"], out.get("legacy_key"), False)
        attribute = (m or {}).get("sdmAttribute")
        if attribute:
            mapping[out["output_uid"]] = attribute
    return mapping


def _plan(tenant: str, dl_id: str, sensor: dict, shared_code: str) -> tuple:
    """(the instance profile row to store, the sensor's entries now, the output rows it was planned on);
    409 when it would change the routing, now or once an output that left the declaration comes back."""
    sensor_uid, urn = sensor["sensor_uid"], sensor["device_urn"]
    shared = dataloggers.read_profile(tenant, shared_code)
    if not shared:
        raise ApiError(502, "Device profile unavailable", "routing")
    if shared.get("instance_device_urn") == urn:
        raise ApiError(409, "Device is on an instance profile of its own", "profile")
    if shared.get("instance_device_urn"):
        raise ApiError(409, "Profile belongs to another device", "profile")
    stored = _outputs(tenant, dl_id, sensor_uid, declared_only=False)
    outputs = [o for o in stored if o["declared"]]
    before = link_routing.sensor_entries(shared, sensor_uid, outputs, False)
    link_outputs = _link_outputs(shared, stored)
    code = instance_code(sensor["external_id"])
    copied = {c: shared.get(c) for c in _COPIED}
    # ASSUMPTION: the instance DeviceModel names the same model as the shared one; without a model name
    # the shared DeviceModel says its code, so the instance one says that code too, not its own.
    copied["model_name"] = shared.get("model_name") or shared_code
    profile = {**copied, "code": code, "sdm_entity_type": "Device",
               "instance_device_urn": urn, "mapping": shared.get("mapping") or {},
               "metadata": {"linkOutputs": link_outputs, "adoptedFrom": shared_code,
                            dataloggers.ADOPT_IN_PROGRESS: True}}
    after = link_routing.sensor_entries(profile, sensor_uid, outputs, True)
    every_before = link_routing.sensor_entries(shared, sensor_uid, stored, False)
    every_after = link_routing.sensor_entries(profile, sensor_uid, stored, True)
    if after != before or every_after != every_before \
            or link_routing._window(profile) != link_routing._window(shared):
        logger.warning("conversion refused, the routing would change: tenant=%s datalogger=%s sensor=%s "
                       "profile=%s", tenant, dl_id, sensor_uid, shared_code)
        raise ApiError(409, "adopt_would_change_routing")
    device_models.profile_attrs(tenant, profile)      # 400 when the code cannot be a DeviceModel id
    return profile, before, stored


# -- writes ----------------------------------------------------------------

@dataloggers.in_step("db", "Database error")
def _store(tenant: str, dl_id: str, sensor_uid: str, profile: dict, user: str, planned: list) -> None:
    """Step 2: the instance profile, its history row and the sensor's code with the pending flag, at once.

    The link row is locked first (the declaration PUT takes the same lock) and the sensor and its
    outputs are read again: anything changed since `_plan` read them is 409 `sensor_changed`.
    """
    code, urn = profile["code"], profile["instance_device_urn"]
    existing = dataloggers.read_profile(tenant, code)
    if existing:
        raise ApiError(409, "Profile code is in use", "profile")
    columns = ("tenant_id", "code", "sdm_entity_type", "instance_device_urn", "mapping", "metadata", *_COPIED)
    values = (tenant, code, "Device", urn, Json(profile["mapping"]), Json(profile["metadata"]),
              *(profile.get(c) for c in _COPIED))
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT routing_state FROM iot_datalogger_links "
                    "WHERE datalogger_id = %s AND tenant_id = %s FOR UPDATE", (dl_id, tenant))
        link = cur.fetchone()
        cur.execute("SELECT sensor_uid, state, declared, external_id, profile_code "
                    "FROM iot_datalogger_declared_sensors "
                    "WHERE datalogger_id = %s AND tenant_id = %s AND sensor_uid = %s FOR UPDATE",
                    (dl_id, tenant, sensor_uid))
        row = next((r for r in cur.fetchall() if r["sensor_uid"] == sensor_uid), None)
        same = ((link or {}).get("routing_state") == "platform" and row is not None
                and row["state"] == "connected" and row["profile_code"] is None
                and f"inst-{row['external_id']}" == code
                and _sensor_outputs(cur, tenant, dl_id, sensor_uid) == planned)
        if not same:
            conn.rollback()
            raise ApiError(409, "sensor_changed")
        cur.execute(f"INSERT INTO sensor_profiles ({', '.join(columns)}) "
                    f"VALUES ({', '.join(['%s'] * len(columns))})", values)
        cur.execute("INSERT INTO sensor_profile_history (tenant_id, code, mapping, changed_by) "
                    "VALUES (%s, %s, %s, %s)", (tenant, code, Json(profile["mapping"]), user))
        cur.execute("UPDATE iot_datalogger_declared_sensors SET profile_code = %s, device_update_pending = true "
                    "WHERE datalogger_id = %s AND tenant_id = %s AND sensor_uid = %s AND profile_code IS NULL",
                    (code, dl_id, tenant, sensor_uid))
        conn.commit()      # the row is locked and was re-read above: the UPDATE matches it


# -- the operation ---------------------------------------------------------

def _internal() -> ApiError:
    return ApiError(500, "Internal error", "adopt")


def adopt_sensor(tenant: str, dl_id: str, sensor_uid: str, user: str) -> dict:
    trace: dict = {}
    try:
        dl_id = dataloggers.require_usable_datalogger(tenant, dl_id)["id"]
        with link_confirm._placement_lock(tenant, dl_id, sensor_uid):
            out = _adopt_locked(tenant, dl_id, sensor_uid, user, trace)
    except ApiError as exc:
        _log(tenant, dl_id, sensor_uid, trace.get("from"), trace.get("to"), FAILED, exc.step or exc.message)
        raise
    except Exception as exc:
        logger.exception("conversion failed: tenant=%s datalogger=%s sensor=%s error=%s",
                         tenant, dl_id, sensor_uid, type(exc).__name__)
        _log(tenant, dl_id, sensor_uid, trace.get("from"), trace.get("to"), FAILED, "adopt")
        raise _internal() from None
    _log(tenant, dl_id, sensor_uid, out["profileFrom"], out["profileTo"], out["result"])
    return out


def _adopt_locked(tenant: str, dl_id: str, sensor_uid: str, user: str, trace: dict) -> dict:
    with ExitStack() as stack:
        lock = stack.enter_context(dataloggers.profile_change_lock(tenant))
        # Read under the placement and shared locks; the Device's own lock (taken by every profile
        # change of a Device) keeps its profile from changing until the switch is done.
        sensor, _ = link_confirm._sensor_of_active_link(tenant, dl_id, sensor_uid)
        urn, external_id = sensor["device_urn"], sensor["external_id"]
        if sensor["state"] != "connected" or not urn or not external_id:
            raise ApiError(409, "sensor_not_connected")
        stack.enter_context(dataloggers.device_profile_lock(tenant, urn))
        link = dataloggers.device_link(tenant, urn)
        if not link or str(link.get("datalogger_id")) != str(dl_id):
            raise ApiError(409, "device_not_on_datalogger")
        code = sensor["profile_code"]
        if code:
            own = dataloggers.read_profile(tenant, code)
            if not own or own.get("instance_device_urn") != urn:
                raise ApiError(409, "instance_profile_missing")
            from_code = (own.get("metadata") or {}).get("adoptedFrom")
            trace.update({"from": from_code, "to": code})
            if not _pending(tenant, dl_id, sensor_uid):
                on_device = _broker_code(tenant, urn)
                if on_device != code:
                    logger.critical("INCONSISTENCY: a converted sensor's Device is on another profile: "
                                    "tenant=%s datalogger=%s sensor=%s expected=%s found=%s",
                                    tenant, dl_id, sensor_uid, code, on_device)
                    raise ApiError(409, "device_profile_mismatch")
                return _result(sensor_uid, ALREADY, urn, from_code, code)
            if not (own.get("metadata") or {}).get(dataloggers.ADOPT_IN_PROGRESS):
                # Pending because of another operation (an outputs change of a sensor the link placed,
                # or of a converted one): that operation resumes it, not this one.
                raise ApiError(409, "device_update_pending")
            before = link_routing.sensor_entries(own, sensor_uid, _outputs(tenant, dl_id, sensor_uid), True)
        else:
            from_code = _broker_code(tenant, urn)
            trace["from"] = from_code
            profile, before, planned = _plan(tenant, dl_id, sensor, from_code)
            code = profile["code"]
            trace["to"] = code
            _store(tenant, dl_id, sensor_uid, profile, user, planned)
        try:
            dataloggers.adopt_device_profile(tenant, urn, code, lock)
        except Exception:
            _undo_unless_switched(tenant, dl_id, sensor_uid, urn, code, from_code)
            raise
    _finish(tenant, dl_id, sensor_uid, code)       # only now may a build tell the logger
    try:
        doc = link_routing.rebuild(tenant, dl_id, user)
    except Exception as exc:
        # The sensor IS converted and its entries are the same by construction; the logger's document
        # is held by something else (another sensor's unconfirmed update) or failed, and the next
        # rebuild of the logger carries this sensor unchanged.
        error = exc if isinstance(exc, ApiError) else _internal()
        logger.warning("converted, the routing document was not rebuilt: tenant=%s datalogger=%s sensor=%s "
                       "step=%s error=%s", tenant, dl_id, sensor_uid, error.step, type(exc).__name__)
        return _result(sensor_uid, ADOPTED, urn, from_code, code,
                       routing_error={"status": error.status, "error": error.message, "step": error.step})
    after = [e for d in (doc or {}).get("devices", []) if d.get("externalId") == external_id
             for e in d.get("outputs", [])]
    unchanged = after == before
    if not unchanged:
        logger.critical("INCONSISTENCY: the routing of a converted sensor changed: tenant=%s datalogger=%s "
                        "sensor=%s", tenant, dl_id, sensor_uid)
    return _result(sensor_uid, ADOPTED, urn, from_code, code, unchanged)


@dataloggers.in_step("db", "Database error")
def _finish(tenant: str, dl_id: str, sensor_uid: str, code: str) -> None:
    """The Device is on its profile: the pending flag and the conversion mark go in one transaction."""
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("UPDATE iot_datalogger_declared_sensors SET device_update_pending = false "
                    "WHERE datalogger_id = %s AND tenant_id = %s AND sensor_uid = %s",
                    (dl_id, tenant, sensor_uid))
        cur.execute("UPDATE sensor_profiles SET metadata = metadata - %s WHERE code = %s AND tenant_id = %s",
                    (dataloggers.ADOPT_IN_PROGRESS, code, tenant))
        conn.commit()


def _undo_unless_switched(tenant: str, dl_id: str, sensor_uid: str, urn: str, code: str,
                          from_code: str) -> None:
    """After a failed switch: back to the shared profile when the broker says the Device is still on it.

    `change_device_profile` puts the IoT Agent attributes back when its last write fails, so a Device
    the broker shows on `from_code` is as it was: steps 1-2 are undone and the logger's routing is not
    held. Any other answer (the instance code, another, none, a broker error) keeps the sensor pending:
    the same call resumes the switch. Never raises.
    """
    try:
        now = link_routing.device_profile_codes(tenant, [urn]).get(urn)
    except Exception as exc:
        logger.warning("conversion kept pending, the broker cannot be read: tenant=%s datalogger=%s sensor=%s "
                       "error=%s", tenant, dl_id, sensor_uid, type(exc).__name__)
        return
    if now != from_code:
        logger.warning("conversion kept pending, repeat it to finish: tenant=%s datalogger=%s sensor=%s "
                       "device_profile=%s", tenant, dl_id, sensor_uid, now)
        return
    try:
        with get_db_connection_with_tenant(tenant) as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute("UPDATE iot_datalogger_declared_sensors SET profile_code = NULL, "
                        "device_update_pending = false WHERE datalogger_id = %s AND tenant_id = %s "
                        "AND sensor_uid = %s AND profile_code = %s", (dl_id, tenant, sensor_uid, code))
            cur.execute("DELETE FROM sensor_profiles WHERE code = %s AND tenant_id = %s "
                        "AND instance_device_urn = %s", (code, tenant, urn))
            conn.commit()
    except Exception as exc:
        logger.critical("INCONSISTENCY: a failed conversion was not undone; the sensor stays pending and "
                        "holds the routing of its datalogger until the conversion is repeated: tenant=%s "
                        "datalogger=%s sensor=%s error=%s", tenant, dl_id, sensor_uid, type(exc).__name__)


@dataloggers.in_step("db", "Database error")
def _connected_sensors(tenant: str, dl_id: str) -> list:
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT routing_state FROM iot_datalogger_links "
                    "WHERE datalogger_id = %s AND tenant_id = %s", (dl_id, tenant))
        link = cur.fetchone()
        cur.execute("SELECT sensor_uid, state, declared, external_id, device_urn, profile_code "
                    "FROM iot_datalogger_declared_sensors WHERE datalogger_id = %s AND tenant_id = %s",
                    (dl_id, tenant))
        rows = cur.fetchall()
        conn.rollback()
    if (link or {}).get("routing_state") != "platform":
        raise ApiError(409, "link_not_active")
    # The sensors the shared-profile guard counts (`dataloggers.platform_loggers_of_devices`): connected
    # with a Device, declared now or not, so that converting them all always lifts the guard.
    return sorted(r["sensor_uid"] for r in rows if r["state"] == "connected" and r["device_urn"])


def adopt_all(tenant: str, dl_id: str, user: str) -> dict:
    """Every connected sensor of the logger, one after another; one result each, in sensor order."""
    dl_id = dataloggers.require_usable_datalogger(tenant, dl_id)["id"]
    results = []
    for sensor_uid in _connected_sensors(tenant, dl_id):
        try:
            results.append(adopt_sensor(tenant, dl_id, sensor_uid, user))
        except ApiError as exc:          # adopt_sensor turns any other error into a 500 ApiError
            if exc.status == 409 and exc.message == "device_update_pending":
                # Not a failure: an outputs change is pending on it, and the outputs route resumes it.
                results.append({"sensorUid": sensor_uid, "result": PENDING, "error": exc.message})
                continue
            results.append({"sensorUid": sensor_uid, "result": FAILED, "status": exc.status,
                            "error": exc.message, "step": exc.step})
    return {"dataloggerId": str(dl_id), "sensors": results}
