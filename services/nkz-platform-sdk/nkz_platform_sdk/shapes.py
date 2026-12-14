"""Shapes of attribute values at the context broker boundary.

The broker answers a one-element array as the bare element, at the top of an
attribute value and nested inside it, and refuses an empty array anywhere in an
attribute value. Readers turn the paths they know to be lists back into lists;
writers leave empty lists out (absent = none).

Pure functions: no network, inputs are never modified.
"""
from __future__ import annotations

import copy
from typing import Any, Iterable

__all__ = ["as_list", "normalize_list_paths", "without_empty_lists"]


def as_list(value: Any) -> list:
    """``value`` as a list: None -> [], a list -> itself, anything else -> [value]."""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _parse(path: str) -> list[tuple[str, bool]]:
    """``"a[].b.c"`` -> [("a", True), ("b", False), ("c", False)]."""
    if not isinstance(path, str) or not path:
        raise ValueError(f"invalid list path: {path!r}")
    out = []
    for segment in path.split("."):
        each = segment.endswith("[]")
        key = segment[:-2] if each else segment
        if not key or "[" in key or "]" in key:
            raise ValueError(f"invalid list path: {path!r}")
        out.append((key, each))
    return out


# NGSI-LD attribute types other than Property: their payload is not a value to reshape.
_OTHER_ATTRIBUTE_TYPES = frozenset({
    "Relationship", "GeoProperty", "LanguageProperty", "VocabProperty",
    "JsonProperty", "ListProperty", "ListRelationship",
})


def _attribute_holder(entity: dict, name: str) -> tuple[dict, str] | None:
    """Where the attribute's value lives: the Property's ``value`` (normalized form)
    or the entity key itself (keyValues form). None when absent, and None for
    another attribute type (Relationship, GeoProperty, ...): it is not reshaped."""
    if name not in entity:
        return None
    attr = entity[name]
    if isinstance(attr, dict) and attr.get("type") in ("Property", None) and "value" in attr:
        return attr, "value"
    if isinstance(attr, dict) and attr.get("type") in _OTHER_ATTRIBUTE_TYPES:
        return None
    return entity, name


def _apply(holder: dict, key: str, rest: list[tuple[str, bool]], each: bool) -> None:
    """Normalize ``holder[key]`` and walk ``rest`` below it."""
    if key not in holder:
        return
    if not rest:
        holder[key] = as_list(holder[key])
        return
    if each:
        holder[key] = as_list(holder[key])
        targets = holder[key]
    else:
        targets = [holder[key]]
    (next_key, next_each), tail = rest[0], rest[1:]
    for target in targets:
        if isinstance(target, dict):
            _apply(target, next_key, tail, next_each)


def normalize_list_paths(entity: dict, paths: Iterable[str]) -> dict:
    """A copy of ``entity`` where every value at ``paths`` is a list.

    A path is ``attr``, ``attr.key`` or ``attr[].key`` (``[]``: for each element
    of that list). The root attribute may be in normalized form (its Property
    ``value`` is used) or keyValues form. Absent paths stay absent.
    Raises ValueError on a malformed path.
    """
    parsed = [_parse(p) for p in paths]
    out = copy.deepcopy(entity)
    for steps in parsed:
        (name, each), rest = steps[0], steps[1:]
        located = _attribute_holder(out, name)
        if located is None:
            continue
        holder, key = located
        _apply(holder, key, rest, each)
    return out


def _is_empty_property(value: Any) -> bool:
    return isinstance(value, dict) and value.get("type") == "Property" and value.get("value") == []


def without_empty_lists(value: Any) -> Any:
    """A copy of ``value`` without empty lists as object members, at any depth.

    A member whose value is ``[]`` is left out, and so is an attribute that is a
    Property with ``value: []``. Empty lists that are list elements are kept (they
    have no key to leave out). Empty objects, None and other scalars are kept.
    """
    if isinstance(value, dict):
        return {k: without_empty_lists(v) for k, v in value.items()
                if v != [] and not _is_empty_property(v)}
    if isinstance(value, list):
        return [without_empty_lists(v) for v in value]
    return value
