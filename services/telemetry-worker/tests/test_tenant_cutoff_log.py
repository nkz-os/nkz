"""A burst of refused readings logs one line per entity and window; the counter counts every one."""

import logging
import os
import sys
from datetime import datetime, timezone

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_SERVICES_DIR = os.path.normpath(os.path.join(_TEST_DIR, "..", ".."))
for _p in [os.path.join(_TEST_DIR, ".."), _SERVICES_DIR, os.path.join(_SERVICES_DIR, "common")]:
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

from telemetry_worker import event_sink
from telemetry_worker.event_sink import PostgreSQLSink, TelemetryEvent


def _event(entity, minute):
    return TelemetryEvent(tenant_id="acme", observed_at=datetime(2026, 12, 29, 11, minute, tzinfo=timezone.utc),
                          device_id="d", entity_id=entity, entity_type="DeviceMeasurement", payload={})


def _counted():
    return event_sink.TELEMETRY_BEFORE_CUTOFF.labels(path="direct")._value.get()


def test_a_burst_of_refusals_logs_one_line_per_entity_and_counts_every_reading(monkeypatch, caplog):
    monkeypatch.setattr(event_sink, "_refusal_log", {})
    before = _counted()
    with caplog.at_level(logging.WARNING, logger=event_sink.logger.name):
        for minute in range(50):
            PostgreSQLSink._refused(_event("urn:e:1", minute), "direct")
        PostgreSQLSink._refused(_event("urn:e:2", 0), "direct")
        monkeypatch.setattr(event_sink, "REFUSAL_LOG_SECONDS", 0.0)    # the window has passed
        PostgreSQLSink._refused(_event("urn:e:1", 51), "direct")
    lines = [r.getMessage() for r in caplog.records if "telemetry_before_cutoff" in r.getMessage()]
    assert _counted() - before == 52
    assert len(lines) == 3
    assert "entity_id=urn:e:1" in lines[0] and "refused_since_last_line=0" in lines[0]
    assert "entity_id=urn:e:2" in lines[1]
    assert "entity_id=urn:e:1" in lines[2] and "refused_since_last_line=49" in lines[2]


def test_the_entity_table_never_grows_past_its_bound(monkeypatch):
    monkeypatch.setattr(event_sink, "_refusal_log", {})
    monkeypatch.setattr(event_sink, "REFUSAL_LOG_MAX_ENTITIES", 3)
    for i in range(10):
        PostgreSQLSink._refused(_event(f"urn:e:{i}", 0), "direct")
    assert len(event_sink._refusal_log) <= 3
