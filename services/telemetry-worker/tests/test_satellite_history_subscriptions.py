"""Satellite scene history is switched on per tenant (TELEMETRY_SATELLITE_HISTORY_TENANTS).

A listed tenant gets the scene subscription and loses the VegetationIndex one; any other
tenant keeps today's pair. Deploying with the list empty changes nothing, removing a
tenant restores today's state, and both are deleted by exact id only.
"""
import os
import sys
from unittest.mock import MagicMock, patch

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_SVC_DIR = os.path.normpath(os.path.join(_TEST_DIR, ".."))
if _SVC_DIR not in sys.path:
    sys.path.insert(0, _SVC_DIR)

from telemetry_worker import subscription_manager as sm  # noqa: E402

TENANT = "tenant-a"


def _def(description):
    return next(d for d in sm.SUBSCRIPTIONS + [sm.SCENE_HISTORY_SUBSCRIPTION]
                if d["description"] == description)


SCENE_ID = sm._subscription_id(_def(sm.SCENE_HISTORY_DESCRIPTION))
VI_ID = sm._subscription_id(_def(sm.VEGETATION_INDEX_DESCRIPTION))


class Broker:
    """One tenant's subscriptions: POST adds, DELETE removes, listing returns what is there."""

    def __init__(self, subs):
        self.subs = {s["id"]: s for s in subs}
        self.posted, self.deleted = [], []

    def listing(self, headers):
        return list(self.subs.values())

    def post(self, url, json=None, **kwargs):
        self.posted.append(json["id"])
        self.subs[json["id"]] = {
            "id": json["id"], "description": json["description"], "status": "active",
            "notification": {"endpoint": {"uri": json["notification"]["endpoint"]["uri"]}},
        }
        return _resp(201)

    def delete(self, url, **kwargs):
        sub_id = url.rsplit("/", 1)[-1]
        self.deleted.append(sub_id)
        self.subs.pop(sub_id, None)
        return _resp(204)


def _resp(status):
    r = MagicMock()
    r.status_code = status
    r.text = ""
    return r


def _live(description, sub_id=None):
    d = _def(description)
    return {
        "id": sub_id or sm._subscription_id(d), "description": description, "status": "active",
        "notification": {"endpoint": {"uri": d["notification"]["endpoint"]["uri"]}},
    }


def _today():
    """Every subscription a tenant has today (the VegetationIndex one included)."""
    return [_live(d["description"]) for d in sm.SUBSCRIPTIONS]


def _reconcile(monkeypatch, broker, listed):
    monkeypatch.setenv(sm.SATELLITE_HISTORY_TENANTS_ENV, listed)
    monkeypatch.setattr(sm, "INTERNAL_SERVICE_SECRET", "")
    monkeypatch.setattr(sm, "_fetch_all_subscriptions", broker.listing)
    monkeypatch.setattr(sm, "reactivate_if_paused", lambda *a, **k: None)
    with patch.object(sm.requests, "post", side_effect=broker.post), \
         patch.object(sm.requests, "patch", side_effect=lambda *a, **k: _resp(204)), \
         patch.object(sm.requests, "delete", side_effect=broker.delete):
        sm._ensure_tenant_subscriptions(TENANT)


def test_the_list_is_empty_by_default_and_trims_names(monkeypatch):
    monkeypatch.delenv(sm.SATELLITE_HISTORY_TENANTS_ENV, raising=False)
    assert sm.satellite_history_tenants() == frozenset()
    monkeypatch.setenv(sm.SATELLITE_HISTORY_TENANTS_ENV, " tenant-a , ,tenant-b")
    assert sm.satellite_history_tenants() == {"tenant-a", "tenant-b"}


def test_deploying_with_an_empty_list_changes_nothing(monkeypatch):
    broker = Broker(_today())
    _reconcile(monkeypatch, broker, "")
    assert broker.posted == [] and broker.deleted == []


def test_a_listed_tenant_gets_the_scene_subscription_and_loses_vegetation_index(monkeypatch):
    broker = Broker(_today())
    _reconcile(monkeypatch, broker, f"other,{TENANT}")
    assert broker.posted == [SCENE_ID]
    assert broker.deleted == [VI_ID]


def test_a_foreign_subscription_with_the_vegetation_index_description_is_kept(monkeypatch):
    foreign = _live(sm.VEGETATION_INDEX_DESCRIPTION, sub_id="urn:ngsi-ld:Subscription:someone-else:vi")
    broker = Broker(_today() + [foreign])
    _reconcile(monkeypatch, broker, TENANT)
    assert foreign["id"] in broker.subs
    assert broker.deleted == [VI_ID]


def test_outside_the_list_only_the_scene_subscription_is_removed(monkeypatch):
    broker = Broker(_today() + [_live(sm.SCENE_HISTORY_DESCRIPTION)])
    _reconcile(monkeypatch, broker, "other")
    assert broker.deleted == [SCENE_ID]
    assert broker.posted == []
    assert set(broker.subs) == {s["id"] for s in _today()}


def test_switching_on_and_back_off_restores_todays_state(monkeypatch):
    broker = Broker(_today())
    before = set(broker.subs)
    _reconcile(monkeypatch, broker, TENANT)
    assert set(broker.subs) == (before - {VI_ID}) | {SCENE_ID}
    _reconcile(monkeypatch, broker, "")
    assert set(broker.subs) == before


def test_a_second_pass_while_listed_does_nothing(monkeypatch):
    broker = Broker(_today())
    _reconcile(monkeypatch, broker, TENANT)
    broker.posted.clear(), broker.deleted.clear()
    _reconcile(monkeypatch, broker, TENANT)
    assert broker.posted == [] and broker.deleted == []


def test_the_scene_subscription_has_no_throttling_and_normalized_format():
    d = _def(sm.SCENE_HISTORY_DESCRIPTION)
    assert "throttling" not in d
    assert d["entities"] == [{"type": "EOSatelliteImagery"}]
    assert d["notification"]["format"] == "normalized"
    assert d["notification"]["endpoint"]["uri"] == sm.NOTIFICATION_URL
    assert "notificationTrigger" not in d


def test_subscriptions_is_what_an_unlisted_tenant_has(monkeypatch):
    monkeypatch.delenv(sm.SATELLITE_HISTORY_TENANTS_ENV, raising=False)
    assert sm.subscriptions_for_tenant(TENANT) == (list(sm.SUBSCRIPTIONS), [sm.SCENE_HISTORY_SUBSCRIPTION])
    assert sm.SCENE_HISTORY_SUBSCRIPTION not in sm.SUBSCRIPTIONS
