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
    for switch in ("registration", "registration_errors"):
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


def test_the_row_writer_connection_is_bounded(monkeypatch):
    """It now runs on the registration request: a stuck database must not hold the only thread."""
    import notification_handler as nh
    seen = {}
    monkeypatch.setattr(nh, "POSTGRES_URL", "postgresql://db/x")
    monkeypatch.setattr(nh.psycopg2, "connect", lambda url, **kw: seen.update(url=url, **kw) or object())
    nh._get_conn()
    assert seen["connect_timeout"] == 10
    assert "statement_timeout=10000" in seen["options"]
