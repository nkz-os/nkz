"""A new tenant asks entity-manager for its default modules: once, after the commit, never in the way."""

from __future__ import annotations

import logging
from unittest.mock import MagicMock, patch

import pytest

from . import test_tenant_identity as identity
from .test_tenant_identity import ACME, OLD, OWNER, FakeDb, _ensure


@pytest.fixture
def client(webhook_module):
    return webhook_module.app.test_client()


class TestWhoAsks:
    @pytest.mark.parametrize("mode", ["email", "none", "new_account"])
    def test_a_tenant_inserted_here(self, webhook_module, default_modules_asked, mode):
        _ensure(webhook_module, FakeDb(), "a@example.test", "farm", match=mode)
        assert default_modules_asked == ["farm"]

    def test_only_once_committed(self, webhook_module, monkeypatch):
        db, commits = FakeDb(), []
        monkeypatch.setattr(webhook_module, "_install_default_modules_async",
                            lambda tenant_id: commits.append(db.commits))
        _ensure(webhook_module, db, "a@example.test", "farm")
        assert commits == [1]

    def test_issuing_a_code_and_redeeming_it_ask_once(self, webhook_module, default_modules_asked):
        db = FakeDb()
        _ensure(webhook_module, db, OWNER, "Farm", allow_suspended=True)
        _ensure(webhook_module, db, OWNER, "Farm")
        assert db.inserted == ["farm"] and [u[0] for u in db.updated] == ["farm"]
        assert default_modules_asked == ["farm"]

    def test_an_account_that_was_there_never_does(self, webhook_module, default_modules_asked):
        _ensure(webhook_module, FakeDb([ACME]), OWNER, "x")
        _ensure(webhook_module, FakeDb([OLD]), OWNER, "x", allow_suspended=True)
        assert default_modules_asked == []

    def test_a_commit_that_fails_asks_nothing(self, webhook_module, default_modules_asked):
        db = FakeDb()
        db.commit = MagicMock(side_effect=RuntimeError("down"))
        with pytest.raises(RuntimeError):
            _ensure(webhook_module, db, "a@example.test", "farm")
        assert default_modules_asked == []

    def test_when_the_caller_commits_the_caller_asks(self, webhook_module, default_modules_asked):
        _ensure(webhook_module, FakeDb(), "a@example.test", "farm", commit=False)
        assert default_modules_asked == []


class TestPublicRegistration:
    def _post(self, client, webhook_module, **kw):
        return identity.TestRegister()._post(client, webhook_module, **kw)

    def test_asks_after_its_own_commit(self, client, webhook_module, monkeypatch):
        conn, order = MagicMock(), []
        conn.commit.side_effect = lambda: order.append("commit")
        monkeypatch.setattr(webhook_module, "_install_default_modules_async", order.append)
        assert self._post(client, webhook_module, conn=conn).status_code == 201
        assert order == ["commit", "acme"]

    def test_no_account_or_no_commit_asks_nothing(self, client, webhook_module, default_modules_asked):
        self._post(client, webhook_module, kc={"success": False, "error": "x"})
        conn = MagicMock()
        conn.commit.side_effect = RuntimeError("down")
        self._post(client, webhook_module, conn=conn)
        assert default_modules_asked == []


@pytest.mark.real_default_modules
class TestTheCall:
    def _run(self, webhook_module, answers):
        slept = []
        with patch.object(webhook_module.requests, "post", side_effect=answers) as post, \
             patch.object(webhook_module, "internal_service_headers", return_value={"X-Internal-Service-Secret": "s"}), \
             patch.object(webhook_module.time, "sleep", slept.append):
            webhook_module._install_default_modules_async("acme").join(5)
        return post, slept

    def _answer(self, status, state="installed"):
        response = MagicMock(status_code=status)
        response.json.return_value = {"modules": {"weather": state}}
        return response

    def test_one_answer_is_enough(self, webhook_module):
        post, slept = self._run(webhook_module, [self._answer(200)])
        assert slept == [0]
        (url,), kw = post.call_args
        assert url.endswith("/api/internal/tenants/acme/default-modules")
        assert kw["headers"] == {"X-Internal-Service-Secret": "s"} and kw["timeout"]

    def test_waits_for_a_service_that_restarts(self, webhook_module, caplog):
        caplog.set_level(logging.ERROR)
        post, slept = self._run(webhook_module, [ConnectionError(), self._answer(503), self._answer(200)])
        assert post.call_count == 3 and slept == [0, 10, 50]
        assert "DEFAULT_MODULES_NOT_INSTALLED" not in caplog.text

    def test_giving_up_leaves_a_text_to_count(self, webhook_module, caplog):
        caplog.set_level(logging.ERROR)
        post, _ = self._run(webhook_module, [self._answer(503)] * 3)
        assert post.call_count == 3
        assert caplog.text.count("DEFAULT_MODULES_NOT_INSTALLED tenant=acme last=HTTP 503") == 1

    @pytest.mark.parametrize("state, logged", [("installed", 0), ("already", 0), ("skipped", 1)])
    def test_a_module_that_was_skipped_is_counted_and_not_asked_again(self, webhook_module, caplog, state, logged):
        caplog.set_level(logging.ERROR)
        post, _ = self._run(webhook_module, [self._answer(200, state)])
        assert post.call_count == 1
        assert caplog.text.count("DEFAULT_MODULES_NOT_INSTALLED tenant=acme last=skipped") == logged

    def test_without_a_thread_the_signup_goes_on(self, webhook_module, caplog):
        with patch.object(webhook_module.threading, "Thread") as thread:
            thread.return_value.start.side_effect = RuntimeError("can't start new thread")
            assert webhook_module._install_default_modules_async("acme") is None
        assert "DEFAULT_MODULES_NOT_INSTALLED tenant=acme" in caplog.text
