"""Datalogger link proposals: which platform parameter an output may be assigned to, and its unit check."""
import json
import logging
from pathlib import Path
from unittest.mock import patch

import pytest

from tests.telemetry_fakes import TENANT as _FAKES_TENANT  # noqa: F401  (loads the shared fakes first)

import dataloggers
import link_proposals
import observation_catalogue
from common.entity_type_guard import context_terms
from common.controlled_property import MAPPING

TENANT = "tenant-a"
# Rows mirroring migration 113 (the catalogue the platform maintains); no wind rows on purpose.
CATALOGUE = {
    "airTemperature": {"unit": "°C", "temporal_semantics": "instant"},
    "relativeHumidity": {"unit": "%", "temporal_semantics": "instant"},
    "precipitation": {"unit": "mm", "temporal_semantics": "cumulative"},
}
DOCKERFILE = Path(__file__).resolve().parent.parent / "Dockerfile"
CONTEXT_COPY = "COPY config/ngsi-ld-context.json /app/sdm-conformance/config/ngsi-ld-context.json"


@pytest.fixture(autouse=True)
def catalogue():
    def get_property(tenant, name):
        assert tenant == TENANT
        return CATALOGUE.get(name)

    link_proposals.reset_cache()
    with patch.object(observation_catalogue, "get_property", get_property):
        yield
    link_proposals.reset_cache()


def test_propose_wind():
    assert link_proposals.propose(TENANT, "windSpeed", "m/s")["sdmAttribute"] == "windSpeed"
    assert link_proposals.propose(TENANT, "windSpeed", "m/s") == {
        "sdmAttribute": "windSpeed", "unitCode": "MTS", "statistics": ["mean"]}


def test_name_match_ignores_case_and_separators():
    for declared in ("wind_speed", "Wind Speed", "WIND-SPEED", "wind.speed"):
        assert link_proposals.propose(TENANT, declared, None)["sdmAttribute"] == "windSpeed"


def test_propose_direction_defaults_to_last():
    got = link_proposals.propose(TENANT, "windDirection", "deg")
    assert got["statistics"] == ["last"] and got["unitCode"] == "DD"


def test_cumulative_attribute_defaults_to_last():
    assert link_proposals.propose(TENANT, "precipitation", "mm")["statistics"] == ["last"]


def test_unknown_name_has_no_proposal():
    assert link_proposals.propose(TENANT, "xq_17", None) is None


@pytest.mark.parametrize("unit", ["mm", "%", "°C", "furlongs"])
def test_a_unit_alone_never_proposes(unit):
    """`precipitation` is the only parameter in mm: that does not make "Channel 1" in mm a rain gauge."""
    assert link_proposals.propose(TENANT, "Channel 1", unit) is None


def test_an_output_without_proposal_can_still_be_assigned():
    assert link_proposals.assignable(TENANT, "mm") is True
    assert link_proposals.assignable(TENANT, None) is True
    assert link_proposals.assignable(TENANT, "furlongs") is False
    link_proposals.reset_cache()
    with patch.object(link_proposals, "_locate", lambda: None):
        assert link_proposals.assignable(TENANT, "mm") is False
    link_proposals.reset_cache()


def test_parameters_carry_the_catalogue_medium_or_none():
    records = {"airTemperature": {"default_medium": "ambientAir"}, "soilMoisture": {"default_medium": "soil"},
               "precipitation": {"default_medium": "somewhere"}, "relativeHumidity": {}}
    got = {p["sdmAttribute"]: p["defaultMedium"] for p in link_proposals.parameters(TENANT, records)}
    assert got["airTemperature"] == "ambientAir"
    assert got["soilMoisture"] == "soil"
    assert got["precipitation"] is None  # not a medium the platform knows
    assert got["relativeHumidity"] is None and got["windSpeed"] is None


def test_parameters_carry_their_own_default_statistic():
    """The base a row starts with comes from the parameter chosen, not from a name-matched proposal."""
    records = {"precipitation": {"temporal_semantics": "cumulative"}, "airTemperature": {"temporal_semantics": "instant"}}
    got = {p["sdmAttribute"]: p["defaultStatistic"] for p in link_proposals.parameters(TENANT, records)}
    assert got["precipitation"] == "last"
    assert got["airTemperature"] == "mean"
    assert got["windSpeed"] == "mean"  # no catalogue row
    assert set(got.values()) <= {"mean", "last"}


def test_an_angle_unit_imposes_last_whatever_the_parameter():
    assert link_proposals.unit_statistic("deg") == "last"
    assert link_proposals.unit_statistic("m/s") is None
    assert link_proposals.unit_statistic(None) is None
    assert link_proposals.unit_statistic("furlongs") is None
    assert link_proposals.default_statistic("deg", {"temporal_semantics": "instant"}) == "last"
    assert link_proposals.default_statistic("mm", {"temporal_semantics": "cumulative"}) == "last"
    assert link_proposals.default_statistic("m/s", None) == "mean"


def test_check_unit():
    assert link_proposals.check_unit(TENANT, "airTemperature", "°C") is None
    assert link_proposals.check_unit(TENANT, "airTemperature", "m/s") == "unit_mismatch"
    assert link_proposals.check_unit(TENANT, "airTemperature", "furlongs") == "unit_unknown"
    # no unit of record for windSpeed: nothing to compare against
    assert link_proposals.check_unit(TENANT, "windSpeed", "m/s") is None
    assert link_proposals.check_unit(TENANT, "airTemperature", None) is None
    assert link_proposals.check_unit(TENANT, "airTemperature", "") is None


def test_candidates_are_context_terms_that_pass_the_profile_validation():
    terms = context_terms(json.loads(
        (Path(__file__).resolve().parents[3] / "config" / "ngsi-ld-context.json").read_text("utf-8")))
    names = link_proposals.candidates()
    assert names == tuple(sorted(names)) and names
    assert {"windSpeed", "windDirection", "airTemperature"} <= set(names)
    for name in names:
        assert name in MAPPING and name in terms
        dataloggers.validate_profile_mappings([{"type": name, "incomingKey": name, "sdmAttribute": name}])
    assert "equipmentTemperature" not in names  # in MAPPING, not a term of the platform context


def test_missing_context_file_offers_nothing_and_logs_once(caplog):
    link_proposals.reset_cache()
    with patch.object(link_proposals, "_locate", lambda: None), caplog.at_level(logging.DEBUG):
        assert link_proposals.candidates() == ()
        assert link_proposals.candidates() == ()
        assert link_proposals.propose(TENANT, "windSpeed", "m/s") is None
        assert link_proposals.parameters(TENANT) == []
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errors) == 1


def test_unreadable_context_file_offers_nothing(tmp_path, caplog):
    bad = tmp_path / "ngsi-ld-context.json"
    bad.write_text("{not json", encoding="utf-8")
    link_proposals.reset_cache()
    with patch.object(link_proposals, "_locate", lambda: bad), caplog.at_level(logging.DEBUG):
        assert link_proposals.candidates() == ()
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errors) == 1 and "{not json" not in caplog.text


def test_parameters_carry_the_catalogue_unit_code():
    got = {p["sdmAttribute"]: p["unitCode"] for p in link_proposals.parameters(TENANT)}
    assert got["airTemperature"] == "CEL" and got["precipitation"] == "MMT" and got["windSpeed"] is None


def test_parameters_carry_the_catalogue_unit_text():
    got = {p["sdmAttribute"]: p["unit"] for p in link_proposals.parameters(TENANT)}
    assert got["airTemperature"] == "\u00b0C" and got["precipitation"] == "mm"
    assert got["windSpeed"] is None  # no catalogue row


def test_parameters_unit_is_none_for_empty_or_non_string_text():
    records = {"airTemperature": {"unit": ""}, "precipitation": {"unit": None},
               "relativeHumidity": {"unit": 5}, "windSpeed": {"unit": "m/s"}}
    got = {p["sdmAttribute"]: p for p in link_proposals.parameters(TENANT, records)}
    for name in ("airTemperature", "precipitation", "relativeHumidity"):
        assert got[name]["unit"] is None
    assert got["windSpeed"]["unit"] == "m/s" and got["windSpeed"]["unitCode"] == "MTS"


def test_image_copies_the_context_where_the_locator_looks():
    lines = [line.strip() for line in DOCKERFILE.read_text(encoding="utf-8").splitlines()]
    assert lines.count(CONTEXT_COPY) == 1
    assert sum(1 for line in lines if line.startswith("COPY config/ngsi-ld-context.json ")) == 1
    assert link_proposals.IMAGE_CONTEXT == Path("sdm-conformance") / "config" / "ngsi-ld-context.json"


def test_locator_prefers_the_image_copy_when_present(tmp_path):
    image_copy = tmp_path / link_proposals.IMAGE_CONTEXT
    image_copy.parent.mkdir(parents=True)
    image_copy.write_text("{}", encoding="utf-8")
    with patch.object(link_proposals, "__file__", str(tmp_path / "link_proposals.py")):
        assert link_proposals._locate().resolve() == image_copy.resolve()


def test_locator_falls_back_to_the_repository_copy(tmp_path):
    module_dir = tmp_path / "services" / "entity-manager"
    module_dir.mkdir(parents=True)
    repo_copy = tmp_path / "config" / "ngsi-ld-context.json"
    repo_copy.parent.mkdir()
    repo_copy.write_text("{}", encoding="utf-8")
    with patch.object(link_proposals, "__file__", str(module_dir / "link_proposals.py")):
        assert link_proposals._locate().resolve() == repo_copy.resolve()
