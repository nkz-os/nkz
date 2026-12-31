"""Pairing redemption bounded in time, on the fake database (runs in CI).

The real lock waits and clock are in test_link_pairing_pg.py, which needs a PostgreSQL server.
Here a busy logger row is injected as PostgreSQL's `LockNotAvailable` (what `lock_timeout` raises)
and the clock of `link_store` is moved by hand.

Row locks of the logger during one issue-password redemption, in order: 1 consume (step 2),
2 rotation (step 3), 3 store (step 4), 4 give back.
"""
import re
import time
from unittest.mock import patch

# The fakes stub `common` (auth included) and must be imported before the service modules.
from tests.test_link_pairing import AUTH, DL, USER, app_client, linked, new_code, pair, seeded

import dataloggers  # noqa: E402
import link_store  # noqa: E402

BUSY = {"error": "pairing_busy", "step": "lock"}


def _codes(st):
    return list(st.pairing_codes.values())


def _redeem_with_busy_rows(monkeypatch, busy):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        code = new_code(c)["code"]
        st.row_locks = 0
        st.fail["row_lock_at"] = set(busy)
        r = pair(c, code)
        st.fail.pop("row_lock_at")
        again = pair(c, code)
    return st, r, again


def test_negative_control_no_busy_row_completes(monkeypatch):
    st, r, _ = _redeem_with_busy_rows(monkeypatch, ())
    assert r.status_code == 200, r.get_json()
    assert st.row_locks == 3  # consume, rotation, store; the second try stops at the used code


def test_every_row_lock_of_a_redemption_has_a_lock_timeout(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        code = new_code(c)["code"]
        start = len(st.log)
        assert pair(c, code).status_code == 200
    _assert_every_lock_has_its_own_bound(list(st.log)[start:], row_locks=3)


def _assert_every_lock_has_its_own_bound(entries, row_locks):
    """Each lock (row or advisory) is taken in a transaction that set a transaction-local
    lock_timeout before it, in milliseconds and never longer than the whole deadline."""
    locks = [i for i, e in enumerate(entries)
             if e[:2] in (("sql", "FOR UPDATE"), ("sql", "FOR NO KEY UPDATE")) or e[:2] == ("sql", "lock")]
    assert len([i for i in locks if entries[i][1] != "lock"]) == row_locks
    assert any(entries[i][1] == "lock" for i in locks), "the rotation's advisory lock was not taken"
    assert not [e for e in entries if e[:2] == ("sql", "lock_timeout_session")], "lock_timeout leaks"
    for e in entries:
        if e[:2] == ("sql", "lock_timeout"):
            assert re.fullmatch(r"[1-9][0-9]*ms", e[2]), e
            assert int(e[2][:-2]) <= link_store.PAIR_DEADLINE_S * 1000, e
    bounded = False  # a lock_timeout is set in the current transaction
    for i, e in enumerate(entries):
        if e[:2] == ("sql", "lock_timeout"):
            bounded = True
        elif e in (("sql", "commit"), ("sql", "rollback"), ("sql", "lock_not_available")):
            bounded = False
        elif i in locks:
            assert bounded, f"lock {e} at {i} in a transaction without a lock_timeout"


def test_giving_the_code_back_has_its_own_lock_timeout(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        code = new_code(c)["code"]
        start = len(st.log)
        st.row_locks = 0
        st.fail["row_lock_at"] = {3}  # the store; the give back is row lock 4
        assert pair(c, code).status_code == 503
    _assert_every_lock_has_its_own_bound(list(st.log)[start:], row_locks=4)


def test_a_busy_row_before_consuming_answers_busy_and_the_code_stays_unused(monkeypatch):
    st, r, again = _redeem_with_busy_rows(monkeypatch, {1})
    assert (r.status_code, r.get_json()) == (503, BUSY)
    assert again.status_code == 200, again.get_json()


def test_a_busy_row_at_the_rotation_answers_busy_and_gives_the_code_back(monkeypatch):
    st, r, again = _redeem_with_busy_rows(monkeypatch, {2})
    assert (r.status_code, r.get_json()) == (503, BUSY)
    assert again.status_code == 200, again.get_json()


def test_a_busy_row_at_the_last_step_answers_busy_and_gives_the_code_back(monkeypatch):
    st, r, again = _redeem_with_busy_rows(monkeypatch, {3})
    assert (r.status_code, r.get_json()) == (503, BUSY)
    assert again.status_code == 200, again.get_json()


def test_busy_is_never_said_when_the_code_could_not_be_given_back(monkeypatch):
    st, r, again = _redeem_with_busy_rows(monkeypatch, {3, 4})
    assert (r.status_code, r.get_json()) == (401, {"error": "pairing_failed"})
    assert all(row["used_at"] is not None for row in _codes(st))
    assert again.get_json() == {"error": "pairing_failed"}


class _Clock:
    """`link_store`'s clock, moved forward by hand."""

    def __init__(self):
        self.offset = 0.0

    def __call__(self):
        return time.monotonic() + self.offset


def test_too_little_time_left_before_consuming_answers_busy(monkeypatch):
    st = seeded()
    clock = _Clock()
    real_apikey = dataloggers.get_apikey

    def slow_apikey(tenant):
        clock.offset += link_store.PAIR_DEADLINE_S - link_store.CONSUME_NEEDS_S + 0.5
        return real_apikey(tenant)

    with linked(st, monkeypatch), patch.object(link_store, "_clock", clock), \
            patch.object(dataloggers, "get_apikey", slow_apikey):
        c = app_client()
        code = new_code(c)["code"]
        r = pair(c, code)
    assert (r.status_code, r.get_json()) == (503, {"error": "pairing_busy", "step": "deadline"})
    assert all(row["used_at"] is None for row in _codes(st))
    assert not [e for e in st.log if e[0] == "dynsec"]


def test_too_little_time_left_before_rotating_gives_the_code_back(monkeypatch):
    st = seeded()
    clock = _Clock()
    real_consume = link_store._consume

    def slow_consume(*args, **kwargs):
        out = real_consume(*args, **kwargs)
        clock.offset += link_store.PAIR_DEADLINE_S  # the consume waited out the whole budget
        return out

    with linked(st, monkeypatch), patch.object(link_store, "_clock", clock), \
            patch.object(link_store, "_consume", slow_consume):
        c = app_client()
        code = new_code(c)["code"]
        dynsec_before = len([e for e in st.log if e[0] == "dynsec"])
        r = pair(c, code)
    assert (r.status_code, r.get_json()) == (503, {"error": "pairing_busy", "step": "deadline"})
    assert all(row["used_at"] is None for row in _codes(st))          # given back
    assert len([e for e in st.log if e[0] == "dynsec"]) == dynsec_before  # never rotated


# -- what the rotation of the redemption must not do, and when the next code forces a new password --

def _paired_then(st, monkeypatch, rotate_from_screen):
    with linked(st, monkeypatch):
        c = app_client()
        assert pair(c, new_code(c)["code"]).status_code == 200
        if rotate_from_screen:
            r = c.post(f"/api/sensors/dataloggers/{DL}/rotate", headers=AUTH)
            assert r.status_code == 200, r.get_json()
        return new_code(c, {"issueMqttPassword": False})


def test_negative_control_without_a_later_rotation_the_installer_keeps_the_password(monkeypatch):
    assert _paired_then(seeded(), monkeypatch, rotate_from_screen=False)["issueMqttPassword"] is False


def test_a_rotation_after_the_last_pairing_forces_a_new_password_on_the_next_code(monkeypatch):
    assert _paired_then(seeded(), monkeypatch, rotate_from_screen=True)["issueMqttPassword"] is True


def test_a_broker_that_lost_the_account_is_not_rebuilt_inside_the_redemption(monkeypatch):
    st = seeded()
    with linked(st, monkeypatch):
        c = app_client()
        code = new_code(c)["code"]
        st.missing_clients.add(USER)
        r = pair(c, code)
    assert r.status_code == 502, r.get_json()
    assert r.get_json().get("step") == "mqtt_account"
    assert not [e for e in st.log if e[:2] == ("dynsec", "create_account")]
    assert all(row["used_at"] is None for row in _codes(st))  # given back


def test_busy_is_never_said_when_the_rotation_was_busy_and_the_code_could_not_be_given_back(monkeypatch):
    st, r, again = _redeem_with_busy_rows(monkeypatch, {2, 3})  # rotation busy, then the give back
    assert (r.status_code, r.get_json()) == (401, {"error": "pairing_failed"})
    assert all(row["used_at"] is not None for row in _codes(st))
    assert again.get_json() == {"error": "pairing_failed"}


def test_busy_is_never_said_when_time_ran_out_and_the_code_could_not_be_given_back(monkeypatch):
    st = seeded()
    clock = _Clock()
    real_consume = link_store._consume

    def slow_consume(*args, **kwargs):
        out = real_consume(*args, **kwargs)
        clock.offset += link_store.PAIR_DEADLINE_S
        st.row_locks = 0
        st.fail["row_lock_at"] = {1}  # the give back
        return out

    with linked(st, monkeypatch), patch.object(link_store, "_clock", clock), \
            patch.object(link_store, "_consume", slow_consume):
        c = app_client()
        code = new_code(c)["code"]
        r = pair(c, code)
    assert (r.status_code, r.get_json()) == (401, {"error": "pairing_failed"})
    assert all(row["used_at"] is not None for row in _codes(st))


def test_a_busy_row_held_by_another_redemption_of_the_same_code_is_not_busy(monkeypatch):
    """Two redemptions of one code: the other one consumed it and holds the row; this one's wait
    ends. «Retry with the same code» would be false."""
    import psycopg2.errors
    st = seeded()

    def consumed_by_the_other(*args, **kwargs):
        for row in st.pairing_codes.values():
            row["used_at"] = row["expires_at"]
        raise psycopg2.errors.LockNotAvailable("lock timeout")

    with linked(st, monkeypatch), patch.object(link_store, "_consume", consumed_by_the_other):
        c = app_client()
        code = new_code(c)["code"]
        r = pair(c, code)
    assert (r.status_code, r.get_json()) == (401, {"error": "pairing_failed"})


def test_negative_control_a_busy_row_with_the_code_unused_is_busy(monkeypatch):
    import psycopg2.errors
    st = seeded()

    def busy(*args, **kwargs):
        raise psycopg2.errors.LockNotAvailable("lock timeout")

    with linked(st, monkeypatch), patch.object(link_store, "_consume", busy):
        c = app_client()
        r = pair(c, new_code(c)["code"])
    assert (r.status_code, r.get_json()) == (503, BUSY)


def _slow_first_step(clock, seconds):
    real_apikey = dataloggers.get_apikey

    def slow_apikey(tenant):
        clock.offset += seconds
        return real_apikey(tenant)

    return slow_apikey


def test_a_code_that_keeps_the_password_needs_only_the_time_of_its_own_steps(monkeypatch):
    """No rotation: a first step too slow for a rotation still leaves time to consume and store."""
    st = seeded()
    clock = _Clock()
    slow = link_store.PAIR_DEADLINE_S - link_store.CONSUME_NEEDS_S + 2.0
    with linked(st, monkeypatch), patch.object(link_store, "_clock", clock), \
            patch.object(dataloggers, "get_apikey", _slow_first_step(clock, slow)):
        c = app_client()
        r = pair(c, new_code(c, {"issueMqttPassword": False})["code"], username=USER)
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["mqtt"]["password"] is None


def test_a_code_that_keeps_the_password_still_stops_when_even_its_own_steps_do_not_fit(monkeypatch):
    st = seeded()
    clock = _Clock()
    slow = link_store.PAIR_DEADLINE_S - link_store.KEEP_NEEDS_S + 0.5
    with linked(st, monkeypatch), patch.object(link_store, "_clock", clock), \
            patch.object(dataloggers, "get_apikey", _slow_first_step(clock, slow)):
        c = app_client()
        r = pair(c, new_code(c, {"issueMqttPassword": False})["code"], username=USER)
    assert (r.status_code, r.get_json()) == (503, {"error": "pairing_busy", "step": "deadline"})
    assert all(row["used_at"] is None for row in _codes(st))


def test_out_of_time_before_using_a_code_another_redemption_used_is_a_spent_code(monkeypatch):
    st = seeded()
    clock = _Clock()
    real_apikey = dataloggers.get_apikey

    def slow_and_beaten(tenant):
        clock.offset += link_store.PAIR_DEADLINE_S  # meanwhile the other redemption used the code
        for row in st.pairing_codes.values():
            row["used_at"] = row["expires_at"]
        return real_apikey(tenant)

    with linked(st, monkeypatch), patch.object(link_store, "_clock", clock), \
            patch.object(dataloggers, "get_apikey", slow_and_beaten):
        c = app_client()
        r = pair(c, new_code(c)["code"])
    assert (r.status_code, r.get_json()) == (401, {"error": "pairing_failed"})


def test_a_busy_row_when_the_code_expired_meanwhile_is_a_spent_code(monkeypatch):
    import psycopg2.errors
    from datetime import datetime, timedelta, timezone
    st = seeded()

    def expired_while_waiting(*args, **kwargs):
        for row in st.pairing_codes.values():
            row["expires_at"] = datetime.now(timezone.utc) - timedelta(minutes=5)
        raise psycopg2.errors.LockNotAvailable("lock timeout")

    with linked(st, monkeypatch), patch.object(link_store, "_consume", expired_while_waiting):
        c = app_client()
        r = pair(c, new_code(c)["code"])
    assert (r.status_code, r.get_json()) == (401, {"error": "pairing_failed"})


def test_the_last_step_waits_no_longer_than_half_the_time_left(monkeypatch):
    st = seeded()
    clock = _Clock()
    real_rotate = dataloggers.rotate_datalogger
    left_after_rotation = 6.0

    def slow_rotate(*args, **kwargs):
        out = real_rotate(*args, **kwargs)
        clock.offset = link_store.PAIR_DEADLINE_S - left_after_rotation - (time.monotonic() - started[0])
        return out

    started = []
    real_clock_start = link_store._clock

    def clock_with_start():
        if not started:
            started.append(real_clock_start())
        return clock()

    with linked(st, monkeypatch), patch.object(link_store, "_clock", clock_with_start), \
            patch.object(dataloggers, "rotate_datalogger", slow_rotate):
        c = app_client()
        code = new_code(c)["code"]
        start = len(st.log)
        assert pair(c, code).status_code == 200
    entries = list(st.log)[start:]
    rotation_set = [i for i, e in enumerate(entries) if e[:2] == ("dynsec", "set_password")][0]
    step4 = [e for e in entries[rotation_set:] if e[:2] == ("sql", "lock_timeout")]
    assert step4, "the last step set no lock_timeout"
    assert int(step4[0][2][:-2]) <= (left_after_rotation / 2 + 0.2) * 1000, step4[0]
