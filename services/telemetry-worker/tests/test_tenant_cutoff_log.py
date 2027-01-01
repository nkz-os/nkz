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
from telemetry_worker.log_throttle import ThrottledWarnings


def _event(entity, minute):
    return TelemetryEvent(tenant_id="acme", observed_at=datetime(2026, 12, 29, 11, minute, tzinfo=timezone.utc),
                          device_id="d", entity_id=entity, entity_type="DeviceMeasurement", payload={})


def _counted():
    return event_sink.TELEMETRY_BEFORE_CUTOFF.labels(path="direct")._value.get()


class _Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def _throttle(monkeypatch, **kw):
    clock = _Clock()
    monkeypatch.setattr(event_sink, "_refusal_warnings", ThrottledWarnings(
        event_sink.logger, window_s=event_sink.REFUSAL_WINDOW_S, clock=clock, **kw))
    return clock


def _lines(caplog):
    return [r.getMessage() for r in caplog.records if "telemetry_before_cutoff" in r.getMessage()]


def test_a_burst_of_refusals_logs_one_line_per_entity_and_counts_every_reading(monkeypatch, caplog):
    clock = _throttle(monkeypatch)
    before = _counted()
    with caplog.at_level(logging.WARNING, logger=event_sink.logger.name):
        for minute in range(50):
            PostgreSQLSink._refused(_event("urn:e:1", minute), "direct")
        PostgreSQLSink._refused(_event("urn:e:2", 0), "direct")
        clock.now = event_sink.REFUSAL_WINDOW_S + 1                  # the window has passed
        PostgreSQLSink._refused(_event("urn:e:1", 51), "direct")
    lines = _lines(caplog)
    assert _counted() - before == 52
    assert len(lines) == 3
    assert "entity_id=urn:e:1" in lines[0] and "suppressed" not in lines[0]
    assert "entity_id=urn:e:2" in lines[1]
    assert "entity_id=urn:e:1" in lines[2] and "49 similar suppressed" in lines[2]


def test_the_entity_table_stays_bounded_and_reports_what_it_drops(monkeypatch, caplog):
    _throttle(monkeypatch, max_keys=3)
    with caplog.at_level(logging.WARNING, logger=event_sink.logger.name):
        for _ in range(2):
            PostgreSQLSink._refused(_event("urn:e:0", 0), "direct")          # one held back
        for i in range(1, 10):
            PostgreSQLSink._refused(_event(f"urn:e:{i}", 0), "direct")
    assert len(event_sink._refusal_warnings) <= 3
    assert any("entity_id=urn:e:0" in line and "1 similar suppressed" in line for line in _lines(caplog))
