"""FIWARE IoT Agent (JSON) provisioning helper shared by services.

One service group per tenant: its apikey is the first segment of every MQTT
topic of the tenant (/<apikey>/<device_id>/attrs). Callers pass the IoT Agent
URL and the already-built FIWARE headers, so this module holds no
configuration and no auth dependency.
"""

import logging
import os
import secrets
from typing import Optional

import requests

from common.context_aliases import canonical_attribute
from common.window_statistics import expand_measurements

logger = logging.getLogger(__name__)


# Entity types the agent may be given. The main type is the device itself; the multi-entity
# types are the other entities a mapping may write (`entity_type` of an attribute). All of
# them must also be in config/entity-types/allowed.txt (a test enforces it).
ALLOWED_ENTITY_TYPES = frozenset({"Device", "ManufacturingMachine"})
ALLOWED_MULTI_ENTITY_TYPES = frozenset({"DeviceMeasurement"})


class IotAgentError(Exception):
    """The IoT Agent answered with a non-2xx status."""

    def __init__(self, status_code: int, body: str = ""):
        self.status_code = status_code
        self.body = (body or "")[:200]
        super().__init__(f"IoT Agent error: {status_code} - {self.body}")


def _generate_tenant_apikey() -> str:
    """Generate a random API key for a tenant service group."""
    return f"nkz_iot_{secrets.token_hex(16)}"


def get_or_create_service_group(tenant: str, iota_url: str, headers: dict,
                                cbroker: Optional[str] = None) -> Optional[str]:
    """Return the tenant's service-group apikey, creating the group if absent.

    `cbroker` defaults to the ORION_URL environment variable. Returns None on
    failure (never raises).
    """
    cbroker = cbroker or os.getenv("ORION_URL", "")
    try:
        resp = requests.get(f"{iota_url}/iot/services", headers=headers, timeout=5)
        if resp.status_code == 200:
            services = resp.json().get("services", [])
            if services:
                existing_apikey = services[0].get("apikey")
                if not existing_apikey:
                    logger.error(f"Service group for tenant '{tenant}' has no apikey")
                    return None
                logger.debug(f"Service group exists for tenant '{tenant}', apikey=<redacted:{len(existing_apikey)}ch>")
                return existing_apikey

        tenant_apikey = _generate_tenant_apikey()
        service_group = {
            "services": [{
                "resource": "/iot/json",
                "apikey": tenant_apikey,
                "cbroker": cbroker,
                "entity_type": "Device",
                "attributes": [],
                "lazy": [],
                "commands": [],
                "static_attributes": [],
            }]
        }
        resp = requests.post(f"{iota_url}/iot/services", json=service_group,
                             headers=headers, timeout=5)

        if resp.status_code in [200, 201]:
            logger.info(f"Created service group for tenant '{tenant}' with apikey=<redacted:{len(tenant_apikey)}ch>")
            return tenant_apikey
        elif resp.status_code == 409:
            # Race condition: another request created it first - retrieve it
            resp2 = requests.get(f"{iota_url}/iot/services", headers=headers, timeout=5)
            if resp2.status_code == 200:
                services = resp2.json().get("services", [])
                if services:
                    return services[0].get("apikey")
            logger.warning(f"Service group 409 but cannot retrieve for tenant '{tenant}'")
            return None
        else:
            logger.error(f"Failed to create service group for tenant '{tenant}': "
                         f"{resp.status_code} - {resp.text[:200]}")
            return None
    except Exception as e:
        logger.error(f"Error in get_or_create_service_group for tenant '{tenant}': {e}")
        return None


TIME_INSTANT_ATTRIBUTE = {"object_id": "TimeInstant", "name": "TimeInstant", "type": "DateTime"}


def build_iota_attributes(measurements: list) -> list:
    """IoT Agent attribute mappings from profile `mapping.measurements[]`.

    `expression` is passed through verbatim: it is JEXL over the incoming keys
    (e.g. "r3 * 0.1"); the legacy "${@...}" forms are silently ignored by the
    agent and must not be produced here.
    """
    attributes = []
    for m in expand_measurements(measurements):
        attr = {
            "object_id": m.get("incomingKey") or m["type"],
            "name": canonical_attribute(m["sdmAttribute"]),
            "type": m.get("valueType") or ("Number" if m.get("unit") else "Text"),
        }
        if m.get("expression"):
            attr["expression"] = m["expression"]
        attributes.append(attr)
    # The agent runs with explicit attributes, so an undeclared TimeInstant key is
    # dropped and observedAt becomes the arrival time. Declared, the device's own
    # timestamp is kept as observedAt (buffered readings keep their real time).
    if not any(a["object_id"] == TIME_INSTANT_ATTRIBUTE["object_id"] for a in attributes):
        attributes.append(dict(TIME_INSTANT_ATTRIBUTE))
    return attributes


def _check_entity_types(entity_type: Optional[str], attributes: list) -> None:
    """Raise ValueError for a type outside the whitelists, before any request is made."""
    if entity_type is not None and entity_type not in ALLOWED_ENTITY_TYPES:
        raise ValueError(f"Entity type {entity_type!r} is not allowed for IoT Agent devices")
    for attr in attributes:
        multi = attr.get("entity_type")
        if multi is not None and multi not in ALLOWED_MULTI_ENTITY_TYPES:
            raise ValueError(f"Entity type {multi!r} is not allowed in IoT Agent mappings")


def device_settings(static_attributes: Optional[list] = None) -> dict:
    """What a device is created with besides its identity and mappings, in one place: a caller
    that reads a device back compares against this, never against its own copy."""
    return {"protocol": "IoTA-JSON", "transport": "MQTT", "lazy": [], "commands": [],
            "static_attributes": list(static_attributes or [])}


def provision_device(iota_url: str, headers: dict, *, apikey: str, device_id: str,
                     entity_name: str, entity_type: str, attributes: list,
                     static_attributes: Optional[list] = None, timeout: float = 10) -> None:
    """Register a device in the IoT Agent. Raises IotAgentError on non-2xx (409 included).

    Raises ValueError for an entity type outside the whitelists.
    """
    _check_entity_types(entity_type, attributes)
    body = {
        "devices": [{
            "device_id": device_id,
            "entity_name": entity_name,
            "entity_type": entity_type,
            "apikey": apikey,
            "attributes": attributes,
            **device_settings(static_attributes),
        }]
    }
    resp = requests.post(f"{iota_url}/iot/devices", json=body, headers=headers, timeout=timeout)
    if not 200 <= resp.status_code < 300:
        raise IotAgentError(resp.status_code, resp.text)


def delete_device(iota_url: str, headers: dict, device_id: str, timeout: float = 10,
                  apikey: Optional[str] = None) -> bool:
    """Delete a device. True when it is gone (204 or 404).

    With `apikey`, only the device under that key: the agent may hold the same id twice in one
    service under two keys, and a bare DELETE removes either of them.
    """
    by_key = {"params": {"apikey": apikey}} if apikey else {}  # without it, the call as it always was
    resp = requests.delete(f"{iota_url}/iot/devices/{device_id}", headers=headers, timeout=timeout,
                           **by_key)
    return resp.status_code in (204, 404)


def update_device_attributes(iota_url: str, headers: dict, device_id: str,
                             attributes: list) -> None:
    """Replace a device's attribute mappings.

    Succeeds only on 204: for a device whose entity is missing the agent answers 200 with an
    error body and applies nothing. Raises IotAgentError otherwise, ValueError for an
    attribute entity type outside the whitelist (checked before the request).
    """
    _check_entity_types(None, attributes)
    resp = requests.put(f"{iota_url}/iot/devices/{device_id}",
                        json={"attributes": attributes}, headers=headers, timeout=10)
    if resp.status_code != 204:
        raise IotAgentError(resp.status_code, resp.text)


def get_device(iota_url: str, headers: dict, device_id: str, timeout: float = 10,
               apikey: Optional[str] = None) -> dict:
    """The agent's own document of a device (`GET /iot/devices/{id}`).

    Raises IotAgentError on any status other than 200 or a body that is not a JSON object.
    """
    by_key = {"params": {"apikey": apikey}} if apikey else {}  # that key's device only (see delete_device)
    resp = requests.get(f"{iota_url}/iot/devices/{device_id}", headers=headers, timeout=timeout,
                        **by_key)
    if resp.status_code != 200:
        raise IotAgentError(resp.status_code, resp.text)
    try:
        doc = resp.json()
    except ValueError:
        doc = None
    if not isinstance(doc, dict):
        raise IotAgentError(resp.status_code, "device document is not a JSON object")
    return doc
