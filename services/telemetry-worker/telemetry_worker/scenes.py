"""Satellite scene rows: EOSatelliteImagery entities kept whole as history.

A scene is not a sensor reading. Its row is the entity as notified, so a reader can
rebuild the scene of any day with the same parser it uses on the broker:

- ``observed_at`` is the arrival instant (the notification time), never an attribute
  ``observedAt``: a scene rewritten long after its acquisition must not land in a
  compressed chunk. The acquisition day stays in ``payload.raw.sensingDate``.
- ``payload`` is ``{"raw": <entity>}`` without ``measurements``, so nothing is copied to
  the measurements table and no profile, calibration or health check applies.
- A scene without ``sensingDate`` is dropped with a log; a tombstone (``retiredAt``,
  sent by the retiring module through the internal route, which marks its origin) is
  kept as ``{"raw": <entity>, "tombstone": true}``. A notified scene with ``retiredAt``
  is stored as a plain scene.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, Optional

_SDM = "https://smartdatamodels.org/dataModel.SatelliteImagery/"

# Both the compact name and the expanded IRI: a notification compacted without the
# platform context carries the IRI, and missing it would send the scene down the
# sensor path.
SCENE_TYPES = frozenset({"EOSatelliteImagery", _SDM + "EOSatelliteImagery"})
_SENSING_DATE_KEYS = ("sensingDate", _SDM + "sensingDate")
TOMBSTONE_KEY = "retiredAt"
# Set only by the internal tombstone route, stripped from every Orion notification:
# a scene that merely carries retiredAt in the broker is not a tombstone.
TOMBSTONE_ORIGIN_KEY = "@nkzTombstone"
MAX_TOMBSTONES_PER_CALL = 500

# Changes on every write of the same scene: left out of the dedup hash.
_VOLATILE_KEYS = frozenset({"modifiedAt", "dateModified", "createdAt", "observedAt"})


def is_scene_type(entity_type: Any) -> bool:
    return isinstance(entity_type, str) and entity_type in SCENE_TYPES


def is_tombstone(entity: Dict[str, Any]) -> bool:
    """A tombstone queued by the internal route (origin mark and retiredAt)."""
    return entity.get(TOMBSTONE_ORIGIN_KEY) is True and TOMBSTONE_KEY in entity


def without_origin_mark(entity: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in entity.items() if k != TOMBSTONE_ORIGIN_KEY}


def tenant_of(entity_id: str) -> str:
    """Tenant segment of a scene id (``urn:ngsi-ld:EOSatelliteImagery:{tenant}:…``), '' if none."""
    parts = entity_id.split(":")
    return parts[3] if len(parts) > 4 and parts[:2] == ["urn", "ngsi-ld"] else ""


def sensing_date(entity: Dict[str, Any]) -> Optional[date]:
    """The acquisition day, from a plain value or a Property, None when absent or unparseable."""
    for key in _SENSING_DATE_KEYS:
        if key not in entity:
            continue
        attr = entity[key]
        value = attr.get("value", attr.get("@value")) if isinstance(attr, dict) else attr
        if isinstance(value, dict):  # {"@type": "Date", "@value": "..."}
            value = value.get("@value")
        if not isinstance(value, str):
            return None
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def target_of(entity_id: str) -> str:
    """``{parcel|zone}:{targetId}`` of a scene id, the history key of its target.

    Id scheme: ``urn:ngsi-ld:EOSatelliteImagery:{tenant}:{parcel|zone}:{targetId}:{family}:{day}``;
    a zone target id has colons of its own. Falls back to the whole id when the
    scheme does not match.
    """
    parts = entity_id.split(":")
    if len(parts) >= 8 and parts[4] in ("parcel", "zone"):
        return ":".join(parts[4:-2])
    return entity_id


def dedup_material(value: Any) -> Any:
    """The entity without the keys that change on every write, at any depth."""
    if isinstance(value, dict):
        return {k: dedup_material(v) for k, v in value.items() if k not in _VOLATILE_KEYS}
    if isinstance(value, list):
        return [dedup_material(v) for v in value]
    return value
