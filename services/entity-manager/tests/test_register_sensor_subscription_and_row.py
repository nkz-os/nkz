"""A registration ensures the Device registration subscription first and writes the sensors row last.

Orion-LD sends no notification for an entity that already exists when a subscription is created,
and a new subscription may take up to the cache interval to fire on the other broker replica: so
the row is written by the registration itself, with the same function the notification uses. If
that write fails the Device still works: the response says the row is pending (never silently).
"""
import json
import logging

from tests.telemetry_fakes import AUTH, PARCEL, PROFILE, TENANT, FakeState, client, seed_datalogger, wired

DL = "11111111-1111-1111-1111-111111111111"
URN = f"urn:ngsi-ld:Device:{TENANT}:S1"
BASE = {"external_id": "S1", "name": "Sensor 1", "profile": "p",
        "location": {"lat": 42.0, "lon": -2.0}, "controlledAsset": [PARCEL], "datalogger_id": DL}


def _state():
    st = FakeState()
    seed_datalogger(st, dl_id=DL)
    st.profiles["p"] = dict(PROFILE)
    return st


def _register(c):
    return c.post("/api/sensors/register", content_type="application/json", headers=AUTH, data=json.dumps(BASE))


def _first(log, head):
    return next(i for i, e in enumerate(log) if e[:len(head)] == head)


def test_the_registration_subscription_is_ensured_before_anything_is_written():
    st = _state()
    with wired(st):
        r = _register(client())
    assert r.status_code == 201, r.get_json()
    ensured = _first(st.log, ("registration", (TENANT,)))
    assert ensured < _first(st.log, ("orion", "upsert")) and ensured < _first(st.log, ("orion", "post"))


def test_a_registration_subscription_that_cannot_be_ensured_fails_before_writing():
    for switch in ("registration", "registration_missing"):
        st = _state()
        st.fail[switch] = True
        with wired(st) as w:
            r = _register(client())
        assert r.status_code == 502, switch
        assert r.get_json()["step"] == "registration_subscription"
        assert w.orion.entities == {} and st.devices == []
        assert not any(e[0] in ("orion", "iota", "dynsec", "bridge", "sensor_row") for e in st.log), st.log


def test_the_sensors_row_is_written_last_from_the_device_in_the_broker():
    st = _state()
    with wired(st):
        r = _register(client())
    assert r.status_code == 201
    assert ("sensor_row", TENANT, (URN,)) in st.log
    assert _first(st.log, ("bridge",)) < _first(st.log, ("sensor_row",))
    assert "sensor_row_pending" not in r.get_json()


def test_a_failed_row_keeps_the_device_and_says_so(caplog):
    for switch in ("sensor_row", "sensor_row_zero"):
        st = _state()
        st.fail[switch] = True
        caplog.clear()
        with caplog.at_level(logging.ERROR), wired(st) as w:
            r = _register(client())
        assert r.status_code == 201, switch
        assert r.get_json()["sensor_row_pending"] is True
        assert URN in w.orion.entities and len(st.devices) == 1
        assert ("iota", "delete", "S1") not in st.log
        assert any("sensor_row_pending" in m and TENANT in m and URN in m for m in caplog.messages), caplog.messages


def test_notify_keeps_the_connection_it_had(monkeypatch):
    """A lock wait longer than a bound would drop a delivery Orion does not retry: /notify stays unbounded."""
    import notification_handler as nh
    seen = {}
    monkeypatch.setattr(nh, "POSTGRES_URL", "postgresql://db/x")
    monkeypatch.setattr(nh.psycopg2, "connect", lambda *a, **kw: seen.update(args=a, kw=kw) or object())
    nh._get_conn()
    assert seen == {"args": ("postgresql://db/x",), "kw": {}}


def test_the_registration_row_connection_is_bounded(monkeypatch):
    import notification_handler as nh
    seen = {}
    monkeypatch.setattr(nh, "POSTGRES_URL", "postgresql://db/x")
    monkeypatch.setattr(nh.psycopg2, "connect", lambda url, **kw: seen.update(url=url, **kw) or object())
    nh._get_bounded_conn()
    assert seen["connect_timeout"] == nh.ROW_CONNECT_TIMEOUT_SECONDS
    assert f"statement_timeout={nh.ROW_STATEMENT_TIMEOUT_MS}" in seen["options"]


class _CountingConn:
    def __init__(self):
        self.statements = []

    def cursor(self):
        conn = self

        class Cur:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def execute(self, sql, params=None):
                conn.statements.append(sql.split()[0].upper())

            def fetchone(self):
                return (7,)

        return Cur()

    def commit(self):
        self.statements.append("COMMIT")

    def rollback(self):
        pass

    def close(self):
        pass


def test_the_registration_tail_is_bounded_below_the_liveness_probe(monkeypatch):
    """GET (connect + read) + connect + every statement one row sends, the commit included: at most 15 s."""
    import blueprints.sensors as sensors
    import notification_handler as nh
    conn = _CountingConn()
    monkeypatch.setattr(nh, "_registered_device", lambda t, e: {"external_id": "S1", "profile_code": "p1",
                                                                "installed_at": None, "status": None})
    device = {"id": URN, "type": "Device", "name": {"type": "Property", "value": "Sensor 1"}}
    assert nh._handle_agrisensor(TENANT, [device], connect=lambda: conn) == 1
    statements = len(conn.statements)
    assert statements == 4, conn.statements  # tenant context, profile, upsert, commit
    get_connect, get_read = sensors.ROW_GET_TIMEOUT_SECONDS
    worst = get_connect + get_read + nh.ROW_CONNECT_TIMEOUT_SECONDS + statements * nh.ROW_STATEMENT_TIMEOUT_MS / 1000
    assert worst <= 15, worst


def test_the_registration_row_uses_the_bounded_connection_and_a_short_get(monkeypatch):
    import blueprints.sensors as sensors
    import notification_handler as nh
    seen = {}

    def get(tenant, urn, timeout=None):
        seen["get_timeout"] = timeout
        return {"id": urn, "type": "Device"}

    def write(tenant, entities, connect=None):
        seen["connect"] = connect
        return 1

    monkeypatch.setattr(sensors, "_orion_get_entity", get)
    monkeypatch.setattr(nh, "_handle_agrisensor", write)
    assert sensors._write_sensor_row(TENANT, URN) is True
    assert seen == {"get_timeout": sensors.ROW_GET_TIMEOUT_SECONDS, "connect": nh._get_bounded_conn}


class _FailingConn:
    def __init__(self, fail_on):
        self.fail_on, self.rolled_back = fail_on, False

    def cursor(self):
        conn = self

        class Cur:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def execute(self, sql, params=None):
                if conn.fail_on == "upsert" and "INSERT INTO sensors" in sql:
                    raise RuntimeError("upsert failed")

            def fetchone(self):
                return None

        return Cur()

    def commit(self):
        if self.fail_on == "commit":
            raise RuntimeError("commit failed")

    def rollback(self):
        self.rolled_back = True

    def close(self):
        pass


def test_a_write_that_is_not_committed_counts_zero(monkeypatch):
    """`_write_sensor_row` and the backfill trust this count: rows rolled back are not rows."""
    import notification_handler as nh
    device = {"id": URN, "type": "Device", "name": {"type": "Property", "value": "Sensor 1"}}
    monkeypatch.setattr(nh, "_set_tenant_context", lambda c, t: None)
    monkeypatch.setattr(nh, "_registered_device", lambda t, e: {"external_id": "S1", "profile_code": None,
                                                                "installed_at": None, "status": None})
    for fail_on in ("commit", "upsert"):
        conn = _FailingConn(fail_on)
        monkeypatch.setattr(nh, "_get_conn", lambda: conn)
        assert nh._handle_agrisensor(TENANT, [device, dict(device, id=URN + "2")]) == 0, fail_on
        assert conn.rolled_back
    ok = _FailingConn(None)
    monkeypatch.setattr(nh, "_get_conn", lambda: ok)
    assert nh._handle_agrisensor(TENANT, [device]) == 1
