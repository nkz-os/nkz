"""Datalogger link: an installer places one declared sensor and assigns its outputs.

Placing a sensor creates a Device through the registration path of the sensor wizard
(`blueprints.sensors._register_core`) with a profile of its own, an "instance profile":
`sensor_profiles.instance_device_urn` names the one Device that may use it. One measurement per
output, named and keyed by the platform parameter (`sdmAttribute`) the output is assigned to;
`metadata.linkOutputs` maps each output to that parameter, which is what the link status reads
back as `assigned`.

Order of `confirm_sensor`, and what a failure leaves behind:

  1. validate (read-only): nothing is written on a refusal. The medium the sensor measures
     (`observationContext`) is required and never assumed: 422 `medium_required`;
  2. reserve `external_id` and `profile_code = "inst-" + external_id` on the declared-sensor row,
     state `incomplete`, and commit. A retry reuses them, so it never creates a second
     DeviceModel. A failure leaves the sensor as it was;
  3. insert the instance profile and its `sensor_profile_history` row in one transaction (a retry
     finds the row and writes the same content again). A failure leaves the sensor `incomplete`;
  4. register the Device (`_register_core`, which undoes its own steps). If it fails the
     instance profile row is deleted again, unless a link row of the Device exists (it is
     then not ours to remove) and the sensor stays `incomplete` with the reserved ids; the
     DeviceModel it may have written is shared by retries and is kept. A second call resumes;
     when the Device is already linked to this datalogger it goes straight to step 5;
  5. set the sensor `connected` with its `device_urn`. A failure leaves a working Device and an
     `incomplete` sensor; a second call finishes the job;
  6. rebuild the routing document (`link_routing.rebuild`, a no-op for a `declared_only` logger). A
     failure leaves the placement as it is (the sensor is already `connected`) and answers with the
     rebuild's 5xx (step `routing`). A second confirm is refused (`sensor_not_placeable`); the retry is
     `activate`, and the next output change or declaration builds it as well.

Placing one sensor is exclusive across processes: a session-level advisory lock keyed on
(tenant, datalogger id, sensor uid), non-blocking, on its own connection (the helpers of
`writer_move_lock`), is held from before step 2 until after step 5, and for the whole of
`change_outputs`. A caller that cannot get it answers 409 `placement_in_progress` having written
nothing; a lock query that fails is 502 `db`. The sensor row is read again once the lock is held.

A confirm that finds the Device of its sensor already created by an earlier attempt finishes
step 5 and never applies its own body: the answer says `resumed` (200) when the body matches the
stored instance profile, and is 409 `placed_with_earlier_values` when it does not.

`change_outputs` rebuilds the routing document after the Device was updated. The rebuild runs while
the placement lock is still held, and before a `placed_with_earlier_values` answer is given.

`device_update_pending` on the sensor row is set in the transaction that saves a changed instance
profile and cleared only once the IoT Agent update of the Device is confirmed; while it is set
`link_routing.build` fails (502 `routing`), so the logger is told nothing new. `confirm_sensor` does
not use it: a sensor is `connected` (the only state `build` reads) only after `_register_core`
answered 201, which undoes its own steps on any failure, so no unconfirmed registration is ever routed.
"""
import logging
import re
import secrets
import unicodedata
from contextlib import ExitStack, contextmanager
from typing import Optional

import psycopg2
from psycopg2.extras import Json, RealDictCursor

import dataloggers
import deployments
import link_db
import link_proposals
import link_routing
import writer_move_lock
from common.window_statistics import BASE_NAME_STATISTICS, STATISTICS
from dataloggers import ApiError
from db_helper import get_db_connection_with_tenant

logger = logging.getLogger(__name__)

_SLUG_MAX = 48
_NAME_MAX = 200
_PLACEABLE = ("pending", "incomplete")
LOCK_CLASS = "link-placement"
_LOCK_SQL = "SELECT pg_try_advisory_lock(hashtext(%s), hashtext(%s))"


class OutputProblem(ApiError):
    """A 422 that names the output and what is wrong with it."""

    def __init__(self, output_uid: str, problem: str):
        super().__init__(422, "output_invalid")
        self.output_uid = output_uid
        self.problem = problem

    def body(self) -> dict:
        return {"error": self.message, "outputUid": self.output_uid, "problem": self.problem}


def new_external_id(name: str) -> str:
    """A slug of `name` ([a-z0-9-], at most 48 characters) and 6 random hex digits.

    `sensor-<hex>` when the slug is empty or would start with `gw-` (the gateway namespace).
    """
    folded = unicodedata.normalize("NFKD", name if isinstance(name, str) else "")
    ascii_name = folded.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name).strip("-")[:_SLUG_MAX].strip("-")
    token = secrets.token_hex(3)
    result = f"{slug}-{token}" if slug else f"sensor-{token}"
    if result.startswith("gw-"):
        result = f"sensor-{token}"
    return result


class PlacedWithEarlierValues(ApiError):
    """409: the Device was placed by an earlier attempt and keeps that attempt's outputs."""

    def __init__(self, entity_id: str, external_id: str):
        super().__init__(409, "placed_with_earlier_values")
        self.entity_id = entity_id
        self.external_id = external_id

    def body(self) -> dict:
        return {"error": self.message, "entity_id": self.entity_id, "externalId": self.external_id}


def _connect_lock():
    return writer_move_lock._connect()


@contextmanager
def _placement_lock(tenant: str, dl_id: str, sensor_uid: str):
    """Exclusive, non-blocking, released on exit (closing its connection releases it)."""
    try:
        conn = _connect_lock()
    except writer_move_lock.LockUnavailable:
        raise ApiError(502, "Database error", "db") from None
    try:
        try:
            with conn.cursor() as cur:
                cur.execute(_LOCK_SQL, (LOCK_CLASS, f"{tenant}:{dl_id}:{sensor_uid}"))
                got = bool(cur.fetchone()[0])
            conn.commit()
        except psycopg2.Error as exc:
            writer_move_lock._rollback(conn)
            logger.error("placement lock query failed: %s", type(exc).__name__)
            raise ApiError(502, "Database error", "db") from None
        if not got:
            raise ApiError(409, "placement_in_progress")
        yield
    finally:
        writer_move_lock._close(conn)


def _urn(tenant: str, external_id: str) -> str:
    return f"urn:ngsi-ld:Device:{tenant}:{external_id}"


# -- reads ------------------------------------------------------------------

@dataloggers.in_step("db", "Database error")
def _read_declared(tenant: str, dl_id: str, sensor_uid: str) -> tuple:
    """(routing_state or None, the sensor row, its output rows); 404 when the sensor is not declared."""
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT routing_state FROM iot_datalogger_links "
                    "WHERE datalogger_id = %s AND tenant_id = %s", (dl_id, tenant))
        link = cur.fetchone()
        cur.execute("SELECT sensor_uid, name, state, declared, maker, external_id, device_urn, "
                    "profile_code FROM iot_datalogger_declared_sensors "
                    "WHERE datalogger_id = %s AND tenant_id = %s", (dl_id, tenant))
        sensor = next((r for r in cur.fetchall() if r["sensor_uid"] == sensor_uid), None)
        cur.execute("SELECT sensor_uid, output_uid, name, unit, declared, duplicate_name "
                    "FROM iot_datalogger_declared_outputs "
                    "WHERE datalogger_id = %s AND tenant_id = %s", (dl_id, tenant))
        outputs = [r for r in cur.fetchall() if r["sensor_uid"] == sensor_uid]
        conn.rollback()
    if sensor is None:
        raise ApiError(404, "Sensor not found")
    return (link or {}).get("routing_state"), sensor, outputs


def _sensor_of_active_link(tenant: str, dl_id: str, sensor_uid: str) -> tuple:
    """(sensor row, output rows) of a logger in `platform` routing state."""
    state, sensor, outputs = _read_declared(tenant, dl_id, sensor_uid)
    if state != "platform":
        raise ApiError(409, "link_not_active")
    return sensor, outputs


# -- validation -------------------------------------------------------------

def _window(body: dict) -> Optional[int]:
    from blueprints import sensors  # imports this module

    window = body.get("windowSeconds")
    if window is not None:
        sensors.check_window_seconds(window)    # the rule of the profile-save route, not a copy
    return window


def _output_specs(tenant: str, declared: list, body: dict) -> list:
    """The body's outputs checked against the declaration: a list of (declared row, attribute, statistics).

    422 `output_invalid` names the first output that cannot be placed and the problem:
    undeclared, duplicate_output, duplicate_name, unit_unknown, no_parameter, unit_mismatch,
    duplicate_parameter or statistics_invalid.
    """
    items = body.get("outputs")
    if not isinstance(items, list) or not items or not all(isinstance(i, dict) for i in items):
        raise ApiError(400, "outputs must be a non-empty list")
    by_uid = {r["output_uid"]: r for r in declared}
    candidates = set(link_proposals.candidates())
    seen_uids, seen_attributes, specs = set(), set(), []
    for item in items:
        uid, attribute, statistics = item.get("outputUid"), item.get("sdmAttribute"), item.get("statistics")
        if not isinstance(uid, str) or not isinstance(attribute, str) or not attribute.strip():
            raise ApiError(400, "Each output needs outputUid and sdmAttribute")
        attribute = attribute.strip()
        row = by_uid.get(uid)
        if row is None or not row["declared"]:
            raise OutputProblem(uid, "undeclared")
        if uid in seen_uids:
            raise OutputProblem(uid, "duplicate_output")
        seen_uids.add(uid)
        if row["duplicate_name"]:
            raise OutputProblem(uid, "duplicate_name")
        if link_proposals.unit_unknown(row["unit"]):
            raise OutputProblem(uid, "unit_unknown")
        if attribute not in candidates:
            raise OutputProblem(uid, "no_parameter")
        unit_problem = link_proposals.check_unit(tenant, attribute, row["unit"])
        if unit_problem:
            raise OutputProblem(uid, unit_problem)
        if attribute in seen_attributes:
            raise OutputProblem(uid, "duplicate_parameter")
        seen_attributes.add(attribute)
        if (not isinstance(statistics, list) or not statistics
                or not all(isinstance(s, str) and s in STATISTICS for s in statistics)
                or not any(s in BASE_NAME_STATISTICS for s in statistics)):
            # A placed output always publishes its parameter itself (mean, last or sum): min/max/stddev alone
            # would leave the parameter without a value.
            raise OutputProblem(uid, "statistics_invalid")
        specs.append((row, attribute, list(statistics)))
    return specs


def _profile_content(tenant: str, name: str, specs: list, window: Optional[int]) -> tuple:
    """(profile name, validated mapping, {outputUid: sdmAttribute}); the hand-made profile rules apply."""
    from blueprints import sensors  # imports this module

    measurements = [{"type": attribute, "incomingKey": attribute, "sdmAttribute": attribute,
                     "unit": row["unit"] or "", "statistics": statistics}
                    for row, attribute, statistics in specs]
    mapping = {"measurements": measurements}
    if window is not None:
        mapping["windowSeconds"] = window
    profile_name, _, mapping = sensors._validated_profile(
        {"name": name, "sdm_entity_type": "Device", "mapping": mapping}, tenant)
    link_outputs = {row["output_uid"]: measured["sdmAttribute"]
                    for (row, _, _), measured in zip(specs, mapping["measurements"], strict=True)}
    return profile_name, mapping, link_outputs


def _maker_columns(maker) -> dict:
    """The profile's maker columns from a declared maker ({manufacturer, brand, model}); unusable values are left out."""
    columns = dict.fromkeys(("manufacturer_name", "brand_name", "model_name"))
    if not isinstance(maker, dict):
        return columns
    for key, column in (("manufacturer", "manufacturer_name"), ("brand", "brand_name"),
                        ("model", "model_name")):
        value = maker.get(key)
        if isinstance(value, str) and 1 <= len(value.strip()) <= 128:
            columns[column] = value.strip()
    return columns


def _placement(body: dict) -> dict:
    """The registration body fields of a confirm body; 400 before anything is written."""
    from blueprints import sensors  # imports this module

    name = body.get("name")
    if not isinstance(name, str) or not name.strip() or len(name) > _NAME_MAX:
        raise ApiError(400, "name is required")
    location = body.get("location")
    if not isinstance(location, dict):
        raise ApiError(400, "Location (lat, lon) is required")
    sensors._coordinate(location.get("lat"), "lat")
    sensors._coordinate(location.get("lon"), "lon")
    parcels = sensors._checked_parcels(body)
    return {"name": name.strip(), "location": {"lat": location["lat"], "lon": location["lon"]},
            "controlledAsset": parcels}


def _observation(body: dict, attributes: set) -> dict:
    """The medium fields of a confirm body, normalized; refused before anything is written."""
    from blueprints import sensors  # imports this module

    observation = sensors._validated_observation(
        {key: body[key] for key in ("observationContext", "channelOverrides") if key in body}, attributes)
    if not observation.get("observationContext"):
        raise ApiError(422, "medium_required")
    return {"observationContext": observation["observationContext"],
            "channelOverrides": observation.get("channelOverrides") or {}}


def _same_observation(tenant: str, urn: str, observation: dict) -> bool:
    """Whether the Device's current deployment declares exactly this medium."""
    current = deployments.current_by_device(tenant, [urn]).get(urn)
    return current is not None and all((current[key] or {}) == value for key, value in observation.items())


# -- writes -----------------------------------------------------------------

@dataloggers.in_step("db", "Database error")
def _reserve(tenant: str, dl_id: str, sensor_uid: str, name: str) -> tuple:
    """(external_id, profile_code) of the sensor, reserved on first use and reused afterwards."""
    with link_db.refusing_after(get_db_connection_with_tenant(tenant)) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT sensor_uid, state, declared, external_id, profile_code "
                    "FROM iot_datalogger_declared_sensors "
                    "WHERE datalogger_id = %s AND tenant_id = %s AND sensor_uid = %s FOR UPDATE",
                    (dl_id, tenant, sensor_uid))
        row = next((r for r in cur.fetchall() if r["sensor_uid"] == sensor_uid), None)
        if row is None:
            conn.rollback()
            raise ApiError(404, "Sensor not found")
        if row["state"] not in _PLACEABLE or not row["declared"]:
            conn.rollback()
            raise ApiError(409, "sensor_not_placeable")
        if row["external_id"] and row["profile_code"]:
            conn.rollback()
            return row["external_id"], row["profile_code"]
        external_id = new_external_id(name)
        profile_code = f"inst-{external_id}"
        cur.execute("UPDATE iot_datalogger_declared_sensors SET external_id = %s, profile_code = %s, "
                    "state = 'incomplete' WHERE datalogger_id = %s AND tenant_id = %s "
                    "AND sensor_uid = %s", (external_id, profile_code, dl_id, tenant, sensor_uid))
        conn.commit()
    return external_id, profile_code


@dataloggers.in_step("db", "Database error")
def _store_profile(tenant: str, code: str, urn: str, name: str, mapping: dict, link_outputs: dict,
                   maker: dict, user: str) -> None:
    """The instance profile of `urn` with its history row, in one transaction; again with the same code it is rewritten."""
    existing = dataloggers.read_profile(tenant, code)
    if existing and existing.get("instance_device_urn") != urn:
        raise ApiError(409, "Profile code is in use", "profile")
    values = {"name": name, "mapping": Json(mapping), "metadata": Json({"linkOutputs": link_outputs}),
              **maker}
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        if existing:
            assignments = ", ".join(f"{column} = %s" for column in values)
            cur.execute(f"UPDATE sensor_profiles SET {assignments} WHERE code = %s AND tenant_id = %s",
                        (*values.values(), code, tenant))
        else:
            columns = ("tenant_id", "code", "sdm_entity_type", "instance_device_urn", *values)
            cur.execute(f"INSERT INTO sensor_profiles ({', '.join(columns)}) "
                        f"VALUES ({', '.join(['%s'] * len(columns))})",
                        (tenant, code, "Device", urn, *values.values()))
        cur.execute("INSERT INTO sensor_profile_history (tenant_id, code, mapping, changed_by) "
                    "VALUES (%s, %s, %s, %s)", (tenant, code, Json(mapping), user))
        conn.commit()


def _drop_profile(tenant: str, code: str, urn: str) -> None:
    """Undo `_store_profile` after a failed registration; never raises."""
    try:
        if dataloggers.device_link(tenant, urn):
            logger.warning("instance profile kept, the device is linked: profile=%s", code)
            return
        with get_db_connection_with_tenant(tenant) as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute("DELETE FROM sensor_profiles WHERE code = %s AND tenant_id = %s "
                        "AND instance_device_urn = %s", (code, tenant, urn))
            conn.commit()
    except Exception as exc:
        logger.critical("INCONSISTENCY: instance profile %s of %s not deleted after a failed "
                        "registration: %s", code, urn, type(exc).__name__)


@dataloggers.in_step("db", "Database error")
def _connect(tenant: str, dl_id: str, sensor_uid: str, external_id: str, urn: str) -> bool:
    """True when the sensor row was updated; False when it is gone (its datalogger was deleted meanwhile)."""
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("UPDATE iot_datalogger_declared_sensors SET state = 'connected', "
                    "external_id = %s, device_urn = %s "
                    "WHERE datalogger_id = %s AND tenant_id = %s AND sensor_uid = %s",
                    (external_id, urn, dl_id, tenant, sensor_uid))
        updated = cur.rowcount == 1
        conn.commit()
    return updated


def _changed_during_placement() -> ApiError:
    return ApiError(409, "Datalogger link changed during placement", "link")


# -- a Device that was deleted ----------------------------------------------

def device_removed(tenant: str, device_urn: str, user: str) -> Optional[str]:
    """The PostgreSQL rows of a Device the broker and the IoT Agent no longer hold, then its logger.

    Called after the Device's entity and agent device were deleted. One transaction
    (`_forget_device`) removes what the platform keeps for it: its open deployment is closed (kept as
    history), the declared sensors placed on it go back to `pending` (placeable again with new ids),
    its row in the `sensors` catalogue is deleted (unless a namesake of the other entity type still on a
    logger owns it), and then its instance profile (the catalogue row references it, so the row goes
    first). The history of profile mappings, the closed deployments and
    their change log stay. Every statement is a no-op when there is nothing left to do, so a call that
    failed is finished by the same call again.

    The placement lock of each of its declared sensors is taken before, without waiting, as
    `confirm_sensor` takes it: when a placement or an output change of the same sensor is running this
    is 409 `placement_in_progress` having written nothing, and the same call can be repeated.

    Returns the datalogger id a sensor was released from (None when there was none). After the commit
    the routing document is rebuilt for each such logger in `platform` state; a failing rebuild raises
    its ApiError (5xx, step `routing`) and leaves the rest in place: `activate` builds the document.
    """
    external_id = dataloggers.parse_device_urn(tenant, device_urn)
    found = dataloggers.declared_sensors_on_device(tenant, device_urn)
    with ExitStack() as locks:
        for dl_id, sensor_uid in found:
            locks.enter_context(_placement_lock(tenant, dl_id, sensor_uid))
        closed, released = _forget_device(tenant, device_urn, external_id, found, user)
    if closed is not None:
        logger.info("deployment closed tenant=%s device=%s id=%s", tenant, device_urn, closed["id"])
    for dl_id, sensor_uid in released:
        logger.info("sensor released: datalogger=%s sensor=%s device=%s by=%s", dl_id, sensor_uid, device_urn, user)
    loggers = list(dict.fromkeys(dl_id for dl_id, _ in released))
    for dl_id in loggers:
        link_routing.rebuild_if_platform(tenant, dl_id, user)
    return loggers[0] if loggers else None


@dataloggers.in_step("db", "Database error")
def _forget_device(tenant: str, device_urn: str, external_id: str, found: list, user: str) -> tuple:
    """One transaction: (the deployment closed or None, [(datalogger id, sensor uid) released])."""
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        closed = deployments.close_open_on(cur, tenant, device_urn, user, "device deleted")
        released = []
        for dl_id, sensor_uid in found:
            cur.execute("UPDATE iot_datalogger_declared_sensors SET state = 'pending', device_urn = NULL, "
                        "external_id = NULL, profile_code = NULL, device_update_pending = false "
                        "WHERE datalogger_id = %s AND tenant_id = %s AND sensor_uid = %s AND device_urn = %s",
                        (dl_id, tenant, sensor_uid, device_urn))
            if cur.rowcount:
                released.append((dl_id, sensor_uid))
        # The catalogue row is a projection of the Device and references its profile: it goes first. It is
        # keyed by external id only, so a Device and a ManufacturingMachine of the same external id share it:
        # it is this Device's when it is on this Device's instance profile, and otherwise it goes only when
        # no namesake is still on a logger (that one's notifications write the row).
        cur.execute("DELETE FROM sensors WHERE tenant_id = %s AND external_id = %s "
                    "AND (profile_id IN (SELECT id FROM sensor_profiles WHERE tenant_id = %s "
                    "AND instance_device_urn = %s) "
                    "OR NOT EXISTS (SELECT 1 FROM iot_datalogger_devices WHERE tenant_id = %s "
                    "AND external_id = %s AND device_urn <> %s))",
                    (tenant, external_id, tenant, device_urn, tenant, external_id, device_urn))
        # By the Device, not by a sensor's profile code: an instance profile left without its sensor goes too.
        cur.execute("DELETE FROM sensor_profiles WHERE tenant_id = %s AND instance_device_urn = %s",
                    (tenant, device_urn))
        conn.commit()
    return closed, released


# -- the two operations -----------------------------------------------------

def confirm_sensor(tenant: str, dl_id: str, sensor_uid: str, body: dict, user: str) -> dict:
    """Place a declared sensor: its Device, its instance profile and its outputs. See the module notes.

    Returns `{entity_id, externalId}` (201); with `resumed: true` (200) when an earlier attempt had
    already made the Device. Raises 409 `placed_with_earlier_values` when that attempt's outputs differ.
    """
    dl_id = dataloggers.require_usable_datalogger(tenant, dl_id)["id"]
    with _placement_lock(tenant, dl_id, sensor_uid):
        return _confirm_locked(tenant, dl_id, sensor_uid, body, user)


def _confirm_locked(tenant: str, dl_id: str, sensor_uid: str, body: dict, user: str) -> dict:
    from blueprints import sensors  # imports this module

    sensor, declared = _sensor_of_active_link(tenant, dl_id, sensor_uid)
    if sensor["state"] not in _PLACEABLE or not sensor["declared"]:
        raise ApiError(409, "sensor_not_placeable")
    placement = _placement(body)
    window = _window(body)
    specs = _output_specs(tenant, declared, body)
    profile_name, mapping, link_outputs = _profile_content(tenant, placement["name"], specs, window)
    observation = _observation(body, set(link_outputs.values()))
    maker = _maker_columns(sensor["maker"])

    external_id, profile_code = _reserve(tenant, dl_id, sensor_uid, placement["name"])
    urn = _urn(tenant, external_id)
    linked = dataloggers.device_link(tenant, urn)
    resumed = bool(linked) and str(linked["datalogger_id"]) == dl_id
    result = {"entity_id": urn, "externalId": external_id}
    earlier_values = False

    if resumed:
        # The Device was made by an earlier call that stopped before the last step: its profile stays.
        profile = dataloggers.read_profile(tenant, profile_code)
        if not profile:
            _store_profile(tenant, profile_code, urn, profile_name, mapping, link_outputs, maker, user)
        else:
            stored = (profile.get("mapping"), (profile.get("metadata") or {}).get("linkOutputs"))
            earlier_values = stored != (mapping, link_outputs)
        earlier_values = earlier_values or not _same_observation(tenant, urn, observation)
        result["resumed"] = True
    else:
        _store_profile(tenant, profile_code, urn, profile_name, mapping, link_outputs, maker, user)
        try:
            registered, status = sensors._register_core(tenant, {
                "external_id": external_id, "name": placement["name"], "profile": profile_code,
                "location": placement["location"], "controlledAsset": placement["controlledAsset"],
                "datalogger_id": dl_id, **observation})
            if status != 201:
                raise ApiError(status, registered.get("error") or "Registration failed", "register")
        except Exception:
            _drop_profile(tenant, profile_code, urn)
            raise
        if registered.get("needs_rotation"):
            result["needs_rotation"] = True
        if registered.get("sensor_row_pending"):
            result["sensor_row_pending"] = True

    if not _connect(tenant, dl_id, sensor_uid, external_id, urn):
        # The datalogger vanished between the registration and now. The instance profile goes unless
        # the Device is still linked (`_drop_profile`); the Device itself is not deleted here: a person
        # removes it with the Device delete route.
        if not resumed:
            _drop_profile(tenant, profile_code, urn)
        logger.error("placement lost its sensor row: datalogger=%s sensor=%s device=%s", dl_id, sensor_uid, urn)
        raise _changed_during_placement()
    logger.info("sensor placed: datalogger=%s sensor=%s device=%s resumed=%s",
                dl_id, sensor_uid, urn, resumed)
    link_routing.rebuild(tenant, dl_id, user)
    if earlier_values:
        raise PlacedWithEarlierValues(urn, external_id)
    return result


def change_outputs(tenant: str, dl_id: str, sensor_uid: str, body: dict, user: str) -> dict:
    """Change the output assignment of a placed sensor: its instance profile, and only that Device.

    The profile is saved with its history row, then pushed through the profile-update path
    (IoT Agent device and Orion). Unless the push confirms THIS Device was updated (it is in the
    `reprovisioned` list, with no listing or refresh error) the answer is 502 `device_update`, before
    the routing rebuild: the profile row stays saved, the logger is told nothing new, and the same call
    can be repeated; it applies the saved profile.
    """
    dl_id = dataloggers.require_usable_datalogger(tenant, dl_id)["id"]
    with _placement_lock(tenant, dl_id, sensor_uid):
        return _change_outputs_locked(tenant, dl_id, sensor_uid, body, user)


def _change_outputs_locked(tenant: str, dl_id: str, sensor_uid: str, body: dict, user: str) -> dict:
    from blueprints import sensors  # imports this module

    sensor, declared = _sensor_of_active_link(tenant, dl_id, sensor_uid)
    code, urn = sensor["profile_code"], sensor["device_urn"]
    if sensor["state"] != "connected" or not code or not urn:
        raise ApiError(409, "sensor_not_connected")
    window = _window(body)
    specs = _output_specs(tenant, declared, body)

    with dataloggers.profile_change_lock(tenant) as lock:
        profile = dataloggers.read_profile(tenant, code)
        if not profile or profile.get("instance_device_urn") != urn:
            raise ApiError(409, "instance_profile_missing")
        metadata = profile.get("metadata") or {}
        if metadata.get(dataloggers.ADOPT_IN_PROGRESS):
            # A conversion to this profile is half done: the conversion route finishes it. Rewriting the
            # profile here would change what the conversion keeps and leave neither route able to end.
            raise ApiError(409, "adopt_pending", "adopt")
        profile_name, mapping, link_outputs = _profile_content(tenant, profile["name"], specs, window)
        # Only the outputs are this route's: every other metadata key (`adoptedFrom`) stays.
        columns = {"mapping": Json(mapping), "metadata": Json({**metadata, "linkOutputs": link_outputs})}

        def mark_pending(cur) -> None:     # in the transaction that saves the profile
            cur.execute("UPDATE iot_datalogger_declared_sensors SET device_update_pending = true "
                        "WHERE datalogger_id = %s AND tenant_id = %s AND sensor_uid = %s",
                        (dl_id, tenant, sensor_uid))
        if sensors._update_profile_row(tenant, code, columns, history_user=user, also=mark_pending) is None:
            raise ApiError(409, "instance_profile_missing")
        pushed = sensors._reprovision_profile_devices(tenant, code, mapping, lock)
    if urn not in pushed.get("reprovisioned", ()) or urn in pushed.get("failed", ()) \
            or pushed.get("error") or pushed.get("refresh_failed"):
        # Positive confirmation only: a broker answer without the Device is not a success. The profile
        # row (and its history row) stay saved, nothing was rebuilt and the logger was told nothing new;
        # the same call again applies the saved profile.
        logger.error("instance profile saved, device not confirmed updated: device=%s result=%s", urn, pushed)
        raise ApiError(502, "Device update failed", "device_update")
    _clear_device_update_pending(tenant, dl_id, sensor_uid)     # only now may a build tell the logger
    link_routing.rebuild(tenant, dl_id, user)
    return {"entity_id": urn, "externalId": sensor["external_id"], "outputs": link_outputs}


@dataloggers.in_step("db", "Database error")
def _clear_device_update_pending(tenant: str, dl_id: str, sensor_uid: str) -> None:
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("UPDATE iot_datalogger_declared_sensors SET device_update_pending = false "
                    "WHERE datalogger_id = %s AND tenant_id = %s AND sensor_uid = %s",
                    (dl_id, tenant, sensor_uid))
        conn.commit()
