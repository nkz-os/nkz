"""The gateway's registered-device guard and sensor registration share one id rule.

Registration writes `urn:ngsi-ld:Device:<tenant>:<externalId>`, with the tenant normalised by
`tenant_utils` and the externalId checked by entity-manager. If the guard's rule drifts from
those, it stops covering registered sensors without any error: these tests keep them together.
"""

import importlib.util
import os

import pytest

import device_guard
import tenant_utils

_EM = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "entity-manager")


def _em_module(name):
    spec = importlib.util.spec_from_file_location(f"_em_{name}", os.path.join(_EM, f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


EXTERNAL_IDS = [
    "S1", "air-02", "a.b_c-9", "BP_Vaso_PAR_1", "gw-0a1b2c3d4e5f", "x" * 64,
    "", "x" * 65, "a b", "a:b", "a/b", "a%3Ab", "ñ", "a\n", "a+b", "a#b",
]


def test_the_tenant_rule_is_the_platform_rule():
    assert device_guard.TENANT_ID_PATTERN is tenant_utils.TENANT_ID_PATTERN


@pytest.mark.parametrize("module,attribute", [("device_urn", "EXTERNAL_ID_RE"), ("link_wire", "EXTERNAL_ID_RE")])
def test_the_external_id_rule_is_the_registration_rule(module, attribute):
    registration = getattr(_em_module(module), attribute)
    assert registration.pattern == device_guard.EXTERNAL_ID_PATTERN.pattern
    for external_id in EXTERNAL_IDS:
        assert bool(registration.fullmatch(external_id)) == bool(device_guard.EXTERNAL_ID_PATTERN.fullmatch(external_id)), external_id


@pytest.mark.parametrize("tenant", ["acme", "Demo Coop", "demo-coop", "tenant_a", "Tenant One"])
def test_every_id_registration_builds_is_guarded(tenant):
    registration = _em_module("device_urn").EXTERNAL_ID_RE
    canonical = tenant_utils.normalize_tenant_id(tenant)
    for external_id in EXTERNAL_IDS:
        if registration.fullmatch(external_id):
            assert device_guard.is_registered_device_id(f"urn:ngsi-ld:Device:{canonical}:{external_id}"), external_id
