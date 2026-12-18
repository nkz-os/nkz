"""Satellite scene history is switched on per tenant with two lists, one step each.

List 1 (TELEMETRY_SATELLITE_HISTORY_TENANTS) adds the scene subscription; list 2
(TELEMETRY_VEGETATION_INDEX_RETIRED_TENANTS) then drops the VegetationIndex one. Only
those two deletes belong to the switch: by exact id, at most one tenant per pass, and
every other tenant's pass stays read-only. Driven through a paginated fake broker.
"""
import logging
import os
import sys
from unittest.mock import MagicMock, patch

import pytest

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_SVC_DIR = os.path.normpath(os.path.join(_TEST_DIR, ".."))
if _SVC_DIR not in sys.path:
    sys.path.insert(0, _SVC_DIR)

from telemetry_worker import subscription_manager as sm  # noqa: E402

A, B, C = "tenant-a", "tenant-b", "tenant-c"
FOREIGN = 22  # more than Orion's default page of 20, over several of our pages


def _def(description):
    return next(d for d in sm.SUBSCRIPTIONS + [sm.SCENE_HISTORY_SUBSCRIPTION]
                if d["description"] == description)


SCENE_ID = sm._subscription_id(_def(sm.SCENE_HISTORY_DESCRIPTION))
VI_ID = sm._subscription_id(_def(sm.VEGETATION_INDEX_DESCRIPTION))


def _resp(status, body=None):
    r = MagicMock()
    r.status_code = status
    r.text = ""
    r.json.return_value = body
    r.raise_for_status = MagicMock()
    return r


def _live(sub_id, description, active=True):
    d = _def(description) if description in {s["description"] for s in sm.SUBSCRIPTIONS} | {
        sm.SCENE_HISTORY_DESCRIPTION} else None
    uri = d["notification"]["endpoint"]["uri"] if d else "http://elsewhere/notify"
    return {"id": sub_id, "description": description,
            "status": "active" if active else "paused", "isActive": active,
            "notification": {"endpoint": {"uri": uri}}}


def _today():
    return {sm._subscription_id(d): _live(sm._subscription_id(d), d["description"])
            for d in sm.SUBSCRIPTIONS}


def _foreign(tenant):
    return {f"urn:ngsi-ld:Subscription:other:{tenant}:{i}":
            _live(f"urn:ngsi-ld:Subscription:other:{tenant}:{i}", f"Other {i}")
            for i in range(FOREIGN)}


class Broker:
    """Subscriptions per tenant; records every write as (method, tenant, id)."""

    def __init__(self, tenants):
        self.subs = {t: {**_foreign(t), **subs} for t, subs in tenants.items()}
        self.writes = []
        self.listings = {}  # tenant -> listings started (offset 0) in the last pass
        self.delete_status = 204
        self.failing_listings = set()  # tenants whose listing answers 503

    @staticmethod
    def _tenant(headers):
        return headers.get("NGSILD-Tenant") or headers.get("Fiware-Service")

    def get(self, url, headers=None, params=None, **kwargs):
        tenant = self._tenant(headers)
        rows = list(self.subs[tenant].values())
        offset, limit = params["offset"], params["limit"]
        if offset == 0:
            self.listings[tenant] = self.listings.get(tenant, 0) + 1
        if tenant in self.failing_listings:
            r = _resp(503)
            r.raise_for_status.side_effect = sm.requests.HTTPError("503")
            return r
        return _resp(200, rows[offset:offset + limit])

    def post(self, url, json=None, headers=None, **kwargs):
        tenant = self._tenant(headers)
        self.writes.append(("POST", tenant, json["id"]))
        self.subs[tenant][json["id"]] = _live(json["id"], json["description"])
        return _resp(201)

    def patch(self, url, headers=None, **kwargs):
        self.writes.append(("PATCH", self._tenant(headers), url.rsplit("/", 1)[-1]))
        return _resp(204)

    def delete(self, url, headers=None, **kwargs):
        tenant, sub_id = self._tenant(headers), url.rsplit("/", 1)[-1]
        self.writes.append(("DELETE", tenant, sub_id))
        if self.delete_status in (200, 204):
            self.subs[tenant].pop(sub_id, None)
        return _resp(self.delete_status)

    def ids(self, tenant):
        return {i for i in self.subs[tenant] if ":other:" not in i}


@pytest.fixture
def run(monkeypatch):
    monkeypatch.setattr(sm, "INTERNAL_SERVICE_SECRET", "")
    monkeypatch.setattr(sm, "ORION_PAGE_SIZE", 7)
    monkeypatch.setattr(sm, "_FIRST_SEEN", {})
    monkeypatch.setattr(sm, "_PENDING", {})

    def _run(broker, history="", retired="", active=None):
        monkeypatch.setenv(sm.SATELLITE_HISTORY_TENANTS_ENV, history)
        monkeypatch.setenv(sm.VEGETATION_INDEX_RETIRED_TENANTS_ENV, retired)
        monkeypatch.setattr(sm, "_get_active_tenants", lambda: list(active or broker.subs))
        monkeypatch.setattr(sm, "_read_active_tenants", lambda: list(active or broker.subs))
        broker.writes.clear()
        broker.listings.clear()
        with patch.object(sm.requests, "get", side_effect=broker.get), \
             patch.object(sm.requests, "post", side_effect=broker.post), \
             patch.object(sm.requests, "patch", side_effect=broker.patch), \
             patch.object(sm.requests, "delete", side_effect=broker.delete), \
             patch("common.subscription_health.requests.patch", side_effect=broker.patch):
            sm.ensure_subscriptions_for_all_tenants.retry_with(stop=lambda *_: True)()
        return list(broker.writes)
    return _run


def _with(tenant_subs, *extra):
    out = dict(tenant_subs)
    for sub_id, sub in extra:  # sub: a live subscription, or a description
        out[sub_id] = sub if isinstance(sub, dict) else _live(sub_id, sub)
    return out


def _scene(active=True):
    return SCENE_ID, _live(SCENE_ID, sm.SCENE_HISTORY_DESCRIPTION, active)


# ---- lists -------------------------------------------------------------------

def test_both_lists_are_empty_by_default_and_trim_names(monkeypatch):
    monkeypatch.delenv(sm.SATELLITE_HISTORY_TENANTS_ENV, raising=False)
    monkeypatch.delenv(sm.VEGETATION_INDEX_RETIRED_TENANTS_ENV, raising=False)
    assert sm.satellite_history_tenants() == frozenset()
    assert sm.vegetation_index_retired_tenants() == frozenset()
    monkeypatch.setenv(sm.VEGETATION_INDEX_RETIRED_TENANTS_ENV, " tenant-a , ,tenant-b")
    assert sm.vegetation_index_retired_tenants() == {"tenant-a", "tenant-b"}


@pytest.mark.parametrize("h, r, state", [
    (False, False, sm.STATE_NONE), (True, False, sm.STATE_HISTORY),
    (True, True, sm.STATE_RETIRED), (False, True, sm.STATE_INVALID),
])
def test_the_four_states(h, r, state):
    assert sm.satellite_state(A, frozenset({A} if h else ()), frozenset({A} if r else ())) == state


def test_vegetation_index_is_never_retired_or_replaced():
    assert sm.VEGETATION_INDEX_DESCRIPTION not in sm.RETIRED_DESCRIPTIONS
    assert sm.VEGETATION_INDEX_DESCRIPTION not in sm.REPLACED_DESCRIPTIONS
    assert sm.VEGETATION_INDEX_DESCRIPTION not in sm.REPLACED_DESCRIPTIONS.values()
    assert sm.SCENE_HISTORY_SUBSCRIPTION not in sm.SUBSCRIPTIONS


def test_the_scene_subscription_has_no_throttling_and_normalized_format():
    d = _def(sm.SCENE_HISTORY_DESCRIPTION)
    assert "throttling" not in d and "notificationTrigger" not in d
    assert d["entities"] == [{"type": "EOSatelliteImagery"}]
    assert d["notification"]["format"] == "normalized"
    assert d["notification"]["endpoint"]["uri"] == sm.NOTIFICATION_URL


# ---- (1) one pass per state ----------------------------------------------------

def test_empty_lists_change_nothing_anywhere(run):
    broker = Broker({A: _today(), B: _today()})
    assert run(broker) == []


def test_list_1_only_adds_the_scene_subscription(run):
    broker = Broker({A: _today(), B: _today()})
    assert run(broker, history=A) == [("POST", A, SCENE_ID)]
    assert VI_ID in broker.ids(A)


def test_lists_1_and_2_drop_vegetation_index_once_the_scene_one_is_active(run):
    broker = Broker({A: _with(_today(), _scene()), B: _today()})
    assert run(broker, history=A, retired=A) == [("DELETE", A, VI_ID)]


def test_both_lists_in_one_commit_never_create_and_delete_in_the_same_pass(run):
    broker = Broker({A: _today(), B: _today()})
    assert run(broker, history=A, retired=A) == [("POST", A, SCENE_ID)]
    assert VI_ID in broker.ids(A)
    assert run(broker, history=A, retired=A) == [("DELETE", A, VI_ID)]  # next pass


def test_a_paused_scene_subscription_keeps_vegetation_index(run, caplog):
    broker = Broker({A: _with(_today(), _scene(active=False))})
    with caplog.at_level(logging.WARNING):
        writes = run(broker, history=A, retired=A)
    assert ("DELETE", A, VI_ID) not in writes
    assert "scene subscription not active" in caplog.text


def test_list_2_alone_deletes_nothing_and_is_an_error(run, caplog):
    broker = Broker({A: _with(_today(), _scene())})
    with caplog.at_level(logging.ERROR):
        assert run(broker, retired=A) == []
    assert SCENE_ID in broker.ids(A) and VI_ID in broker.ids(A)
    assert "not in TELEMETRY_SATELLITE_HISTORY_TENANTS" in caplog.text


def test_list_2_alone_still_ensures_vegetation_index(run):
    subs = _today()
    del subs[VI_ID]
    broker = Broker({A: subs})
    assert run(broker, retired=A) == [("POST", A, VI_ID)]


# ---- cap: one tenant's switch delete per pass -------------------------------------

def test_two_tenants_due_for_a_delete_get_none_and_an_error(run, caplog):
    broker = Broker({A: _with(_today(), _scene()), B: _with(_today(), _scene())})
    with caplog.at_level(logging.ERROR):
        assert run(broker) == []  # list 1 emptied by mistake
    assert "2 tenants due for a subscription delete" in caplog.text
    assert SCENE_ID in broker.ids(A) and SCENE_ID in broker.ids(B)


def test_one_tenant_due_gets_its_delete(run):
    broker = Broker({A: _with(_today(), _scene()), B: _today()})
    assert run(broker) == [("DELETE", A, SCENE_ID)]  # control for the cap


def test_the_cap_counts_deletes_not_listed_tenants(run):
    converged = {k: v for k, v in _with(_today(), _scene()).items() if k != VI_ID}
    broker = Broker({A: converged, B: _with(_today(), _scene())})
    assert run(broker, history=f"{A},{B}", retired=f"{A},{B}") == [("DELETE", B, VI_ID)]


def test_a_failed_listing_blocks_every_switch_delete_in_that_pass(run, caplog):
    # List 1 emptied by mistake; A's listing fails, so only B seems due.
    broker = Broker({A: _with(_today(), _scene()), B: _with(_today(), _scene())})
    broker.failing_listings.add(A)
    with caplog.at_level(logging.ERROR):
        assert run(broker) == []
    assert "listing failed for 1 tenants" in caplog.text
    assert SCENE_ID in broker.ids(A) and SCENE_ID in broker.ids(B)
    broker.failing_listings.clear()
    assert run(broker) == []  # next pass sees both: still capped


def test_without_a_failed_listing_the_one_due_tenant_gets_its_delete(run):
    broker = Broker({A: _today(), B: _with(_today(), _scene())})  # control
    assert run(broker) == [("DELETE", B, SCENE_ID)]


def test_mixed_deletes_over_two_tenants_are_capped_too(run):
    broker = Broker({A: _with(_today(), _scene()), B: _with(_today(), _scene())})
    assert run(broker, history=B, retired=B) == []  # A back to none, B to retired


# ---- unknown names -----------------------------------------------------------------

def test_unknown_or_inactive_names_are_ignored_with_a_warning(run, caplog):
    broker = Broker({A: _today()})
    with caplog.at_level(logging.WARNING):
        assert run(broker, history="ghost", retired="ghost") == []
    assert "unknown or inactive tenant 'ghost'" in caplog.text


def test_an_inactive_listed_tenant_is_not_reconciled_at_all(run):
    broker = Broker({A: _today(), B: _with(_today(), _scene())})
    assert run(broker, history=B, retired=B, active=[A]) == []


# ---- (3) the other tenants stay read-only ---------------------------------------------

@pytest.mark.parametrize("start, h, r", [
    ("today", A, ""),             # none -> 1
    ("scene", A, A),              # 1 -> 1+2
    ("retired", A, ""),           # 1+2 -> 1
    ("scene", "", ""),            # 1 -> none
])
def test_every_transition_writes_only_on_its_tenant(run, start, h, r):
    subs = {"today": _today(), "scene": _with(_today(), _scene()),
            "retired": {k: v for k, v in _with(_today(), _scene()).items() if k != VI_ID}}[start]
    broker = Broker({A: subs, B: _today(), C: _today()})
    writes = run(broker, history=h, retired=r)
    assert len(writes) == 1 and writes[0][1] == A


def test_the_read_only_check_does_see_writes_elsewhere(run):
    missing = _today()
    del missing[next(iter(missing))]
    broker = Broker({A: _today(), B: missing})
    assert [w[:2] for w in run(broker)] == [("POST", B)]  # control


# ---- (4) switching back, two symmetric steps -------------------------------------------

def test_round_trip_restores_todays_subscriptions_one_write_per_step(run):
    broker = Broker({A: _today(), B: _today()})
    before = broker.ids(A)
    seen = []
    for h, r in [(A, ""), (A, A), (A, ""), ("", "")]:
        seen.append(run(broker, history=h, retired=r))
    assert seen == [[("POST", A, SCENE_ID)], [("DELETE", A, VI_ID)],
                    [("POST", A, VI_ID)], [("DELETE", A, SCENE_ID)]]
    assert broker.ids(A) == before


# ---- (5) restarts and broker failures ------------------------------------------------

@pytest.mark.parametrize("h, r", [("", ""), (A, ""), (A, A), ("", A)])
def test_once_converged_more_passes_write_nothing(run, h, r):
    broker = Broker({A: _with(_today(), _scene()), B: _today()})
    run(broker, history=h, retired=r)
    run(broker, history=h, retired=r)
    assert run(broker, history=h, retired=r) == []


def test_a_lost_scene_subscription_in_1_plus_2_is_recreated_without_vegetation_index(run):
    converged = {k: v for k, v in _with(_today(), _scene()).items() if k not in (VI_ID, SCENE_ID)}
    broker = Broker({A: converged})
    assert run(broker, history=A, retired=A) == [("POST", A, SCENE_ID)]
    assert VI_ID not in broker.ids(A)


def test_a_failed_delete_is_an_error_and_the_next_pass_completes_it(run, caplog):
    broker = Broker({A: _with(_today(), _scene())})
    broker.delete_status = 503
    with caplog.at_level(logging.ERROR):
        assert run(broker, history=A, retired=A) == [("DELETE", A, VI_ID)]
    assert "retried next pass" in caplog.text
    assert VI_ID in broker.ids(A)
    broker.delete_status = 204
    assert run(broker, history=A, retired=A) == [("DELETE", A, VI_ID)]
    assert VI_ID not in broker.ids(A)


def test_a_foreign_subscription_with_the_vegetation_index_description_is_kept(run):
    foreign = "urn:ngsi-ld:Subscription:someone-else:vi"
    broker = Broker({A: _with(_today(), _scene(), (foreign, sm.VEGETATION_INDEX_DESCRIPTION))})
    run(broker, history=A, retired=A)
    assert foreign in broker.subs[A]


# ---- one listing per tenant and pass for the reconcile ------------------------------

# Two listings per tenant and pass, as before this switch: the legacy port-8080 cleanup
# and the reconcile; the switch adds none.
LISTINGS_PER_TENANT = 2


@pytest.mark.parametrize("h, r", [("", ""), (A, ""), (A, A), ("", A)])
def test_the_switch_adds_no_listing(run, h, r):
    broker = Broker({A: _with(_today(), _scene()), B: _today()})
    run(broker, history=h, retired=r)
    assert broker.listings == {A: LISTINGS_PER_TENANT, B: LISTINGS_PER_TENANT}


def test_the_listing_count_does_see_an_extra_listing(run, monkeypatch):
    broker = Broker({A: _today()})
    real = sm._cleanup_broken_subscriptions

    def cleanup_twice(tenant_id):  # control: one more listing per tenant
        real(tenant_id)
        sm._fetch_all_subscriptions(sm._make_headers(tenant_id))

    monkeypatch.setattr(sm, "_cleanup_broken_subscriptions", cleanup_twice)
    run(broker)
    assert broker.listings == {A: LISTINGS_PER_TENANT + 1}
