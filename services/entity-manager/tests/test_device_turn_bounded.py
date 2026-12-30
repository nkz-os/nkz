"""A device's turn is waited for a bounded time, and the profile read inside it is bounded too.

Without a bound, one handler that hangs holds every later notification of its device, each one on a
gunicorn thread (2 workers x 2 threads): the whole API stops. With it, a reading that waited too long
is written without its turn, counted (metric) and logged.
"""

import logging
import threading
import time
from unittest.mock import patch

from prometheus_client import REGISTRY

import blueprints.notifications as notif
from entity_turn import EntityTurns
from tests.test_device_reading_order import WAIT, _reading, _start

TIMEOUTS = 'entity_manager_device_turn_timeouts_total'


def _timeouts():
    return REGISTRY.get_sample_value(TIMEOUTS) or 0.0


def test_a_wait_past_its_bound_runs_without_the_turn_and_says_so():
    turns, release = EntityTurns(), threading.Event()
    held, result = threading.Event(), {}

    def holder():
        with turns.hold('k', timeout=None) as in_turn:
            result['holder'] = in_turn
            held.set()
            release.wait(WAIT)

    thread = threading.Thread(target=holder, daemon=True)
    thread.start()
    assert held.wait(WAIT)
    started = time.monotonic()
    with turns.hold('k', timeout=0.2) as in_turn:
        result['late'] = in_turn
        waited = time.monotonic() - started
    release.set()
    thread.join(WAIT)
    assert result == {'holder': True, 'late': False}
    assert 0.15 <= waited < 1.5  # its own bound, not some other wait
    assert len(turns) == 0


def test_a_wait_that_gave_up_does_not_hold_back_those_behind_it():
    """The waiter that gave up leaves the queue at once: a later one waits only for the holder."""
    turns, release = EntityTurns(), threading.Event()
    held, order = threading.Event(), []

    def holder():
        with turns.hold('k'):
            held.set()
            release.wait(WAIT)
            order.append('holder')

    def patient():
        with turns.hold('k', timeout=WAIT) as in_turn:
            order.append(('patient', in_turn))

    threading.Thread(target=holder, daemon=True).start()
    assert held.wait(WAIT)
    with turns.hold('k', timeout=0.1) as in_turn:  # gives up, runs without the turn
        assert in_turn is False
        late_patient = threading.Thread(target=patient, daemon=True)
        late_patient.start()
        deadline = time.monotonic() + WAIT
        while turns.waiting('k') < 1:
            assert time.monotonic() < deadline
            time.sleep(0.001)
        assert turns.waiting('k') == 1  # the patient one; the one that gave up is not in the queue
        release.set()  # the holder ends while the one that gave up still runs
        late_patient.join(WAIT)
    assert order == ['holder', ('patient', True)]
    assert len(turns) == 0


def test_a_turn_taken_in_time_is_a_normal_turn():
    turns = EntityTurns()
    with turns.hold('k', timeout=1) as in_turn:
        assert in_turn is True
    assert len(turns) == 0


def test_a_notification_held_back_past_the_bound_is_written_without_its_turn_and_counted(caplog):
    written, first_started, release = [], threading.Event(), threading.Event()

    def write(_tenant, entity):
        if entity['value'] == 1:
            first_started.set()
            release.wait(WAIT)  # a handler that hangs
        written.append(entity['value'])
        return True

    before = _timeouts()
    with patch.object(notif, '_handle_device_measurement_notification', write), \
            patch.object(notif, 'DEVICE_TURN_WAIT_SECONDS', 0.2), caplog.at_level(logging.WARNING):
        first = _start(_reading('d9', 1))
        assert first_started.wait(WAIT)
        second = _start(_reading('d9', 2))
        second.join(WAIT)
        written_while_held = list(written)
        release.set()
        first.join(WAIT)
    assert written_while_held == [2]
    assert _timeouts() == before + 1
    [msg] = [r.getMessage() for r in caplog.records if 'device_turn_wait_timeout' in r.getMessage()]
    assert 'tenant=acme' in msg and 'urn:ngsi-ld:Device:acme:d9' in msg


def test_the_device_turn_timeout_series_exists_at_zero_from_the_start():
    assert REGISTRY.get_sample_value(TIMEOUTS) is not None


class _Cursor:
    def __init__(self, log):
        self.log = log

    def execute(self, sql, params=None):
        self.log.append(sql)

    def fetchone(self):
        return None

    def close(self):
        pass


class _Conn:
    def __init__(self, log):
        self.log = log

    def cursor(self, cursor_factory=None):
        return _Cursor(self.log)

    def close(self):
        pass


def test_the_profile_read_has_a_connect_timeout_and_a_statement_timeout_before_any_query():
    calls, log = [], []

    def connect(dsn, **kwargs):
        calls.append(kwargs)
        return _Conn(log)

    with patch.object(notif, 'POSTGRES_URL', 'postgresql://x@localhost/x'), \
            patch.object(notif.psycopg2, 'connect', connect):
        notif._read_dm_writer_and_profile('acme', 'urn:ngsi-ld:Device:acme:d1', 'code-1')
    assert calls == [{'connect_timeout': notif.PROFILE_READ_CONNECT_TIMEOUT_SECONDS}]
    assert log[0] == f"SET statement_timeout = '{notif.PROFILE_READ_STATEMENT_TIMEOUT_MS}ms'"
    assert any('FROM sensor_profiles' in sql for sql in log[1:])


def test_the_bounds_fit_inside_the_turn_bound():
    """The holder's bounded steps (connect, two profile queries, one broker batch POST) end before
    a waiter gives up on its turn: the bound only fires when a holder hangs."""
    import inspect

    from nkz_platform_sdk import SyncOrionClient

    broker = inspect.signature(SyncOrionClient).parameters['timeout'].default
    assert (notif.PROFILE_READ_CONNECT_TIMEOUT_SECONDS
            + 2 * notif.PROFILE_READ_STATEMENT_TIMEOUT_MS / 1000 + broker) < notif.DEVICE_TURN_WAIT_SECONDS
