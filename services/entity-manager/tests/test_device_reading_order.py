"""Readings of one device are written in the order they arrive, whatever the number of threads."""

import threading
import time
from unittest.mock import patch

import pytest

from tests.test_device_measurement_subscription import _app
from entity_turn import EntityTurns
import blueprints.notifications as notif

WAIT = 5


def _reading(device, value):
    return {
        'data': [{
            'id': f'urn:ngsi-ld:Device:acme:{device}',
            'type': 'Device',
            'value': value,
        }]
    }


def _post(body):
    with _app.test_client() as client:
        return client.post(
            '/api/internal/notify/measurements', json=body,
            headers={'NGSILD-Tenant': 'acme'},
        ).status_code


def _start(body):
    thread = threading.Thread(target=_post, args=(body,), daemon=True)
    thread.start()
    return thread


def test_a_newer_reading_waits_for_the_older_one_of_the_same_device():
    written, first_started, second_written = [], threading.Event(), threading.Event()

    def slow_first_write(_tenant, entity):
        if entity['value'] == 1:
            first_started.set()
            second_written.wait(0.5)  # only elapses if the second reading is held back
        written.append(entity['value'])
        if entity['value'] == 2:
            second_written.set()
        return True

    with patch.object(notif, '_handle_device_measurement_notification', slow_first_write):
        first = _start(_reading('d1', 1))
        assert first_started.wait(WAIT)
        second = _start(_reading('d1', 2))
        first.join(WAIT)
        second.join(WAIT)
    assert written == [1, 2]


def test_another_device_does_not_wait():
    first_started, other_written = threading.Event(), threading.Event()
    seen = []

    def write(_tenant, entity):
        if entity['id'].endswith(':d1'):
            first_started.set()
            seen.append(other_written.wait(WAIT))
        else:
            other_written.set()
        return True

    with patch.object(notif, '_handle_device_measurement_notification', write):
        first = _start(_reading('d1', 1))
        assert first_started.wait(WAIT)
        _start(_reading('d2', 1)).join(WAIT)
        first.join(WAIT)
    assert seen == [True]


def test_turns_are_first_come_first_served():
    turns, order, threads = EntityTurns(), [], []

    def work(number):
        with turns.hold('k'):
            order.append(number)

    with turns.hold('k'):
        for number in range(20):
            thread = threading.Thread(target=work, args=(number,), daemon=True)
            thread.start()
            threads.append(thread)
            deadline = time.monotonic() + WAIT
            while turns.waiting('k') < number + 1:
                assert time.monotonic() < deadline
                time.sleep(0.001)
    for thread in threads:
        thread.join(WAIT)
    assert order == list(range(20))


def test_a_failure_gives_the_turn_back_and_nothing_is_kept():
    turns = EntityTurns()
    with pytest.raises(ValueError):
        with turns.hold('k'):
            raise ValueError
    with turns.hold('k'):
        assert turns.waiting('k') == 0
    assert len(turns) == 0
