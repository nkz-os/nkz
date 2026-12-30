"""A device's turn is waited for within one budget per notification; the profile read is bounded too.

The broker gives up on a notification after 5 s and pauses the subscription after three failures in a
row. Without a bound, one handler that hangs holds every later notification of its device past that, each
on a gunicorn thread (2 workers x 2 threads). With it, a reading that waited too long is written without its
turn, counted (metric) and logged. A profile that cannot be read is counted and logged apart from one that
does not exist.
"""

import logging
import threading
import time
from contextlib import contextmanager
from unittest.mock import patch

from prometheus_client import REGISTRY

# First: it sets the environment the notifications module reads at import (as test_device_reading_order).
from tests.test_device_reading_order import WAIT, _post, _reading, _start
import blueprints.notifications as notif  # noqa: E402
from entity_turn import EntityTurns  # noqa: E402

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
    assert 0.15 <= waited < 2.5  # its own bound (0.2 s), with room for a slow CI runner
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
            patch.object(notif, 'DEVICE_TURN_WAIT_BUDGET_SECONDS', 0.2), caplog.at_level(logging.WARNING):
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


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class _HeldTurns:
    """Every device's turn is taken by someone else: each wait runs to its bound (on a fake clock)."""

    def __init__(self, clock):
        self.clock, self.timeouts = clock, []

    @contextmanager
    def hold(self, key, timeout=None):
        self.timeouts.append(timeout)
        self.clock.now += timeout
        yield timeout is not None and timeout < 0  # never in turn


def test_the_turn_budget_is_for_the_whole_notification_not_for_each_device():
    """Three devices in one notification, all held: the first wait spends the budget, the others
    do not wait at all. One budget per request, or the waits add up past the broker's patience."""
    clock = _Clock()
    turns = _HeldTurns(clock)
    data = {'data': [_reading(f'd{n}', n)['data'][0] for n in (1, 2, 3)]}
    with patch.object(notif, '_device_turns', turns), patch.object(notif, 'monotonic', clock), \
            patch.object(notif, '_handle_device_measurement_notification', lambda tenant, entity: True):
        assert _post(data) == 200
    assert turns.timeouts == [notif.DEVICE_TURN_WAIT_BUDGET_SECONDS, 0.0, 0.0]


def test_the_turn_budget_leaves_the_broker_time_for_the_work():
    """The broker gives up on a notification after BROKER_NOTIFICATION_TIMEOUT_SECONDS (measured), and
    three failures in a row pause the subscription. The turn may take at most a fifth of that: this
    says nothing about the handler's own steps, which are bounded against hangs, not to this budget."""
    assert notif.BROKER_NOTIFICATION_TIMEOUT_SECONDS == 5
    assert 0 < notif.DEVICE_TURN_WAIT_BUDGET_SECONDS <= notif.BROKER_NOTIFICATION_TIMEOUT_SECONDS / 5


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
    assert [c['connect_timeout'] for c in calls] == [notif.PROFILE_READ_CONNECT_TIMEOUT_SECONDS]
    assert log[0] == f"SET statement_timeout = '{notif.PROFILE_READ_STATEMENT_TIMEOUT_MS}ms'"
    assert any('FROM sensor_profiles' in sql for sql in log[1:])


PROFILE_FAILURES = 'entity_manager_profile_read_failures_total'


def test_a_profile_that_cannot_be_read_is_not_taken_for_a_missing_one():
    """A timeout or any database error reading the profile raises; only a missing row is 'no profile'."""
    import psycopg2

    def down(dsn, **kwargs):
        raise psycopg2.OperationalError('timeout expired')

    with patch.object(notif, 'POSTGRES_URL', 'postgresql://x@localhost/x'), \
            patch.object(notif.psycopg2, 'connect', down):
        try:
            notif._read_dm_writer_and_profile('acme', 'urn:ngsi-ld:Device:acme:d1', 'code-1')
        except notif.ProfileReadError as exc:
            assert 'OperationalError' in str(exc) and 'timeout expired' not in str(exc)  # class, never text
        else:
            raise AssertionError('a failed read was taken for a missing profile')

    log = []
    with patch.object(notif, 'POSTGRES_URL', 'postgresql://x@localhost/x'), \
            patch.object(notif.psycopg2, 'connect', lambda dsn, **kw: _Conn(log)):
        assert notif._read_dm_writer_and_profile('acme', 'urn:ngsi-ld:Device:acme:d1', 'code-1') == ('em', None)


def test_a_reading_whose_profile_cannot_be_read_is_counted_logged_and_answered_as_handled(caplog):
    """Dropped, never silently: own metric and ERROR line, not the 'No sensor_profiles row' warning. The
    answer stays 2xx (PROFILE_READ_FAILED_STATUS): the broker does not retry a notification, and failed
    deliveries count against the subscription (see the module's note on the broker)."""
    from tests.test_device_measurement_subscription import DEVICE_ENTITY  # carries a profile code
    from tests.test_device_reading_order import _post

    def unreadable(tenant, entity_id, code):
        raise notif.ProfileReadError('QueryCanceled sqlstate=57014')

    before = REGISTRY.get_sample_value(PROFILE_FAILURES) or 0.0
    with patch.object(notif, '_read_dm_writer_and_profile', unreadable), caplog.at_level(logging.WARNING):
        status = _post({'data': [DEVICE_ENTITY]})
    assert status == notif.PROFILE_READ_FAILED_STATUS and 200 <= status < 300
    assert REGISTRY.get_sample_value(PROFILE_FAILURES) == before + 1
    [msg] = [r.getMessage() for r in caplog.records if 'profile_read_failed' in r.getMessage()]
    assert 'tenant=acme' in msg and DEVICE_ENTITY['id'] in msg and 'sqlstate=57014' in msg
    assert not any('No sensor_profiles row' in r.getMessage() for r in caplog.records)


def test_the_profile_read_connection_detects_a_dead_peer():
    calls = []

    def connect(dsn, **kwargs):
        calls.append(kwargs)
        return _Conn([])

    with patch.object(notif, 'POSTGRES_URL', 'postgresql://x@localhost/x'), \
            patch.object(notif.psycopg2, 'connect', connect):
        notif._read_dm_writer_and_profile('acme', 'urn:ngsi-ld:Device:acme:d1', 'code-1')
    [kw] = calls
    assert kw['keepalives'] == 1 and kw['tcp_user_timeout'] > 0
    assert kw['keepalives_idle'] + kw['keepalives_interval'] * kw['keepalives_count'] <= 10


def test_an_unreadable_profile_is_logged_without_the_connection_string(caplog):
    """libpq quotes pieces of a malformed connection string in its errors, password included (a raw
    '%' in it is enough): only the error class and the SQLSTATE are logged, on every notification."""
    from tests.test_device_measurement_subscription import DEVICE_ENTITY

    leaky = 'postgresql://em:fake%ZZpw@localhost/nekazari'  # not a real credential: a raw '%' breaks parsing
    with patch.object(notif, 'POSTGRES_URL', leaky), caplog.at_level(logging.DEBUG):
        status = _post({'data': [DEVICE_ENTITY]})
    assert status == notif.PROFILE_READ_FAILED_STATUS
    text = '\n'.join(r.getMessage() for r in caplog.records)
    assert 'profile_read_failed' in text and 'ProgrammingError' in text
    assert 'fake%ZZpw' not in text and 'ZZpw' not in text


WRITER_FAILURES = 'entity_manager_dm_writer_read_failures_total'


def test_a_writer_that_cannot_be_read_is_counted_and_written_as_entity_manager(caplog):
    """The writer read fails (any error, e.g. a statement timeout): the reading is written by
    entity-manager (a duplicate with the IoT Agent's is preferred to a hole), counted and logged."""
    class _Cur:
        def __init__(self):
            self.sql = []

        def execute(self, sql, params=None):
            self.sql.append(sql)
            if 'FROM iot_datalogger_devices' in sql:
                raise RuntimeError('canceling statement due to statement timeout')

        def fetchone(self):
            return {'id': 1, 'sdm_entity_type': 'DeviceMeasurement', 'mapping': {}}

        def close(self):
            pass

    cur = _Cur()

    class _C:
        def cursor(self, cursor_factory=None):
            return cur

        def close(self):
            pass

    before = REGISTRY.get_sample_value(WRITER_FAILURES) or 0.0
    with patch.object(notif, 'POSTGRES_URL', 'postgresql://x@localhost/x'), \
            patch.object(notif.psycopg2, 'connect', lambda dsn, **kw: _C()), caplog.at_level(logging.WARNING):
        writer, profile = notif._read_dm_writer_and_profile('acme', 'urn:ngsi-ld:Device:acme:d1', 'code-1')
    assert (writer, profile['id']) == ('em', 1)
    assert 'ROLLBACK TO SAVEPOINT dm_writer_read' in cur.sql
    assert REGISTRY.get_sample_value(WRITER_FAILURES) == before + 1
    [msg] = [r.getMessage() for r in caplog.records if 'dm_writer_read_failed' in r.getMessage()]
    assert 'tenant=acme' in msg and 'RuntimeError' in msg and 'statement timeout' not in msg
