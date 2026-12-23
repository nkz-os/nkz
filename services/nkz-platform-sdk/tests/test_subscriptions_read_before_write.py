"""ensure_all reads before it writes; remove_all deletes only what the listing shows.

The hourly pass used to POST (409) and PATCH every declared subscription in every
tenant, and DELETE (404) it in every tenant without the module, whether or not
anything was wrong. Now a subscription that already matches its declaration and is
firing gets no write, and every case the read cannot settle (read failed, unknown
shape, not readable yet) falls back to the write the registrar always made.
"""

import copy

import httpx
import pytest
import respx
from httpx import Response

from nkz_platform_sdk import subscriptions as subs_mod
from nkz_platform_sdk.subscriptions import SubscriptionRegistrar

ORION = "http://orion-ld-service:1026"
SUBS_URL = f"{ORION}/ngsi-ld/v1/subscriptions"
CTX = "http://ctx.example/ngsi-ld-context.json"
NOTIFY = "http://crop-health-api-service:8000/api/crop-health/webhooks/orion"
SUB_ID = "urn:ngsi-ld:Subscription:crop-health:EOProduct"
NON_EXISTING_TENANT = {
    "type": "https://uri.etsi.org/ngsi-ld/errors/NonExistingTenant",
    "title": "No such tenant",
}


def registrar(watched=("productType", "dateObserved")) -> SubscriptionRegistrar:
    return SubscriptionRegistrar(
        orion_url=ORION,
        notification_url=NOTIFY,
        module_name="crop-health",
        context_url=CTX,
        internal_secret="s3",
        derived_tokens=True,
        subscriptions=[{"type": "EOProduct", "throttling": 30,
                        "watched_attributes": list(watched) if watched else None}],
    )


def as_orion(reg: SubscriptionRegistrar, tenant: str = "tenant-a") -> dict:
    """The declared subscription as Orion returns it: its body plus what the broker adds."""
    got = copy.deepcopy(reg._body(reg._subs[0], tenant))
    got["status"] = "active"
    got["createdAt"] = "2026-12-01T10:00:00.000Z"
    got["modifiedAt"] = "2026-12-20T10:00:00.000Z"
    got["notification"].update({
        "status": "ok", "timesSent": 12, "timesFailed": 0,
        "lastNotification": "2026-12-23T09:00:00.000Z",
        "lastSuccess": "2026-12-23T09:00:00.000Z",
    })
    return got


def get_route(**kwargs):
    return respx.get(f"{SUBS_URL}/{SUB_ID}").mock(**kwargs)


def patch_route():
    return respx.patch(f"{SUBS_URL}/{SUB_ID}").mock(return_value=Response(204))


def post_route(status=409):
    headers = {"Location": f"/ngsi-ld/v1/subscriptions/{SUB_ID}"} if status == 201 else None
    return respx.post(SUBS_URL).mock(return_value=Response(status, headers=headers))


# ── unchanged: no write ────────────────────────────────────────────────────────


def _unwrapped_entities(g):
    g["entities"] = g["entities"][0]


def _swapped_watched(g):
    g["watchedAttributes"] = list(reversed(g["watchedAttributes"]))


def _unwrapped_receiver_info(g):
    g["notification"]["endpoint"]["receiverInfo"] = g["notification"]["endpoint"]["receiverInfo"][0]


def _replica_failed_status(g):
    # notification.status is kept per broker replica (measured: "failed" on the replica
    # that delivered, "ok" on the other); it says nothing about whether it fires.
    g["notification"]["status"] = "failed"


def _default_format_and_accept(g):
    del g["notification"]["format"]
    del g["notification"]["endpoint"]["accept"]


def _float_throttling(g):
    g["throttling"] = 30.0


def _no_status(g):
    del g["status"]


@pytest.mark.asyncio
@respx.mock
@pytest.mark.parametrize("shape", [
    None, _unwrapped_entities, _swapped_watched, _unwrapped_receiver_info,
    _replica_failed_status, _default_format_and_accept, _float_throttling, _no_status,
])
async def test_matching_and_firing_subscription_gets_no_write(shape):
    reg = registrar()
    got = as_orion(reg)
    if shape:
        shape(got)
    get = get_route(return_value=Response(200, json=got))
    post, patch = post_route(), patch_route()
    result = await reg.ensure_all(["tenant-a"])
    assert get.call_count == 1
    assert not post.called and not patch.called
    assert result["unchanged"] == 1 and result["converged"] == 1 and result["skipped"] == 1
    assert result["errors"] == []


@pytest.mark.asyncio
@respx.mock
async def test_single_watched_attribute_unwrapped_to_a_string_is_equal():
    reg = registrar(watched=("productType",))
    got = as_orion(reg)
    got["watchedAttributes"] = "productType"
    get = get_route(return_value=Response(200, json=got))
    post, patch = post_route(), patch_route()
    result = await reg.ensure_all(["tenant-a"])
    assert get.call_count == 1 and not post.called and not patch.called
    assert result["unchanged"] == 1


# ── differs or not firing: PATCH, never POST ───────────────────────────────────


def _set(path, value):
    def apply(g):
        node = g
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = value
    apply.__name__ = ".".join(path)
    return apply


def _drop(path):
    def apply(g):
        node = g
        for key in path[:-1]:
            node = node[key]
        del node[path[-1]]
    apply.__name__ = "drop " + ".".join(path)
    return apply


def _extra_master_secret(g):
    g["notification"]["endpoint"]["receiverInfo"].append(
        {"key": "X-Internal-Service-Secret", "value": "s3"})


def _undeclared_notification_attributes(g):
    g["notification"]["attributes"] = ["productType"]


def _undeclared_endpoint_member(g):
    g["notification"]["endpoint"]["notifierInfo"] = [{"key": "MQTT-Version", "value": "mqtt5.0"}]


@pytest.mark.asyncio
@respx.mock
@pytest.mark.parametrize("change", [
    _set(("throttling",), 60),
    _drop(("throttling",)),
    _set(("entities",), [{"type": "AgriParcel"}]),
    _set(("entities",), [{"type": "https://smartdatamodels.org/dataModel.Agrifood/EOProduct"}]),
    _set(("watchedAttributes",), ["productType"]),
    _set(("watchedAttributes",), ["productType", "https://example.org/old-iri/dateObserved"]),
    _drop(("watchedAttributes",)),
    _set(("description",), "nkz-module: EOProduct -> someone-else"),
    _set(("jsonldContext",), "http://ctx.example/old-context.json"),
    _drop(("jsonldContext",)),
    _set(("notification", "endpoint", "uri"), "http://old-host:8000/webhooks/orion"),
    _set(("notification", "endpoint", "accept"), "application/ld+json"),
    _set(("notification", "endpoint", "receiverInfo"), [{"key": "X-Notification-Token", "value": "f" * 64}]),
    _drop(("notification", "endpoint", "receiverInfo")),
    _extra_master_secret,
    _undeclared_notification_attributes,
    _undeclared_endpoint_member,
    _set(("notification", "format"), "keyValues"),
    _set(("isActive",), False),
    _set(("status",), "paused"),
    _set(("status",), "expired"),
    _set(("type",), "Subscription2"),
], ids=lambda f: f.__name__)
async def test_differing_or_not_firing_subscription_is_patched(change):
    reg = registrar()
    got = as_orion(reg)
    change(got)
    get = get_route(return_value=Response(200, json=got))
    post, patch = post_route(), patch_route()
    result = await reg.ensure_all(["tenant-a"])
    assert get.call_count == 1
    assert not post.called
    assert patch.call_count == 1
    assert patch.calls[0].request.content == httpx.Request(
        "PATCH", "http://x", json=reg._fragment(reg._subs[0], "tenant-a")).content
    assert result["converged"] == 1 and result["unchanged"] == 0
    assert result["errors"] == []


# ── what the read cannot settle: the write the registrar always made ───────────


@pytest.mark.asyncio
@respx.mock
@pytest.mark.parametrize("garbage", [
    "not a subscription",
    [],
    {"notification": "garbage"},
    {"entities": 7},
])
async def test_unknown_shape_is_patched_and_counted(garbage):
    reg = registrar()
    got = garbage if not isinstance(garbage, dict) else {**as_orion(reg), **garbage}
    get = get_route(return_value=Response(200, json=got))
    post, patch = post_route(), patch_route()
    result = await reg.ensure_all(["tenant-a"])
    assert get.call_count == 1 and not post.called and patch.call_count == 1
    assert result["compare_unknown"] == 1 and result["converged"] == 1
    assert result["errors"] == []


@pytest.mark.asyncio
@respx.mock
async def test_declared_member_the_comparison_does_not_know_is_patched(monkeypatch):
    reg = registrar()
    fragment = reg._fragment
    monkeypatch.setattr(reg, "_fragment", lambda sub, tenant=None: {
        **fragment(sub, tenant), "expiresAt": "2030-01-01T00:00:00Z"})
    got = {**as_orion(reg), "expiresAt": "2030-01-01T00:00:00Z"}
    get_route(return_value=Response(200, json=got))
    post, patch = post_route(), patch_route()
    result = await reg.ensure_all(["tenant-a"])
    assert not post.called and patch.call_count == 1
    assert result["compare_unknown"] == 1


@pytest.mark.asyncio
@respx.mock
@pytest.mark.parametrize("failure", [
    {"return_value": Response(500)},
    {"return_value": Response(503, text="upstream down")},
    {"side_effect": httpx.ConnectError("refused")},
    {"side_effect": httpx.ReadTimeout("slow")},
    {"return_value": Response(200, text="<html>not json</html>")},
])
async def test_failed_read_falls_back_to_create_then_patch(failure):
    reg = registrar()
    get = get_route(**failure)
    post, patch = post_route(409), patch_route()
    result = await reg.ensure_all(["tenant-a"])
    assert get.call_count == 1
    assert post.call_count == 1 and patch.call_count == 1
    assert result["read_failed"] == 1 and result["skipped"] == 1 and result["converged"] == 1
    assert result["errors"] == []


@pytest.mark.asyncio
@respx.mock
async def test_missing_subscription_is_created_without_patch():
    reg = registrar()
    get_route(return_value=Response(404))
    respx.get(SUBS_URL).mock(return_value=Response(200, json=[]))  # legacy sweep after 201
    post, patch = post_route(201), patch_route()
    result = await reg.ensure_all(["tenant-a"])
    assert post.call_count == 1 and not patch.called
    assert result["created"] == 1 and result["lagged"] == 0


@pytest.mark.asyncio
@respx.mock
async def test_new_tenant_is_created():
    reg = registrar()
    get_route(return_value=Response(404, json=NON_EXISTING_TENANT))
    respx.get(SUBS_URL).mock(return_value=Response(200, json=[]))
    post, patch = post_route(201), patch_route()
    result = await reg.ensure_all(["tenant-a"])
    assert post.call_count == 1 and not patch.called and result["created"] == 1


@pytest.mark.asyncio
@respx.mock
async def test_not_yet_readable_but_existing_is_counted_and_still_patched():
    """GET 404 then POST 409: the read lagged (subscription reads trail writes by
    up to the broker's cache interval). 409 means it exists; it is patched as before,
    so a read that keeps missing it can never stop it from being repaired."""
    reg = registrar()
    get_route(return_value=Response(404))
    post, patch = post_route(409), patch_route()
    result = await reg.ensure_all(["tenant-a"])
    assert post.call_count == 1 and patch.call_count == 1
    assert result["lagged"] == 1 and result["skipped"] == 1 and result["converged"] == 1
    assert result["errors"] == []


@pytest.mark.asyncio
@respx.mock
async def test_force_writes_without_reading():
    reg = registrar()
    get = get_route(return_value=Response(200, json=as_orion(reg)))
    post, patch = post_route(409), patch_route()
    result = await reg.ensure_all(["tenant-a"], force=True)
    assert not get.called
    assert post.call_count == 1 and patch.call_count == 1 and result["converged"] == 1


@pytest.mark.asyncio
@respx.mock
async def test_repair_of_a_confirmed_pause_writes_even_if_a_lagging_read_says_active(monkeypatch):
    """repair_not_firing saw the pause twice in the listing; a GET on a broker replica
    that has not refreshed yet can still say active, and must not cancel the repair."""
    monkeypatch.setattr(subs_mod, "CONFIRM_SECONDS", 0)
    reg = registrar()
    paused = as_orion(reg)
    paused.update(status="paused", isActive=False)
    respx.get(SUBS_URL).mock(return_value=Response(200, json=[paused]))
    get = get_route(return_value=Response(200, json=as_orion(reg)))  # stale replica: active
    post, patch = post_route(409), patch_route()

    async def tenants():
        return ["tenant-a"]

    repaired = await reg.repair_not_firing(tenants)
    assert repaired == ["tenant-a"]
    assert not get.called
    assert patch.call_count == 1


# ── remove_all: delete what the listing shows, nothing when it cannot be read ──


def _listing(*ids, description=None):
    return [{"id": i, "type": "Subscription", "description": description or "x",
             "entities": [{"type": "EOProduct"}]} for i in ids]


@pytest.mark.asyncio
@respx.mock
async def test_remove_all_deletes_a_listed_subscription():
    reg = registrar()
    respx.get(SUBS_URL).mock(return_value=Response(200, json=_listing(SUB_ID, "urn:other")))
    delete = respx.delete(url__startswith=f"{SUBS_URL}/").mock(return_value=Response(204))
    result = await reg.remove_all(["tenant-a"])
    assert [c.request.url.path.rsplit("/", 1)[-1] for c in delete.calls] == [SUB_ID]
    assert result == {"removed": 1, "absent": 0, "errors": []}


@pytest.mark.asyncio
@respx.mock
async def test_remove_all_writes_nothing_where_the_subscription_is_not_listed():
    reg = registrar()
    respx.get(SUBS_URL).mock(return_value=Response(200, json=_listing("urn:other")))
    delete = respx.delete(url__startswith=f"{SUBS_URL}/").mock(return_value=Response(204))
    result = await reg.remove_all(["tenant-a", "tenant-b"])
    assert not delete.called
    assert result == {"removed": 0, "absent": 0, "errors": []}


@pytest.mark.asyncio
@respx.mock
@pytest.mark.parametrize("failure", [
    {"return_value": Response(500)},
    {"side_effect": httpx.ConnectError("refused")},
    {"return_value": Response(200, text="not json")},
])
async def test_remove_all_failed_listing_deletes_nothing_and_says_so(failure):
    """A listing that cannot be read is never taken for "nothing there", nor
    answered with blind deletes: the next pass retries."""
    reg = registrar()
    respx.get(SUBS_URL).mock(**failure)
    delete = respx.delete(url__startswith=f"{SUBS_URL}/").mock(return_value=Response(204))
    result = await reg.remove_all(["tenant-a"])
    assert not delete.called
    assert result["removed"] == 0 and len(result["errors"]) == 1


@pytest.mark.asyncio
@respx.mock
async def test_remove_all_tenant_unknown_to_the_broker_has_nothing_to_remove():
    reg = registrar()
    respx.get(SUBS_URL).mock(return_value=Response(404, json=NON_EXISTING_TENANT))
    delete = respx.delete(url__startswith=f"{SUBS_URL}/").mock(return_value=Response(204))
    result = await reg.remove_all(["tenant-a"])
    assert not delete.called
    assert result == {"removed": 0, "absent": 0, "errors": []}


# ── full passes spread out ─────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_full_pass_interval_is_spread(monkeypatch):
    """Two modules started together must not stay in step: the interval between full
    passes is spread, not only the first one and the checks."""
    clock = {"now": 0.0}
    full_at: list[float] = []

    class Stop(Exception):
        pass

    async def fake_sleep(seconds):
        # _periodic swallows what a run raises, so it is stopped from the clock.
        if len(full_at) >= 3:
            raise Stop
        clock["now"] += seconds

    async def full_pass():
        full_at.append(clock["now"])

    async def check():
        return None

    monkeypatch.setattr(subs_mod.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(subs_mod.random, "uniform", lambda a, b: b)
    with pytest.raises(Stop):
        await registrar()._periodic(60, full_pass, check)
    gaps = [b - a for a, b in zip(full_at, full_at[1:])]
    assert gaps == [pytest.approx(3600 * 1.1)] * 2


# ── what callers count keeps its meaning ───────────────────────────────────────


@pytest.mark.asyncio
@respx.mock
@pytest.mark.parametrize("change", [None, _set(("throttling",), 60), _set(("status",), "paused")],
                         ids=["unchanged", "patched", "rearmed"])
async def test_callers_counts_keep_their_meaning(change):
    """Callers count `created + skipped` as "it exists" and `created + converged` as "it is
    in place" (entity-manager refuses a sensor registration without the first, and keeps
    retired copies without the second). A subscription found by the read existed, and
    once matching or patched it is in place, whether or not it needed a write."""
    reg = registrar()
    got = as_orion(reg)
    if change:
        change(got)
    get_route(return_value=Response(200, json=got))
    post_route(), patch_route()
    result = await reg.ensure_all(["tenant-a"])
    assert result["created"] + result["skipped"] == 1
    assert result["created"] + result["converged"] == 1


@pytest.mark.asyncio
@respx.mock
@pytest.mark.parametrize("error", [RuntimeError("client bug"), AttributeError("no such method"),
                                   AssertionError("unmocked request")], ids=lambda e: type(e).__name__)
async def test_any_error_of_the_read_falls_back_to_the_write_path(error):
    """Whatever the read raises, the subscription gets the write it always got: a caller
    whose broker client or test double cannot read by id keeps working as before."""
    reg = registrar()
    get_route(side_effect=error)
    post, patch = post_route(409), patch_route()
    result = await reg.ensure_all(["tenant-a"])
    assert post.call_count == 1 and patch.call_count == 1
    assert result["read_failed"] == 1 and result["converged"] == 1 and result["errors"] == []


@pytest.mark.asyncio
@respx.mock
async def test_read_found_it_but_patch_finds_it_gone_creates_it():
    """A replica that has not refreshed still serves a subscription deleted through
    another one: the read shows it differing, the PATCH answers 404. It is created."""
    reg = registrar()
    got = as_orion(reg)
    got["throttling"] = 60
    get_route(return_value=Response(200, json=got))
    respx.get(SUBS_URL).mock(return_value=Response(200, json=[]))  # legacy sweep after 201
    respx.patch(f"{SUBS_URL}/{SUB_ID}").mock(return_value=Response(404))
    post = post_route(201)
    result = await reg.ensure_all(["tenant-a"])
    assert post.call_count == 1
    assert result["created"] == 1 and result["skipped"] == 0 and result["converged"] == 0
    assert result["errors"] == []
