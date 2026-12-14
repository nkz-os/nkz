"""Alert entities written by sensor-health-beat."""

import asyncio
import os
import sys
from unittest.mock import AsyncMock, MagicMock, patch

_SVC_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
if _SVC_DIR not in sys.path:
    sys.path.insert(0, _SVC_DIR)

from sensor_health_beat.alert_manager import AlertManager  # noqa: E402


def test_alert_is_issued_with_date_issued():
    # observedAt is a reserved NGSI-LD name; SDM Alert carries the issue time as dateIssued.
    client = MagicMock()
    client.post = AsyncMock(return_value=MagicMock(status_code=201))
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=None)
    with patch("sensor_health_beat.alert_manager.httpx.AsyncClient", return_value=client):
        aid = asyncio.run(AlertManager("http://orion", "http://ctx").create_alert(
            "tenant-a", "urn:ngsi-ld:Device:d1", "d1", "timeout", ["temperature"], "no data"))
    entity = client.post.call_args.kwargs["json"]
    assert aid == entity["id"]
    assert "observedAt" not in entity
    issued = entity["dateIssued"]
    assert issued["type"] == "Property" and issued["value"]["@type"] == "DateTime"
    assert issued["value"]["@value"].endswith("Z")
