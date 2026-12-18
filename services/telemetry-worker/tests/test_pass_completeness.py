""""Complete" releases the start pass to the hourly rhythm and lets the geometry
backfill list, so it must mean every declared subscription of every tenant is armed:
a create, a refresh or a re-arm the broker refused leaves the pass incomplete, and a
tenant list that could not be read reconciles nothing (it does not fall back to the
default tenant, which the broker would then create)."""

import os
import sys
from unittest.mock import MagicMock, patch

import pytest

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_SVC_DIR = os.path.normpath(os.path.join(_TEST_DIR, ".."))
_SERVICES_DIR = os.path.normpath(os.path.join(_SVC_DIR, ".."))
for _p in [_SVC_DIR, _SERVICES_DIR]:
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

import common.subscription_health as health  # noqa: E402
import telemetry_worker.subscription_manager as sm  # noqa: E402

TENANT = "tenant-a"


def _resp(status, body=None):
    r = MagicMock()
    r.status_code = status
    r.json.return_value = body if body is not None else {}
    r.text = ""
    r.raise_for_status.return_value = None
    return r


def _declared(status="active"):
    return [{"id": sm._subscription_id(s), "type": "Subscription", "description": s["description"],
             "status": status, "isActive": status == "active"}
            for s in sm.subscriptions_for_tenant(sm.STATE_NONE)]


@pytest.fixture
def one_tenant(monkeypatch):
    monkeypatch.setattr(sm, "_read_active_tenants", lambda: [TENANT])
    monkeypatch.setattr(sm, "_get_active_tenants", lambda: [TENANT])
    return sm.ensure_subscriptions_for_all_tenants.retry_with(stop=lambda *_: True)


@pytest.mark.parametrize("status,complete", [(503, False), (400, False), (201, True)])
def test_a_create_the_broker_refuses_leaves_the_pass_incomplete(one_tenant, status, complete):
    with patch.object(sm.requests, "get", return_value=_resp(200, [])), \
            patch.object(sm.requests, "post", return_value=_resp(status)) as post, \
            patch.object(sm.requests, "delete"):
        assert one_tenant() is complete
    assert post.call_count == len(sm.subscriptions_for_tenant(sm.STATE_NONE))


@pytest.mark.parametrize("status,complete", [(500, False), (204, True)])
def test_a_refresh_the_broker_refuses_leaves_the_pass_incomplete(one_tenant, monkeypatch, status, complete):
    monkeypatch.setattr(sm, "_matches_are_stale", lambda subs, tenant_id: True)
    with patch.object(sm.requests, "get", return_value=_resp(200, _declared())), \
            patch.object(sm.requests, "patch", return_value=_resp(status)) as refresh, \
            patch.object(sm.requests, "post") as post, patch.object(sm.requests, "delete"):
        assert one_tenant() is complete
    assert refresh.called and not post.called


@pytest.mark.parametrize("status,complete", [(500, False), (204, True)])
def test_a_paused_subscription_that_cannot_be_rearmed_leaves_the_pass_incomplete(
        one_tenant, monkeypatch, status, complete):
    monkeypatch.setattr(sm, "_matches_are_stale", lambda subs, tenant_id: False)
    with patch.object(sm.requests, "get", return_value=_resp(200, _declared("paused"))), \
            patch.object(health.requests, "patch", return_value=_resp(status)) as rearm, \
            patch.object(sm.requests, "post") as post, patch.object(sm.requests, "delete"):
        assert one_tenant() is complete
    assert rearm.called and not post.called


def test_armed_subscriptions_make_a_complete_pass(one_tenant, monkeypatch):
    monkeypatch.setattr(sm, "_matches_are_stale", lambda subs, tenant_id: False)
    with patch.object(sm.requests, "get", return_value=_resp(200, _declared())), \
            patch.object(health.requests, "patch") as rearm, \
            patch.object(sm.requests, "post") as post, patch.object(sm.requests, "delete"):
        assert one_tenant() is True
    assert not rearm.called and not post.called


def test_a_tenant_list_that_cannot_be_read_reconciles_nothing(monkeypatch):
    def unreadable():
        raise OSError("connection refused")

    monkeypatch.setattr(sm, "_read_active_tenants", unreadable)
    run = sm.ensure_subscriptions_for_all_tenants.retry_with(stop=lambda *_: True)
    with patch.object(sm.requests, "get", return_value=_resp(200, [])) as get, \
            patch.object(sm.requests, "post") as post:
        assert run() is False
    assert not get.called and not post.called  # the default tenant is not created
