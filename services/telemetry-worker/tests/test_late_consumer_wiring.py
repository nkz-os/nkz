"""The late-queue consumer is off unless switched on, and is built from the settings."""

from telemetry_worker import late_consumer as lc
from telemetry_worker.config import Settings


def _settings(**kw):
    return Settings(postgres_url="postgresql://test:test@localhost/test", **kw)


def test_the_late_queue_consumer_is_off_by_default():
    from app import late_consumer_from_settings

    s = _settings()
    assert s.late_queue_enabled is False
    assert late_consumer_from_settings(s, sink_pool=object(), live_inbox=object(),
                                       lock_pool=object(), maintenance_pool=object()) is None


def test_switched_on_it_reads_the_late_queue_with_the_backup_blackouts_and_both_gates():
    from app import late_consumer_from_settings

    s = _settings(late_queue_enabled=True, late_queue_blackouts_utc="04:45-05:15,10:45-11:15", late_queue_min_cpu_idle=55)
    live = object()
    c = late_consumer_from_settings(s, sink_pool=object(), live_inbox=live, lock_pool=object(), maintenance_pool=object())
    assert isinstance(c, lc.LateQueueConsumer)
    assert c._queue == "telemetry_late"
    assert c._blackouts == (("04:45", "05:15"), ("10:45", "11:15"))
    kinds = [type(g) for g in c._gate._gates]
    assert kinds == [lc.LiveQueueGate, lc.CpuIdleGate]
    assert c._gate._gates[0]._live is live and c._gate._gates[1]._min_idle == 55


def test_the_default_blackouts_are_the_three_backup_windows():
    assert lc.parse_blackouts(_settings().late_queue_blackouts_utc) == lc.DEFAULT_BLACKOUTS
