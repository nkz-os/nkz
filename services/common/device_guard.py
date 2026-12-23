"""Which entity ids belong to a sensor registered through the sensors API.

Pure rule for the gateway's registered-device guard; no Flask import. The shape is the
one the registration route writes, `urn:ngsi-ld:Device:<tenant>:<externalId>`, the same
rule the host applies before sending a delete to the sensors API.
"""

from __future__ import annotations

import re

from ngsi_read_guard import percent_decoded
from tenant_utils import TENANT_ID_PATTERN

# The externalId rule of sensor registration (entity-manager `device_urn.EXTERNAL_ID_RE`, which
# the registration route checks). That code lives in another image, so the rule is repeated
# here and services/tests/test_registered_device_id_rule.py fails the build if the two differ.
EXTERNAL_ID_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


def is_registered_device_id(entity_id: str) -> bool:
    """True for a registered sensor's Device id, and for an id that does not decode."""
    decoded = percent_decoded(entity_id)
    if decoded is None:
        return True
    parts = decoded.split(":")
    return (
        len(parts) == 5
        and parts[:3] == ["urn", "ngsi-ld", "Device"]
        and bool(TENANT_ID_PATTERN.fullmatch(parts[3]))
        and bool(EXTERNAL_ID_PATTERN.fullmatch(parts[4]))
    )
