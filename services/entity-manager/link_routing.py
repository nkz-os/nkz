"""Datalogger link: the routing document, the platform's instruction to a paired logger.

For every output the logger declared and a person placed, the document says under which Device
(`externalId`) and key to publish, with which statistics and window, and which outputs to stop
publishing (`removed`). Every version is kept in `iot_datalogger_routing_history` with its author.

`rebuild` is the only writer. In one transaction holding the link row `FOR UPDATE` it reads the
stored declaration and the sensors, builds the document, runs the platform's own copy of the
logger's checks (`link_wire.check_routing`) and, only when the content differs from the current
document, stores the next version. What a failure leaves behind:

  * the self-check fails: 500 `routing`, nothing is written, no version changes;
  * the context broker cannot be read for a legacy Device's profile: 502 `routing`, nothing written;
  * a database error: 502 `routing`, the transaction is rolled back.

A logger still in `declared_only` is never sent a document: `rebuild` does nothing for it.

The profile of a legacy Device (one that existed before pairing) is known only to the broker, so
it is read BEFORE the lock is taken, afresh on every attempt; if the set of legacy Devices seen under
the lock differs from the one read, the transaction is repeated (at most three attempts).
PostgreSQL decides whether a Device still belongs to the logger (`iot_datalogger_devices`, read under
the lock); the broker only supplies the profile code. A Device that is still linked MUST resolve to a
profile: if it does not, the build fails (502) and nothing is stored, so a broker that answers 200 with
an empty or partial list can never tell the logger to stop publishing. A Device no longer linked has no
entries and its routed outputs go to `removed`. An output that was ever routed and is no longer listed stays in `removed`
forever; `removed` only ever grows.

Nothing here writes to the context broker, and nothing is deleted. Nothing a logger sent is logged.
"""
import logging
from typing import Callable, Dict, Iterable, Optional

from psycopg2.extras import Json, RealDictCursor

import dataloggers
import link_db
import link_wire
from dataloggers import ApiError
from db_helper import get_db_connection_with_tenant
from device_profile import entity_profile_code

logger = logging.getLogger(__name__)

MAX_REPORT_BYTES = 65_536
MAX_REPORT_DETAILS = 50
_MAX_TEXT = 200
_MAX_ATTEMPTS = 3
REJECTION_REASONS = frozenset({"malformed", "duplicate_output", "unknown_id", "bad_external_id",
                               "omits_published", "cutover_mismatch"})
_DETAIL_KEYS = ("sensorUid", "outputUid", "name", "problem")

_LINK_SQL = ("SELECT routing_state, declaration, declaration_hash, routing_version, routing_document, "
             "routing_hash, routing_stale FROM iot_datalogger_links WHERE datalogger_id = %s AND tenant_id = %s FOR UPDATE")


class _NeedDeviceCodes(Exception):
    """Internal: legacy Devices whose profile code has not been read yet."""

    def __init__(self, urns: Iterable[str]):
        super().__init__("device profile codes needed")
        self.urns = sorted(urns)


# -- which measurement an output is published as ----------------------------------

def _measurements(profile: Optional[dict]) -> list:
    found = ((profile or {}).get("mapping") or {}).get("measurements")
    return [m for m in found if isinstance(m, dict)] if isinstance(found, list) else []


def match_measurement(profile: Optional[dict], output_uid: str, legacy_key: Optional[str],
                      instance: bool) -> Optional[dict]:
    """The measurement of `profile` an output is published as, or None.

    An instance profile (made by the link) names it in `metadata.linkOutputs`; a legacy sensor's
    profile is matched by the output's `legacy.key`: the measurement whose `sdmAttribute` equals
    it, else the one whose key does, the rule the logger has always applied.
    """
    measurements = _measurements(profile)
    if instance:
        attribute = (((profile or {}).get("metadata") or {}).get("linkOutputs") or {}).get(output_uid)
        if not attribute:
            return None
        return next((m for m in measurements if m.get("sdmAttribute") == attribute), None)
    if not legacy_key:
        return None
    for m in measurements:
        attribute = m.get("sdmAttribute")
        if attribute and legacy_key in (attribute, dataloggers._config_measurement(m)["sdmAttribute"]):
            return m
    return next((m for m in measurements if dataloggers._config_measurement(m)["key"] == legacy_key), None)


def device_profile_codes(tenant: str, urns: Iterable[str]) -> Dict[str, Optional[str]]:
    """{device urn: profile code or None} read from the broker (a read; nothing is written)."""
    wanted = sorted(set(urns))
    if not wanted:
        return {}
    entities = dataloggers._orion_devices(tenant, wanted)
    return {urn: entity_profile_code(tenant, entities.get(urn)) for urn in wanted}


def _window(profile: dict) -> Optional[int]:
    window = (profile.get("mapping") or {}).get("windowSeconds")
    return window if isinstance(window, int) and not isinstance(window, bool) and window > 0 else None


# -- building ---------------------------------------------------------------------

def _placed(cur, tenant: str, dl_id: str) -> list:
    """Declared, `connected` sensors whose Device is still linked to this logger, by sensor_uid.

    Read in the caller's transaction. A connected sensor whose Device link is gone is not placed.
    """
    where = (dl_id, tenant)
    cur.execute("SELECT sensor_uid, state, declared, external_id, device_urn, profile_code, "
                "device_update_pending FROM iot_datalogger_declared_sensors "
                "WHERE datalogger_id = %s AND tenant_id = %s", where)
    sensors = sorted(cur.fetchall(), key=lambda r: r["sensor_uid"])
    cur.execute("SELECT device_urn FROM iot_datalogger_devices WHERE tenant_id = %s AND datalogger_id = %s",
                (tenant, dl_id))
    linked = {r["device_urn"] for r in cur.fetchall()}
    return [s for s in sensors if s["declared"] and s["state"] == "connected" and s["external_id"]
            and s["device_urn"] in linked]


def _legacy_urns(placed: list) -> set:
    return {s["device_urn"] for s in placed if not s["profile_code"]}


def _unavailable() -> ApiError:
    return ApiError(502, "Device profile unavailable", "routing")


def _hold(dl_id: str, sensor_uids: list) -> None:
    """No document while a Device update is unconfirmed: one WARNING with the ids, then the 502."""
    logger.warning("routing held, device update pending: datalogger=%s sensors=%s", dl_id, sorted(sensor_uids))
    raise link_db.DeviceUpdatePending(sensor_uids)


def build(cur, tenant: str, dl_id: str, device_codes: dict) -> dict:
    """The document for what `cur`'s transaction sees (version 0: `rebuild` numbers it).

    One entry per declared output of a connected, declared sensor whose Device is still linked to the
    logger and that maps to a measurement of its profile; a device appears only when it has an entry.
    `removed` is every output ever routed that has no entry now. `device_codes` maps a legacy Device
    urn to the profile code the broker gave; `build` never reads the broker. A linked Device whose
    profile does not resolve raises 502 `Device profile unavailable`, never a silent omission; a sensor
    whose Device update is not confirmed (`device_update_pending`) raises 502 `Device update pending`.
    """
    placed = _placed(cur, tenant, dl_id)
    needed = _legacy_urns(placed)
    if needed - device_codes.keys():
        raise _NeedDeviceCodes(needed)
    where = (dl_id, tenant)
    cur.execute("SELECT sensor_uid, output_uid, legacy_key, declared FROM iot_datalogger_declared_outputs "
                "WHERE datalogger_id = %s AND tenant_id = %s", where)
    outputs = {}
    for row in cur.fetchall():
        if row["declared"]:
            outputs.setdefault(row["sensor_uid"], []).append(row)
    cur.execute("SELECT output_uid FROM iot_datalogger_routed_outputs "
                "WHERE datalogger_id = %s AND tenant_id = %s", where)
    routed = {row["output_uid"] for row in cur.fetchall()}

    profiles: Dict[str, Optional[dict]] = {}
    devices, entered = [], set()
    held = [s["sensor_uid"] for s in placed if s.get("device_update_pending")]
    if held:
        _hold(dl_id, held)
    for sensor in placed:
        code = sensor["profile_code"] or device_codes.get(sensor["device_urn"])
        if code and code not in profiles:
            profiles[code] = dataloggers.read_profile(tenant, code)
        profile = profiles.get(code) if code else None
        if not profile:
            logger.error("routing: profile unavailable: datalogger=%s sensor=%s", dl_id, sensor["sensor_uid"])
            raise _unavailable()
        entries = sensor_entries(profile, sensor["sensor_uid"], outputs.get(sensor["sensor_uid"], []),
                                 bool(sensor["profile_code"]))
        if entries:
            devices.append({"externalId": sensor["external_id"], "windowSeconds": _window(profile),
                            "outputs": entries})
            entered.update(e["outputUid"] for e in entries)
    # The profile reads above ran on their own connections. A change of an instance profile commits its
    # pending flag together with the profile, so a profile seen above has its flag visible to this later
    # statement: re-read the flags before the document is used.
    cur.execute("SELECT sensor_uid, device_update_pending FROM iot_datalogger_declared_sensors "
                "WHERE datalogger_id = %s AND tenant_id = %s AND device_update_pending", where)
    flagged = {r["sensor_uid"] for r in cur.fetchall() if r.get("device_update_pending")}
    held = [s["sensor_uid"] for s in placed if s["sensor_uid"] in flagged]
    if held:
        _hold(dl_id, held)
    devices.sort(key=lambda d: d["externalId"])
    return {"schema": link_wire.ROUTING_SCHEMA, "version": 0, "devices": devices,
            "removed": sorted(routed - entered)}


def sensor_entries(profile: Optional[dict], sensor_uid: str, outputs: list, instance: bool) -> list:
    """The document entries of one sensor: one per declared output that maps to a measurement of
    `profile` with a key (at most one output per measurement), in output order. Pure."""
    claimed, entries = set(), []
    for out in sorted(outputs, key=lambda r: r["output_uid"]):
        m = match_measurement(profile, out["output_uid"], out.get("legacy_key"), instance)
        if m is None or id(m) in claimed:
            continue
        published = dataloggers._config_measurement(m)
        if not isinstance(published["key"], str) or not published["key"]:
            continue
        claimed.add(id(m))
        entries.append({"outputUid": out["output_uid"], "sensorUid": sensor_uid,
                        "key": published["key"], "statistics": published.get("statistics", {})})
    return entries


def has_entry(cur, tenant: str, dl_id: str, output_uid: str, codes: dict) -> bool:
    """True when the document `build` makes now has an entry for `output_uid` (same function, same snapshot)."""
    doc = build(cur, tenant, dl_id, device_codes=codes)
    return any(e["outputUid"] == output_uid for d in doc["devices"] for e in d["outputs"])


def _known(declaration: dict) -> Dict[str, set]:
    return {s["sensorUid"]: {o["outputUid"] for o in s["outputs"]} for s in declaration["sensors"]}


# -- storing ----------------------------------------------------------------------

def _lock_link(cur, tenant: str, dl_id: str) -> Optional[dict]:
    cur.execute(_LINK_SQL, (dl_id, tenant))
    return cur.fetchone()


def _rebuild_once(tenant: str, dl_id: str, user: str, codes: dict,
                  before: Optional[Callable]) -> Optional[dict]:
    with link_db.refusing_after(get_db_connection_with_tenant(tenant)) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        try:
            link = _lock_link(cur, tenant, dl_id)
            if before is not None:
                before(cur, link, codes)
                link = _lock_link(cur, tenant, dl_id)
            end = conn.commit if before is not None else conn.rollback   # `before` writes: keep it
            if not link or link["routing_state"] != "platform" or not link["declaration"]:
                end()
                return None
            doc = build(cur, tenant, dl_id, device_codes=codes)
            version = int(link["routing_version"] or 0)
            doc["version"] = version
            problem = link_wire.check_routing(doc, _known(link["declaration"]), set())
            if problem is not None:
                failure = link_wire.routing_failure(doc)
                where, rule = (failure.where, failure.rule) if failure else (None, None)
                logger.error("routing self-check failed: datalogger=%s reason=%s device=%r rule=%s",
                             dl_id, problem[0], where, rule)
                if rule:
                    shown = where if isinstance(where, str) and link_wire.EXTERNAL_ID_RE.fullmatch(where) else "?"
                    raise ApiError(500, f"Routing self-check failed: {shown} {rule}", "routing")
                raise ApiError(500, "Routing self-check failed", "routing")
            if link["routing_document"] is not None and link["routing_hash"] == link_wire.canonical_hash(doc):
                if link.get("routing_stale"):    # nothing new to store, and the logger is not behind
                    cur.execute("UPDATE iot_datalogger_links SET routing_stale = false "
                                "WHERE datalogger_id = %s AND tenant_id = %s", (dl_id, tenant))
                    conn.commit()
                else:
                    end()
                return link["routing_document"]
            doc["version"] = version + 1
            digest = link_wire.canonical_hash(doc)
            cur.execute("UPDATE iot_datalogger_links SET routing_version = %s, routing_document = %s, "
                        "routing_hash = %s, routing_stale = false WHERE datalogger_id = %s AND tenant_id = %s",
                        (doc["version"], Json(doc), digest, dl_id, tenant))
            cur.execute("INSERT INTO iot_datalogger_routing_history (datalogger_id, tenant_id, version, "
                        "hash, document, created_by) VALUES (%s, %s, %s, %s, %s, %s)",
                        (dl_id, tenant, doc["version"], digest, Json(doc), user))
            for device in doc["devices"]:
                for entry in device["outputs"]:
                    cur.execute("INSERT INTO iot_datalogger_routed_outputs (datalogger_id, tenant_id, "
                                "output_uid) VALUES (%s, %s, %s) "
                                "ON CONFLICT (datalogger_id, output_uid) DO NOTHING",
                                (dl_id, tenant, entry["outputUid"]))
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    logger.info("routing document stored: datalogger=%s version=%s", dl_id, doc["version"])
    return doc


def _unlocked_legacy_urns(tenant: str, dl_id: str) -> set:
    """The legacy Devices of the logger's placed sensors, by a plain read (no lock)."""
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        urns = _legacy_urns(_placed(cur, tenant, dl_id))
        conn.rollback()
    return urns


@dataloggers.in_step("routing", "Routing could not be built")
def rebuild(tenant: str, dl_id: str, user: str, before: Optional[Callable] = None) -> Optional[dict]:
    """Build and, when it changed, store the next routing document; returns the current document.

    None when there is nothing to send: no link row, no declaration yet, or `declared_only`.
    `before(cur, link, codes)`, when given, runs first under the same lock and transaction (the
    activation flips the state, a stop checks and records); `link` is None when the logger is not
    paired; `codes` are the profile codes of this attempt, for a `build` of its own.

    Each attempt reads the broker afresh for the legacy Devices (first from an unlocked read, later
    from the set the locked pass saw) and retries only when the set under the lock differs. Limit: a
    profile code changed in the broker between that read and the lock is picked up by the next rebuild.
    """
    try:
        return _rebuild_attempts(tenant, dl_id, user, before)
    except ApiError as exc:
        if exc.status >= 500:
            _mark_stale(tenant, dl_id)
        raise                      # a refusal of the request (4xx) says nothing about the logger's routing
    except Exception:
        _mark_stale(tenant, dl_id)
        raise


def _rebuild_attempts(tenant: str, dl_id: str, user: str, before: Optional[Callable]) -> Optional[dict]:
    if before is None and _routing_state(tenant, dl_id) != "platform":
        return None          # `declared_only` or not paired: nothing to build, so the broker is not read
    urns = None
    for _ in range(_MAX_ATTEMPTS):
        if urns is None:
            urns = _unlocked_legacy_urns(tenant, dl_id)
        try:
            codes = device_profile_codes(tenant, urns)
        except ApiError as exc:
            raise ApiError(502, exc.message, "routing") from None
        try:
            return _rebuild_once(tenant, dl_id, user, codes, before)
        except _NeedDeviceCodes as need:
            urns = set(need.urns)
    raise ApiError(500, "Routing could not be built", "routing")


def _mark_stale(tenant: str, dl_id: str) -> None:
    """After a failed rebuild: the logger of a `platform` link may be on stale routing. Best effort,
    on its own connection; a failure here is logged and never replaces the rebuild's error."""
    try:
        with get_db_connection_with_tenant(tenant) as conn:
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute("UPDATE iot_datalogger_links SET routing_stale = true WHERE datalogger_id = %s "
                        "AND tenant_id = %s AND routing_state = 'platform'", (dl_id, tenant))
            conn.commit()
    except Exception as exc:
        logger.error("routing stale marker not set: datalogger=%s error=%s", dl_id, type(exc).__name__)


# -- after an existing operation changed what a Device needs ------------------------

def rebuild_for_devices(tenant: str, device_urns: Iterable[str], user: str) -> list:
    """Rebuild the document of every `platform` logger of the tenant with a `connected` declared
    sensor on one of the Devices; returns their ids. For the operations that already existed and
    changed a Device's profile (a shared profile edit, a profile switch).

    Nothing found: `[]`, and no lock and no broker call. A `declared_only` logger is never found.
    Every logger is tried; when some rebuild fails the others still run and the first failure is
    raised afterwards (the document of a logger that failed is built by the next rebuild).
    """
    return _rebuild_each(tenant, dataloggers.platform_loggers_of_devices(tenant, device_urns), user)


def rebuild_all_platform(tenant: str, user: str) -> list:
    """Rebuild every `platform` logger of the tenant (for when the Devices of a change cannot be
    listed); returns their ids. None: `[]`, no lock, no broker call. Failures as `rebuild_for_devices`."""
    return _rebuild_each(tenant, dataloggers.platform_loggers(tenant), user)


def _rebuild_each(tenant: str, dl_ids: list, user: str) -> list:
    rebuilt, failure = [], None
    for dl_id in dl_ids:
        try:
            rebuild(tenant, dl_id, user)
        except ApiError as exc:
            failure = failure or exc
            continue
        rebuilt.append(dl_id)
    if failure is not None:
        raise failure
    return rebuilt


@dataloggers.in_step("routing", "Routing could not be built")
def _routing_state(tenant: str, dl_id: str) -> Optional[str]:
    with get_db_connection_with_tenant(tenant) as conn:
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute("SELECT routing_state FROM iot_datalogger_links WHERE datalogger_id = %s AND tenant_id = %s",
                    (dl_id, tenant))
        row = cur.fetchone()
    return row["routing_state"] if row else None


def rebuild_if_platform(tenant: str, dl_id: str, user: str) -> bool:
    """`rebuild` for a logger in `platform` state, nothing at all for any other; True when it ran."""
    if _routing_state(tenant, dl_id) != "platform":
        return False
    rebuild(tenant, dl_id, user)
    return True


# -- what the logger reports --------------------------------------------------------

def _text(value, required: bool = False) -> Optional[str]:
    if not isinstance(value, str) or (required and not value):
        raise ApiError(400, "invalid_report")
    return value[:_MAX_TEXT]


def checked_report(raw) -> dict:
    """The wire fields of an `applied` report, bounded; 400 `invalid_report` for anything else.

    Only `version`, `hash`, `result`, `reason` and `details` are kept; `details` is cut to its first
    50 items and each text to 200 characters. The result is what is stored and shown.
    """
    if not isinstance(raw, dict):
        raise ApiError(400, "invalid_report")
    version, digest, result, reason = raw.get("version"), raw.get("hash"), raw.get("result"), raw.get("reason")
    if isinstance(version, bool) or not isinstance(version, int) or not isinstance(digest, str) \
            or not 0 < len(digest) <= 128 or result not in ("applied", "rejected") \
            or not (reason is None or reason in REJECTION_REASONS):
        raise ApiError(400, "invalid_report")
    details = raw.get("details", [])
    if not isinstance(details, list):
        raise ApiError(400, "invalid_report")
    kept = []
    for item in details[:MAX_REPORT_DETAILS]:
        if not isinstance(item, dict):
            raise ApiError(400, "invalid_report")
        entry = {key: _text(item[key]) for key in _DETAIL_KEYS if key in item}
        entry["problem"] = _text(item.get("problem"), required=True)
        kept.append(entry)
    return {"version": version, "hash": digest, "result": result, "reason": reason, "details": kept}
