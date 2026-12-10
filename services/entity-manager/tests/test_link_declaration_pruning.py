"""Declaration churn is bounded: rows that never carried anything are deleted when they leave the declaration."""
import copy
import uuid

from tests.telemetry_fakes import TENANT, seed_datalogger  # isort: skip
from tests.test_link_declaration import CRED, METER, PROBE, decl, give_credential, put, run, seeded  # isort: skip
from tests.test_link_pairing import DL  # isort: skip


def fresh(n):
    """A declaration whose sensor and output uids are all new."""
    doc = decl()
    for sensor in doc["sensors"]:
        sensor["sensorUid"] = str(uuid.uuid4())
        sensor["legacy"] = {"externalId": None}
        for out in sensor["outputs"]:
            out["outputUid"] = str(uuid.uuid4())
            out["legacy"] = {"key": None}
    doc["sensors"] = doc["sensors"][:n] if n else doc["sensors"]
    return doc


def rows(st):
    return ({k[1] for k in st.declared_sensors if k[0] == DL},
            {k[2] for k in st.declared_outputs if k[0] == DL})


def uids(doc):
    return ({s["sensorUid"] for s in doc["sensors"]},
            {o["outputUid"] for s in doc["sensors"] for o in s["outputs"]})


def test_three_declarations_with_new_uids_leave_only_the_last(monkeypatch):
    st = seeded(devices=())
    docs = [fresh(0) for _ in range(3)]
    for doc in docs:
        assert run(st, monkeypatch, lambda c, doc=doc: put(c, doc)).status_code == 200
    assert rows(st) == uids(docs[-1])


def test_a_placed_sensor_that_disappears_is_kept_with_its_device_assignment_and_history(monkeypatch):
    st = seeded(devices=("dev-a",))
    run(st, monkeypatch, lambda c: put(c))                       # PROBE is bound to dev-a
    st.routed_outputs[(DL, "someone")] = dict(datalogger_id=DL, tenant_id=TENANT, output_uid="someone")
    st.profile_history.append(dict(tenant_id=TENANT, code="p", mapping={}, changed_by="u1"))
    before_devices, before_history = copy.deepcopy(st.devices), copy.deepcopy(st.profile_history)
    gone = fresh(1)                                              # nothing of the first declaration remains
    run(st, monkeypatch, lambda c: put(c, gone))
    probe = st.declared_sensors[(DL, PROBE)]
    assert probe["declared"] is False and probe["state"] == "connected" and probe["device_urn"]
    assert all(o["declared"] is False for k, o in st.declared_outputs.items() if k[1] == PROBE) \
        and len([k for k in st.declared_outputs if k[1] == PROBE]) == 2
    assert (DL, METER) not in st.declared_sensors                # never placed: gone
    assert not [k for k in st.declared_outputs if k[1] == METER]
    assert st.devices == before_devices and st.profile_history == before_history
    assert (DL, "someone") in st.routed_outputs


def test_an_output_that_was_routed_is_kept_when_it_disappears(monkeypatch):
    st = seeded(devices=())
    doc = decl()
    run(st, monkeypatch, lambda c: put(c, doc))
    routed_uid = doc["sensors"][0]["outputs"][1]["outputUid"]
    never = doc["sensors"][0]["outputs"][0]["outputUid"]
    st.routed_outputs[(DL, routed_uid)] = dict(datalogger_id=DL, tenant_id=TENANT, output_uid=routed_uid)
    smaller = copy.deepcopy(doc)
    smaller["sensors"][0]["outputs"] = []
    run(st, monkeypatch, lambda c: put(c, smaller))
    assert (DL, PROBE, routed_uid) in st.declared_outputs
    assert st.declared_outputs[(DL, PROBE, routed_uid)]["declared"] is False
    assert (DL, PROBE, never) not in st.declared_outputs          # never routed, never assigned: gone
    assert (DL, PROBE) in st.declared_sensors


def test_a_sensor_with_a_routed_output_is_kept_even_when_pending(monkeypatch):
    st = seeded(devices=())
    doc = decl()
    run(st, monkeypatch, lambda c: put(c, doc))
    routed_uid = doc["sensors"][1]["outputs"][0]["outputUid"]
    st.routed_outputs[(DL, routed_uid)] = dict(datalogger_id=DL, tenant_id=TENANT, output_uid=routed_uid)
    run(st, monkeypatch, lambda c: put(c, fresh(1)))
    assert st.declared_sensors[(DL, METER)]["declared"] is False
    assert (DL, METER, routed_uid) in st.declared_outputs
    assert (DL, PROBE) not in st.declared_sensors


def test_an_assigned_output_of_a_declared_placed_sensor_is_kept_and_an_unassigned_one_is_not(monkeypatch):
    st = seeded(devices=())
    doc = decl()
    run(st, monkeypatch, lambda c: put(c, doc))
    a, b = (o["outputUid"] for o in doc["sensors"][0]["outputs"])
    row = st.declared_sensors[(DL, PROBE)]
    row.update(state="connected", external_id="inst-x", device_urn=f"urn:ngsi-ld:Device:{TENANT}:x",
               profile_code="inst-x")
    st.profiles["inst-x"] = {"tenant_id": TENANT, "instance_device_urn": row["device_urn"],
                             "mapping": {"measurements": []}, "metadata": {"linkOutputs": {a: "airTemperature"}}}
    smaller = copy.deepcopy(doc)
    smaller["sensors"][0]["outputs"] = []
    run(st, monkeypatch, lambda c: put(c, smaller))
    assert st.declared_outputs[(DL, PROBE, a)]["declared"] is False       # assigned: kept, undeclared
    assert (DL, PROBE, b) not in st.declared_outputs                      # unassigned and never routed
    assert st.declared_sensors[(DL, PROBE)]["state"] == "connected"


def test_a_placed_sensor_whose_profile_is_missing_keeps_its_outputs(monkeypatch):
    st = seeded(devices=())
    doc = decl()
    run(st, monkeypatch, lambda c: put(c, doc))
    st.declared_sensors[(DL, PROBE)].update(state="incomplete", external_id="inst-y", profile_code="inst-y")
    smaller = copy.deepcopy(doc)
    smaller["sensors"][0]["outputs"] = []
    run(st, monkeypatch, lambda c: put(c, smaller))
    assert len([k for k in st.declared_outputs if k[1] == PROBE]) == 2


def test_another_loggers_and_tenants_rows_are_untouched(monkeypatch):
    st = seeded(devices=())
    other_dl, other_tenant = "33333333-3333-3333-3333-333333333333", "tenant-b"
    seed_datalogger(st, dl_id=other_dl, tenant=other_tenant, username="dl_cccccccccccccccc")
    give_credential(st, other_dl, other_tenant, "nkz_dl_tenant-b-credential")
    run(st, monkeypatch, lambda c: put(c, decl(), cred="nkz_dl_tenant-b-credential"))
    other_before = {k: copy.deepcopy(v) for k, v in {**st.declared_sensors, **st.declared_outputs}.items()
                    if k[0] == other_dl}
    assert other_before
    run(st, monkeypatch, lambda c: put(c, decl()))
    run(st, monkeypatch, lambda c: put(c, fresh(0)))
    other_after = {k: v for k, v in {**st.declared_sensors, **st.declared_outputs}.items() if k[0] == other_dl}
    assert other_after == other_before


# -- round 2 ---------------------------------------------------------------------------------------

def test_a_reservation_after_the_snapshot_keeps_its_outputs_and_the_sensor_is_marked(monkeypatch):
    # F2: the declaration read the sensor as pending; `_reserve` committed an external id before the delete.
    import link_store
    from tests.telemetry_fakes import fake_db
    st = seeded(devices=())
    doc = decl()
    run(st, monkeypatch, lambda c: put(c, doc))
    snapshot_sensors = {uid: dict(row) for (dl, uid), row in st.declared_sensors.items()}
    snapshot_outputs = {(s, o): dict(row) for (dl, s, o), row in st.declared_outputs.items()}
    st.declared_sensors[(DL, METER)].update(external_id="meter-x", profile_code="inst-meter-x", state="incomplete")
    with fake_db(st)(TENANT) as conn:
        cur = conn.cursor()
        counts = link_store._prune_and_mark(cur, TENANT, DL, snapshot_sensors, snapshot_outputs, set(), set(),
                                            set(), set())
        mine = [k for k in conn.working["declared_outputs"] if k[1] == METER]
        assert mine and counts == (1, 2)       # only the PROBE (still pending, untouched) went; METER kept
        assert conn.working["declared_sensors"][(DL, METER)]["declared"] is False
        assert all(conn.working["declared_outputs"][k]["declared"] is False for k in mine)


def test_churned_output_uids_under_a_legacy_bound_sensor_do_not_accumulate(monkeypatch):
    # F6
    st = seeded(devices=("dev-a",))
    run(st, monkeypatch, lambda c: put(c))
    assert st.declared_sensors[(DL, PROBE)]["device_urn"]
    other_dl, other_tenant = "33333333-3333-3333-3333-333333333333", "tenant-b"
    seed_datalogger(st, dl_id=other_dl, tenant=other_tenant, username="dl_cccccccccccccccc")
    give_credential(st, other_dl, other_tenant, "nkz_dl_tenant-b-credential")
    run(st, monkeypatch, lambda c: put(c, decl(), cred="nkz_dl_tenant-b-credential"))
    other_before = {k: copy.deepcopy(v) for k, v in st.declared_outputs.items() if k[0] == other_dl}
    routed = decl()["sensors"][0]["outputs"][1]["outputUid"]
    st.routed_outputs[(DL, routed)] = dict(datalogger_id=DL, tenant_id=TENANT, output_uid=routed)
    last = None
    for _ in range(4):
        last = decl()
        for out in last["sensors"][0]["outputs"]:
            out["outputUid"] = str(uuid.uuid4())
        run(st, monkeypatch, lambda c, last=last: put(c, last))
    mine = {k[2] for k in st.declared_outputs if k[0] == DL and k[1] == PROBE}
    assert mine == {o["outputUid"] for o in last["sensors"][0]["outputs"]} | {routed}
    assert st.declared_outputs[(DL, PROBE, routed)]["declared"] is False
    assert {k: v for k, v in st.declared_outputs.items() if k[0] == other_dl} == other_before
