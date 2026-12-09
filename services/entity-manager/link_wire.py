"""Datalogger link wire rules (v1): hashing and validation of the declaration and routing documents.

Pure functions (standard library plus the statistic names of `common.window_statistics`). The same rules are implemented by the logger
against the same golden vectors, so the hash rule and the reason strings are exact.
"""
import hashlib
import json
import re
import uuid
from typing import Dict, List, Optional, Set, Tuple

from common.window_statistics import STATISTICS

DECLARATION_SCHEMA = "nkz-datalogger-declaration/1"
ROUTING_SCHEMA = "nkz-datalogger-routing/1"
MAX_DECLARATION_BYTES = 1_048_576
MAX_SENSORS = 256
MAX_OUTPUTS_PER_SENSOR = 256

MIN_WINDOW_SECONDS = 60
MAX_WINDOW_SECONDS = 86_400

EXTERNAL_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
VALUE_TYPES = frozenset({"Number", "Text"})

_SENSOR_KEYS = ("active", "description", "legacy", "maker", "name", "outputs",
                "pollSeconds", "readOnly", "sensorUid")
_OUTPUT_KEYS = ("legacy", "name", "outputUid", "unit", "valueType")


class WireError(Exception):
    """A document broke a wire rule; `reason` is the exact wire reason string."""

    def __init__(self, reason: str, where: Optional[str] = None, rule: Optional[str] = None):
        super().__init__(reason)
        self.reason = reason
        self.where = where      # the device externalId a device rule broke on, else None
        self.rule = rule        # window_out_of_range | unknown_statistic | duplicate_key | missing_key


def canonical_hash(doc: dict) -> str:
    text = json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _is_uuid(value) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return str(uuid.UUID(value)) == value.lower()
    except ValueError:
        return False


def _require(cond: bool, reason: str = "invalid", where: Optional[str] = None,
             rule: Optional[str] = None) -> None:
    if not cond:
        raise WireError(reason, where, rule)


def validate_declaration(doc: dict) -> None:
    """Raise WireError("invalid" | "too_many_sensors" | "too_many_outputs"); extra keys are ignored."""
    _require(isinstance(doc, dict) and doc.get("schema") == DECLARATION_SCHEMA)
    _require(isinstance(doc.get("software"), dict))
    sensors = doc.get("sensors")
    _require(isinstance(sensors, list))
    if len(sensors) > MAX_SENSORS:
        raise WireError("too_many_sensors")
    sensor_uids: Set[str] = set()
    output_uids: Set[str] = set()
    for sensor in sensors:
        _require(isinstance(sensor, dict) and all(k in sensor for k in _SENSOR_KEYS))
        _require(_is_uuid(sensor["sensorUid"]) and sensor["sensorUid"] not in sensor_uids)
        sensor_uids.add(sensor["sensorUid"])
        outputs = sensor["outputs"]
        _require(isinstance(outputs, list))
        if len(outputs) > MAX_OUTPUTS_PER_SENSOR:
            raise WireError("too_many_outputs")
        for out in outputs:
            _require(isinstance(out, dict) and all(k in out for k in _OUTPUT_KEYS))
            _require(_is_uuid(out["outputUid"]) and out["outputUid"] not in output_uids)
            output_uids.add(out["outputUid"])
            _require(out["valueType"] in VALUE_TYPES)


def _published_keys(entry: dict) -> Set[str]:
    """Keys an entry publishes: the values of `statistics`, or `{key}` when there are none."""
    statistics = entry.get("statistics")
    return set(statistics.values()) if statistics else {entry["key"]}


def _check_device_rules(device: dict) -> None:
    """Window, statistic names, entry keys and key collisions of one device ("malformed", with where and rule)."""
    where = device["externalId"]
    window = device.get("windowSeconds")
    if window is not None:
        _require(isinstance(window, int) and not isinstance(window, bool)
                 and MIN_WINDOW_SECONDS <= window <= MAX_WINDOW_SECONDS, "malformed", where, "window_out_of_range")
    seen: Set[str] = set()
    entry_keys: Set[str] = set()
    for entry in device["outputs"]:
        key = entry.get("key")
        _require(isinstance(key, str) and key != "", "malformed", where, "missing_key")
        _require(key not in entry_keys, "malformed", where, "duplicate_key")   # one window per entry key
        entry_keys.add(key)
        statistics = entry.get("statistics")
        if statistics is not None:
            _require(isinstance(statistics, dict)
                     and all(name in STATISTICS and isinstance(value, str) and value != ""
                             for name, value in statistics.items()), "malformed", where, "unknown_statistic")
        keys = _published_keys(entry)
        _require(not (keys & seen), "malformed", where, "duplicate_key")
        seen |= keys


def validate_routing(doc: dict) -> None:
    """Procedure steps 1-2 plus the externalId rule: "malformed" | "duplicate_output" | "bad_external_id"."""
    _require(isinstance(doc, dict) and doc.get("schema") == ROUTING_SCHEMA, "malformed")
    version = doc.get("version")
    _require(isinstance(version, int) and not isinstance(version, bool), "malformed")
    devices, removed = doc.get("devices"), doc.get("removed")
    _require(isinstance(devices, list) and isinstance(removed, list), "malformed")
    _require(all(isinstance(r, str) for r in removed), "malformed")
    for device in devices:
        _require(isinstance(device, dict) and isinstance(device.get("externalId"), str)
                 and isinstance(device.get("outputs"), list), "malformed")
        for entry in device["outputs"]:
            _require(isinstance(entry, dict) and isinstance(entry.get("outputUid"), str)
                     and isinstance(entry.get("sensorUid"), str), "malformed")
        _check_device_rules(device)
    claimed = set(removed)
    for device in devices:
        for entry in device["outputs"]:
            if entry["outputUid"] in claimed:
                raise WireError("duplicate_output")
            claimed.add(entry["outputUid"])
    for device in devices:
        if not EXTERNAL_ID_RE.fullmatch(device["externalId"]):
            raise WireError("bad_external_id")


def routing_failure(doc: dict) -> Optional[WireError]:
    """The WireError `validate_routing` raises for `doc` (with where and rule for a device rule), or None."""
    try:
        validate_routing(doc)
    except WireError as exc:
        return exc
    return None


def check_routing(doc: dict, known: Dict[str, Set[str]],
                  published: Set[str]) -> Optional[Tuple[str, List[dict]]]:
    """Decision procedure steps 2-4. `known` maps sensorUid -> outputUids.

    Returns (reason, details) or None when the document passes. Unknown ids in
    `removed` are ignored.
    """
    try:
        validate_routing(doc)
    except WireError as exc:
        return exc.reason, []

    details: List[dict] = []
    seen_sensors: Set[str] = set()
    listed: Set[str] = set()
    for device in doc["devices"]:
        for entry in device["outputs"]:
            sensor_uid, output_uid = entry["sensorUid"], entry["outputUid"]
            listed.add(output_uid)
            if sensor_uid not in known:
                if sensor_uid not in seen_sensors:
                    seen_sensors.add(sensor_uid)
                    details.append({"sensorUid": sensor_uid})
            elif output_uid not in known[sensor_uid]:
                details.append({"outputUid": output_uid})
    if details:
        return "unknown_id", details

    covered = listed | set(doc["removed"])
    missing = sorted(published - covered)
    if missing:
        return "omits_published", [{"outputUid": uid} for uid in missing]
    return None
