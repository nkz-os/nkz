"""Shape of the attributes in the entity writes the gateway forwards."""

import json

import pytest
from ngsi_write_guard import attribute_problem

LIST = "/ngsi-ld/v1/entities"
ENTITY = LIST + "/urn:ngsi-ld:Device:1"
VOCAB = {"type": "VocabProperty", "vocab": "x"}
TYPED = {"type": 1, "coordinates": [1, 2]}
POINT = {"type": "Point", "coordinates": [1, 2]}
DATASET = "urn:ngsi-ld:dataset:d1"


def prop(**members):
    return {"type": "Property", "value": 1, **members}


# (attribute named in the answer, attributes of the body)
OTHER_ATTRIBUTES = [
    ("a", {"a": prop(s=VOCAB)}),
    ("a", {"a": prop(s={"type": "VocabularyProperty", "vocab": "x"})}),
    ("a", {"a": prop(s={"vocab": "x"})}),
    ("a", {"a": prop(s={"type": "VocabProperty", "vocab": ["x", "y"]})}),
    ("a", {"a": [prop(), prop(datasetId=DATASET, s=VOCAB)]}),
    ("r", {"r": {"type": "Relationship", "object": "urn:ngsi-ld:Device:2", "s": VOCAB}}),
    ("a", {"a": {"value": TYPED}}),
    ("a", {"a": {"value": {"type": None, "coordinates": [1, 2]}}}),
    ("a", {"a": {"value": {"type": 1}}}),
    ("a", {"a": prop(s={"value": TYPED})}),
    ("a", {"a": {}}),
    ("b", {"a": prop(), "b": {}}),
    ("a", {"a": [{}]}),
    ("a", {"a": prop(s=[VOCAB])}),
    ("a", {"a": prop(s=[1, VOCAB])}),
    ("a", {"a": prop(valueList=[VOCAB])}),
    ("a", {"a": prop(objectList=VOCAB)}),
    ("location", {"location": {"type": "GeoProperty", "value": POINT, "s": VOCAB}}),
    ("a", {"a": prop(s=prop(t={"value": TYPED}))}),
    ("a", {"a": {"type": 1, "value": {"type": 1}}}),
    ("a", {"a": {"@type": "Property", "value": 1}}),
    ("a", {"a": [prop(), {"@type": "Property", "value": 5}]}),
    ("a", {"a": prop(s={"@type": "Property", "value": 2})}),
    ("a", {"a": prop(s=prop(t={"@type": "Property", "value": 2}))}),
]
KNOWN_ATTRIBUTES = [
    {},
    {"a": prop()},
    {"v": VOCAB},
    {"a": {"type": "Property", "value": {"vocab": "x"}}},
    {"a": {"type": "Property", "value": TYPED}},
    {"a": {"type": "Property", "value": POINT}},
    {"a": {"value": POINT}},
    {"a": {"type": "Property", "value": {"b": {}, "c": []}}},
    {"location": {"type": "GeoProperty", "value": POINT}},
    {"location": POINT},
    {"a": prop(unitCode="CEL", observedAt="2026-01-01T00:00:00Z", s=prop(), r={"type": "Relationship", "object": "urn:ngsi-ld:Device:2"})},
    {"a": [prop(), prop(datasetId=DATASET)]},
    {"a": "x", "b": 1, "c": [1, 2], "d": True, "e": None},
    {"address": {"addressCountry": "ES", "geo": {"lat": 1}}},
    {"a": prop(s=prop(t=VOCAB))},
    {"a": prop(valueList=[1, 2])},
    {"a": prop(objectList=["urn:ngsi-ld:Device:2"])},
    {"j": {"type": "JsonProperty", "json": {"vocab": "x", "@type": "x"}}},
    {"a": prop(j={"type": "JsonProperty", "json": {"vocab": "x"}})},
    {"a": {"value": [{"type": 1}]}},
    {"a": {"type": "Property", "value": {"@type": "x", "s": {"vocab": "x"}}}},
    {"languageMap": {"type": "LanguageProperty", "languageMap": {"es": "x", "en": "y"}}},
]
OTHER_FRAGMENTS = [
    ("s", {"s": VOCAB}),
    ("s", {"s": {"vocab": "x"}}),
    ("s", {"s": {"value": TYPED}}),
    ("value", {"value": TYPED}),
    ("datasetId", {"value": 2, "datasetId": DATASET}),
    ("datasetId", {"datasetId": 1}),
    ("@type", {"@type": "Property", "value": 5}),
    ("s", {"s": {"@type": "Property", "value": 2}}),
    ("s", {"s": [VOCAB]}),
    ("s", {"s": prop(t={"value": TYPED})}),
    ("valueList", {"valueList": [VOCAB]}),
    ("objectList", {"objectList": VOCAB}),
]
KNOWN_FRAGMENTS = [
    {},
    {"value": 3},
    {"value": POINT},
    {"type": "Property", "value": TYPED},
    {"type": "VocabProperty", "vocab": "y"},
    {"unitCode": "CEL"},
    {"s": prop()},
    {"s": prop(t=VOCAB)},
    {"value": [{"type": 1}]},
    {"value": 5, "@context": {"vocab": "https://example.org/v"}},
]


@pytest.mark.parametrize("name, attributes", OTHER_ATTRIBUTES)
def test_other_attributes_are_named(name, attributes):
    assert attribute_problem({"id": "urn:ngsi-ld:Device:1", "type": "Device", **attributes}) == name
    assert attribute_problem(attributes) == name


@pytest.mark.parametrize("attributes", KNOWN_ATTRIBUTES)
def test_known_attributes(attributes):
    assert attribute_problem({"id": "urn:ngsi-ld:Device:1", "type": "Device", "@context": {"a": {}}, **attributes}) is None


@pytest.mark.parametrize("name, fragment", OTHER_FRAGMENTS)
def test_other_fragments_are_named(name, fragment):
    assert attribute_problem(fragment, single=True) == name


@pytest.mark.parametrize("fragment", KNOWN_FRAGMENTS)
def test_known_fragments(fragment):
    assert attribute_problem(fragment, single=True) is None


def test_a_table_of_attributes_may_name_a_dataset():
    assert attribute_problem({"a": prop(datasetId=DATASET)}) is None


class _Upstream:
    content = b""
    status_code = 204
    headers = {}
    text = ""


@pytest.fixture
def calls(monkeypatch):
    import fiware_api_gateway as gw

    seen = []
    for method in ("get", "post", "put", "patch", "delete"):
        monkeypatch.setattr(gw.requests, method, lambda url, **kw: seen.append(kw.get("json")) or _Upstream())
    monkeypatch.setattr(gw, "rate_limit", lambda t: True)
    monkeypatch.setattr(gw, "validate_jwt_token", lambda t, **k: {"tenant_id": "acme", "realm_access": {"roles": []}} if t == "user" else None)
    monkeypatch.setattr(gw, "extract_tenant_id", lambda p: "acme")
    monkeypatch.setattr(gw, "has_role", lambda *a, **k: False)
    return seen


USER = {"Authorization": "Bearer user"}


def _send(client, method, path, body):
    return getattr(client, method)(path, data=json.dumps(body), content_type="application/json", headers=USER)


TABLES = pytest.mark.parametrize(
    "method, path", [("post", LIST), ("post", "/api" + LIST), ("put", ENTITY), ("patch", ENTITY), ("patch", ENTITY + "/attrs"), ("patch", "/api" + ENTITY + "/attrs")]
)
FRAGMENTS = pytest.mark.parametrize(
    "path",
    [
        ENTITY + "/attrs/a", "/api" + ENTITY + "/attrs/a", ENTITY + "/attrs/a/", ENTITY + "%2Fattrs%2Fa", ENTITY + "/attrs//a",
        ENTITY + "//attrs/a", ENTITY + "/attrs/attrs", ENTITY + "/attrs/https://example.org/a", LIST + "/attrs/attrs/a",
    ],
)


@TABLES
@pytest.mark.parametrize("name, attributes", OTHER_ATTRIBUTES)
def test_other_attributes_are_refused(client, calls, method, path, name, attributes):
    resp = _send(client, method, path, attributes)
    assert resp.status_code == 400
    assert resp.get_json() == {"error": "Invalid entity body", "attribute": name}
    assert calls == []


@TABLES
@pytest.mark.parametrize("attributes", KNOWN_ATTRIBUTES)
def test_known_attributes_are_forwarded(client, calls, method, path, attributes):
    assert _send(client, method, path, attributes).status_code == 204
    assert len(calls) == 1


@FRAGMENTS
@pytest.mark.parametrize("method", ["patch", "put"])
@pytest.mark.parametrize("name, fragment", OTHER_FRAGMENTS)
def test_other_fragments_are_refused(client, calls, path, method, name, fragment):
    resp = _send(client, method, path, fragment)
    assert resp.status_code == 400
    assert resp.get_json() == {"error": "Invalid entity body", "attribute": name}
    assert calls == []


@FRAGMENTS
@pytest.mark.parametrize("fragment", KNOWN_FRAGMENTS)
def test_known_fragments_are_forwarded(client, calls, path, fragment):
    assert _send(client, "patch", path, fragment).status_code == 204
    assert calls == [fragment]


@pytest.mark.parametrize("path", [ENTITY + "/attrs/", ENTITY + "/attrs//", LIST + "/attrs", LIST + "/attrs/attrs"])
def test_a_path_that_ends_in_attrs_takes_a_table(client, calls, path):
    assert _send(client, "patch", path, {"a": prop(datasetId=DATASET)}).status_code == 204
    assert _send(client, "patch", path, {"a": {}}).status_code == 400
    assert len(calls) == 1


def test_a_long_name_is_cut_in_the_answer(client, calls):
    resp = _send(client, "patch", ENTITY + "/attrs", {"a" * 300: {}})
    assert resp.get_json()["attribute"] == "a" * 128
