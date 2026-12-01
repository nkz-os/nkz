#!/usr/bin/env python3
"""Deletion of the five legacy attributes still stored on the Devices of one tenant.

`profileCode`, `sensorType`, `installedAt`, `status` and `externalId` were written next to the
official attributes (`refDeviceModel`, `dateInstalled`, `deviceState`, the URN segment) until the
registration stopped writing them. This tool deletes the stored values, one tenant at a time, in
three separate runs that are never chained:

    python3 scripts/device_legacy_attrs_delete.py plan   --tenant T --out PLAN.json
    python3 scripts/device_legacy_attrs_delete.py apply  --plan PLAN.json --confirm T [--rerun]
    python3 scripts/device_legacy_attrs_delete.py verify --plan PLAN.json

RUNBOOK (run from /app in a one-off pod with the entity-manager image and environment, never
inside the serving pod; ORION_URL and CONTEXT_URL must be set):

  1. prepare: `plan` reads only. It lists the tenant's Devices (pages of 200 by `limit`/`offset`,
     no `q`), reads each one WITHOUT Link and writes PLAN.json: every stored legacy attribute with
     its stored IRI, the readings it keeps (C4: an attribute the Device's profile declares as a
     reading, e.g. `status` on an inverter) and the gateway Devices it left out. It stops, and
     writes nothing, on any key whose local name is one of the five but whose IRI is not the
     expected one (`unexpected_iri`), on a Device whose `refDeviceModel` is missing or unusable
     (`no_device_model`) or whose profile is not in `sensor_profiles` (`profile_unknown`). Only the
     model's profile decides what is a reading: a `profileCode` that names another profile is
     stale and deleted. It reads `sensor_profiles`, so it needs the database environment as well
     as the broker's. It never overwrites PLAN.json.
  2. review: show the counts of PLAN.json and get the explicit go for the tenant.
  3. apply: `--confirm` must repeat the tenant of PLAN.json. One DELETE per attribute; only a 204
     counts as deleted. A 404 stops the run (the plan just saw the attribute: something else
     changed the Device) unless `--rerun`, used only to finish an interrupted apply of the same
     PLAN.json, where a 404 counts as already gone. Any other answer, or a request without an
     answer, stops the run at once. The plan is checked before the first request: every entry
     must be a non-gateway Device of the tenant and one of the five at its expected IRI.
  4. verify (after apply): an independent read of every Device of PLAN.json WITHOUT Link (it never
     plans again). It passes only when what is left of the five is exactly the readings PLAN.json
     kept. After a `--rerun` it is the only check that the deletes reached the stored attributes.

Release notes: Expand and Contract, contract step. Deletion cannot be undone: PLAN.json records
attribute names only, never values, and the tool cannot restore anything.
Exclusions: `ManufacturingMachine` (its `installedAt`/`status` are its official attributes) is
never listed; the network `Device` of a gateway (`urn:ngsi-ld:Device:<tenant>:gw-<12 hex>`,
`gateways.is_gateway_urn`) is left out. Once a tenant is done, `device_official_backfill` has
nothing of the old attributes to copy from.

How each attribute is addressed (it must expand to the IRI it is stored under):
  * `profileCode`, `installedAt`, `externalId` (default vocabulary) and `status` (core context):
    the bare name WITHOUT Link. Live on Orion-LD (2026-10-11) the URL-encoded full IRI of a
    default-vocabulary attribute answered 404 and deleted nothing; the bare name answered 204.
  * `sensorType` (`saref:SensorType`): the bare name WITH the platform Link, as every writer does.
    ASSUMPTION: not yet proven on a live broker (the local rehearsal does). A broker whose cached
    context lacks the term expands it elsewhere; the answer is a 404 and the first apply stops.

stdout carries one JSON summary, logs go to stderr. Exit codes: 0 ok; 1 the run stopped or verify
found something other than the kept readings; 2 bad arguments or a confirmation that does not match.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Mapping, NamedTuple, Optional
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
_TIMEOUT = 10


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


class KeptReading(NamedTuple):
    urn: str
    short_name: str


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
               "deleted": [p._asdict() for p in self.deleted],
               "already_gone": [p._asdict() for p in self.already_gone],
               "not_attempted": [p._asdict() for p in self.not_attempted]}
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


def _readings(tenant: str, urn: str, stored: Mapping, profiles: dict) -> set[str]:
    """What the Device's profile declares as readings; refuses when the profile is not certain."""
    codes = profile_codes(tenant, stored)
    if codes.model is None:
        raise LegacyDeleteError("no_device_model", urn=urn, reason=codes.model_error or "absent")
    # ASSUMPTION: a `profileCode` that names another profile is stale (the model wins, see
    # `common.device_model`): a re-profiled Device keeps it until this deletion. Only the model's
    # profile says what is a reading, so a `status` left by the old profile's reading is deleted.
    if codes.legacy is not None and codes.legacy != codes.model:
        logger.info("stale profileCode: tenant=%s urn=%s refDeviceModel=%s profileCode=%s",
                    tenant, urn, codes.model, codes.legacy)
    if codes.model not in profiles:
        profiles[codes.model] = dataloggers.read_profile(tenant, codes.model)
    profile = profiles[codes.model]
    if profile is None:
        raise LegacyDeleteError("profile_unknown", urn=urn, profile=codes.model)
    try:
        return device_models.reading_channels(profile)
    except (KeyError, TypeError, AttributeError) as exc:
        raise LegacyDeleteError("profile_malformed", urn=urn, profile=codes.model,
                                cause=type(exc).__name__) from None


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
        shorts = []
        for key in keys:
            if key not in _EXPECTED_KEYS:
                raise UnexpectedIri(urn, key)
            shorts.append(_EXPECTED_KEYS[key])
        if len(set(shorts)) != len(shorts):
            raise LegacyDeleteError("repeated_attribute", urn=urn, keys=keys)
        readings = _readings(tenant, urn, stored, profiles)
        for short in sorted(shorts):
            if canonical_attribute(short) in readings:
                kept.append(KeptReading(urn, short))  # C4: a reading, never deleted
            else:
                planned.append(PlannedDelete(urn, STORED_IRI[short], short))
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
    for entry in planned:
        if not isinstance(entry, PlannedDelete):
            raise InvalidPlan("not_a_planned_delete", entry=repr(entry))
        if (external_id_of(tenant, entry.urn) is None or not is_device_type(entry.urn)
                or is_gateway_urn(entry.urn)):
            raise InvalidPlan("not_a_device_of_the_tenant", urn=entry.urn)
        if STORED_IRI.get(entry.short_name) != entry.attr_iri:
            raise InvalidPlan("unexpected_attribute", urn=entry.urn, short_name=entry.short_name,
                              attr_iri=entry.attr_iri)
        if (entry.urn, entry.short_name) in seen:
            raise InvalidPlan("repeated_entry", urn=entry.urn, short_name=entry.short_name)
        seen.add((entry.urn, entry.short_name))


def _delete(tenant: str, entry: PlannedDelete) -> requests.Response:
    name, link = _DELETE_FORM[entry.short_name]
    url = f"{device_models.ORION_URL}/ngsi-ld/v1/entities/{entry.urn}/attrs/{quote(name, safe='')}"
    return requests.delete(url, headers=device_models._headers(tenant, link), timeout=_TIMEOUT)


def apply(tenant: str, planned: list, *, confirm: str, rerun: bool = False) -> Report:
    """One DELETE per planned attribute; stops at the first answer that is not a deletion."""
    if not isinstance(confirm, str) or confirm != tenant:
        raise ConfirmationRequired()
    _check_plan(tenant, planned)
    device_models._headers(tenant, True)  # raises before any request when CONTEXT_URL is not set
    report = Report(tenant, rerun)
    logger.info("apply started: tenant=%s entries=%d rerun=%s", tenant, len(planned), rerun)
    for index, entry in enumerate(planned):
        try:
            resp = _delete(tenant, entry)
        except requests.RequestException as exc:
            report.stopped = {"code": "request_failed", **entry._asdict(), "error": type(exc).__name__}
        else:
            if resp.status_code == 204:
                report.deleted.append(entry)
                logger.info("deleted: tenant=%s urn=%s attr=%s", tenant, entry.urn, entry.attr_iri)
                continue
            if resp.status_code == 404 and rerun:
                report.already_gone.append(entry)
                logger.info("already gone: tenant=%s urn=%s attr=%s", tenant, entry.urn, entry.attr_iri)
                continue
            code = "not_found_on_first_apply" if resp.status_code == 404 else "broker_error"
            report.stopped = {"code": code, **entry._asdict(), "status": resp.status_code}
        logger.error("apply stopped: tenant=%s %s", tenant, report.stopped)
        report.not_attempted = list(planned[index + 1:])
        break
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


def _read_plan(path: str) -> tuple[str, list[PlannedDelete], list[KeptReading]]:
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        tenant = data["tenant"]
        planned = [PlannedDelete(e["urn"], e["attr_iri"], e["short_name"]) for e in data["planned"]]
        kept = [KeptReading(e["urn"], e["short_name"]) for e in data["kept_readings"]]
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
    report = apply(tenant, planned, confirm=args.confirm, rerun=args.rerun)
    print(json.dumps(report.summary(), indent=2))
    return report.exit_code


def _cmd_verify(args) -> int:
    tenant, planned, kept = _read_plan(args.plan)
    urns = sorted({p.urn for p in planned} | {k.urn for k in kept})
    left = verify(tenant, urns)
    expected = {(k.urn, k.short_name.lower()) for k in kept}
    found = {}
    for line in left:
        urn, key = line.split(" ", 1)
        found[(urn, local_name(key).lower())] = line
    unexpected = sorted(line for pair, line in found.items() if pair not in expected)
    missing = sorted(f"{urn} {short}" for urn, short in expected - set(found))
    print(json.dumps({"tenant": tenant, "mode": "verify", "devices": len(urns),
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
