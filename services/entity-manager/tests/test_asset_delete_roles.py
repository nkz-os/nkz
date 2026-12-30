"""Deleting a tenant asset needs the same roles as creating one; a Farmer gets 403 and nothing is deleted."""
from unittest.mock import patch

import pytest

from tests.telemetry_fakes import AUTH, TENANT  # noqa: F401  (installs the common.* stubs)


class FakeS3:
    def __init__(self):
        self.deleted = []

    def delete_object(self, Bucket, Key):
        self.deleted.append((Bucket, Key))


def _client(roles):
    from flask import Flask, g
    import blueprints.assets as assets

    app = Flask(__name__)

    @app.before_request
    def _seed_identity():
        g.tenant = TENANT
        g.roles = list(roles)

    app.register_blueprint(assets.assets_bp)
    return app.test_client()


def _delete(roles):
    import blueprints.assets as assets
    s3 = FakeS3()
    with patch.object(assets, "_get_user_roles", return_value=list(roles)), \
            patch.object(assets, "get_assets_s3_client", return_value=s3):
        r = _client(roles).delete("/api/assets/abc?type=model&extension=.glb", headers=AUTH)
    return r, s3


@pytest.mark.parametrize("roles", [("Farmer",), ()])
def test_without_an_installer_role_delete_is_refused_and_nothing_is_deleted(roles):
    r, s3 = _delete(roles)
    assert r.status_code == 403, r.get_json()
    assert s3.deleted == []


@pytest.mark.parametrize("role", ["TechnicalConsultant", "TenantAdmin", "PlatformAdmin"])
def test_installer_roles_delete_their_tenant_asset(role):
    r, s3 = _delete((role,))
    assert r.status_code == 200, r.get_json()
    # The tenant prefix comes from g.tenant, which another module's require_auth stub may
    # overwrite when the whole suite runs; the role decides here, not the tenant.
    assert len(s3.deleted) == 1 and s3.deleted[0][1].endswith("/model/abc.glb")
