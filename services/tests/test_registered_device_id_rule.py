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

_SERVICES = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_EM = os.path.join(_SERVICES, "entity-manager")
_HOST_DEVICE_IDS = os.path.join(_SERVICES, "..", "apps", "host", "src", "utils", "deviceIds.ts")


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


def _host_regex(name):
    """A `/.../` literal from the host's deviceIds.ts, compiled as Python (both rules are plain)."""
    import re

    source = open(_HOST_DEVICE_IDS, encoding="utf-8").read()
    found = re.search(rf"const {name} = /(.+)/;", source)
    assert found, f"{name} not found in deviceIds.ts"
    return re.compile(found.group(1))


TENANTS = ["acme", "demo-coop", "a1-b2-c3", "Acme", "demo_coop", "-acme", "acme-", "a--b", "ac me", ""]


def test_the_host_routes_to_the_sensors_api_exactly_what_the_guard_refuses():
    # The host sends a registered Device's delete to the sensors API and any other id straight
    # to the broker; an id the guard refuses but the host sends straight would fail with 403.
    external, tenant = _host_regex("EXTERNAL_ID_RE"), _host_regex("TENANT_RE")
    for external_id in EXTERNAL_IDS:
        assert bool(external.fullmatch(external_id)) == bool(device_guard.EXTERNAL_ID_PATTERN.fullmatch(external_id)), external_id
    for t in TENANTS:
        assert bool(tenant.fullmatch(t)) == bool(device_guard.TENANT_ID_PATTERN.fullmatch(t)), t


def _host_string_list(name):
    """A `['a', 'b']` constant from the host's deviceIds.ts, as a tuple of its strings."""
    import re

    source = open(_HOST_DEVICE_IDS, encoding="utf-8").read()
    found = re.search(rf"const {name}\b[^=]*= \[([^\]]*)\];", source)
    assert found, f"{name} not found in deviceIds.ts"
    return tuple(re.findall(r"'([^']*)'", found.group(1)))


def test_the_host_sends_to_the_sensors_api_the_types_registration_writes():
    # A type registration writes but the host leaves out would be deleted on the broker path,
    # leaving its IoT Agent device and ACL entry behind; one it adds would answer 404 there.
    assert _host_string_list("REGISTERED_TYPES") == _em_module("device_urn").DEVICE_TYPES


def test_the_guard_refuses_the_types_registration_writes():
    # A type registration writes but the guard leaves out could be deleted on the broker path,
    # leaving its IoT Agent device and ACL entry behind.
    assert device_guard.REGISTERED_TYPES == _em_module("device_urn").DEVICE_TYPES


@pytest.mark.parametrize("tenant", ["acme", "Demo Coop", "tenant_a"])
def test_every_machine_id_registration_builds_is_guarded_for_its_tenant(tenant):
    registration = _em_module("device_urn").EXTERNAL_ID_RE
    canonical = tenant_utils.normalize_tenant_id(tenant)
    for external_id in EXTERNAL_IDS:
        if registration.fullmatch(external_id):
            urn = f"urn:ngsi-ld:ManufacturingMachine:{canonical}:{external_id}"
            assert device_guard.is_registered_device_id(urn, canonical), external_id
