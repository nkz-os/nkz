"""process_entities(late=True): a reading from the late queue (its week was compressed when it came).

It already passed the throttle/delta filter when it was processed live, so that filter is not applied
again (against the live last values it would drop the reading); it writes no reliabilityStatus to
Orion from an old reading (its quality_flag is still stored); it leaves the delta-filter last values
and the replay state of the live readings as they are; its dedup key is still marked, so it is never
written twice.
"""

import asyncio

from telemetry_worker import notification_handler as nh
from telemetry_worker.config import Settings
from test_device_measurement_notification import FakeProfileService
from test_process_entities import DM_ID, TENANT, RecordingProfileService, Sink, _dedup, _dm, _sensor


class DroppingProfileService(RecordingProfileService):
    """Throttle/delta say no to everything (a live reading was just saved)."""

    def should_persist(self, profile, device_id, measurements):
        return False


class HealthChecker:
    """Every value is out of bounds; records the reliabilityStatus writes to Orion."""

    def __init__(self):
        self.status_writes = []

    async def get_health_config(self, target, tenant_id):
        return {"temperature": {"max": 0}}

    def evaluate_measurement(self, var, val, config, context=None, aliases=False):
        return "out_of_bounds"

    async def update_reliability_status(self, target, tenant_id, status):
        self.status_writes.append((target, status))
        return True


def _wire(sink, profiles, dedup=None, health=None):
    nh.init_handler(
        settings=Settings(postgres_url="postgresql://test:test@localhost/test"),
        profile_service=profiles,
        event_sink=sink,
        dedup=dedup,
        health_checker=health,
    )


def teardown_function(_fn):
    nh.init_handler(
        settings=Settings(postgres_url="postgresql://test:test@localhost/test"),
        profile_service=FakeProfileService(), event_sink=None,
    )


def _process(entity, late):
    asyncio.run(nh.process_entities([entity], TENANT, late=late))


def test_a_late_reading_is_stored_where_the_throttle_or_delta_would_drop_a_live_one():
    sink = Sink()
    _wire(sink, DroppingProfileService())
    _process(_dm(at="2026-10-02T10:00:00Z"), late=False)
    assert sink.inserted == []  # the live path drops it: the filter is in force
    _process(_dm(at="2026-10-02T10:00:00Z"), late=True)
    assert [e.observed_at.isoformat() for e in sink.inserted] == ["2026-10-02T10:00:00+00:00"]


def test_a_late_reading_leaves_the_live_delta_and_replay_state_and_marks_its_dedup_key():
    sink, profiles, dedup = Sink(), RecordingProfileService(), _dedup()
    _wire(sink, profiles, dedup)
    _process(_dm(value=21.5, at="2026-12-30T10:00:00Z"), late=False)  # the live reading, written first
    live_state = (list(profiles.updates), dict(dedup._redis.store))
    _process(_dm(value=12.0, at="2026-10-02T10:00:00Z"), late=True)
    assert len(sink.inserted) == 2
    assert profiles.updates == live_state[0]  # last values: still the live reading's
    new_keys = {k: v for k, v in dedup._redis.store.items() if k not in live_state[1]}
    changed = {k for k, v in live_state[1].items() if dedup._redis.store.get(k) != v}
    assert changed == set()  # the replay record (and every live key) is untouched
    assert len(new_keys) == 1  # only the late reading's dedup key
    assert asyncio.run(dedup.is_replay(TENANT, DM_ID, *nh._replay_fingerprint(_dm(value=21.5, at="2026-12-30T10:00:00Z"))))


def test_a_late_reading_written_once_is_never_written_again():
    sink = Sink()
    _wire(sink, RecordingProfileService(), _dedup())
    _process(_dm(at="2026-10-02T10:00:00Z"), late=True)
    _process(_dm(at="2026-10-02T10:00:00Z"), late=True)
    assert len(sink.inserted) == 1


def test_a_late_reading_writes_no_reliability_status_but_keeps_its_quality_flag():
    sink, health = Sink(), HealthChecker()
    _wire(sink, RecordingProfileService(), health=health)
    _process(_sensor("s1", at="2026-12-30T10:00:00Z"), late=False)
    assert health.status_writes == [("urn:ngsi-ld:AgriSensor:acme:s1", "error")]  # the live path writes it
    _process(_sensor("s1", at="2026-10-02T10:00:00Z"), late=True)
    assert health.status_writes == [("urn:ngsi-ld:AgriSensor:acme:s1", "error")]  # nothing more
    assert [e.quality_flag for e in sink.inserted] == ["out_of_bounds", "out_of_bounds"]
