"""A shared profile is not edited while a paired logger routes one of its Devices.

Editing a shared profile re-provisions every Device on it at the IoT Agent and then tells their loggers
the new keys. If the agent fails for one Device, its logger would still be told, and that Device's
readings would be lost until the profile is saved again. Sensors placed by the link use their own
profile; a sensor recognised from before pairing keeps its shared one until it is converted.
"""
from unittest.mock import patch

from tests.test_link_routing import link, put, world  # isort: skip
from tests.test_link_routing_hooks import edit_profile, keys, legacy_env, renamed_key  # isort: skip

import dataloggers  # noqa: E402

IN_USE = {"error": "Profile is used by sensors of a paired datalogger; convert them to their own profile first",
          "step": "link"}


def test_a_shared_profile_routed_by_a_paired_logger_is_not_edited(monkeypatch):
    st = world()
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        before = (link(st)["routing_version"], dict(keys(st)))
        with patch.object(dataloggers, "reprovision_profile_devices",
                          wraps=dataloggers.reprovision_profile_devices) as push:
            r = edit_profile(c, "p", renamed_key())
    assert (r.status_code, r.get_json()) == (409, IN_USE)
    assert push.call_count == 0                                        # the agent was not touched
    assert st.profiles["p"]["mapping"]["measurements"][0]["incomingKey"] == "t"   # nothing saved
    assert (link(st)["routing_version"], dict(keys(st))) == before     # the logger was told nothing


def test_negative_control_a_declared_only_logger_does_not_block_the_edit(monkeypatch):
    st = world(state="declared_only")
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        r = edit_profile(c, "p", renamed_key())
    assert r.status_code == 200, r.get_json()
    assert st.profiles["p"]["mapping"]["measurements"][0]["incomingKey"] == "t2"


def test_a_shared_profile_whose_devices_are_on_no_paired_logger_is_edited(monkeypatch):
    st = world()
    with legacy_env(st, monkeypatch) as (c, w):
        # no declaration yet: the logger is paired but routes no sensor
        r = edit_profile(c, "p", renamed_key())
    assert r.status_code == 200, r.get_json()


def test_the_guard_reads_under_the_profile_change_lock(monkeypatch):
    st = world()
    order = []
    real_lock = dataloggers.profile_change_lock
    real_probe = dataloggers.platform_loggers_of_devices

    def lock(tenant):
        order.append("lock")
        return real_lock(tenant)

    def probe(tenant, urns):
        order.append("probe")
        return real_probe(tenant, urns)

    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        with patch.object(dataloggers, "profile_change_lock", lock), \
                patch.object(dataloggers, "platform_loggers_of_devices", probe):
            assert edit_profile(c, "p", renamed_key()).status_code == 409
    assert order[:2] == ["lock", "probe"]


def test_a_broker_that_cannot_be_read_refuses_the_edit_when_a_logger_is_paired(monkeypatch, caplog):
    st = world()
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        with patch.object(dataloggers, "_orion_devices", side_effect=RuntimeError("down")):
            r = edit_profile(c, "p", renamed_key())
    assert (r.status_code, r.get_json()) == (502, {"error": "Could not check which dataloggers use this profile; try again later",
                                                 "step": "orion"})
    assert st.profiles["p"]["mapping"]["measurements"][0]["incomingKey"] == "t"
    assert any("tenant=" in m and "profile=p" in m for m in caplog.messages)


def test_a_tenant_without_a_paired_logger_does_not_read_the_broker_for_the_guard(monkeypatch):
    from blueprints import sensors
    st = world(state="declared_only")
    reads_before_save = []
    real_save = sensors._update_profile_row
    with legacy_env(st, monkeypatch) as (c, w):
        with patch.object(dataloggers, "links_on_profile", wraps=dataloggers.links_on_profile) as probe:
            def save(*args, **kwargs):
                reads_before_save.append(probe.call_count)
                return real_save(*args, **kwargs)
            with patch.object(sensors, "_update_profile_row", save):
                r = edit_profile(c, "p", renamed_key())
    assert r.status_code == 200, r.get_json()
    assert reads_before_save == [0]
