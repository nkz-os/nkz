"""Datalogger link wire rules against the shared golden vectors."""
import copy
import json
from pathlib import Path

import pytest

import link_wire

GOLDEN = json.loads(
    (Path(__file__).parent / "data" / "datalogger_link_golden.json").read_text(encoding="utf-8")
)


def _decl():
    return copy.deepcopy(GOLDEN["declaration"])


def _routing():
    return copy.deepcopy(GOLDEN["routing"])


def _known():
    return {
        s["sensorUid"]: {o["outputUid"] for o in s["outputs"]}
        for s in GOLDEN["declaration"]["sensors"]
    }


def _reason(fn, *args):
    with pytest.raises(link_wire.WireError) as exc:
        fn(*args)
    return exc.value.reason


def test_canonical_hash_matches_golden():
    assert link_wire.canonical_hash(GOLDEN["declaration"]) == GOLDEN["declarationHash"]
    assert link_wire.canonical_hash(GOLDEN["routing"]) == GOLDEN["routingHash"]


def test_hash_ignores_key_order_and_keeps_non_ascii():
    reordered = dict(reversed(list(GOLDEN["declaration"].items())))
    assert link_wire.canonical_hash(reordered) == GOLDEN["declarationHash"]
    # Non-ASCII text is hashed as UTF-8, not as \u escapes.
    assert link_wire.canonical_hash({"a": "ñ"}) != link_wire.canonical_hash({"a": "n"})
    import hashlib
    assert link_wire.canonical_hash({"a": "ñ"}) == hashlib.sha256('{"a":"ñ"}'.encode("utf-8")).hexdigest()


def test_golden_declaration_and_routing_validate():
    link_wire.validate_declaration(GOLDEN["declaration"])
    link_wire.validate_routing(GOLDEN["routing"])


def test_constants():
    assert link_wire.DECLARATION_SCHEMA == "nkz-datalogger-declaration/1"
    assert link_wire.ROUTING_SCHEMA == "nkz-datalogger-routing/1"
    assert (link_wire.MAX_DECLARATION_BYTES, link_wire.MAX_SENSORS, link_wire.MAX_OUTPUTS_PER_SENSOR) == (
        1_048_576, 256, 256)


def test_declaration_too_many_sensors():
    doc = _decl()
    base = doc["sensors"][1]
    doc["sensors"] = []
    for i in range(257):
        s = copy.deepcopy(base)
        s["sensorUid"] = f"00000000-0000-4000-8000-{i:012d}"
        s["outputs"][0]["outputUid"] = f"00000000-0000-4000-9000-{i:012d}"
        doc["sensors"].append(s)
    assert _reason(link_wire.validate_declaration, doc) == "too_many_sensors"
    doc["sensors"].pop()
    link_wire.validate_declaration(doc)  # 256 is accepted


def test_declaration_too_many_outputs():
    doc = _decl()
    base = doc["sensors"][1]["outputs"][0]
    outs = []
    for i in range(257):
        o = copy.deepcopy(base)
        o["outputUid"] = f"00000000-0000-4000-9000-{i:012d}"
        outs.append(o)
    doc["sensors"][1]["outputs"] = outs
    assert _reason(link_wire.validate_declaration, doc) == "too_many_outputs"
    outs.pop()
    link_wire.validate_declaration(doc)


def _mut_missing_outputs(d):
    del d["sensors"][0]["outputs"]


def _mut_bad_sensor_uid(d):
    d["sensors"][0]["sensorUid"] = "not-a-uuid"


def _mut_dup_output_uid(d):
    d["sensors"][1]["outputs"][0]["outputUid"] = d["sensors"][0]["outputs"][0]["outputUid"]


def _mut_dup_sensor_uid(d):
    d["sensors"][1]["sensorUid"] = d["sensors"][0]["sensorUid"]


def _mut_bad_value_type(d):
    d["sensors"][0]["outputs"][0]["valueType"] = "Bool"


def _mut_missing_output_key(d):
    del d["sensors"][0]["outputs"][0]["unit"]


def _mut_wrong_schema(d):
    d["schema"] = "nkz-datalogger-declaration/2"


def _mut_sensors_not_list(d):
    d["sensors"] = {}


@pytest.mark.parametrize("mutate", [
    _mut_missing_outputs, _mut_bad_sensor_uid, _mut_dup_output_uid, _mut_dup_sensor_uid,
    _mut_bad_value_type, _mut_missing_output_key, _mut_wrong_schema, _mut_sensors_not_list,
])
def test_declaration_rejects_unknown_shape(mutate):
    doc = _decl()
    mutate(doc)
    assert _reason(link_wire.validate_declaration, doc) == "invalid"


def test_declaration_rejects_non_dict():
    assert _reason(link_wire.validate_declaration, []) == "invalid"


def test_routing_rejects_output_in_removed_and_devices():
    doc = _routing()
    doc["removed"].append(doc["devices"][0]["outputs"][0]["outputUid"])
    assert _reason(link_wire.validate_routing, doc) == "duplicate_output"


@pytest.mark.parametrize("bad", GOLDEN["externalIdInvalid"])
def test_routing_rejects_bad_external_id(bad):
    doc = _routing()
    doc["devices"][0]["externalId"] = bad
    assert _reason(link_wire.validate_routing, doc) == "bad_external_id"


@pytest.mark.parametrize("good", GOLDEN["externalIdValid"])
def test_routing_accepts_valid_external_id(good):
    doc = _routing()
    doc["devices"][0]["externalId"] = good
    link_wire.validate_routing(doc)


def test_routing_malformed():
    doc = _routing()
    del doc["devices"]
    assert _reason(link_wire.validate_routing, doc) == "malformed"
    doc = _routing()
    doc["schema"] = "other/1"
    assert _reason(link_wire.validate_routing, doc) == "malformed"
    doc = _routing()
    doc["devices"][0]["outputs"][0]["outputUid"] = 5
    assert _reason(link_wire.validate_routing, doc) == "malformed"


def test_routing_ignores_unknown_keys():
    doc = _routing()
    doc["future"] = {"x": 1}
    doc["devices"][0]["extra"] = True
    doc["devices"][0]["outputs"][0]["extra"] = True
    link_wire.validate_routing(doc)


def test_check_routing_passes_golden():
    assert link_wire.check_routing(GOLDEN["routing"], _known(), published=set()) is None


def test_check_routing_returns_validation_reason():
    doc = _routing()
    doc["devices"][0]["externalId"] = "a/b"
    assert link_wire.check_routing(doc, _known(), set()) == ("bad_external_id", [])


def test_check_routing_unknown_id():
    doc = _routing()
    doc["devices"][0]["outputs"][0]["outputUid"] = "11111111-1111-4111-8111-111111111111"
    assert link_wire.check_routing(doc, _known(), set()) == (
        "unknown_id", [{"outputUid": "11111111-1111-4111-8111-111111111111"}])


def test_check_routing_unknown_sensor():
    doc = _routing()
    doc["devices"][1]["outputs"][0]["sensorUid"] = "22222222-2222-4222-8222-222222222222"
    result = link_wire.check_routing(doc, _known(), set())
    assert result is not None and result[0] == "unknown_id"
    assert result[1] == [{"sensorUid": "22222222-2222-4222-8222-222222222222"}]


def test_check_routing_unknown_id_in_removed_is_ignored():
    doc = _routing()
    assert doc["removed"][0] not in set().union(*_known().values())
    assert link_wire.check_routing(doc, _known(), set()) is None


def test_check_routing_omits_published():
    doc = _routing()
    temp = doc["devices"][0]["outputs"][0]["outputUid"]
    extra = "33333333-3333-4333-8333-333333333333"
    assert link_wire.check_routing(doc, _known(), {temp, extra}) == (
        "omits_published", [{"outputUid": extra}])


def test_check_routing_published_output_listed_in_removed_passes():
    doc = _routing()
    assert link_wire.check_routing(doc, _known(), {doc["removed"][0]}) is None


def test_routing_rejects_same_output_in_two_device_entries():
    doc = _routing()
    doc["devices"][1]["outputs"].append(copy.deepcopy(doc["devices"][0]["outputs"][0]))
    assert _reason(link_wire.validate_routing, doc) == "duplicate_output"


def test_routing_wrong_schema_is_malformed():
    doc = _routing()
    doc["schema"] = link_wire.ROUTING_SCHEMA + "x"
    assert _reason(link_wire.validate_routing, doc) == "malformed"


def test_declaration_wrong_schema_is_invalid():
    doc = _decl()
    doc["schema"] = link_wire.DECLARATION_SCHEMA + "x"
    assert _reason(link_wire.validate_declaration, doc) == "invalid"


def test_external_id_is_a_full_match_trailing_newline_rejected():
    doc = _routing()
    doc["devices"][0]["externalId"] = "dev-a\n"
    assert _reason(link_wire.validate_routing, doc) == "bad_external_id"


@pytest.mark.parametrize("bad", [59, 86401, 60.5, "60", True, [], {}])
def test_routing_window_seconds_must_be_null_or_60_to_86400(bad):
    doc = _routing()
    doc["devices"][0]["windowSeconds"] = bad
    assert _reason(link_wire.validate_routing, doc) == "malformed"


@pytest.mark.parametrize("good", [None, 60, 86400])
def test_routing_window_seconds_accepts_null_and_bounds(good):
    doc = _routing()
    doc["devices"][0]["windowSeconds"] = good
    link_wire.validate_routing(doc)


def test_routing_window_seconds_may_be_absent():
    doc = _routing()
    del doc["devices"][0]["windowSeconds"]
    link_wire.validate_routing(doc)


@pytest.mark.parametrize("bad", ["mean", ["mean"], {"median": "m"}, {"mean": ""}, {"mean": 5}, {"mean": None}])
def test_routing_statistics_must_be_known_names_with_string_values(bad):
    doc = _routing()
    doc["devices"][0]["outputs"][0]["statistics"] = bad
    assert _reason(link_wire.validate_routing, doc) == "malformed"


@pytest.mark.parametrize("bad", [None, "", 5, ["t"]])
def test_routing_entry_needs_a_non_empty_string_key(bad):
    doc = _routing()
    doc["devices"][0]["outputs"][0]["key"] = bad
    assert _reason(link_wire.validate_routing, doc) == "malformed"


def test_routing_entry_without_key_is_malformed():
    doc = _routing()
    del doc["devices"][0]["outputs"][0]["key"]
    assert _reason(link_wire.validate_routing, doc) == "malformed"


def test_routing_two_entries_publishing_the_same_key_are_malformed():
    doc = _routing()
    doc["devices"][0]["outputs"][1]["key"] = "tMax"     # the first entry already publishes tMax
    assert _reason(link_wire.validate_routing, doc) == "malformed"


def test_routing_key_collision_between_statistics_and_plain_key_is_malformed():
    doc = _routing()
    doc["devices"][0]["outputs"][1]["key"] = "t"        # collides with statistics.mean of entry 0
    assert _reason(link_wire.validate_routing, doc) == "malformed"


def test_routing_same_key_repeated_inside_one_entry_is_allowed():
    doc = _routing()
    doc["devices"][0]["outputs"][0]["statistics"] = {"mean": "t", "last": "t"}
    link_wire.validate_routing(doc)


def test_routing_same_key_in_two_devices_is_allowed():
    doc = _routing()
    doc["devices"][1]["outputs"][0]["key"] = "t"
    link_wire.validate_routing(doc)


def test_check_routing_reports_collision_as_malformed():
    doc = _routing()
    doc["devices"][0]["outputs"][1]["key"] = "tMax"
    assert link_wire.check_routing(doc, _known(), set()) == ("malformed", [])


def test_routing_two_entries_of_one_device_with_the_same_key_are_malformed():
    doc = _routing()
    doc["devices"][0]["outputs"][0]["key"] = "t"
    doc["devices"][0]["outputs"][0]["statistics"] = {"mean": "tA"}
    doc["devices"][0]["outputs"][1]["key"] = "t"
    doc["devices"][0]["outputs"][1]["statistics"] = {"mean": "tB"}
    assert _reason(link_wire.validate_routing, doc) == "malformed"


@pytest.mark.parametrize("mutate,rule", [
    (lambda d: d["devices"][0].update(windowSeconds=10), "window_out_of_range"),
    (lambda d: d["devices"][0]["outputs"][0].update(statistics={"median": "m"}), "unknown_statistic"),
    (lambda d: d["devices"][0]["outputs"][0].pop("key"), "missing_key"),
    (lambda d: d["devices"][0]["outputs"][1].update(key="tMax"), "duplicate_key"),
], ids=["window", "statistic", "missing-key", "duplicate-key"])
def test_device_rule_errors_carry_where_and_rule_without_changing_the_reason(mutate, rule):
    doc = _routing()
    mutate(doc)
    with pytest.raises(link_wire.WireError) as exc:
        link_wire.validate_routing(doc)
    assert (exc.value.reason, exc.value.where, exc.value.rule) == ("malformed", "dev-a", rule)
    assert link_wire.check_routing(doc, _known(), set()) == ("malformed", [])
    assert link_wire.routing_failure(doc).rule == rule


def test_other_wire_errors_have_no_where_or_rule():
    doc = _routing()
    doc["schema"] = "x"
    err = link_wire.routing_failure(doc)
    assert (err.reason, err.where, err.rule) == ("malformed", None, None)
    assert link_wire.routing_failure(_routing()) is None
