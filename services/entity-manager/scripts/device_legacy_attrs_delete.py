#!/usr/bin/env python3
"""Deletion of the five legacy attributes still stored on the Devices of one tenant.

`profileCode`, `sensorType`, `installedAt`, `status` and `externalId` were written next to the
official attributes (`refDeviceModel`, `dateInstalled`, `deviceState`, the URN segment) until the
registration stopped writing them. This tool deletes the stored values, one tenant at a time, in
three separate runs that are never chained:

    python3 scripts/device_legacy_attrs_delete.py plan   --tenant T --out PLAN.json
    python3 scripts/device_legacy_attrs_delete.py apply  --plan PLAN.json --confirm T [--rerun]
                                                  [--pause-s 0.5]
    python3 scripts/device_legacy_attrs_delete.py verify --plan PLAN.json

RUNBOOK (run from /app in a one-off pod with the entity-manager image and environment, never
inside the serving pod; ORION_URL and CONTEXT_URL must be set):

  1. prepare: `plan` reads only. It lists the tenant's Devices (pages of 200 by `limit`/`offset`,
     no `q`), reads each one WITHOUT Link and writes PLAN.json: every stored legacy attribute with
     its stored IRI, its stored attribute as read (`stored`: PLAN.json is the backup for a manual
     restore) and the profile code of the Device's `refDeviceModel` (`model`), the readings it
     keeps and the gateway Devices it left out. C4: an attribute is kept when the profile of
     `refDeviceModel` declares it as a reading (`reading`, e.g. `status` on an inverter) or when
     only the profile named by a stale `profileCode` does (`kept_ambiguous`, fail-safe). It stops,
     and writes nothing, on any key whose local name is one of the five but whose IRI is not the
     expected one (`unexpected_iri`), on a Device whose `refDeviceModel` is missing or unusable
     (`no_device_model`), that carries a reading of its model's profile without a time of its own
     (`undated_readings`: a DELETE fires the Device -> DeviceMeasurement bridge, which would stamp
     the current time on it; date or remove the reading first), one of whose profiles (the
     model's, or the stale `profileCode`'s) is not in `sensor_profiles` (`profile_unknown`), that
     would lose a value without its official counterpart (`no_official_counterpart`:
     `installedAt` without a non-blank `dateInstalled`, a `status` that is not a kept reading
     without `deviceState`; write it first) or whose stored `externalId` is not the last segment
     of the URN (`external_id_mismatch`). A stale `profileCode` itself is deleted. It reads
     `sensor_profiles`, so it needs the database environment as well as the broker's. It never
     overwrites PLAN.json.
  2. review: show the counts of PLAN.json and get the explicit go for the tenant.
  3. rehearsal: the local rehearsal must show a 204 for sensorType before any production apply.
  4. apply: `--confirm` must repeat the tenant of PLAN.json. Devices are done one at a time, with a
     fixed pause between two of them (`--pause-s`, default 0.5). Each Device is read again WITHOUT
     Link just before its deletes, and its profiles are read again; the run stops, deleting
     nothing on it, when a planned attribute is gone (`not_found_on_first_apply`; already gone
     with `--rerun`), when its stored attribute differs from PLAN.json (`value_changed`: someone
     wrote it since the plan), when its `refDeviceModel` names another profile than PLAN.json's
     `model` (`model_changed`: re-profiled since the plan), when a planned attribute is now a
     reading of the model's profile or of the stale `profileCode`'s (`became_reading`, C4), when an
     attribute to delete lost its official counterpart (`no_official_counterpart`), when one of
     the five shows under two keys (`repeated_attribute`), when an undated reading appeared
     (`undated_readings`) or when a read fails. Make a new plan after any of these. Then one DELETE
     per attribute; only a 204 counts as deleted. A 404 stops the run (the plan just saw the
     attribute: something else changed the Device) unless `--rerun`, used only to finish an
     interrupted apply of the same PLAN.json, where a 404 counts as already gone. Any other answer,
     or a request without an answer, stops the run at once. The plan is checked before the first
     request: every entry must be a non-gateway Device of the tenant, one of the five at its
     expected IRI, with its stored attribute and its model (one per Device); a PLAN.json without
     `model` (made by an earlier version of this tool) is refused.
  5. verify (after apply): an independent read of every Device of PLAN.json WITHOUT Link (it never
     plans again). It passes only when what is left of the five is exactly the attributes
     PLAN.json kept on purpose (C4), which its output lists under `kept`. After a `--rerun` it is
     the only check that the deletes reached the stored attributes: verify is mandatory after
     every --rerun.

Release notes: Expand and Contract, contract step. The tool cannot undo a deletion; PLAN.json
holds every deleted attribute as it was stored, so it can be written back by hand: keep the file,
outside any repository.
Exclusions: `ManufacturingMachine` (its `installedAt`/`status` are its official attributes) is
never listed; the network `Device` of a gateway (`urn:ngsi-ld:Device:<tenant>:gw-<12 hex>`,
`gateways.is_gateway_urn`) is left out. Once a tenant is done, `device_official_backfill` has
nothing of the old attributes to copy from.

How each attribute is addressed (it must expand to the IRI it is stored under):
  * `profileCode`, `installedAt`, `externalId` (default vocabulary) and `status` (core context):
    the bare name WITHOUT Link. Live on Orion-LD (2026-10-11) the URL-encoded full IRI of a
    default-vocabulary attribute answered 404 and deleted nothing; the bare name answered 204.
  * `sensorType` (`saref:SensorType`): the bare name WITH the platform Link, as every writer does.
    ASSUMPTION: not yet proven on a live broker (the local rehearsal must, see step 3). A broker
    whose cached context lacks the term expands it elsewhere; the answer is a 404 and the first
    apply stops.

stdout carries one JSON summary, logs go to stderr. Exit codes: 0 ok; 1 the run stopped or verify
found something other than the kept readings; 2 bad arguments or a confirmation that does not match.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Mapping, NamedTuple, Optional
from urllib.parse import quote

_HERE = Path(__file__).resolve().parent
for _p in (_HERE.parent, _HERE.parent.parent):
    if (_p == _HERE.parent or (_p / "common").is_dir()) and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import requests  # noqa: E402

import dataloggers  # noqa: E402
import device_models  # noqa: E402
from common.context_aliases import canonical_attribute  # noqa: E402
from common.device_model import DEFAULT_CONTEXT_IRI, DEVICE_IRI, profile_codes  # noqa: E402
from common.tenant_utils import validate_tenant_id  # noqa: E402
from device_urn import external_id_of, is_device_type  # noqa: E402
from gateways import is_gateway_urn  # noqa: E402

logger = logging.getLogger("device_legacy_attrs_delete")

# The IRI each legacy attribute is stored under (platform context: `saref` = saref core).
STORED_IRI = {
    "profileCode": DEFAULT_CONTEXT_IRI + "profileCode",
    "sensorType": "https://saref.etsi.org/core/SensorType",
    "installedAt": DEFAULT_CONTEXT_IRI + "installedAt",
    "status": "https://uri.etsi.org/ngsi-ld/status",
    "externalId": DEFAULT_CONTEXT_IRI + "externalId",
}
# The keys a read without Link shows for them: the full IRI, or the bare name for the default
# vocabulary and the core context, which the broker always shortens. A bare `sensorType` is the
# default vocabulary, not saref: unexpected.
_EXPECTED_KEYS = {
    **{iri: short for short, iri in STORED_IRI.items()},
    "profileCode": "profileCode", "installedAt": "installedAt", "externalId": "externalId",
    "status": "status",
}
# Local names are compared without case: the saref one is `SensorType`.
_LOCAL_NAMES = frozenset(short.lower() for short in STORED_IRI)
# (name sent in the path, with the platform Link) for each attribute.
_DELETE_FORM = {
    "profileCode": ("profileCode", False),
    "installedAt": ("installedAt", False),
    "externalId": ("externalId", False),
    "status": ("status", False),
    "sensorType": ("sensorType", True),
}
_DEVICE_TYPES = ("Device", DEVICE_IRI + "Device")
# The official attribute that must be on the Device before its legacy one is deleted, read WITHOUT
# Link: only the official IRI counts (under any other IRI the platform readers do not see it).
_OFFICIAL_COUNTERPART = {"installedAt": "dateInstalled", "status": "deviceState"}
_TIMEOUT = 10
# Seconds between two Devices: every write on a Device may notify its subscribers.
PAUSE_S = 0.5
MAX_PAUSE_S = 60.0
_sleep = time.sleep


class LegacyDeleteError(Exception):
    """The tool refuses to go on; `code` and `context` go to the summary."""

    def __init__(self, code: str, **context):
        super().__init__(f"{code} {context}" if context else code)
        self.code = code
        self.context = context


class UnexpectedIri(LegacyDeleteError):
    """A key has the local name of one of the five under another IRI: never guess."""

    def __init__(self, urn: str, key: str):
        super().__init__("unexpected_iri", urn=urn, key=key)


class ConfirmationRequired(LegacyDeleteError):
    def __init__(self):
        super().__init__("confirmation_required", detail="confirm must repeat the tenant id")


class InvalidPlan(LegacyDeleteError):
    pass


class PlannedDelete(NamedTuple):
    urn: str
    attr_iri: str
    short_name: str
    stored: Optional[dict] = None  # the attribute as read without Link: the backup to restore it
    model: Optional[str] = None  # the profile code of the Device's `refDeviceModel` at plan time

    def ref(self) -> dict:
        return {"urn": self.urn, "attr_iri": self.attr_iri, "short_name": self.short_name}


class KeptReading(NamedTuple):
    urn: str
    short_name: str
    # `reading`: the model's profile declares it; `kept_ambiguous`: only the profile named by a
    # stale `profileCode` does. Either way it is never deleted.
    reason: str = "reading"


@dataclass(frozen=True)
class Scan:
    planned: list
    kept: list
    excluded: list


@dataclass
class Report:
    tenant: str
    rerun: bool
    deleted: list = field(default_factory=list)
    already_gone: list = field(default_factory=list)
    not_attempted: list = field(default_factory=list)
    stopped: Optional[dict] = None

    @property
    def changes(self) -> int:
        return len(self.deleted)

    @property
    def exit_code(self) -> int:
        return 1 if self.stopped or self.not_attempted else 0

    def summary(self) -> dict:
        out = {"tenant": self.tenant, "mode": "apply", "rerun": self.rerun,
               "counts": {"deleted": len(self.deleted), "already_gone": len(self.already_gone),
                          "not_attempted": len(self.not_attempted)},
               "deleted": [p.ref() for p in self.deleted],
               "already_gone": [p.ref() for p in self.already_gone],
               "not_attempted": [p.ref() for p in self.not_attempted]}
        if self.stopped:
            out["stopped"] = self.stopped
        return out


def local_name(key: str) -> str:
    """The last segment of an IRI (`/`, `#` or `:`), or the bare name itself."""
    if "://" in key:
        rest = key.split("://", 1)[1]
        for sep in ("#", "/"):
            if sep in rest:
                rest = rest.rsplit(sep, 1)[1]
        return rest
    return key.rsplit(":", 1)[-1]


def _legacy_keys(stored: Mapping) -> list[str]:
    return sorted(key for key in stored if key not in ("id", "type", "@context")
                  and local_name(key).lower() in _LOCAL_NAMES)


# ── plan ───────────────────────────────────────────────────────────────


def _profile_readings(tenant: str, urn: str, code: str, profiles: dict) -> set[str]:
    if code not in profiles:
        profiles[code] = dataloggers.read_profile(tenant, code)
    profile = profiles[code]
    if profile is None:
        raise LegacyDeleteError("profile_unknown", urn=urn, profile=code)
    try:
        return device_models.reading_channels(profile)
    except (KeyError, TypeError, AttributeError) as exc:
        raise LegacyDeleteError("profile_malformed", urn=urn, profile=code,
                                cause=type(exc).__name__) from None


def _readings(tenant: str, urn: str, stored: Mapping, profiles: dict) -> tuple[set[str], set[str]]:
    """(readings of the model's profile, readings only the stale `profileCode`'s profile has).

    Refuses when either profile is not certain. A `profileCode` that names another profile is
    stale (the model wins, see `common.device_model`), but what its profile declares as a reading
    is protected all the same: fail-safe, never deleted.
    """
    codes = profile_codes(tenant, stored)
    if codes.model is None:
        raise LegacyDeleteError("no_device_model", urn=urn, reason=codes.model_error or "absent")
    readings = _profile_readings(tenant, urn, codes.model, profiles)
    if codes.legacy is None or codes.legacy == codes.model:
        return readings, set()
    logger.info("stale profileCode: tenant=%s urn=%s refDeviceModel=%s profileCode=%s",
                tenant, urn, codes.model, codes.legacy)
    return readings, _profile_readings(tenant, urn, codes.legacy, profiles) - readings


def _undated(tenant: str, urn: str, profile_code: str, profiles: dict,
             entity: Mapping) -> Optional[dict]:
    """The stop when the Device carries a reading of its profile without a time of its own.

    Any write on a Device, a DELETE included, fires the Device -> DeviceMeasurement bridge, which
    would stamp the current time on such a reading (same rule as `device_official_backfill`).
    `entity` is read WITH Link: the bridge matches the names the platform context gives.
    """
    try:
        undated = device_models.undated_readings(profiles[profile_code], entity)
    except (KeyError, TypeError, AttributeError) as exc:
        return {"code": "profile_malformed", "urn": urn, "profile": profile_code,
                "cause": type(exc).__name__}
    if undated:
        return {"code": "undated_readings", "urn": urn, "profile": profile_code, "readings": undated}
    return None


def _usable_text(attr: object) -> bool:
    """A Property whose value is non-blank text (a DateTime literal unwrapped).

    ASSUMPTION: the same rule as the readers of the installation date (`notification_handler`)
    and as `device_official_backfill`'s copy: anything else is no official counterpart.
    """
    if not isinstance(attr, Mapping) or attr.get("type") != "Property":
        return False
    value = attr.get("value")
    if isinstance(value, Mapping) and value.get("@type") == "DateTime":
        value = value.get("@value")
    return isinstance(value, str) and bool(value.strip())


def _missing_counterpart(urn: str, stored: Mapping, short_names: Iterable[str]) -> Optional[dict]:
    """The stop when a legacy attribute to delete has no usable official counterpart on the Device.

    Deleting `installedAt` without a usable `dateInstalled`, or `status` without `deviceState`, would
    lose the only value the Device has (a kept `status` reading is not deleted, so it is not checked).
    """
    for short in sorted(short_names):
        official = _OFFICIAL_COUNTERPART.get(short)
        if official is None:
            continue
        attr = stored.get(DEVICE_IRI + official)
        # `deviceState` counts when present, whatever its value: every reader takes the state from
        # it then, never from `status` (`notification_handler`); a date must be usable text.
        if attr is None if official == "deviceState" else not _usable_text(attr):
            return {"code": "no_official_counterpart", "urn": urn, "short_name": short,
                    "official": official}
    return None


def scan(tenant: str) -> Scan:
    """Reads only. What `plan` deletes, the readings it keeps and the gateways it leaves out."""
    planned, kept, excluded = [], [], []
    profiles: dict = {}
    for entity in sorted(device_models.list_entities(tenant, "Device"), key=lambda e: e["id"]):
        urn = entity["id"]
        if is_gateway_urn(urn):
            excluded.append(urn)
            continue
        stored = device_models.read_entity(tenant, urn, link=False)
        if stored is None:
            raise LegacyDeleteError("device_gone", urn=urn)
        keys = _legacy_keys(stored)
        if not keys:
            continue
        if (stored.get("type") not in _DEVICE_TYPES or not is_device_type(urn)
                or external_id_of(tenant, urn) is None):
            raise LegacyDeleteError("not_a_device_of_the_tenant", urn=urn, type=stored.get("type"))
        by_short = {}
        for key in keys:
            if key not in _EXPECTED_KEYS:
                raise UnexpectedIri(urn, key)
            by_short.setdefault(_EXPECTED_KEYS[key], []).append(key)
        if any(len(found) > 1 for found in by_short.values()):
            raise LegacyDeleteError("repeated_attribute", urn=urn, keys=keys)
        if "externalId" in by_short:
            # The URN segment replaces it: a different stored value is not a copy of it.
            attr = stored[by_short["externalId"][0]]
            value = attr.get("value") if isinstance(attr, Mapping) else attr
            if value != external_id_of(tenant, urn):
                raise LegacyDeleteError("external_id_mismatch", urn=urn, stored=value,
                                        expected=external_id_of(tenant, urn))
        readings, stale_readings = _readings(tenant, urn, stored, profiles)
        model = profile_codes(tenant, stored).model
        stop = _undated(tenant, urn, model, profiles, entity)
        if stop:
            raise LegacyDeleteError(stop.pop("code"), **stop)
        device_planned = []
        for short in sorted(by_short):
            name = canonical_attribute(short)
            if name in readings:
                kept.append(KeptReading(urn, short, "reading"))  # C4: never deleted
            elif name in stale_readings:
                kept.append(KeptReading(urn, short, "kept_ambiguous"))
            else:
                device_planned.append(PlannedDelete(urn, STORED_IRI[short], short,
                                                    stored[by_short[short][0]], model))
        stop = _missing_counterpart(urn, stored, [p.short_name for p in device_planned])
        if stop:
            raise LegacyDeleteError(stop.pop("code"), **stop)
        planned.extend(device_planned)
    logger.info("plan made: tenant=%s planned=%d kept=%d excluded=%d",
                tenant, len(planned), len(kept), len(excluded))
    return Scan(planned, kept, excluded)


def plan(tenant: str) -> list[PlannedDelete]:
    """Every stored legacy attribute of the tenant's Devices that may be deleted. Reads only."""
    return scan(tenant).planned


# ── verify ─────────────────────────────────────────────────────────────


def verify(tenant: str, urns: Iterable[str]) -> list[str]:
    """`<urn> <key>` for every key of the five still on these Devices, read WITHOUT Link."""
    left = []
    for urn in urns:
        stored = device_models.read_entity(tenant, urn, link=False)
        if stored is None:
            left.append(f"{urn} <not found>")
            continue
        left.extend(f"{urn} {key}" for key in _legacy_keys(stored))
    return left


# ── apply ──────────────────────────────────────────────────────────────


def _check_plan(tenant: str, planned: list) -> None:
    seen = set()
    models: dict = {}
    for entry in planned:
        if not isinstance(entry, PlannedDelete):
            raise InvalidPlan("not_a_planned_delete", entry=repr(entry))
        if (external_id_of(tenant, entry.urn) is None or not is_device_type(entry.urn)
                or is_gateway_urn(entry.urn)):
            raise InvalidPlan("not_a_device_of_the_tenant", urn=entry.urn)
        if STORED_IRI.get(entry.short_name) != entry.attr_iri:
            raise InvalidPlan("unexpected_attribute", urn=entry.urn, short_name=entry.short_name,
                              attr_iri=entry.attr_iri)
        if not isinstance(entry.stored, Mapping):
            raise InvalidPlan("missing_stored_value", urn=entry.urn, short_name=entry.short_name)
        if (entry.urn, entry.short_name) in seen:
            raise InvalidPlan("repeated_entry", urn=entry.urn, short_name=entry.short_name)
        seen.add((entry.urn, entry.short_name))
        if not isinstance(entry.model, str) or not entry.model:
            raise InvalidPlan("missing_model", urn=entry.urn, short_name=entry.short_name)
        if models.setdefault(entry.urn, entry.model) != entry.model:
            raise InvalidPlan("inconsistent_model", urn=entry.urn)


def _delete(tenant: str, entry: PlannedDelete) -> requests.Response:
    name, link = _DELETE_FORM[entry.short_name]
    url = f"{device_models.ORION_URL}/ngsi-ld/v1/entities/{entry.urn}/attrs/{quote(name, safe='')}"
    return requests.delete(url, headers=device_models._headers(tenant, link), timeout=_TIMEOUT)


def _recheck(tenant: str, urn: str, entries: list, rerun: bool,
             profiles: dict) -> tuple[list, list, Optional[dict]]:
    """Read the Device just before its deletes: (to delete, already gone, stop).

    WITHOUT Link for the stored attributes, WITH Link for its readings (undated ones stop it).
    The plan's checks are repeated against what the Device and its profiles are now: the model is
    the planned one, no planned attribute became a reading (C4, model's or stale `profileCode`'s
    profile), every attribute to delete still has its official counterpart."""
    try:
        stored = device_models.read_entity(tenant, urn, link=False)
    except Exception as exc:
        return [], [], {"code": "read_failed", "urn": urn, "error": device_models.why(exc)}
    if stored is None:
        return [], [], {"code": "device_gone", "urn": urn}
    for key in _legacy_keys(stored):
        if key not in _EXPECTED_KEYS:
            return [], [], {"code": "unexpected_iri", "urn": urn, "key": key}
    code = profile_codes(tenant, stored).model
    if code is None:
        return [], [], {"code": "no_device_model", "urn": urn}
    if code != entries[0].model:
        # Re-profiled since the plan: what it keeps (C4) was decided for another profile.
        return [], [], {"code": "model_changed", "urn": urn, "planned": entries[0].model,
                        "current": code}
    try:
        readings, stale_readings = _readings(tenant, urn, stored, profiles)
        entity = device_models.read_entity(tenant, urn)
    except LegacyDeleteError as exc:
        return [], [], {"code": exc.code, **exc.context}
    except Exception as exc:
        return [], [], {"code": "read_failed", "urn": urn, "error": device_models.why(exc)}
    if entity is None:
        return [], [], {"code": "device_gone", "urn": urn}
    for entry in entries:
        if canonical_attribute(entry.short_name) in readings | stale_readings:
            # C4: a profile edit, or a stale `profileCode` written since, declares it now.
            return [], [], {"code": "became_reading", **entry.ref()}
    stop = _undated(tenant, urn, code, profiles, entity)
    if stop:
        return [], [], stop
    to_delete, gone = [], []
    for entry in entries:
        keys = [key for key in stored if _EXPECTED_KEYS.get(key) == entry.short_name]
        if len(keys) > 1:
            return [], [], {"code": "repeated_attribute", **entry.ref(), "keys": sorted(keys)}
        if not keys:
            if not rerun:
                return [], [], {"code": "not_found_on_first_apply", **entry.ref()}
            gone.append(entry)
        elif stored[keys[0]] != entry.stored:
            # Someone wrote it since the plan: its backup is not the stored value any more.
            return [], [], {"code": "value_changed", **entry.ref()}
        else:
            to_delete.append(entry)
    stop = _missing_counterpart(urn, stored, [entry.short_name for entry in to_delete])
    if stop:
        return [], [], stop
    return to_delete, gone, None


def apply(tenant: str, planned: list, *, confirm: str, rerun: bool = False,
          pause_s: float = PAUSE_S, sleep: Optional[Callable[[float], None]] = None) -> Report:
    """Per Device: read it again, then one DELETE per planned attribute; stops at the first answer
    that is not a deletion and at the first Device that is not as the plan saw it."""
    if not isinstance(confirm, str) or confirm != tenant:
        raise ConfirmationRequired()
    _check_plan(tenant, planned)
    if not isinstance(pause_s, (int, float)) or not 0 <= pause_s <= MAX_PAUSE_S:
        raise InvalidPlan("bad_pause", pause_s=pause_s)
    device_models._headers(tenant, True)  # raises before any request when CONTEXT_URL is not set
    sleep = sleep or _sleep
    report = Report(tenant, rerun)
    devices: dict = {}
    for entry in planned:
        devices.setdefault(entry.urn, []).append(entry)
    logger.info("apply started: tenant=%s devices=%d entries=%d rerun=%s pause_s=%s",
                tenant, len(devices), len(planned), rerun, pause_s)
    order = [entry for entries in devices.values() for entry in entries]
    for position, (urn, entries) in enumerate(devices.items()):
        if position:
            sleep(pause_s)
        # Profiles are read again for every Device: one edited during the run counts (C4).
        to_delete, gone, stop = _recheck(tenant, urn, entries, rerun, {})
        if stop:
            report.stopped = stop
            report.not_attempted = order[order.index(entries[0]):]
            break
        for entry in gone:
            report.already_gone.append(entry)
            logger.info("already gone: tenant=%s urn=%s attr=%s", tenant, entry.urn, entry.attr_iri)
        for entry in to_delete:
            try:
                resp = _delete(tenant, entry)
            except requests.RequestException as exc:
                report.stopped = {"code": "request_failed", **entry.ref(), "error": type(exc).__name__}
            else:
                if resp.status_code == 204:
                    report.deleted.append(entry)
                    logger.info("deleted: tenant=%s urn=%s attr=%s", tenant, entry.urn, entry.attr_iri)
                    continue
                if resp.status_code == 404 and rerun:
                    report.already_gone.append(entry)
                    logger.info("already gone: tenant=%s urn=%s attr=%s",
                                tenant, entry.urn, entry.attr_iri)
                    continue
                code = "not_found_on_first_apply" if resp.status_code == 404 else "broker_error"
                report.stopped = {"code": code, **entry.ref(), "status": resp.status_code}
            report.not_attempted = order[order.index(entry) + 1:]
            break
        if report.stopped:
            break
    if report.stopped:
        logger.error("apply stopped: tenant=%s %s", tenant, report.stopped)
    logger.info("apply done: tenant=%s deleted=%d already_gone=%d not_attempted=%d stopped=%s",
                tenant, report.changes, len(report.already_gone), len(report.not_attempted),
                bool(report.stopped))
    return report


# ── command line ───────────────────────────────────────────────────────


def _tenant_argument(value: str) -> str:
    valid, reason = validate_tenant_id(value)
    if not valid:
        raise argparse.ArgumentTypeError(reason)
    return value


def _pause_argument(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError("not a number") from None
    if not 0 <= seconds <= MAX_PAUSE_S:
        raise argparse.ArgumentTypeError(f"must be between 0 and {MAX_PAUSE_S}")
    return seconds


def _read_plan(path: str) -> tuple[str, list[PlannedDelete], list[KeptReading]]:
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        tenant = data["tenant"]
        planned = [PlannedDelete(e["urn"], e["attr_iri"], e["short_name"], e["stored"], e["model"])
                   for e in data["planned"]]
        kept = [KeptReading(e["urn"], e["short_name"], e["reason"]) for e in data["kept_readings"]]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise InvalidPlan("bad_plan_file", path=path, detail=type(exc).__name__) from None
    _tenant_argument(tenant)
    return tenant, planned, kept


def _cmd_plan(args) -> int:
    result = scan(args.tenant)
    out = {"tenant": args.tenant,
           "planned": [p._asdict() for p in result.planned],
           "kept_readings": [k._asdict() for k in result.kept],
           "excluded_gateways": result.excluded}
    with open(args.out, "x", encoding="utf-8") as handle:  # never overwrites a plan
        json.dump(out, handle, indent=2)
    counts = {short: sum(p.short_name == short for p in result.planned) for short in STORED_IRI}
    print(json.dumps({"tenant": args.tenant, "mode": "plan", "plan_file": args.out,
                      "counts": {"devices": len({p.urn for p in result.planned}),
                                 "attributes": len(result.planned), **counts,
                                 "kept_readings": len(result.kept),
                                 "excluded_gateways": len(result.excluded)}}, indent=2))
    return 0


def _cmd_apply(args) -> int:
    tenant, planned, _ = _read_plan(args.plan)
    report = apply(tenant, planned, confirm=args.confirm, rerun=args.rerun, pause_s=args.pause_s)
    print(json.dumps(report.summary(), indent=2))
    return report.exit_code


def _cmd_verify(args) -> int:
    tenant, planned, kept = _read_plan(args.plan)
    urns = sorted({p.urn for p in planned} | {k.urn for k in kept})
    left = verify(tenant, urns)
    expected = {(k.urn, k.short_name.lower()) for k in kept}
    found: dict = {}
    for line in left:
        urn, key = line.split(" ", 1)
        found.setdefault((urn, local_name(key).lower()), []).append(line)
    # A kept reading accounts for one key only: a second one with its local name is unexpected.
    unexpected = sorted(line for pair, lines in found.items()
                        if pair not in expected or len(lines) > 1 for line in lines)
    missing = sorted(f"{urn} {short}" for urn, short in expected - set(found))
    print(json.dumps({"tenant": tenant, "mode": "verify", "devices": len(urns),
                      "kept": [k._asdict() for k in kept],
                      "left": sorted(left), "unexpected": unexpected, "missing_kept": missing},
                     indent=2))
    return 0 if not unexpected and not missing else 1


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="device_legacy_attrs_delete",
                                     description="Delete the legacy attributes of a tenant's Devices.")
    sub = parser.add_subparsers(dest="command", required=True)
    p_plan = sub.add_parser("plan", help="read only: write the plan file")
    p_plan.add_argument("--tenant", required=True, type=_tenant_argument)
    p_plan.add_argument("--out", required=True, metavar="PLAN.json")
    p_apply = sub.add_parser("apply", help="delete what the plan file lists")
    p_apply.add_argument("--plan", required=True, metavar="PLAN.json")
    p_apply.add_argument("--confirm", required=True, metavar="TENANT")
    p_apply.add_argument("--rerun", action="store_true",
                         help="finish an interrupted apply of the same plan: a 404 counts as done")
    p_apply.add_argument("--pause-s", type=_pause_argument, default=PAUSE_S, metavar="SECONDS",
                         help=f"pause between two Devices (default {PAUSE_S})")
    p_verify = sub.add_parser("verify", help="read only: what is left of the five")
    p_verify.add_argument("--plan", required=True, metavar="PLAN.json")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    command = {"plan": _cmd_plan, "apply": _cmd_apply, "verify": _cmd_verify}[args.command]
    try:
        return command(args)
    except (ConfirmationRequired, InvalidPlan, argparse.ArgumentTypeError) as exc:
        logger.error("refused: %s", exc)
        print(json.dumps({"mode": args.command, "error": _error(exc)}, indent=2))
        return 2
    except LegacyDeleteError as exc:
        logger.error("stopped: %s", exc)
        print(json.dumps({"mode": args.command, "error": _error(exc)}, indent=2))
        return 1
    except FileExistsError:
        logger.error("the plan file exists already: %s", getattr(args, "out", None))
        print(json.dumps({"mode": args.command, "error": {"code": "plan_file_exists"}}, indent=2))
        return 1
    except Exception as exc:
        logger.exception("stopped: unexpected error")
        print(json.dumps({"mode": args.command,
                          "error": {"code": "unexpected_error", "detail": device_models.why(exc)}},
                         indent=2))
        return 1


def _error(exc: Exception) -> dict:
    if isinstance(exc, LegacyDeleteError):
        return {"code": exc.code, **exc.context}
    return {"code": "bad_plan_file", "detail": str(exc)}


if __name__ == "__main__":
    sys.exit(main())
