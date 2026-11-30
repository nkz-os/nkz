"""The gateway signs what it forwards to sdm-integration."""

import pytest


class _Upstream:
    status_code = 201
    headers = {"Content-Type": "application/json"}
    content = b"{}"
    text = "{}"

    def json(self):
        return {}


@pytest.fixture
def forwarded(client, monkeypatch):
    import fiware_api_gateway as gw

    calls = []
    monkeypatch.setattr(gw, "get_request_token", lambda: "tok")
    monkeypatch.setattr(gw, "validate_jwt_token", lambda t: {"tenant_id": "tenant-a"})
    monkeypatch.setattr(gw, "extract_tenant_id", lambda p: "tenant-a")
    monkeypatch.setattr(gw, "rate_limit", lambda t: True)
    monkeypatch.setattr(gw, "generate_hmac_signature", lambda token, tenant: f"sig({token},{tenant}):1")
    monkeypatch.setattr(gw.requests, "request", lambda **kw: calls.append(kw) or _Upstream())
    return client, calls


def test_the_sdm_proxy_forwards_a_signed_request(forwarded):
    client, calls = forwarded
    resp = client.post("/api/sdm/entities/Device/instances?x=1", json={"name": "Probe"})
    assert resp.status_code == 201
    (call,) = calls
    assert call["method"] == "POST"
    assert call["url"].endswith("/sdm/entities/Device/instances")
    assert call["params"] == {"x": "1"}
    assert call["json"] == {"name": "Probe"}
    assert call["headers"]["X-Auth-Signature"] == "sig(tok,tenant-a):1"
    assert call["headers"]["X-Tenant-ID"] == "tenant-a"
