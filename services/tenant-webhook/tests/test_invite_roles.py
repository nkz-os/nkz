"""Roles a caller may put in an invitation: the same rule as user management."""
from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest
from common.tenant_constants import TENANT_ADMIN_ASSIGNABLE_ROLES

ALL_ROLES = ["Farmer", "TechnicalConsultant", "GestorCUE", "TenantAdmin", "PlatformAdmin"]
RESERVED = [r for r in ALL_ROLES if r not in TENANT_ADMIN_ASSIGNABLE_ROLES]


def _invite(webhook_module, caller_roles, body):
    """POST the invitation as an authenticated caller; returns status, body, connection, email."""
    svc = webhook_module.webhook_service
    conn = MagicMock()
    conn.cursor.return_value.fetchone.side_effect = [
        (5, "basic"), (0,), None, None, ("CODE",), (1,)]
    with webhook_module.app.test_request_context(json=body), \
         patch.object(svc, "get_db_connection", return_value=conn) as connect, \
         patch.object(svc, "find_keycloak_user_by_email", return_value=None), \
         patch.object(webhook_module, "_email_post",
                      return_value=MagicMock(status_code=200)) as email:
        webhook_module.g.tenant_id = "acme"
        webhook_module.g.email = "admin@example.test"
        webhook_module.g.roles = caller_roles
        resp, status = webhook_module.invite_user_to_tenant.__wrapped__()
    return status, resp.get_json(), connect, conn, email


def _stored_role(conn):
    inserts = [c.args for c in conn.cursor.return_value.execute.call_args_list
               if "INSERT INTO tenant_invitations" in c.args[0]]
    assert len(inserts) == 1
    assert isinstance(inserts[0][1][5], datetime)
    return inserts[0][1][3]


@pytest.mark.parametrize("role", RESERVED)
def test_a_tenant_admin_cannot_invite_with_a_reserved_role(webhook_module, role):
    status, body, connect, _, email = _invite(
        webhook_module, ["TenantAdmin"], {"email": "a@example.test", "role": role})
    assert (status, body) == (403, {"error": "Insufficient permissions"})
    connect.assert_not_called()
    email.assert_not_called()


@pytest.mark.parametrize("role", TENANT_ADMIN_ASSIGNABLE_ROLES)
def test_a_tenant_admin_invites_with_an_assignable_role(webhook_module, role):
    status, _, _, conn, _ = _invite(
        webhook_module, ["TenantAdmin"], {"email": "a@example.test", "role": role})
    assert status == 201
    assert _stored_role(conn) == role


def test_the_default_role_is_assignable(webhook_module):
    status, _, _, conn, _ = _invite(webhook_module, ["TenantAdmin"], {"email": "a@example.test"})
    assert status == 201
    assert _stored_role(conn) == "Farmer"


@pytest.mark.parametrize("role", ALL_ROLES)
def test_a_platform_admin_invites_with_any_role(webhook_module, role):
    status, _, _, conn, _ = _invite(
        webhook_module, ["TenantAdmin", "PlatformAdmin"], {"email": "a@example.test", "role": role})
    assert status == 201
    assert _stored_role(conn) == role


@pytest.mark.parametrize("role", ["Unknown", "", None, ["PlatformAdmin"], {"a": 1}])
def test_an_unknown_role_is_a_bad_request(webhook_module, role):
    status, _, connect, _, _ = _invite(
        webhook_module, ["TenantAdmin"], {"email": "a@example.test", "role": role})
    assert status == 400
    connect.assert_not_called()


def test_both_services_share_one_list(webhook_module):
    assert webhook_module.TENANT_ADMIN_ASSIGNABLE_ROLES is TENANT_ADMIN_ASSIGNABLE_ROLES
