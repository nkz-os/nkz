"""The welcome email carries no key, whatever the sender passes."""

import importlib
import os
import sys
from unittest.mock import patch

import pytest

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_SVC_DIR = os.path.normpath(os.path.join(_TEST_DIR, ".."))
_SERVICES_DIR = os.path.normpath(os.path.join(_SVC_DIR, ".."))
for _p in [_SVC_DIR, _SERVICES_DIR, os.path.join(_SERVICES_DIR, "common")]:
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

email_service_module = importlib.import_module("email_service")

KEY = "k3y-that-must-not-appear-0123456789abcdef"
BODY = {"email": "user@example.com", "farmer_name": "Ana", "farm_name": "demo-coop",
        "tenant_id": "tenant-a"}


@pytest.fixture
def client():
    email_service_module.app.config["TESTING"] = True
    with patch.object(email_service_module, "EMAIL_REQUIRE_INTERNAL_SECRET", False), \
            email_service_module.app.test_client() as c:
        yield c


@pytest.mark.parametrize("extra", [{}, {"api_key": KEY}], ids=["new-sender", "old-sender"])
def test_welcome_is_sent_without_any_key(client, extra):
    svc = email_service_module.email_service
    with patch.object(svc, "send_email", return_value=True) as send:
        r = client.post("/send/welcome", json={**BODY, **extra})
    assert r.status_code == 200, r.get_json()
    html = send.call_args.args[2]
    assert KEY not in html
    assert "API Key" not in html and "Tu clave" not in html
    assert "Ana" in html and "demo-coop" in html


@pytest.mark.parametrize("missing", ["email", "farmer_name", "farm_name", "tenant_id"])
def test_welcome_still_requires_its_other_fields(client, missing):
    body = {k: v for k, v in BODY.items() if k != missing}
    r = client.post("/send/welcome", json=body)
    assert r.status_code == 400
