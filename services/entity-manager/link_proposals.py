"""Datalogger link: which platform parameter a declared output may be assigned to.

Candidates are the names of `common.controlled_property.MAPPING` (the platform's closed table of
measurement property names) that are also terms of the platform context and that a one-measurement
profile can use (`dataloggers.validate_profile_mappings`). The units of record are the ones of the
observation catalogue (`observation_catalogue.get_property`); an attribute the catalogue does not
have has no unit of record and its unit is never guessed.

The context file is the copy the image carries at `<module dir>/sdm-conformance/config/ngsi-ld-context.json`, or
the repository's `config/` when run from a checkout. If it cannot be found or read, one error is
logged and the candidate set is empty: nothing is offered, never an unfiltered list.
"""
import json
import logging
import re
from pathlib import Path
from typing import Optional

import dataloggers
import observation_catalogue
from common.controlled_property import MAPPING
from common.entity_type_guard import GuardUnavailable, context_terms
from common.observation_context import MEDIA
from common.unit_codes import to_unit_code

logger = logging.getLogger(__name__)

IMAGE_CONTEXT = Path("sdm-conformance") / "config" / "ngsi-ld-context.json"
_REPO_CONTEXT = Path("..") / ".." / "config" / "ngsi-ld-context.json"
_ANGLE_CODE = to_unit_code("deg")  # degrees of plane angle: the only angle unit the table has
_SEPARATORS = re.compile(r"[\s_.\-]")

_UNKNOWN = object()  # a unit text the unit table does not know
_candidates: Optional[tuple] = None


def reset_cache() -> None:
    global _candidates
    _candidates = None


def _locate() -> Optional[Path]:
    here = Path(__file__).resolve().parent
    for relative in (IMAGE_CONTEXT, _REPO_CONTEXT):
        path = here / relative
        if path.is_file():
            return path
    return None


def candidates() -> tuple:
    """Sorted attribute names an output may be assigned to; empty (and one error logged) on failure."""
    global _candidates
    if _candidates is None:
        _candidates = _load_candidates()
    return _candidates


def _load_candidates() -> tuple:
    path = _locate()
    if path is None:
        logger.error("link proposals: platform context file not found; no parameter is offered")
        return ()
    try:
        terms = context_terms(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, GuardUnavailable) as exc:
        logger.error("link proposals: platform context file %s unusable (%s); no parameter is offered",
                     path.name, type(exc).__name__)
        return ()
    names = []
    for name in sorted(MAPPING):
        if name not in terms:
            continue
        try:
            dataloggers.validate_profile_mappings(
                [{"type": name, "incomingKey": name, "sdmAttribute": name}])
        except (ValueError, KeyError):
            continue
        names.append(name)
    return tuple(names)


def _code(unit_text):
    """The unit code of a declared unit: None for no unit, `_UNKNOWN` for a symbol the table lacks."""
    if unit_text is None or unit_text == "":
        return None
    if not isinstance(unit_text, str):
        return _UNKNOWN
    try:
        return to_unit_code(unit_text)
    except ValueError:
        return _UNKNOWN


def unit_unknown(unit_text) -> bool:
    """True when a declared unit is not in the unit table; no unit at all is not unknown."""
    return _code(unit_text) is _UNKNOWN


def catalogue(tenant: str) -> dict:
    """attribute -> catalogue row for every candidate the catalogue has (one read each)."""
    found = {}
    for name in candidates():
        row = observation_catalogue.get_property(tenant, name)
        if row:
            found[name] = row
    return found


def _record_code(row):
    """The unit code of record of a catalogue row, or None when it has none or the table lacks it."""
    if not row:
        return None
    code = _code(row.get("unit"))
    return None if code is _UNKNOWN else code


def _normal(text: str) -> str:
    return _SEPARATORS.sub("", text).lower()


def _record_unit(row):
    """The unit text of record of a catalogue row as stored, or None when it has none or is not text."""
    if not row:
        return None
    unit = row.get("unit")
    return unit if isinstance(unit, str) and unit else None


def _default_medium(row):
    """The medium a catalogue row proposes, or None: no row, no medium, or one the platform does not know."""
    medium = (row or {}).get("default_medium")
    return medium if isinstance(medium, str) and medium in MEDIA else None


def _parameter_statistic(row) -> str:
    """The base statistic a parameter starts with: `last` for a cumulative quantity (a counter), else `mean`."""
    return "last" if (row or {}).get("temporal_semantics") == "cumulative" else "mean"


def unit_statistic(unit_text) -> Optional[str]:
    """The base statistic a declared unit imposes, or None: `last` for an angle (a mean of angles is wrong at 0/360)."""
    return "last" if _code(unit_text) == _ANGLE_CODE else None


def default_statistic(unit_text, row) -> str:
    """The base statistic an output starts with once its parameter is chosen: the unit's, else the parameter's."""
    return unit_statistic(unit_text) or _parameter_statistic(row)


def parameters(tenant: str, records: Optional[dict] = None) -> list:
    """The offered parameters: `{"sdmAttribute", "unitCode", "unit", "defaultMedium", "defaultStatistic"}`.

    `unit` is the human-readable unit of record. `defaultMedium` is the medium the parameter is usually
    measured in, a proposal for the person who places the sensor; null means they are asked.
    `defaultStatistic` is the base statistic the parameter starts with (`mean` or `last`); an output whose
    declared unit imposes one (`unitStatistic` of the output) takes that instead.
    """
    records = catalogue(tenant) if records is None else records
    return [{"sdmAttribute": name, "unitCode": _record_code(records.get(name)),
             "unit": _record_unit(records.get(name)),
             "defaultMedium": _default_medium(records.get(name)),
             "defaultStatistic": _parameter_statistic(records.get(name))} for name in candidates()]


def assignable(tenant: str, unit_text: Optional[str], records: Optional[dict] = None) -> bool:
    """True when some offered parameter accepts the declared unit: an output without a proposal can be assigned."""
    records = catalogue(tenant) if records is None else records
    return any(check_unit(tenant, name, unit_text, records) is None for name in candidates())


def propose(tenant: str, name: str, unit_text: Optional[str], records: Optional[dict] = None) -> Optional[dict]:
    """The parameter whose name is the output's, or None. A unit alone never proposes: many quantities share one."""
    names = candidates()
    if not names or not isinstance(name, str):
        return None
    records = catalogue(tenant) if records is None else records
    declared = _code(unit_text)
    wanted = _normal(name)
    chosen = next((c for c in names if _normal(c) == wanted), None)
    if chosen is None:
        return None
    return {"sdmAttribute": chosen,
            "unitCode": None if declared is _UNKNOWN else declared,
            "statistics": [default_statistic(unit_text, records.get(chosen))]}


def check_unit(tenant: str, sdm_attribute: str, unit_text: Optional[str],
               records: Optional[dict] = None) -> Optional[str]:
    """None, "unit_unknown" or "unit_mismatch"; no unit of record means nothing to compare."""
    declared = _code(unit_text)
    if declared is None:
        return None
    if declared is _UNKNOWN:
        return "unit_unknown"
    if records is None:
        row = observation_catalogue.get_property(tenant, sdm_attribute)
    else:
        row = records.get(sdm_attribute)
    recorded = _record_code(row)
    if recorded is None:
        return None
    return None if recorded == declared else "unit_mismatch"
