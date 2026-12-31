"""Pairing redemption bounded in time, on the fake database (runs in CI).

The real lock waits and clock are in test_link_pairing_pg.py, which needs a PostgreSQL server.
Here a busy logger row is injected as PostgreSQL's `LockNotAvailable` (what `lock_timeout` raises)
and the clock of `link_store` is moved by hand.

Row locks of the logger during one issue-password redemption, in order: 1 consume (step 2),
2 rotation (step 3), 3 store (step 4), 4 give back.
"""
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
    entries = list(st.log)[start:]
    row_locks = [e for e in entries if e[:2] in (("sql", "FOR UPDATE"), ("sql", "FOR NO KEY UPDATE"))]
    timeouts = [e for e in entries if e[:2] == ("sql", "lock_timeout")]
    assert len(row_locks) == 3
    assert len(timeouts) >= len(row_locks)
    # each row lock follows a lock_timeout set after the previous row lock
    last_timeout = last_lock = -1
    for i, e in enumerate(entries):
        if e[:2] == ("sql", "lock_timeout"):
            last_timeout = i
        elif e in row_locks:
            assert last_timeout > last_lock, f"row lock at {i} without its own lock_timeout"
            last_lock = i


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
