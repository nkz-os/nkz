"""One source for the DeviceMeasurement shape in force: `DEVICE_MEASUREMENT_SDM_SHAPE_ENABLED`.

The entity-manager builder, the gateway projection and the cutover command all read it. The retired
`IOTA_DM_SHAPE` is ignored; when it is set and contradicts the flag, the start is refused.
"""
import pathlib

import pytest

from tests.telemetry_fakes import TENANT  # noqa: F401,I001  (stubs the modules dataloggers imports)

import gateways  # noqa: E402
from blueprints import measurements  # noqa: E402

FLAG = "DEVICE_MEASUREMENT_SDM_SHAPE_ENABLED"
RETIRED = "IOTA_DM_SHAPE"
SERVICE = pathlib.Path(measurements.__file__).resolve().parent.parent


@pytest.mark.parametrize("raw,shape", [
    (None, "legacy"), ("false", "legacy"), ("nope", "legacy"), ("true", "sdm"), ("TRUE", "sdm")])
def test_the_shape_in_force_follows_the_sdm_flag(monkeypatch, raw, shape):
    if raw is None:
        monkeypatch.delenv(FLAG, raising=False)
    else:
        monkeypatch.setenv(FLAG, raw)
    monkeypatch.setenv(RETIRED, "sdm" if shape == "legacy" else "legacy")  # never read for the shape
    assert measurements.shape_in_force() == shape


@pytest.mark.parametrize("flag,retired", [
    ("false", None), ("true", None), ("false", ""), ("false", "legacy"), ("true", "sdm")])
def test_a_retired_shape_variable_that_is_absent_or_agrees_is_accepted(monkeypatch, flag, retired):
    monkeypatch.setenv(FLAG, flag)
    if retired is None:
        monkeypatch.delenv(RETIRED, raising=False)
    else:
        monkeypatch.setenv(RETIRED, retired)
    measurements.check_retired_shape_env()


@pytest.mark.parametrize("flag,retired", [
    ("false", "sdm"), ("true", "legacy"), ("true", "SDM"), ("false", "other")])
def test_a_retired_shape_variable_that_contradicts_the_flag_is_refused(monkeypatch, flag, retired):
    monkeypatch.setenv(FLAG, flag)
    monkeypatch.setenv(RETIRED, retired)
    with pytest.raises(RuntimeError, match=RETIRED):
        measurements.check_retired_shape_env()


def test_the_service_checks_the_retired_variable_at_startup():
    source = (SERVICE / "entity_management_api.py").read_text()
    assert "check_retired_shape_env()" in source


@pytest.mark.parametrize("flag,shape", [("false", "legacy"), ("true", "sdm")])
def test_the_gateway_projection_builds_its_mappings_in_the_shape_in_force(monkeypatch, flag, shape):
    monkeypatch.setenv(FLAG, flag)
    monkeypatch.setenv(RETIRED, "sdm" if shape == "legacy" else "legacy")
    seen = []

    class Stop(Exception):
        pass

    def fake_build(tenant, external_id, s):
        seen.append(s)
        raise Stop

    monkeypatch.setattr(gateways, "build_iota_attributes", fake_build)
    ext = "gw-0123456789ab"
    with pytest.raises(Stop):
        gateways._sync_agent_device(TENANT, "key", ext, gateways.gateway_urn(TENANT, ext))
    assert seen == [shape]


def test_only_the_measurements_module_reads_a_shape_from_the_environment():
    readers = sorted(
        str(p.relative_to(SERVICE)) for p in SERVICE.rglob("*.py")
        if "tests" not in p.parts and (FLAG in p.read_text() or RETIRED in p.read_text()))
    assert readers == ["blueprints/measurements.py"], readers
