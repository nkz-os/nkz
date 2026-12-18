"""A tenant Orion has never seen (no entity and no subscription yet) answers a
subscription listing with 404 NonExistingTenant. That means "no subscriptions yet":
the reconcile goes on and creates them, and the first create makes Orion create the
tenant. Treated as a failure, the tenant got no subscription until something else
created it in Orion, and its first readings had nowhere to go."""

import os
import sys
from unittest.mock import MagicMock, patch

import pytest
import requests

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_SVC_DIR = os.path.normpath(os.path.join(_TEST_DIR, ".."))
_SERVICES_DIR = os.path.normpath(os.path.join(_SVC_DIR, ".."))
for _p in [_SVC_DIR, _SERVICES_DIR]:
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

import telemetry_worker.subscription_manager as sm  # noqa: E402


def _resp(status, body):
    r = MagicMock()
    r.status_code = status
    if isinstance(body, Exception):
        r.json.side_effect = body
    else:
        r.json.return_value = body
    r.text = str(body)[:200]
    if status >= 400:
        r.raise_for_status.side_effect = requests.HTTPError(f"{status} Client Error", response=r)
    else:
        r.raise_for_status.return_value = None
    return r


def _problem(kind):
    return {"type": f"https://uri.etsi.org/ngsi-ld/errors/{kind}", "title": "x", "detail": "tenant1"}


def test_a_tenant_orion_has_not_seen_has_no_subscriptions_yet():
    with patch.object(sm.requests, "get", return_value=_resp(404, _problem("NonExistingTenant"))):
        assert sm._fetch_all_subscriptions(sm._make_headers("tenant1")) == []


@pytest.mark.parametrize("body", [
    _problem("ResourceNotFound"),
    {"detail": "no type"},
    ValueError("not JSON"),
    ["NonExistingTenant"],
])
def test_any_other_404_still_fails(body):
    with patch.object(sm.requests, "get", return_value=_resp(404, body)):
        with pytest.raises(requests.HTTPError):
            sm._fetch_all_subscriptions(sm._make_headers("tenant1"))


def test_other_errors_still_fail():
    with patch.object(sm.requests, "get", return_value=_resp(500, _problem("NonExistingTenant"))):
        with pytest.raises(requests.HTTPError):
            sm._fetch_all_subscriptions(sm._make_headers("tenant1"))


def test_the_reconcile_creates_the_subscriptions_of_a_tenant_orion_has_not_seen():
    with patch.object(sm.requests, "get", return_value=_resp(404, _problem("NonExistingTenant"))), \
            patch.object(sm.requests, "post", return_value=_resp(201, {})) as post, \
            patch.object(sm.requests, "delete") as delete:
        due = sm._ensure_tenant_subscriptions("tenant1")
    assert due is not None  # reconciled: the start pass can complete
    created = {c.kwargs["json"]["id"] for c in post.call_args_list}
    assert created == {sm._subscription_id(s) for s in sm.subscriptions_for_tenant(sm.STATE_NONE)}
    assert not delete.called


def test_a_tenant_that_vanishes_mid_listing_still_fails():
    """Only a first page can say "no such tenant": later, a partial list would pass for whole."""
    pages = [_resp(200, [{"id": f"urn:ngsi-ld:Subscription:x-{i}"} for i in range(sm.ORION_PAGE_SIZE)]),
             _resp(404, _problem("NonExistingTenant"))]
    with patch.object(sm.requests, "get", side_effect=pages):
        with pytest.raises(requests.HTTPError):
            sm._fetch_all_subscriptions(sm._make_headers("tenant1"))
