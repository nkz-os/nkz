"""Which entity ids belong to a sensor or machine registered through the sensors API.

Pure rule for the gateway's registered-device guard; no Flask import. The shape is the
one the registration route writes, `urn:ngsi-ld:<Device|ManufacturingMachine>:<tenant>:<externalId>`,
always with the caller's tenant: the same rule the host applies before sending a delete to
the sensors API, where entity-manager decides who may remove it.
"""

from __future__ import annotations

import re
from typing import Optional

from ngsi_read_guard import percent_decoded
from tenant_utils import TENANT_ID_PATTERN

# The externalId rule of sensor registration (entity-manager `device_urn.EXTERNAL_ID_RE`, which
# the registration route checks). That code lives in another image, so the rule is repeated
# here and services/tests/test_registered_device_id_rule.py fails the build if the two differ.
EXTERNAL_ID_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")

# The entity types registration writes (entity-manager `device_urn.DEVICE_TYPES`; the same build
# check compares them).
REGISTERED_TYPES = ("Device", "ManufacturingMachine")


def is_registered_device_id(entity_id: str, tenant: Optional[str] = None) -> bool:
    """True for a registered sensor's or machine's id, and for an id that does not decode.

    With `tenant` (the caller's, in the form the broker receives) only an id of that tenant
    counts: registration never writes another one, and the fleet wizard's `<Type>:current:<ms>`
    ids must stay removable. Without it the shape alone decides.
    """
    decoded = percent_decoded(entity_id)
    if decoded is None:
        return True
    parts = decoded.split(":")
    return (
        len(parts) == 5
        and parts[:2] == ["urn", "ngsi-ld"]
        and parts[2] in REGISTERED_TYPES
        and bool(TENANT_ID_PATTERN.fullmatch(parts[3]))
        and bool(EXTERNAL_ID_PATTERN.fullmatch(parts[4]))
        and (tenant is None or parts[3] == tenant)
    )
