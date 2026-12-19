"""entity-manager's own subscriptions through the SDK registrar: same ids, kept by a heal thread.

The registrar's own invariants (create with a deterministic id, converge on 409, re-arm a paused
one, a tenant the broker has not seen yet) are the SDK's tests; here, what this service declares
and how it runs them.
"""
import asyncio
import os
import sys

import httpx
import pytest

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_SVC_DIR = os.path.normpath(os.path.join(_TEST_DIR, ".."))
if _SVC_DIR not in sys.path:
    sys.path.insert(0, _SVC_DIR)

import registration_subscriptions as rs  # noqa: E402

# The ids the hand-rolled manager created: the registrar must converge onto them, not add others.
TODAY_IDS = {
    "Device": "urn:ngsi-ld:Subscription:entity-manager:device-registration",
    "DeviceCommand": "urn:ngsi-ld:Subscription:entity-manager:devicecommand-tracking",
}
WATCHED = ["name", "externalId", "profileCode", "controlledAsset", "parcelId", "location", "status",
           "metadata", "isUnderCanopy", "altitudeMeters", "installedAt", "refDeviceModel",
           "dateInstalled", "deviceState"]


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setattr(rs, "INTERNAL_SERVICE_SECRET", "test-secret")


def _bodies(tenant="tenant-a"):
    reg = rs.registrar()
    return {s.type: reg._body(s, tenant) for s in reg._subs}


# ── what is declared ─────────────────────────────────────────────────────


def test_the_ids_are_the_ones_already_in_the_broker():
    assert {t: b["id"] for t, b in _bodies().items()} == TODAY_IDS
    assert rs.DECLARED_IDS == set(TODAY_IDS.values())


def test_device_registration_watches_the_sensors_fields_without_throttling():
    device = _bodies()["Device"]
    assert device["watchedAttributes"] == WATCHED
    assert "throttling" not in device
    assert device["entities"] == [{"type": "Device"}]


def test_command_tracking_keeps_its_one_second_throttle():
    command = _bodies()["DeviceCommand"]
    assert command["throttling"] == 1
    assert "watchedAttributes" not in command


def test_both_deliver_to_the_notify_receiver():
    for body in _bodies().values():
        assert body["notification"]["endpoint"]["uri"].endswith("/notify")


def test_the_legacy_agrisensor_registration_is_not_declared():
    """Retired (contract 1.5): no real data uses AgriSensor; the bench registers Device."""
    assert "AgriSensor" not in _bodies()


def test_a_description_is_never_both_declared_and_retired():
    declared = {b["description"] for b in _bodies().values()}
    assert rs.RETIRED_DESCRIPTIONS
    assert not declared & rs.RETIRED_DESCRIPTIONS


def test_without_a_secret_the_registrar_is_refused(monkeypatch):
    """A PATCH replaces `notification` whole: without the secret it would strip the receiver's token
    from subscriptions that work. Fail closed (the hand-rolled manager never touched them either)."""
    monkeypatch.setattr(rs, "INTERNAL_SERVICE_SECRET", "")
    with pytest.raises(rs.SubscriptionSecretMissing):
        rs.registrar()
    with pytest.raises(rs.SubscriptionSecretMissing):
        rs.device_registrar()


def test_without_a_secret_the_heal_writes_nothing_and_says_so(monkeypatch, caplog):
    import logging
    monkeypatch.setattr(rs, "INTERNAL_SERVICE_SECRET", "")
    reg, retired = _FakeRegistrar(), []

    async def tenants():
        return ["tenant-a"]

    async def remove(t):
        retired.append(t)

    monkeypatch.setattr(rs, "active_tenants", tenants)
    monkeypatch.setattr(rs, "remove_retired", remove)
    with caplog.at_level(logging.ERROR, logger=rs.logger.name), pytest.raises(rs.SubscriptionSecretMissing):
        asyncio.run(rs.heal_forever(reg))
    assert reg.calls == [] and retired == []
    assert any("subscription_secret_missing" in r.getMessage() for r in caplog.records)


def test_without_a_secret_a_registration_is_refused(monkeypatch):
    monkeypatch.setattr(rs, "INTERNAL_SERVICE_SECRET", "")
    with pytest.raises(rs.SubscriptionSecretMissing):
        rs.ensure_device_registration("tenant-a")


def test_derived_mode_sends_a_tenant_token_and_never_the_master(monkeypatch):
    monkeypatch.setattr(rs, "INTERNAL_SERVICE_SECRET", "s3cret")
    monkeypatch.setenv("NKZ_NOTIFY_DERIVED_TOKENS", "true")
    for body in _bodies("tenant-a").values():
        info = body["notification"]["endpoint"]["receiverInfo"]
        assert [h["key"] for h in info] == ["X-Notification-Token"]
        assert "s3cret" not in str(info)


# ── retired subscriptions ────────────────────────────────────────────────


class _FakeClient:
    """OrionClient stand-in: one listing per tenant, deletes recorded."""

    listings: dict = {}
    deleted: list = []
    fail_delete: set = set()

    def __init__(self, tenant_id, base_url=None, **_):
        self.tenant = tenant_id

    async def query_all_subscriptions(self):
        listing = self.listings[self.tenant]
        if isinstance(listing, Exception):
            raise listing
        return listing

    async def delete_subscription(self, sub_id):
        if sub_id in self.fail_delete:
            raise httpx.HTTPError("boom")
        self.deleted.append((self.tenant, sub_id))

    async def close(self):
        return None


@pytest.fixture
def orion(monkeypatch):
    _FakeClient.listings, _FakeClient.deleted, _FakeClient.fail_delete = {}, [], set()
    monkeypatch.setattr(rs, "OrionClient", _FakeClient)
    return _FakeClient


RETIRED = next(iter(rs.RETIRED_DESCRIPTIONS))


def test_every_copy_of_a_retired_subscription_goes_and_nothing_else(orion):
    orion.listings = {"tenant-a": [{"id": "r1", "description": RETIRED}, {"id": "r2", "description": RETIRED},
                                   {"id": TODAY_IDS["Device"], "description": "nkz-module: Device -> entity-manager"},
                                   {"id": "other", "description": "Something else"}]}
    assert asyncio.run(rs.remove_retired(["tenant-a"])) == 2
    assert orion.deleted == [("tenant-a", "r1"), ("tenant-a", "r2")]


def test_a_failed_delete_does_not_stop_the_others(orion):
    orion.listings = {"tenant-a": [{"id": "r1", "description": RETIRED}, {"id": "r2", "description": RETIRED}]}
    orion.fail_delete = {"r1"}
    assert asyncio.run(rs.remove_retired(["tenant-a"])) == 1
    assert orion.deleted == [("tenant-a", "r2")]


def test_a_tenant_that_cannot_be_listed_is_skipped(orion):
    orion.listings = {"tenant-a": httpx.HTTPError("404"), "tenant-b": [{"id": "r1", "description": RETIRED}]}
    assert asyncio.run(rs.remove_retired(["tenant-a", "tenant-b"])) == 1
    assert orion.deleted == [("tenant-b", "r1")]


def test_a_retired_subscription_without_id_is_skipped(orion):
    orion.listings = {"tenant-a": [{"description": RETIRED}]}
    assert asyncio.run(rs.remove_retired(["tenant-a"])) == 0


# ── the heal thread ──────────────────────────────────────────────────────


PLACED = {"created": 0, "skipped": 2, "converged": 2, "errors": []}


class _FakeRegistrar:
    def __init__(self, results=None, delay=0):
        self.calls, self.results, self.delay = [], results or {}, delay

    async def ensure_all(self, tenants):
        self.calls.append(("ensure_all", list(tenants)))
        if self.delay:
            await asyncio.sleep(self.delay)
        result = self.results.get(tenants[0], PLACED) if len(tenants) == 1 else PLACED
        if isinstance(result, Exception):
            raise result
        return result

    async def periodic_heal(self, provider, interval):
        self.calls.append(("periodic_heal", provider, interval))


def test_start_pass_then_retired_then_the_periodic_heal(monkeypatch):
    reg, retired = _FakeRegistrar(), []

    async def tenants():
        return ["tenant-a", "tenant-b"]

    async def remove(t):
        retired.append(list(t))

    monkeypatch.setattr(rs, "active_tenants", tenants)
    monkeypatch.setattr(rs, "remove_retired", remove)
    asyncio.run(rs.heal_forever(reg))
    assert reg.calls[:2] == [("ensure_all", ["tenant-a"]), ("ensure_all", ["tenant-b"])]
    assert retired == [["tenant-a", "tenant-b"]]
    assert reg.calls[2] == ("periodic_heal", tenants, 60)


def test_unreadable_tenants_write_nothing_and_the_heal_still_starts(monkeypatch):
    """Strict read: no guessed tenant (never `platform`) and no create when the database is down."""
    reg, retired = _FakeRegistrar(), []

    async def tenants():
        raise RuntimeError("database down")

    async def remove(t):
        retired.append(t)

    monkeypatch.setattr(rs, "active_tenants", tenants)
    monkeypatch.setattr(rs, "remove_retired", remove)
    asyncio.run(rs.heal_forever(reg))
    assert [c[0] for c in reg.calls] == ["periodic_heal"]
    assert retired == []


def test_active_tenants_reads_strictly(monkeypatch):
    def boom(url):
        raise RuntimeError("database down")

    monkeypatch.setattr(rs, "read_active_tenant_ids", boom)
    with pytest.raises(RuntimeError):
        asyncio.run(rs.active_tenants())


def test_the_heal_runs_in_a_named_daemon_thread(monkeypatch):
    monkeypatch.setattr(rs, "keep_healing", lambda: None)
    thread = rs.start_heal_thread()
    thread.join(5)
    assert thread.name == "subscription-heal" and thread.daemon


def test_the_registration_registrar_holds_only_the_device_subscription():
    reg = rs.device_registrar()
    assert [sub.type for sub in reg._subs] == ["Device"]
    assert reg._body(reg._subs[0], "tenant-a") == _bodies()["Device"]


@pytest.mark.parametrize("result", [
    {"created": 1, "skipped": 0, "converged": 0, "errors": []},
    {"created": 0, "skipped": 1, "converged": 1, "errors": []},
    {"created": 0, "skipped": 1, "converged": 0, "errors": ["tenant-a/Device: converge failed"]},
    {"created": 1, "skipped": 0, "converged": 0, "errors": ["tenant-a legacy purge list: 500"]},
], ids=["created", "converged", "exists-not-converged", "created-purge-list-failed"])
def test_a_registration_goes_on_when_the_device_subscription_is_in_place(monkeypatch, result):
    reg = _FakeRegistrar({"tenant-a": result})
    monkeypatch.setattr(rs, "device_registrar", lambda: reg)
    rs.ensure_device_registration("tenant-a")
    assert reg.calls == [("ensure_all", ["tenant-a"])]


@pytest.mark.parametrize("result", [
    {"created": 0, "skipped": 0, "converged": 0, "errors": ["tenant-a/Device: create failed twice"]},
    RuntimeError("broker down"),
], ids=["not-placed", "raised"])
def test_a_registration_stops_when_the_device_subscription_is_not_in_place(monkeypatch, result):
    monkeypatch.setattr(rs, "device_registrar", lambda: _FakeRegistrar({"tenant-a": result}))
    with pytest.raises(rs.RegistrationSubscriptionMissing):
        rs.ensure_device_registration("tenant-a")


def test_the_registration_ensure_has_a_total_cap(monkeypatch):
    """The worker has one thread and its liveness probe kills it after ~65-95 s blocked."""
    assert rs.REGISTRATION_ENSURE_SECONDS <= 20
    monkeypatch.setattr(rs, "REGISTRATION_ENSURE_SECONDS", 0.2)
    monkeypatch.setattr(rs, "device_registrar", lambda: _FakeRegistrar(delay=5))
    t0 = __import__("time").monotonic()
    with pytest.raises(rs.RegistrationSubscriptionMissing):
        rs.ensure_device_registration("tenant-a")
    assert __import__("time").monotonic() - t0 < 2


# ── review: failures are loud, the healer never dies quietly ─────────────


def test_a_listing_error_other_than_an_unknown_tenant_is_an_error(orion, caplog):
    import logging
    unknown = httpx.HTTPStatusError("404", request=httpx.Request("GET", "http://o"),
                                    response=httpx.Response(404))
    down = httpx.ConnectError("refused")
    orion.listings = {"tenant-a": unknown, "tenant-b": down}
    with caplog.at_level(logging.DEBUG, logger=rs.logger.name):
        assert asyncio.run(rs.remove_retired(["tenant-a", "tenant-b"])) == 0
    errors = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errors) == 1 and "tenant-b" in errors[0]


def test_nothing_is_retired_in_a_tenant_whose_start_pass_raised(monkeypatch):
    """If its canonical one could not be placed, an old copy may be all that tenant has."""
    retired = []

    async def tenants():
        return ["tenant-a"]

    async def remove(t):
        retired.append(list(t))

    monkeypatch.setattr(rs, "active_tenants", tenants)
    monkeypatch.setattr(rs, "remove_retired", remove)
    reg = _FakeRegistrar({"tenant-a": RuntimeError("broker down")})
    asyncio.run(rs.heal_forever(reg))
    assert retired in ([], [[]]) and reg.calls[-1][0] == "periodic_heal"


def test_only_tenants_whose_two_were_created_or_converged_this_pass_are_retired(monkeypatch):
    retired = []
    results = {
        "tenant-a": PLACED,
        "tenant-b": {"created": 0, "skipped": 2, "converged": 1, "errors": ["tenant-b/Device: converge failed"]},
        "tenant-c": {"created": 1, "skipped": 0, "converged": 0, "errors": ["tenant-c/DeviceCommand: create failed"]},
        "tenant-d": {"created": 2, "skipped": 0, "converged": 0, "errors": ["tenant-d legacy purge list: 500"]},
    }

    async def tenants():
        return list(results)

    async def remove(t):
        retired.append(list(t))

    monkeypatch.setattr(rs, "active_tenants", tenants)
    monkeypatch.setattr(rs, "remove_retired", remove)
    asyncio.run(rs.heal_forever(_FakeRegistrar(results)))
    assert retired == [["tenant-a", "tenant-d"]]


def test_no_active_tenants_is_a_warning(monkeypatch, caplog):
    import logging

    async def tenants():
        return []

    async def remove(t):
        return 0

    monkeypatch.setattr(rs, "active_tenants", tenants)
    monkeypatch.setattr(rs, "remove_retired", remove)
    with caplog.at_level(logging.INFO, logger=rs.logger.name):
        asyncio.run(rs.heal_forever(_FakeRegistrar()))
    assert any(r.levelno == logging.WARNING and "tenants=0" in r.getMessage() for r in caplog.records)


def test_unreadable_tenants_are_logged_as_errors(monkeypatch, caplog):
    import logging

    def boom(url):
        raise RuntimeError("database down")

    monkeypatch.setattr(rs, "read_active_tenant_ids", boom)
    with caplog.at_level(logging.ERROR, logger=rs.logger.name), pytest.raises(RuntimeError):
        asyncio.run(rs.active_tenants())
    assert any("subscription_tenants_unreadable" in r.getMessage() for r in caplog.records)


class _Stop(Exception):
    pass


def test_a_heal_that_stops_is_logged_and_restarted_with_backoff(monkeypatch, caplog):
    import logging
    runs, sleeps = [], []

    async def heal():
        runs.append(True)
        if len(runs) == 1:
            raise RuntimeError("bug")

    def sleep(s):
        sleeps.append(s)
        if len(sleeps) == 3:
            raise _Stop

    monkeypatch.setattr(rs, "heal_forever", heal)
    with caplog.at_level(logging.ERROR, logger=rs.logger.name), pytest.raises(_Stop):
        rs.keep_healing(sleep=sleep)
    assert len(runs) == 3 and sleeps == sorted(sleeps) and sleeps[0] < sleeps[-1]
    assert sum("subscription_heal_stopped" in r.getMessage() for r in caplog.records) == 3


def test_the_thread_runs_keep_healing(monkeypatch):
    ran = []
    monkeypatch.setattr(rs, "keep_healing", lambda: ran.append(True))
    thread = rs.start_heal_thread()
    thread.join(5)
    assert ran == [True]


# ── review: copies under the old descriptions ────────────────────────────

OLD_DEVICE = "Entity Manager - Device registration"
OLD_COMMAND = "Entity Manager - DeviceCommand tracking"


def test_the_old_descriptions_are_retired():
    """The registrar converges its own ids; a copy under another id keeps the old description and
    would notify twice. The hand-rolled manager deleted such copies; now the retired list does."""
    assert {OLD_DEVICE, OLD_COMMAND} <= rs.RETIRED_DESCRIPTIONS


def test_a_declared_id_is_never_deleted_even_under_an_old_description(orion):
    """A tenant whose start pass failed still holds its own subscription under the old description."""
    orion.listings = {"tenant-a": [{"id": TODAY_IDS["Device"], "description": OLD_DEVICE},
                                   {"id": TODAY_IDS["DeviceCommand"], "description": OLD_COMMAND},
                                   {"id": "urn:ngsi-ld:Subscription:copy", "description": OLD_DEVICE}]}
    assert asyncio.run(rs.remove_retired(["tenant-a"])) == 1
    assert orion.deleted == [("tenant-a", "urn:ngsi-ld:Subscription:copy")]


# ── watched names come back as themselves ────────────────────────────────
# Orion-LD compacts what it returns with the context of the read; if two terms of the platform
# context share an IRI it returns the LAST of them, so a watched name would come back as another.

CONTEXT_FILE = os.path.normpath(os.path.join(_SVC_DIR, "..", "..", "config", "ngsi-ld-context.json"))
DEFAULT_CONTEXT = "https://uri.etsi.org/ngsi-ld/default-context/"


def _platform_iris():
    import json
    with open(CONTEXT_FILE, encoding="utf-8") as handle:
        contexts = json.load(handle)["@context"]
    terms = {t: v for part in contexts if isinstance(part, dict) for t, v in part.items()}
    raw = {t: v if isinstance(v, str) else v.get("@id") for t, v in terms.items()}

    def _expand(value):
        prefix, sep, rest = (value or "").partition(":")
        if sep and not rest.startswith("//") and prefix in raw:
            return _expand(raw[prefix]) + rest
        return value

    return {t: _expand(v) for t, v in raw.items()}


def test_no_watched_name_shares_its_iri_with_another_term():
    from collections import defaultdict
    iris = _platform_iris()
    assert iris["name"] == "https://schema.org/name"  # prefixes are expanded
    terms_of = defaultdict(set)
    for term, iri in iris.items():
        terms_of[iri].add(term)
    for name in rs.DEVICE_WATCHED_ATTRIBUTES:
        iri = iris.get(name, DEFAULT_CONTEXT + name)
        assert terms_of.get(iri, set()) <= {name}, f"{name} comes back as one of {terms_of[iri]}"
