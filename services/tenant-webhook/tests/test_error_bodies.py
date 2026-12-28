"""A failure in another system answers a fixed text and a code; the detail stays in the log."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

DETAIL = "internal-detail-7f3a"


def _admin(webhook_module, **patches):
    """POST /api/admin/tenants/acme/users, past its role check."""
    svc = webhook_module.webhook_service
    body = {"email": "a@example.test", "password": "x" * 12}
    with webhook_module.app.test_request_context(json=body), \
         patch.object(svc, "find_keycloak_user_by_email", return_value=patches["found"]), \
         patch.object(svc, "create_keycloak_user", return_value=patches.get("created")), \
         patch.object(svc, "get_keycloak_token", return_value="t"), \
         patch.object(svc, "_get_keycloak_base_url", return_value="http://kc"), \
         patch.object(svc, "_ensure_tenant_group", return_value="g"), \
         patch.object(svc, "_add_user_to_group"), \
         patch.object(svc, "_assign_role_to_user"), \
         patch.object(webhook_module, "_tenant_plan_info", return_value={}), \
         patch.object(webhook_module, "_closed_by_suspension", return_value=False), \
         patch.object(webhook_module.requests, "get",
                      return_value=MagicMock(status_code=200, json=lambda: {"attributes": {}})), \
         patch.object(webhook_module.requests, "put",
                      return_value=MagicMock(status_code=400, text=DETAIL)):
        return webhook_module.assign_user_to_tenant.__wrapped__("acme")


def _create(webhook_module):
    return _admin(webhook_module, found=None, created={"success": False, "error": DETAIL})


def _update(webhook_module):
    return _admin(webhook_module, found={"success": True, "user_id": "u"})


def _vpn(webhook_module):
    core = MagicMock()
    core.read_namespaced_config_map.side_effect = webhook_module.ApiException(
        status=403, reason=DETAIL)
    with webhook_module.app.test_request_context(method="POST"), \
         patch.object(webhook_module.webhook_service, "k8s_core_v1", core):
        webhook_module.g.tenant_id = "acme"
        return webhook_module.activate_vpn_service.__wrapped__()


def _invitation(webhook_module):
    svc = webhook_module.webhook_service
    conn = MagicMock()
    conn.cursor.return_value.fetchone.side_effect = [
        (1, "acme", "a@example.test", "Farmer", "x", "pending", None),
        None, ("Acme", "basic", 5), (0,)]
    with webhook_module.app.test_request_context(json={"code": "C", "password": "x" * 12}), \
         patch.object(svc, "get_db_connection", return_value=conn), \
         patch.object(svc, "create_keycloak_user",
                      return_value={"success": False, "error": DETAIL}):
        out = webhook_module.accept_invitation()
    conn.commit.assert_not_called()
    conn.close.assert_called_once_with()
    return out


@pytest.mark.parametrize("call, status, message, error_code, extra", [
    (_create, 502, "Failed to create user", "IDENTITY_FAILED", {}),
    (_update, 502, "Failed to update user tenant_id attribute", "IDENTITY_UPDATE_FAILED",
     {"kc_status": 400}),
    (_vpn, 500, "Failed to create VPN configuration", "VPN_CONFIG_FAILED", {}),
    (_invitation, 500, "Failed to create user account", "IDENTITY_FAILED", {}),
], ids=["create-user", "update-user", "vpn", "invitation"])
def test_the_body_is_fixed(webhook_module, caplog, call, status, message, error_code, extra):
    resp, code = call(webhook_module)
    body = resp.get_json()
    assert code == status
    assert DETAIL not in resp.get_data(as_text=True)
    request_id = body.pop("request_id")
    assert body == {"error": message, "error_code": error_code, **extra}
    assert any(request_id in r.getMessage() and DETAIL in r.getMessage() for r in caplog.records)
