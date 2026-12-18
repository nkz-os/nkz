"""The start pass over the subscriptions re-arms the ones Orion paused. It runs in the
background once this service receives: re-armed earlier, the notifications that follow
fail and Orion pauses them again after three."""

import asyncio
import os
import sys

_SVC_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
if _SVC_DIR not in sys.path:
    sys.path.insert(0, _SVC_DIR)

from telemetry_worker import subscription_manager as sm  # noqa: E402


def _drive(results, receiving=None, cap_sleeps=4):
    """Run the loop with a fake clock; `results` are the outcomes of the passes in order."""
    events, sleeps = [], []

    async def scenario():
        complete = asyncio.Event()

        async def fake_sleep(s):
            sleeps.append(s)
            if len(sleeps) == cap_sleeps:
                raise asyncio.CancelledError

        async def default_receiving():
            events.append("receiving")
            return True

        def reconcile():
            outcome = results[min(len([e for e in events if e.startswith("pass")]), len(results) - 1)]
            events.append(f"pass complete={complete.is_set()}")
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        try:
            await sm.run_subscription_reconcile(
                reconcile, receiving or default_receiving, complete=complete,
                sleep=fake_sleep, pending=lambda: False,
            )
        except asyncio.CancelledError:
            pass
        return complete.is_set()

    return asyncio.run(scenario()), events, sleeps


def test_the_start_pass_runs_only_once_the_service_receives():
    complete, events, sleeps = _drive([True])
    assert events[:2] == ["receiving", "pass complete=False"]
    assert complete
    assert sleeps[0] == sm.FIRST_EXTRA_PASS_DELAY_S  # then the periodic loop as before


def test_an_incomplete_start_pass_is_retried_in_the_background():
    complete, events, sleeps = _drive([False, RuntimeError("orion down"), True], cap_sleeps=3)
    assert [e for e in events if e.startswith("pass")] == [
        "pass complete=False", "pass complete=False", "pass complete=False",
    ]
    assert sleeps == [sm.START_RETRY_FIRST_S, 2 * sm.START_RETRY_FIRST_S, sm.FIRST_EXTRA_PASS_DELAY_S]
    assert complete  # set by the third pass, the first complete one


def test_an_incomplete_pass_does_not_release_the_backfill():
    complete, events, _ = _drive([False, RuntimeError("orion down")], cap_sleeps=3)
    assert len([e for e in events if e.startswith("pass")]) == 3
    assert not complete  # the backfill lists only after the subscriptions are re-armed


def test_the_retry_pause_is_capped():
    _, _, sleeps = _drive([False], cap_sleeps=12)
    assert max(sleeps) == sm.START_RETRY_MAX_S
    assert sleeps[-1] == sm.START_RETRY_MAX_S


def test_the_start_pass_runs_even_when_receiving_was_never_seen():
    async def never():
        return False

    complete, events, _ = _drive([True], receiving=never)
    assert "pass complete=False" in events and complete


def _http_200(reader, writer):
    async def answer():
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}")
        await writer.drain()
        writer.close()

    return answer()


def test_receiving_waits_for_the_notification_address_to_answer():
    async def scenario():
        probe = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
        port = probe.sockets[0].getsockname()[1]
        probe.close()
        await probe.wait_closed()  # closed: what Orion meets until the pod is ready

        async def open_later():
            await asyncio.sleep(0.6)
            return await asyncio.start_server(_http_200, "127.0.0.1", port)

        opener = asyncio.create_task(open_later())
        t0 = asyncio.get_running_loop().time()
        seen = await sm.wait_until_receiving(f"http://127.0.0.1:{port}/health", limit_s=10, every_s=0.1)
        waited = asyncio.get_running_loop().time() - t0
        (await opener).close()
        return seen, waited

    seen, waited = asyncio.run(scenario())
    assert seen is True and 0.5 < waited < 5


def test_receiving_gives_up_after_its_limit():
    async def scenario():
        silent = await asyncio.start_server(lambda r, w: asyncio.sleep(3600), "127.0.0.1", 0)
        port = silent.sockets[0].getsockname()[1]
        t0 = asyncio.get_running_loop().time()
        seen = await sm.wait_until_receiving(f"http://127.0.0.1:{port}/health", limit_s=1, every_s=0.1)
        waited = asyncio.get_running_loop().time() - t0
        silent.close()
        return seen, waited

    seen, waited = asyncio.run(scenario())
    assert seen is False and waited < 4


def test_the_receiving_address_is_the_one_orion_notifies():
    assert sm.RECEIVER_HEALTH_URL.rsplit("/", 1)[0] == sm.NOTIFICATION_URL.rsplit("/", 1)[0]


def test_the_pass_says_whether_every_tenant_was_reconciled(monkeypatch):
    outcomes = {}
    monkeypatch.setattr(sm, "_read_active_tenants", lambda: ["tenant-a", "tenant-b"])
    monkeypatch.setattr(sm, "_cleanup_broken_subscriptions", lambda tenant_id: None)
    monkeypatch.setattr(sm, "_run_switch_deletes", lambda owed: None)
    monkeypatch.setattr(sm, "_ensure_tenant_subscriptions",
                        lambda tenant_id, state, unarmed=None: outcomes[tenant_id])
    run = sm.ensure_subscriptions_for_all_tenants.retry_with(stop=lambda *_: True)

    outcomes.update({"tenant-a": [], "tenant-b": []})
    assert run() is True
    outcomes["tenant-b"] = None  # its reconcile failed (Orion down, for one)
    assert run() is False


def test_app_starts_the_pass_in_the_background_and_the_backfill_after_it():
    with open(os.path.join(_SVC_DIR, "app.py"), encoding="utf-8") as f:
        src = f.read()
    lifespan = src[src.index("async def lifespan"):src.index("    yield")]
    assert "run_in_executor(None, ensure_subscriptions_for_all_tenants)" not in lifespan
    assert "run_subscription_reconcile(" in lifespan
    flat = " ".join(src.split())
    assert "complete=subscriptions_complete" in flat
    assert "run_geometry_backfill(sink._pool, subscriptions_complete=subscriptions_complete)" in flat


def test_a_background_task_that_ends_unexpectedly_is_logged(caplog):
    """The subscription and backfill tasks only end at shutdown; anything else is an error."""
    import importlib
    import logging
    app = importlib.import_module("app")

    async def boom():
        raise RuntimeError("bug")

    async def scenario():
        task = asyncio.create_task(boom())
        try:
            await task
        except RuntimeError:
            pass
        caplog.set_level(logging.ERROR)
        app._on_background_task_done(task, "subscription_task", shutting_down=False)
        app._on_background_task_done(task, "subscription_task", shutting_down=True)

    asyncio.run(scenario())
    ended = [r for r in caplog.records if "background_task_ended" in r.getMessage()]
    assert len(ended) == 1 and "subscription_task" in ended[0].getMessage()


def test_shutdown_goes_on_when_a_background_task_failed():
    with open(os.path.join(_SVC_DIR, "app.py"), encoding="utf-8") as f:
        src = f.read()
    shutdown = src[src.index("    yield"):]
    for name in ("subscription_task", "backfill_task"):
        block = shutdown[shutdown.index(f"await {name}"):]
        assert block.index("except Exception") < block.index("\n\n"), name
    flat = " ".join(src.split())
    assert "subscription_task.add_done_callback(" in flat and "backfill_task.add_done_callback(" in flat
