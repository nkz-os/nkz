"""The routing document follows the operations that already change what a Device needs: a shared profile
edit, a Device's profile switch, and the deletion of a Device."""
import copy
import json
from contextlib import contextmanager
from unittest.mock import patch

import pytest

from tests.telemetry_fakes import AUTH, TENANT, FakeState, fake_db, seed_datalogger, seed_device  # isort: skip
from tests.test_link_confirm import LockBoard, SENSOR, body as confirm_body, change, confirm, declare, placed  # isort: skip
from tests.test_link_routing import (  # isort: skip
    PROFILE_A, STATUS, TEMP, activate, env, link, poll, put, stop, stored, stored_declaration, world)
from tests.test_link_pairing import DL  # isort: skip

import dataloggers
import link_confirm
import link_routing

OTHER_TENANT = "tenant-b"
OTHER_DL = "33333333-3333-3333-3333-333333333333"
DEV_A = f"urn:ngsi-ld:Device:{TENANT}:dev-a"


@contextmanager
def legacy_env(st, monkeypatch, **kw):
    """The routing tests' world (legacy Devices on shared profiles) with the confirm module on the same fake."""
    board = LockBoard()
    with env(st, monkeypatch, **kw) as (c, w), \
            patch.object(link_confirm, "get_db_connection_with_tenant", fake_db(st)), \
            patch.object(link_confirm, "_connect_lock", board.connect):
        w.locks = board
        yield c, w


@contextmanager
def unguarded(st, monkeypatch, **kw):
    """`legacy_env` without the guard that refuses editing a shared profile a paired logger routes
    (tested in test_shared_profile_guard): the edit here stands for one that got past the guard, in
    the window it leaves open (a logger turning to `platform` right after its read)."""
    from blueprints import sensors
    with legacy_env(st, monkeypatch, **kw) as (c, w), \
            patch.object(sensors, "_refuse_if_routed_by_a_paired_logger", lambda tenant, code: None):
        yield c, w


def keys(st):
    return {e["outputUid"]: e["key"] for d in stored(st)["devices"] for e in d["outputs"]}


def edit_profile(c, code, mapping, name="Shared"):
    return c.put(f"/api/sensors/profiles/{code}", headers=AUTH, content_type="application/json",
                 data=json.dumps({"name": name, "mapping": mapping}))


def renamed_key(code_mapping=PROFILE_A["mapping"], key="t2"):
    mapping = copy.deepcopy(code_mapping)
    mapping["measurements"][0]["incomingKey"] = key
    return mapping


def place_one(st, c):
    """A placed sensor (instance profile) on a paired logger; returns its Device urn."""
    assert confirm(c).status_code == 201
    return st.declared_sensors[(DL, SENSOR)]["device_urn"]


def delete(c, urn):
    return c.delete(f"/api/sensors/devices/{urn}", headers=AUTH)


# -- a shared profile edit ------------------------------------------------------------

def test_shared_profile_edit_rebuilds_platform_loggers_using_it(monkeypatch):
    st = world()
    with unguarded(st, monkeypatch) as (c, w):
        put(c)
        assert link(st)["routing_version"] == 1 and "t" in keys(st).values()
        r = edit_profile(c, "p", renamed_key())
        assert r.status_code == 200, r.get_json()
    assert link(st)["routing_version"] == 2
    assert "t2" in keys(st).values() and "t" not in keys(st).values()
    assert st.routing_history[-1]["created_by"] == "u1"


def test_shared_profile_edit_leaves_declared_only_logger_alone(monkeypatch):
    st = world(state="declared_only")
    with legacy_env(st, monkeypatch) as (c, w):
        digest = put(c)
        with patch.object(link_routing, "rebuild", wraps=link_routing.rebuild) as spy:
            r = edit_profile(c, "p", renamed_key())
        assert r.status_code == 200, r.get_json()
        assert poll(c, declaration_hash=digest).get_json() == {"status": "none"}
    assert spy.call_count == 0
    assert link(st)["routing_version"] == 0 and link(st)["routing_document"] is None
    assert st.routing_history == []


def test_shared_profile_edit_without_linked_loggers_makes_no_rebuild(monkeypatch):
    st = world()
    st.profiles["z"] = copy.deepcopy(PROFILE_A)          # nobody is on it
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        before = (link(st)["routing_version"], len(st.routing_history))
        st.log.clear()
        with patch.object(link_routing, "rebuild") as rebuild:
            r = edit_profile(c, "z", renamed_key())
        assert r.status_code == 200, r.get_json()
        assert rebuild.call_count == 0
        assert ("sql", "FOR UPDATE") not in st.log        # no link row was locked
    assert (link(st)["routing_version"], len(st.routing_history)) == before


def test_rebuild_failure_after_profile_edit_keeps_the_edit_and_answers_5xx(monkeypatch):
    st = world()
    with unguarded(st, monkeypatch) as (c, w):
        put(c)
        with patch.object(link_routing, "build", side_effect=RuntimeError("boom")):
            r = edit_profile(c, "p", renamed_key())
        assert r.status_code >= 500 and r.get_json()["step"] == "routing"
        assert st.profiles["p"]["mapping"]["measurements"][0]["incomingKey"] == "t2"   # the edit stands
        assert link(st)["routing_version"] == 1
        assert activate(c).status_code == 200
    assert link(st)["routing_version"] == 2 and "t2" in keys(st).values()


# -- a Device's profile switch --------------------------------------------------------

def test_changing_a_device_profile_rebuilds_its_logger(monkeypatch):
    st = world()
    st.profiles["p2"] = copy.deepcopy(PROFILE_A)
    st.profiles["p2"]["mapping"] = renamed_key(key="t3")
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        assert link(st)["routing_version"] == 1
        r = c.put(f"/api/sensors/devices/{DEV_A}/profile", headers=AUTH,
                  content_type="application/json", data=json.dumps({"profile": "p2"}))
        assert r.status_code == 200, r.get_json()
    assert link(st)["routing_version"] == 2 and "t3" in keys(st).values()


# -- deleting or unlinking a Device ---------------------------------------------------

def stored_placed(st, monkeypatch):
    declare(st)
    stored_declaration(st)
    return placed(st, monkeypatch)


def test_deleting_a_placed_device_returns_the_sensor_to_pending_and_routes_it_out(monkeypatch):
    st = FakeState()
    with stored_placed(st, monkeypatch) as (c, w):
        urn = place_one(st, c)
        row_before = st.declared_sensors[(DL, SENSOR)]
        code = row_before["profile_code"]
        outputs_before = copy.deepcopy(st.declared_outputs)
        routed = {e["outputUid"] for d in stored(st)["devices"] for e in d["outputs"]}
        assert link(st)["routing_version"] == 1 and routed
        r = delete(c, urn)
        assert r.status_code == 204, r.get_data()
    row = st.declared_sensors[(DL, SENSOR)]
    assert row["state"] == "pending"
    assert (row["device_urn"], row["external_id"], row["profile_code"]) == (None, None, None)
    assert row["declared"] is True and st.declared_outputs == outputs_before
    assert code not in st.profiles                                   # its instance profile went with it
    assert link(st)["routing_version"] == 2
    assert stored(st)["devices"] == [] and set(stored(st)["removed"]) == routed
    assert st.routing_history[-1]["created_by"] == "u1"
    assert st.devices == [] and urn not in w.orion.entities


def test_unlinking_a_device_does_the_same(monkeypatch):
    st = FakeState()
    with stored_placed(st, monkeypatch) as (c, w):
        urn = place_one(st, c)
        dataloggers.unlink_device(TENANT, urn)
        assert link_confirm.device_removed(TENANT, urn, "u1") == DL
    row = st.declared_sensors[(DL, SENSOR)]
    assert row["state"] == "pending" and row["device_urn"] is None
    assert link(st)["routing_version"] == 2 and stored(st)["devices"] == []
    assert len(st.declared_outputs) == 2


def test_released_sensor_can_be_placed_again(monkeypatch):
    st = FakeState()
    with stored_placed(st, monkeypatch) as (c, w):
        urn = place_one(st, c)
        first = st.declared_sensors[(DL, SENSOR)]["external_id"]
        assert delete(c, urn).status_code == 204
        r = confirm(c)
        assert r.status_code == 201, r.get_json()
        assert r.get_json()["externalId"] != first
    assert len(st.devices) == 1 and st.devices[0]["external_id"] == r.get_json()["externalId"]
    assert st.declared_sensors[(DL, SENSOR)]["state"] == "connected"
    assert link(st)["routing_version"] == 3
    assert [d["externalId"] for d in stored(st)["devices"]] == [r.get_json()["externalId"]]


def test_deleting_a_device_of_no_logger_changes_nothing_in_links(monkeypatch):
    st = world()
    seed_device(st, DL, "dev-c")
    with legacy_env(st, monkeypatch, orion=(("dev-a", "p"), ("dev-b", "q"), ("dev-c", "p"))) as (c, w):
        put(c)
        snapshot = (copy.deepcopy(st.links), copy.deepcopy(st.declared_sensors),
                    copy.deepcopy(st.declared_outputs), copy.deepcopy(st.routing_history))
        urn = f"urn:ngsi-ld:Device:{TENANT}:dev-c"
        with patch.object(link_routing, "rebuild") as rebuild:
            r = delete(c, urn)
        assert r.status_code == 204
        assert rebuild.call_count == 0
        assert w.locks.queries == []                                  # no placement lock was taken
    assert (st.links, st.declared_sensors, st.declared_outputs, st.routing_history) == snapshot


def test_release_while_a_placement_holds_the_sensor_is_409_and_writes_nothing(monkeypatch):
    st = FakeState()
    with stored_placed(st, monkeypatch) as (c, w):
        urn = place_one(st, c)
        before = copy.deepcopy(st.declared_sensors)
        w.locks.held.add(w.locks.key())
        with pytest.raises(dataloggers.ApiError) as exc:
            link_confirm.release_device(TENANT, urn, "u1")
        assert (exc.value.status, exc.value.message) == (409, "placement_in_progress")
        assert st.declared_sensors == before
        w.locks.held.clear()
        assert link_confirm.release_device(TENANT, urn, "u1") == DL
        assert w.locks.held == set()
    assert st.declared_sensors[(DL, SENSOR)]["state"] == "pending"


# -- change_outputs, tenants ----------------------------------------------------------

def test_change_outputs_rebuilds_exactly_once(monkeypatch):
    st = FakeState()
    with stored_placed(st, monkeypatch) as (c, w):
        place_one(st, c)
        with patch.object(link_routing, "rebuild", wraps=link_routing.rebuild) as spy, \
                patch.object(link_routing, "rebuild_for_devices", wraps=link_routing.rebuild_for_devices) as hook:
            r = change(c, {"windowSeconds": None, "outputs": confirm_body()["outputs"][:1]})
        assert r.status_code == 200, r.get_json()
    assert spy.call_count == 1 and hook.call_count == 0
    assert link(st)["routing_version"] == 2


def test_other_tenant_logger_is_never_touched(monkeypatch):
    st = world()
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        other = dict(datalogger_id=OTHER_DL, tenant_id=OTHER_TENANT, routing_state="platform",
                     routing_version=7, routing_document={"marker": 1}, routing_hash="h",
                     declaration={"sensors": []}, declaration_hash="d",
                     mqtt_password_reissue_required=False)
        st.links[OTHER_DL] = other
        st.declared_sensors[(OTHER_DL, "s")] = dict(
            datalogger_id=OTHER_DL, tenant_id=OTHER_TENANT, sensor_uid="s", name="s", declared=True,
            state="connected", external_id="dev-a", device_urn=DEV_A, profile_code=None)
        snapshot = (copy.deepcopy(st.links[OTHER_DL]), copy.deepcopy(st.declared_sensors[(OTHER_DL, "s")]))
        assert link_routing.rebuild_for_devices(OTHER_TENANT, ["urn:ngsi-ld:Device:x:y"], "u1") == []
        assert dataloggers.platform_loggers_of_devices(TENANT, [DEV_A]) == [DL]
        assert delete(c, DEV_A).status_code == 204
        assert edit_profile(c, "p", renamed_key()).status_code == 200
    assert (st.links[OTHER_DL], st.declared_sensors[(OTHER_DL, "s")]) == snapshot


def test_rebuild_for_devices_returns_the_rebuilt_loggers_and_nothing_else(monkeypatch):
    st = world()
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        with patch.object(link_routing, "rebuild") as rebuild:
            assert link_routing.rebuild_for_devices(TENANT, [], "u1") == []
            assert link_routing.rebuild_for_devices(TENANT, ["urn:ngsi-ld:Device:tenant-a:none"], "u1") == []
            assert rebuild.call_count == 0
            assert link_routing.rebuild_for_devices(TENANT, [DEV_A, DEV_A], "u1") == [DL]
            rebuild.assert_called_once_with(TENANT, DL, "u1")


# -- moving a Device ------------------------------------------------------------------

def move(c, urn, dl):
    return c.put(f"/api/sensors/devices/{urn}/datalogger", headers=AUTH,
                 content_type="application/json", data=json.dumps({"datalogger_id": dl}))


def test_moving_a_declared_device_is_refused(monkeypatch):
    st = FakeState()
    with stored_placed(st, monkeypatch) as (c, w):
        urn = place_one(st, c)
        seed_datalogger(st, dl_id=OTHER_DL)
        before = (copy.deepcopy(st.devices), copy.deepcopy(st.links), copy.deepcopy(st.declared_sensors))
        r = move(c, urn, OTHER_DL)
        assert r.status_code == 409, r.get_json()
        assert r.get_json() == {"error": "Device is declared by its datalogger; delete it and place it again",
                                "step": "link"}
    assert (st.devices, st.links, st.declared_sensors) == before
    assert st.declared_sensors[(DL, SENSOR)]["state"] == "connected" and link(st)["routing_version"] == 1


def test_moving_an_undeclared_device_is_unchanged(monkeypatch):
    st = FakeState()
    with stored_placed(st, monkeypatch) as (c, w):
        urn = seed_device(st, DL, "dev-x")
        w.orion.entities[urn] = {"id": urn}
        seed_datalogger(st, dl_id=OTHER_DL)
        r = move(c, urn, OTHER_DL)
        assert r.status_code == 200, r.get_json()
        assert r.get_json() == {"entity_id": urn, "datalogger_id": OTHER_DL}
        assert w.locks.queries == []
    assert next(d for d in st.devices if d["device_urn"] == urn)["datalogger_id"] == OTHER_DL


# -- the stale marker ------------------------------------------------------------------

def stale(c):
    r = c.get(STATUS, headers=AUTH)
    assert r.status_code == 200, r.get_json()
    return r.get_json()["routingStale"]


def failing_build():
    return patch.object(link_routing, "build", side_effect=RuntimeError("boom"))


def test_status_routing_stale_false_by_default(monkeypatch):
    st = world()
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        assert stale(c) is False
        link(st)["routing_state"] = "declared_only"
        link(st)["routing_stale"] = True                      # never shown for a logger that is not on the platform
        assert stale(c) is False


def test_failed_rebuild_marks_routing_stale_and_keeps_the_original_error(monkeypatch):
    st = world()
    with unguarded(st, monkeypatch) as (c, w):
        put(c)
        with failing_build():
            r = edit_profile(c, "p", renamed_key())
        assert r.status_code == 502 and r.get_json()["step"] == "routing"
        assert r.get_json()["error"] == "Routing could not be built"
        assert stale(c) is True


def test_marker_write_failure_does_not_mask_the_rebuild_error(monkeypatch):
    st = world()
    with unguarded(st, monkeypatch) as (c, w):
        put(c)
        st.fail["stale_marker"] = True
        own = dataloggers.ApiError(500, "Routing self-check failed", "routing")
        with patch.object(link_routing, "build", side_effect=own):
            r = edit_profile(c, "p", renamed_key())
        assert r.status_code == 500 and r.get_json() == {"error": "Routing self-check failed", "step": "routing"}
        st.fail.pop("stale_marker")
        assert stale(c) is False                              # it could not be written


def test_successful_rebuild_clears_the_marker(monkeypatch):
    st = world()
    with unguarded(st, monkeypatch) as (c, w):
        put(c)
        with failing_build():
            assert edit_profile(c, "p", renamed_key()).status_code == 502
        assert stale(c) is True
        link_routing.rebuild(TENANT, DL, "u1")                # stores version 2
        assert stale(c) is False and link(st)["routing_version"] == 2
        with failing_build():
            assert edit_profile(c, "p", renamed_key(key="t2")).status_code == 502
        assert stale(c) is True
        link_routing.rebuild(TENANT, DL, "u1")                # content unchanged since: no version, marker cleared
        assert stale(c) is False and link(st)["routing_version"] == 2


def test_activate_on_platform_link_clears_the_marker(monkeypatch):
    st = world()
    with unguarded(st, monkeypatch) as (c, w):
        put(c)
        with failing_build():
            assert edit_profile(c, "p", renamed_key()).status_code == 502
        assert stale(c) is True
        assert activate(c).status_code == 200
        assert stale(c) is False
    assert link(st)["routing_version"] == 2 and "t2" in keys(st).values()


def test_delete_then_failed_rebuild_then_repeat_delete_leaves_marker_set(monkeypatch):
    st = FakeState()
    with stored_placed(st, monkeypatch) as (c, w):
        urn = place_one(st, c)
        with failing_build():
            r = delete(c, urn)
        assert r.status_code == 502 and r.get_json()["step"] == "routing"
        assert delete(c, urn).status_code == 204              # nothing left to release, nothing rebuilt
        assert stale(c) is True and len(stored(st)["devices"]) == 1
        assert activate(c).status_code == 200
        assert stale(c) is False
    assert stored(st)["devices"] == [] and link(st)["routing_version"] == 2


def two_platform_loggers_and_a_declared_only_one(st):
    for dl, state in ((OTHER_DL, "platform"), (THIRD_DL, "declared_only")):
        seed_datalogger(st, dl_id=dl)
        st.links[dl] = {**copy.deepcopy(link(st)), "datalogger_id": dl, "routing_state": state,
                        "routing_version": 0, "routing_document": None, "routing_hash": None}


THIRD_DL = "44444444-4444-4444-4444-444444444444"


def test_profile_edit_with_failed_device_listing_rebuilds_every_platform_logger(monkeypatch):
    st = world()
    with unguarded(st, monkeypatch) as (c, w):
        put(c)
        two_platform_loggers_and_a_declared_only_one(st)
        with patch.object(dataloggers, "reprovision_profile_devices", side_effect=RuntimeError("down")), \
                patch.object(link_routing, "rebuild", wraps=link_routing.rebuild) as spy:
            r = edit_profile(c, "p", renamed_key())
        assert r.status_code == 200 and r.get_json()["error"] == "device_listing_failed"
        assert sorted(call.args[1] for call in spy.call_args_list) == sorted([DL, OTHER_DL])
    assert link(st)["routing_version"] == 2 and "t2" in keys(st).values()
    assert st.links[OTHER_DL]["routing_version"] == 1
    assert st.links[THIRD_DL]["routing_version"] == 0 and st.links[THIRD_DL]["routing_document"] is None


def test_profile_edit_with_failed_device_listing_and_no_platform_logger_does_nothing(monkeypatch):
    st = world(state="declared_only")
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        st.log.clear()
        with patch.object(dataloggers, "reprovision_profile_devices", side_effect=RuntimeError("down")), \
                patch.object(link_routing, "rebuild") as rebuild:
            r = edit_profile(c, "p", renamed_key())
        assert r.status_code == 200 and r.get_json()["error"] == "device_listing_failed"
        assert rebuild.call_count == 0 and ("sql", "FOR UPDATE") not in st.log
        assert link_routing.rebuild_all_platform(TENANT, "u1") == []
    assert link(st)["routing_version"] == 0


def test_refused_stop_does_not_mark_routing_stale(monkeypatch):
    st = world()
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        assert stale(c) is False
        r = stop(c, TEMP)
        assert r.status_code == 409 and r.get_json() == {"error": "output_is_assigned"}
        assert stale(c) is False


def test_stop_on_unknown_datalogger_does_not_mark_stale(monkeypatch):
    import link_store
    st = world()
    with legacy_env(st, monkeypatch) as (c, w):
        put(c)
        with patch.object(link_routing, "_mark_stale") as mark, pytest.raises(dataloggers.ApiError) as exc:
            link_store.stop_output(TENANT, OTHER_DL, "aaaaaaaa-0000-4000-8000-000000000004", "u1")        # reaches `rebuild` through its `before`
        assert exc.value.status == 404 and mark.call_count == 0
        assert stale(c) is False


def test_refusal_leaves_an_existing_marker_set(monkeypatch):
    st = world()
    with unguarded(st, monkeypatch) as (c, w):
        put(c)
        with failing_build():
            assert edit_profile(c, "p", renamed_key()).status_code == 502
        assert stale(c) is True
        assert stop(c, TEMP).status_code == 409
        assert stale(c) is True
