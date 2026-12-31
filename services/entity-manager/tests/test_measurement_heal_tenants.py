"""The tenants of the start-up heal of the measurement subscriptions: read with a bound, never guessed."""

import logging
import os
import socket
import sys
import threading
from unittest.mock import MagicMock, patch

import pytest
from flask import Flask

# The same values as the other notification tests: the module reads them once, on first import.
os.environ.setdefault("INTERNAL_SERVICE_SECRET", "test-secret")
os.environ.setdefault("ORION_URL", "http://orion:1026")
os.environ.setdefault("POSTGRES_URL", "postgresql://test:test@localhost:5432/test")
_em = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
for _p in (_em, os.path.dirname(_em)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tests.real_common import seed_real_common  # noqa: E402

seed_real_common()

import blueprints.notifications as notif  # noqa: E402

# An unescaped "/" in the password: libpq reads "s3cret" as the port and quotes it in its error.
BAD_URL = "postgresql://user:s3cret/more@db:5432/x"


@pytest.fixture
def registrar():
    with patch.object(notif, "SubscriptionRegistrar") as reg, \
         patch.object(notif.asyncio, "run", return_value={"created": 0, "skipped": 0, "errors": []}):
        yield reg


@pytest.fixture
def silent_server():
    """Accepts the connection and never answers, as a hung PostgreSQL does."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        yield server.getsockname()[1]


def test_the_active_tenants_are_healed(registrar):
    conn = MagicMock()
    conn.cursor.return_value.fetchall.return_value = [("tenant-a",), ("tenant-b",)]
    with patch("psycopg2.connect", return_value=conn):
        notif.ensure_device_measurement_subscriptions()
    registrar.return_value.ensure_all.assert_called_once_with(["tenant-a", "tenant-b"])


def test_unreadable_tenants_write_nothing_and_do_not_stop_the_start(registrar, caplog):
    app = Flask(__name__)
    with patch("psycopg2.connect", side_effect=notif.psycopg2.OperationalError("refused")), \
         caplog.at_level(logging.INFO):
        notif.init_notifications(app)
    registrar.return_value.ensure_all.assert_not_called()
    assert "notifications" in app.blueprints
    failed = [r for r in caplog.records if "bootstrap failed" in r.getMessage()]
    assert len(failed) == 1 and failed[0].levelno == logging.ERROR
    assert "OperationalError" in failed[0].getMessage()


def test_without_a_database_url_nothing_is_written(registrar, monkeypatch, caplog):
    monkeypatch.setattr(notif, "POSTGRES_URL", "")
    with caplog.at_level(logging.INFO):
        notif.init_notifications(Flask(__name__))
    registrar.return_value.ensure_all.assert_not_called()
    assert "bootstrap failed" in caplog.text


def test_the_connection_string_is_not_logged(registrar, monkeypatch, caplog):
    monkeypatch.setattr(notif, "POSTGRES_URL", BAD_URL)
    with caplog.at_level(logging.DEBUG):
        notif.init_notifications(Flask(__name__))
    registrar.return_value.ensure_all.assert_not_called()
    text = "\n".join(logging.Formatter().format(r) for r in caplog.records)
    assert "bootstrap failed" in text
    assert "s3cret" not in text


def test_a_silent_database_does_not_hold_the_start(registrar, silent_server, monkeypatch, caplog):
    # The globals of the function in use: other test files reload the common package.
    monkeypatch.setitem(getattr(notif.read_active_tenant_ids, "__globals__"), "CONNECT_TIMEOUT_SECONDS", 2)
    monkeypatch.setattr(notif, "POSTGRES_URL", f"postgresql://u:p@127.0.0.1:{silent_server}/x")
    start = threading.Thread(target=notif.init_notifications, args=(Flask(__name__),), daemon=True)
    start.start()
    start.join(timeout=8)
    assert not start.is_alive(), "the start is still waiting for the database"
    registrar.return_value.ensure_all.assert_not_called()
    assert "bootstrap failed" in caplog.text and "OperationalError" in caplog.text
