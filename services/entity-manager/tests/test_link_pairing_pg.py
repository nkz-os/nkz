"""Pairing-code redemption against a real PostgreSQL (throwaway server).

Skipped unless LINK_PAIRING_PG_URL is set to a SUPERUSER url of a server that may be written to.
The test creates its own database and a NON-superuser role that owns the tables of migrations 109
and 125 (applied from the repository, FORCE ROW LEVEL SECURITY), and drops both at the end.

Only the outside services are doubles: the IoT Agent apikey, the broker endpoint and the dynsec
client. The SQL, the row locks, the lock timeouts and the clock are PostgreSQL's own.

No CI job sets LINK_PAIRING_PG_URL, so these run only where a developer starts a server. The
behaviour CI must hold (busy answers, giving the code back, the deadline, the forcing rule) is also
pinned on the fake database in test_link_pairing_bounds.py.
"""
import os
import pathlib
import threading
import time
import uuid
from contextlib import contextmanager
from unittest.mock import patch

import psycopg2
import pytest
from psycopg2 import extensions

# Same import order as every other entity-manager test: the fakes stub `common` before the service
# modules load, whichever file pytest collects first.
import tests.telemetry_fakes  # noqa: E402,F401

import dataloggers  # noqa: E402
import link_auth  # noqa: E402
import link_store  # noqa: E402
from dataloggers import ApiError  # noqa: E402

ADMIN_URL = os.environ.get("LINK_PAIRING_PG_URL")
pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="LINK_PAIRING_PG_URL not set")

TENANT = "acme"
USER = "dl_aaaaaaaaaaaaaaaa"
ROLE_PASSWORD = "role-" + uuid.uuid4().hex
MIGRATIONS = pathlib.Path(__file__).resolve().parents[3] / "config" / "timescaledb" / "migrations"

PRELUDE = """
CREATE FUNCTION set_current_tenant(tenant TEXT) RETURNS VOID AS $$
BEGIN PERFORM set_config('app.current_tenant', tenant, false); END; $$ LANGUAGE plpgsql;
GRANT EXECUTE ON FUNCTION set_current_tenant(TEXT) TO {role};
CREATE TABLE public.tenants (tenant_id text PRIMARY KEY, deleted_at timestamptz);
ALTER TABLE public.tenants OWNER TO {role};
CREATE TABLE public.sensor_profiles (id serial PRIMARY KEY, tenant_id text NOT NULL);
ALTER TABLE public.sensor_profiles OWNER TO {role};
"""


def _admin(dbname=None):
    conn = psycopg2.connect(extensions.make_dsn(ADMIN_URL, **({"dbname": dbname} if dbname else {})))
    conn.autocommit = True
    return conn


@pytest.fixture(scope="module")
def pg():
    suffix = uuid.uuid4().hex[:10]
    dbname, role = f"pair_test_{suffix}", f"pair_role_{suffix}"
    admin = _admin()
    cur = admin.cursor()
    cur.execute(f"CREATE ROLE {role} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD %s", (ROLE_PASSWORD,))
    cur.execute(f"CREATE DATABASE {dbname} OWNER {role}")
    db = _admin(dbname)
    db.cursor().execute(PRELUDE.format(role=role))
    for name in ("109_iot_dataloggers.sql", "125_datalogger_link.sql"):
        db.cursor().execute((MIGRATIONS / name).read_text().replace("nkz_core", role))
    role_url = extensions.make_dsn(ADMIN_URL, dbname=dbname, user=role, password=ROLE_PASSWORD)
    try:
        yield {"db": db, "role_url": role_url, "role": role}
    finally:
        db.close()
        cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s", (dbname,))
        cur.execute(f"DROP DATABASE IF EXISTS {dbname}")
        cur.execute(f"DROP ROLE IF EXISTS {role}")
        admin.close()


class _BrokerError(Exception):
    """Shaped like `mqtt_dynsec.DynsecError`: `dataloggers` reads only its `error`. Own class, because
    other test files replace the `common` package in sys.modules."""

    def __init__(self, error):
        super().__init__(error)
        self.error = error


class _Dynsec:
    """The broker's dynsec plugin: records commands; `missing` answers like a lost client."""

    def __init__(self):
        self.commands = []
        self.missing = False

    def run(self, commands):
        self.commands.extend(c["command"] for c in commands)
        if self.missing and commands[0]["command"] == "setClientPassword":
            raise _BrokerError("Client not found")
        return [{} for _ in commands]


@pytest.fixture
def world(pg):
    """A clean logger of `acme` and every outside service replaced; the database is real."""
    db = pg["db"].cursor()
    db.execute("TRUNCATE public.iot_dataloggers, public.tenants CASCADE")
    db.execute("INSERT INTO public.tenants (tenant_id) VALUES (%s)", (TENANT,))
    db.execute("INSERT INTO public.iot_dataloggers (tenant_id, name, kind, mqtt_username) "
               "VALUES (%s, 'bench', 'datak', %s) RETURNING id", (TENANT, USER))
    dl_id = str(db.fetchone()[0])

    @contextmanager
    def tenant_conn(tenant):
        conn = psycopg2.connect(pg["role_url"])
        try:
            conn.cursor().execute("SELECT set_current_tenant(%s)", (tenant,))
            yield conn
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def simple_conn():
        return psycopg2.connect(pg["role_url"])

    dynsec = _Dynsec()
    with patch.object(link_store, "get_db_connection_with_tenant", tenant_conn), \
            patch.object(dataloggers, "get_db_connection_with_tenant", tenant_conn), \
            patch.object(link_auth, "get_db_connection_simple", simple_conn), \
            patch.object(link_auth, "return_db_connection", lambda conn: conn.close()), \
            patch.object(dataloggers, "_dynsec", lambda: dynsec), \
            patch.object(dataloggers.mqtt_dynsec, "set_password",
                         lambda c, name, pw: c.run([{"command": "setClientPassword", "username": name}])), \
            patch.object(dataloggers.mqtt_dynsec, "delete_account",
                         lambda c, name: c.run([{"command": "deleteClient", "username": name}])), \
            patch.object(dataloggers.mqtt_dynsec, "create_account",
                         lambda c, name, pw: c.run([{"command": "createClient", "username": name}])), \
            patch.object(dataloggers.mqtt_dynsec, "set_role_topics",
                         lambda c, name, topics: c.run([{"command": "setRoleTopics", "username": name}])), \
            patch.object(dataloggers, "get_apikey", lambda tenant: "apikey1"), \
            patch.object(dataloggers, "mqtt_endpoint_for_devices",
                         lambda: {"configured": True, "host": "broker.invalid", "port": 8883}), \
            patch.object(dataloggers.gateways, "start_projection", lambda *a, **k: False):
        yield {"dl": dl_id, "db": db, "dynsec": dynsec, "pg": pg}


def _code(world, issue=None):
    return link_store.create_pairing_code(TENANT, world["dl"], issue, "u1")


def _redeem(code, install="inst-1", username=USER):
    return link_store.redeem_pairing_code(code, install, username, {"name": "datak", "version": "1.0"})


def _code_row(world):
    world["db"].execute("SELECT used_at, expires_at FROM public.iot_datalogger_pairing_codes "
                        "WHERE datalogger_id = %s ORDER BY created_at DESC LIMIT 1", (world["dl"],))
    return world["db"].fetchone()


def _add_device(world):
    world["db"].execute("INSERT INTO public.iot_datalogger_devices (datalogger_id, tenant_id, device_urn, "
                        "external_id) VALUES (%s, %s, 'urn:ngsi-ld:Device:acme:s1', 's1')",
                        (world["dl"], TENANT))


@contextmanager
def _logger_row_held(world):
    """Another session holds the logger row (as a rotation does across its broker commands)."""
    other = psycopg2.connect(world["pg"]["role_url"])
    cur = other.cursor()
    cur.execute("SELECT set_current_tenant(%s)", (TENANT,))
    cur.execute("SELECT 1 FROM public.iot_dataloggers WHERE id = %s FOR UPDATE", (world["dl"],))
    try:
        yield
    finally:
        other.rollback()
        other.close()


def _timed(fn, release_after):
    """Run `fn` in a thread; (result or exception, seconds). The caller's lock goes at `release_after`."""
    out = {}

    def run():
        t0 = time.monotonic()
        try:
            out["value"] = fn()
        except Exception as exc:  # noqa: BLE001 - the test inspects it
            out["value"] = exc
        out["seconds"] = time.monotonic() - t0

    th = threading.Thread(target=run)
    th.start()
    th.join(release_after)
    return th, out


def test_the_role_is_not_a_superuser(pg):
    cur = pg["db"].cursor()
    cur.execute("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = %s", (pg["role"],))
    assert cur.fetchone() == (False, False)


def test_negative_control_a_plain_pairing_completes(world):
    body = _redeem(_code(world)["code"])
    assert body["mqtt"]["password"] and body["credential"].startswith("nkz_dl_")
    assert world["dynsec"].commands == ["setClientPassword"]


# -- D2-1: a rotation whose redemption is then refused forces a new password next time ------------

def _refused_after_rotation(world):
    """Issue-password code; after the rotation, the installer asks for a new code (default choice)."""
    code = _code(world, issue=True)["code"]
    real_rotate = dataloggers.rotate_datalogger
    later = {}

    def rotate_then_new_code(tenant, dl_id, **kw):
        out = real_rotate(tenant, dl_id, **kw)
        later["code"] = _code(world)  # supersedes the code in flight
        return out

    with patch.object(dataloggers, "rotate_datalogger", rotate_then_new_code):
        with pytest.raises(ApiError) as refused:
            _redeem(code)
    assert refused.value.message == "pairing_failed"
    return later["code"]


def test_refused_after_rotation_forces_a_new_password_on_a_paired_logger(world):
    _redeem(_code(world)["code"])          # paired once
    _add_device(world)                     # now it publishes: the default is to keep the password
    assert _code(world)["issueMqttPassword"] is False
    nxt = _refused_after_rotation(world)
    assert nxt["issueMqttPassword"] is True
    assert _code(world)["issueMqttPassword"] is True   # and it stays forced until a pairing lands


def test_refused_after_rotation_forces_a_new_password_without_a_link_row(world):
    _add_device(world)                     # a logger that publishes but was never paired
    assert _code(world)["issueMqttPassword"] is False
    nxt = _refused_after_rotation(world)
    assert nxt["issueMqttPassword"] is True


def test_negative_control_a_completed_rotation_does_not_force_the_next_code(world):
    _add_device(world)
    body = _redeem(_code(world, issue=True)["code"])
    assert body["mqtt"]["password"]
    assert _code(world)["issueMqttPassword"] is False


# -- D2-2: a slow redemption of a code in its last seconds is not refused by the clock -------------

def test_a_slow_redemption_near_the_end_of_the_code_lifetime_completes(world):
    code = _code(world)["code"]
    world["db"].execute("UPDATE public.iot_datalogger_pairing_codes SET expires_at = now() + interval '1 second' "
                        "WHERE datalogger_id = %s", (world["dl"],))
    real_rotate = dataloggers.rotate_datalogger

    def slow_rotate(tenant, dl_id, **kw):
        time.sleep(2)                      # the code expires by the clock meanwhile
        return real_rotate(tenant, dl_id, **kw)

    with patch.object(dataloggers, "rotate_datalogger", slow_rotate):
        body = _redeem(code)
    assert body["credential"].startswith("nkz_dl_")


def test_an_unpair_after_the_natural_expiry_still_stops_the_redemption(world):
    _redeem(_code(world)["code"])
    code = _code(world)["code"]
    world["db"].execute("UPDATE public.iot_datalogger_pairing_codes SET expires_at = now() + interval '1 second' "
                        "WHERE datalogger_id = %s AND used_at IS NULL", (world["dl"],))
    real_rotate = dataloggers.rotate_datalogger

    def rotate_then_unpair(tenant, dl_id, **kw):
        out = real_rotate(tenant, dl_id, **kw)
        time.sleep(1.5)                    # past the natural expiry
        link_store.unpair(TENANT, world["dl"])
        return out

    with patch.object(dataloggers, "rotate_datalogger", rotate_then_unpair):
        with pytest.raises(ApiError) as refused:
            _redeem(code)
    assert refused.value.message == "pairing_failed"
    world["db"].execute("SELECT count(*) FROM public.iot_datalogger_credentials WHERE datalogger_id = %s",
                        (world["dl"],))
    assert world["db"].fetchone()[0] == 0          # the unpair stands: no credential came back


# -- D2-3 and the lock waits: bounded, so the answer comes before the gateway's 30 s -------------

def test_give_back_does_not_wait_past_its_lock_timeout(world):
    _code(world)
    world["db"].execute("UPDATE public.iot_datalogger_pairing_codes SET used_at = now() "
                        "WHERE datalogger_id = %s RETURNING id", (world["dl"],))
    code_id = str(world["db"].fetchone()[0])
    with _logger_row_held(world):
        th, out = _timed(lambda: link_store._give_back(TENANT, code_id, world["dl"], "rotate"), 9)
        assert not th.is_alive(), "give back still waiting on the logger row after 9 s"
    th.join()
    assert out["value"] is False and out["seconds"] < 8
    assert _code_row(world)[0] is not None          # not re-opened: the installer asks for a new code


def test_consuming_a_code_does_not_wait_past_its_lock_timeout_and_leaves_it_unused(world):
    code = _code(world)["code"]
    with _logger_row_held(world):
        th, out = _timed(lambda: _redeem(code), 9)
        assert not th.is_alive(), "redemption still waiting on the logger row after 9 s"
    th.join()
    assert isinstance(out["value"], ApiError) and out["value"].status == 503
    assert out["seconds"] < 6
    assert _code_row(world)[0] is None              # same code works again
    assert _redeem(code)["credential"].startswith("nkz_dl_")


def _rotate_then_hold_row(world, seconds):
    """A rotation wrapper: after the password changed, another session holds the logger row for
    `seconds` (as a screen rotation or an ACL reconcile does across its broker commands)."""
    real_rotate = dataloggers.rotate_datalogger
    held = []

    def rotate_then_hold(tenant, dl_id, **kw):
        out = real_rotate(tenant, dl_id, **kw)
        other = psycopg2.connect(world["pg"]["role_url"])
        cur = other.cursor()
        cur.execute("SELECT set_current_tenant(%s)", (TENANT,))
        cur.execute("SELECT 1 FROM public.iot_dataloggers WHERE id = %s FOR UPDATE", (dl_id,))
        timer = threading.Timer(seconds, other.rollback)
        held.append((other, timer))
        timer.start()
        return out

    return rotate_then_hold, held


def test_after_the_rotation_the_last_step_waits_for_a_busy_row_and_completes(world):
    code = _code(world)["code"]
    rotate, held = _rotate_then_hold_row(world, 4)
    with patch.object(dataloggers, "rotate_datalogger", rotate):
        body = _redeem(code)
    other, timer = held[0]
    timer.join()
    other.close()
    assert body["credential"].startswith("nkz_dl_") and body["mqtt"]["password"]


def test_a_row_busy_past_the_deadline_after_the_rotation_is_a_spent_code_not_busy(world, monkeypatch):
    monkeypatch.setattr(link_store, "PAIR_DEADLINE_S", link_store.CONSUME_NEEDS_S + 1.0)
    code = _code(world)["code"]
    rotate, held = _rotate_then_hold_row(world, 60)
    with patch.object(dataloggers, "rotate_datalogger", rotate):
        th, out = _timed(lambda: _redeem(code), link_store.PAIR_DEADLINE_S + 8)
    alive = th.is_alive()
    other, timer = held[0]
    timer.cancel()
    other.rollback()
    th.join()
    other.close()
    assert not alive, "redemption still waiting past the deadline"
    assert out["seconds"] <= link_store.PAIR_DEADLINE_S + 2  # the last step waits only for the time left
    assert isinstance(out["value"], ApiError)
    # The code could not be given back (the same row is held): never «retry with the same code».
    assert (out["value"].status, out["value"].message) == (401, "pairing_failed")
    assert _code_row(world)[0] is not None
    # The password changed and no pairing landed: the next code forces a new one (D2-1).
    _add_device(world)
    assert _code(world)["issueMqttPassword"] is True


# -- the deadline before the code is used, and the account rebuild kept out of the redemption --------

def test_a_slow_first_step_answers_503_without_consuming_the_code(world):
    code = _code(world)["code"]

    def slow_apikey(tenant):
        time.sleep(5.5)
        return "apikey1"

    with patch.object(dataloggers, "get_apikey", slow_apikey):
        with pytest.raises(ApiError) as busy:
            _redeem(code)
    assert busy.value.status == 503
    assert _code_row(world)[0] is None
    assert world["dynsec"].commands == []


def test_a_lost_broker_account_is_not_rebuilt_inside_the_redemption(world):
    code = _code(world)["code"]
    world["dynsec"].missing = True
    with pytest.raises(ApiError) as failed:
        _redeem(code)
    assert failed.value.status == 502 and failed.value.step == "mqtt_account"
    assert world["dynsec"].commands == ["setClientPassword"]   # no delete/create of the account
    assert _code_row(world)[0] is None                         # given back: retry after the repair


# -- written down as it is: a completed redemption whose answer never reached the logger -------------

def test_a_completed_redemption_whose_answer_is_lost_is_not_forced_on_the_next_code(world):
    """Measures, does not fix (the queue time before the request reaches the service is not bounded, see the module docstring of link_store): the request
    completed in this service but the logger never read the answer (the gateway had already cut at
    30 s). The broker holds a password nobody received. Step 4 stamps paired_at after step 3 stamped
    the rotation, so the forcing rule (D2-1) does not see it: once the logger has devices, the next
    code keeps the password unless the installer asks for a new one."""
    body = _redeem(_code(world, issue=True)["code"])
    assert body["mqtt"]["password"]  # issued, and lost on the way back
    _add_device(world)
    nxt = _code(world)
    assert nxt["defaultIssueMqttPassword"] is False
    assert nxt["issueMqttPassword"] is False  # NOT forced: recovered only when the installer asks
    assert _code(world, issue=True)["issueMqttPassword"] is True  # the installer's way out


def test_a_busy_tenant_lock_at_the_rotation_answers_busy_and_the_code_is_usable_again(world):
    """The rotation's first wait is the tenant's advisory lock (taken by every ingestion change of
    the tenant); held by another session, the redemption stops in time with the code given back."""
    code = _code(world)["code"]
    other = psycopg2.connect(world["pg"]["role_url"])
    cur = other.cursor()
    cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"ingestion:{TENANT}",))
    try:
        th, out = _timed(lambda: _redeem(code), link_store.PAIR_DEADLINE_S + 5)
        alive = th.is_alive()
    finally:
        other.rollback()
        other.close()
    th.join()
    assert not alive, "redemption still waiting on the tenant lock"
    assert isinstance(out["value"], ApiError), out["value"]
    assert (out["value"].status, out["value"].message, out["value"].step) == (503, "pairing_busy", "lock")
    assert out["seconds"] < link_store.LOCK_WAIT_S + 3
    assert _code_row(world)[0] is None  # given back
    assert _redeem(code)["mqtt"]["password"]  # and the same code works once the lock is free


# -- after the code is used and before the rotation: stopping cleanly, or saying the code is spent --------

class _Clock:
    def __init__(self):
        self.offset = 0.0

    def __call__(self):
        return time.monotonic() + self.offset


def _hold_row(world):
    other = psycopg2.connect(world["pg"]["role_url"])
    cur = other.cursor()
    cur.execute("SELECT set_current_tenant(%s)", (TENANT,))
    cur.execute("SELECT 1 FROM public.iot_dataloggers WHERE id = %s FOR UPDATE", (world["dl"],))
    return other


def _after_consume(clock=None, jump=0.0, hold=None):
    """Wrap step 2: once the code is used, move the clock and/or let another session hold the row."""
    real = link_store._consume
    others = []

    def wrapped(*args, **kwargs):
        out = real(*args, **kwargs)
        if clock is not None:
            clock.offset += jump
        if hold is not None:
            others.append(hold())
        return out

    return wrapped, others


def _release(others):
    for other in others:
        other.rollback()
        other.close()


def test_out_of_time_after_using_the_code_stops_before_the_rotation_and_gives_it_back(world):
    code = _code(world)["code"]
    clock = _Clock()
    wrapped, _ = _after_consume(clock, link_store.PAIR_DEADLINE_S)
    with patch.object(link_store, "_clock", clock), patch.object(link_store, "_consume", wrapped):
        with pytest.raises(ApiError) as exc:
            _redeem(code)
    assert (exc.value.status, exc.value.message, exc.value.step) == (503, "pairing_busy", "deadline")
    assert "setClientPassword" not in world["dynsec"].commands
    assert _code_row(world)[0] is None


def test_out_of_time_and_the_code_cannot_be_given_back_is_a_spent_code(world):
    code = _code(world)["code"]
    clock = _Clock()
    wrapped, others = _after_consume(clock, link_store.PAIR_DEADLINE_S, hold=lambda: _hold_row(world))
    try:
        with patch.object(link_store, "_clock", clock), patch.object(link_store, "_consume", wrapped):
            with pytest.raises(ApiError) as exc:
                _redeem(code)
    finally:
        _release(others)
    assert (exc.value.status, exc.value.message) == (401, "pairing_failed")
    assert "setClientPassword" not in world["dynsec"].commands
    assert _code_row(world)[0] is not None


def test_a_row_busy_at_the_rotation_that_stays_busy_for_the_give_back_is_a_spent_code(world):
    code = _code(world)["code"]
    wrapped, others = _after_consume(hold=lambda: _hold_row(world))
    t0 = time.monotonic()
    try:
        with patch.object(link_store, "_consume", wrapped):
            with pytest.raises(ApiError) as exc:
                _redeem(code)
    finally:
        _release(others)
    assert (exc.value.status, exc.value.message) == (401, "pairing_failed")
    assert time.monotonic() - t0 < link_store.PAIR_DEADLINE_S
    assert "setClientPassword" not in world["dynsec"].commands
    assert _code_row(world)[0] is not None


def test_the_lock_timeout_does_not_stay_on_a_pooled_connection(world):
    """Connections are reused by the pool: every bound is local to its transaction."""
    shared = psycopg2.connect(world["pg"]["role_url"])

    @contextmanager
    def pooled(tenant):
        shared.cursor().execute("SELECT set_current_tenant(%s)", (tenant,))
        try:
            yield shared
        except Exception:
            shared.rollback()
            raise
        finally:
            shared.rollback()  # what the pool hands back: no open transaction

    try:
        with patch.object(link_store, "get_db_connection_with_tenant", pooled), \
                patch.object(dataloggers, "get_db_connection_with_tenant", pooled):
            assert _redeem(_code(world)["code"])["mqtt"]["password"]
        cur = shared.cursor()
        cur.execute("SHOW lock_timeout")
        assert cur.fetchone()[0] == "0"
    finally:
        shared.close()


def test_two_redemptions_of_one_code_the_one_that_waits_is_told_the_code_is_spent(world):
    """B passes step 1 before A uses the code; A holds the row in the broker command; B's wait
    ends. B must not be told to retry the same code."""
    code = _code(world)["code"]
    b_past_lookup, a_in_broker, release = threading.Event(), threading.Event(), threading.Event()
    real_run = world["dynsec"].run

    def slow_run(commands):
        if commands[0]["command"] == "setClientPassword":
            a_in_broker.set()
            release.wait(10)
        return real_run(commands)

    def apikey(tenant):
        if threading.current_thread().name == "B":
            b_past_lookup.set()
            a_in_broker.wait(10)
        return "apikey1"

    out = {}

    def run(name):
        try:
            out[name] = _redeem(code)
        except Exception as exc:  # noqa: BLE001 - the test inspects it
            out[name] = exc

    with patch.object(world["dynsec"], "run", slow_run), patch.object(dataloggers, "get_apikey", apikey):
        b = threading.Thread(target=run, args=("B",), name="B")
        b.start()
        assert b_past_lookup.wait(10)  # B found the code unused and waits in step 1
        a = threading.Thread(target=run, args=("A",), name="A")
        a.start()
        b.join(link_store.PAIR_DEADLINE_S)
        release.set()
        a.join(link_store.PAIR_DEADLINE_S)
    assert not b.is_alive() and not a.is_alive()
    assert isinstance(out["B"], ApiError), out["B"]
    assert (out["B"].status, out["B"].message) == (401, "pairing_failed")
    assert out["A"]["mqtt"]["password"]
    assert a_in_broker.is_set()


def test_a_code_that_keeps_the_password_completes_after_a_first_step_too_slow_for_a_rotation(world):
    _redeem(_code(world, issue=True)["code"])  # paired once, so a keep-password code is allowed
    _add_device(world)
    code = _code(world, issue=False)["code"]
    clock = _Clock()

    def slow_apikey(tenant):
        clock.offset += link_store.PAIR_DEADLINE_S - link_store.CONSUME_NEEDS_S + 2.0
        return "apikey1"

    with patch.object(link_store, "_clock", clock), patch.object(dataloggers, "get_apikey", slow_apikey):
        body = _redeem(code)
    assert body["mqtt"]["password"] is None
    assert _code_row(world)[0] is not None



def _while_first_step(world, sql, clock=None, jump=0.0):
    """Step 1's apikey read is where another redemption, or the clock, overtakes this one."""
    def apikey(tenant):
        world["db"].execute(sql, (world["dl"],))
        if clock is not None:
            clock.offset += jump
        return "apikey1"
    return apikey


def test_out_of_time_before_using_a_code_another_redemption_used_is_a_spent_code(world):
    code = _code(world)["code"]
    clock = _Clock()
    used = "UPDATE public.iot_datalogger_pairing_codes SET used_at = now() WHERE datalogger_id = %s"
    with patch.object(link_store, "_clock", clock), \
            patch.object(dataloggers, "get_apikey", _while_first_step(world, used, clock, link_store.PAIR_DEADLINE_S)):
        with pytest.raises(ApiError) as exc:
            _redeem(code)
    assert (exc.value.status, exc.value.message) == (401, "pairing_failed")


def test_a_busy_row_when_the_code_expired_meanwhile_is_a_spent_code(world):
    code = _code(world)["code"]
    expired = ("UPDATE public.iot_datalogger_pairing_codes SET expires_at = now() - interval '5 minutes' "
               "WHERE datalogger_id = %s")
    with patch.object(dataloggers, "get_apikey", _while_first_step(world, expired)), _logger_row_held(world):
        with pytest.raises(ApiError) as exc:
            _redeem(code)
    assert (exc.value.status, exc.value.message) == (401, "pairing_failed")
