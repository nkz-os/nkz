"""Value shapes at the context broker boundary.

The broker answers a one-element array as the bare element (top level and nested)
and refuses an empty array anywhere in an attribute value.
"""
import copy

import pytest

from nkz_platform_sdk.shapes import as_list, normalize_list_paths, without_empty_lists


@pytest.mark.parametrize("value, expected", [
    (None, []),
    ([], []),
    ([1, 2], [1, 2]),
    ("a", ["a"]),
    (0, [0]),
    ({"k": 1}, [{"k": 1}]),
])
def test_as_list(value, expected):
    assert as_list(value) == expected


def test_as_list_returns_the_same_list():
    v = [1]
    assert as_list(v) is v


def _entity(horizons, extra=None):
    e = {"id": "urn:ngsi-ld:AgriSoil:tenant-a:p1", "type": "AgriSoil",
         "horizons": {"type": "Property", "value": horizons}}
    e.update(extra or {})
    return e


def test_normalize_top_level_attribute():
    e = _entity({"depthTo": 5})
    out = normalize_list_paths(e, ["horizons"])
    assert out["horizons"]["value"] == [{"depthTo": 5}]
    assert e["horizons"]["value"] == {"depthTo": 5}  # input unchanged


def test_normalize_nested_paths_through_each_element():
    h = {"depthTo": 5, "mods": {"name": "oc"}}
    e = _entity([h, {"depthTo": 30, "mods": [{"name": "a"}, {"name": "b"}]}])
    out = normalize_list_paths(e, ["horizons", "horizons[].mods"])
    assert [x["mods"] for x in out["horizons"]["value"]] == [
        [{"name": "oc"}], [{"name": "a"}, {"name": "b"}]]


def test_normalize_element_path_on_collapsed_top_level():
    e = _entity({"depthTo": 5, "mods": "oc"})
    out = normalize_list_paths(e, ["horizons[].mods"])
    assert out["horizons"]["value"] == [{"depthTo": 5, "mods": ["oc"]}]


def test_normalize_object_key_path():
    e = {"id": "x", "type": "T", "summary": {"type": "Property", "value": {"operations": {"d": 1}}}}
    out = normalize_list_paths(e, ["summary.operations"])
    assert out["summary"]["value"]["operations"] == [{"d": 1}]


def test_normalize_key_values_form():
    e = {"id": "x", "type": "T", "horizons": {"depthTo": 5}}
    out = normalize_list_paths(e, ["horizons"])
    assert out["horizons"] == [{"depthTo": 5}]


def test_normalize_leaves_absent_paths_absent():
    e = {"id": "x", "type": "T", "summary": {"type": "Property", "value": {}}}
    before = copy.deepcopy(e)
    out = normalize_list_paths(e, ["horizons", "summary.operations", "horizons[].mods"])
    assert out == before


def test_normalize_already_lists_is_identity():
    e = _entity([{"depthTo": 5, "mods": ["a"]}])
    assert normalize_list_paths(e, ["horizons", "horizons[].mods"]) == e


@pytest.mark.parametrize("bad", ["", "a..b", "[]", "a.[]", ".a"])
def test_normalize_rejects_malformed_paths(bad):
    with pytest.raises(ValueError):
        normalize_list_paths({"id": "x"}, [bad])


def test_without_empty_lists_drops_keys_and_empty_properties():
    e = {"id": "x", "type": "T",
         "a": {"type": "Property", "value": []},
         "b": {"type": "Property", "value": {"warnings": [], "ok": True, "n": [[], [1]]}},
         "c": {"type": "Property", "value": [1]}}
    before = copy.deepcopy(e)
    out = without_empty_lists(e)
    assert out == {"id": "x", "type": "T",
                   "b": {"type": "Property", "value": {"ok": True, "n": [[], [1]]}},
                   "c": {"type": "Property", "value": [1]}}
    assert e == before  # input unchanged


def test_without_empty_lists_keeps_scalars_and_empty_objects():
    assert without_empty_lists({"a": {}, "b": 0, "c": None, "d": ""}) == {"a": {}, "b": 0, "c": None, "d": ""}


@pytest.mark.parametrize("attr", [
    {"type": "Relationship", "object": "urn:ngsi-ld:AgriParcel:tenant-a:p1"},
    {"type": "GeoProperty", "value": {"type": "Point", "coordinates": [0.0, 0.0]}},
    {"type": "LanguageProperty", "languageMap": {"es": "a"}},
])
def test_normalize_leaves_a_non_property_attribute_untouched(attr):
    """Only a Property value (or a keyValues value) is reshaped; another attribute
    type is never wrapped into an invalid list."""
    e = {"id": "urn:ngsi-ld:AgriSoil:tenant-a:p1", "type": "AgriSoil", "x": copy.deepcopy(attr)}
    assert normalize_list_paths(e, ["x"])["x"] == attr
    assert normalize_list_paths(e, ["x.k"])["x"] == attr


def test_normalize_wraps_a_keyvalues_element_that_has_its_own_type_member():
    e = {"id": "urn:ngsi-ld:AgriSoil:tenant-a:p1", "type": "AgriSoil",
         "horizons": {"type": "topsoil", "depthTo": 5}}
    assert normalize_list_paths(e, ["horizons"])["horizons"] == [{"type": "topsoil", "depthTo": 5}]
