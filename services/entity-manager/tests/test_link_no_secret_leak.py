"""No datalogger-link secret reaches a log line or an audit record, with the real audit middleware."""
import json
import logging
import os
import sys
from unittest.mock import patch

from flask import Flask, g

from tests.telemetry_fakes import AUTH, TENANT, FakeState, seed_datalogger  # isort: skip
from tests.test_link_declaration import CRED, GOLDEN, decl, give_credential  # isort: skip
from tests.test_link_pairing import CODE_URL, DL, PAIR, SECRET, USER, linked  # isort: skip

COMMON = os.path.join(os.path.dirname(__file__), "..", "..", "common")


def _install_audit(app, monkeypatch):
    """The real middleware and the real `audit_log`; only the database write is faked."""
    monkeypatch.syspath_prepend(os.path.abspath(COMMON))
    for name in ("audit_logger", "audit_middleware"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    import audit_logger
    import audit_middleware
    records = []
    monkeypatch.setattr(audit_middleware, "AUDIT_MIDDLEWARE_ENABLED", True)
    monkeypatch.setattr(audit_logger, "AUDIT_LOG_ENABLED", True)
    monkeypatch.setattr(audit_logger, "_write_to_db", lambda data, postgres_url=None: records.append(data))
    audit_middleware.setup_audit_middleware(app)
    return records, audit_logger


def _app(monkeypatch):
    import blueprints.sensors as sensors
    from blueprints.datalogger_link import link_bp

    app = Flask(__name__)

    @app.before_request
    def _seed_identity():
        g.tenant = TENANT
        g.current_user = {"tenant_id": TENANT, "user_id": "u1"}
        g.user_id = "u1"
        g.roles = ["TenantAdmin"]

    records, audit_logger = _install_audit(app, monkeypatch)      # after the identity hook, as in the service
    app.register_blueprint(sensors.sensors_bp)
    app.register_blueprint(link_bp)
    return app, records, audit_logger


def _leaks(secrets, caplog, records):
    seen = caplog.text + json.dumps(records, default=str)
    return [s for s in secrets if s and s in seen]


def test_pairing_and_declaration_leave_no_secret_in_logs_or_audit(monkeypatch, caplog):
    st = FakeState()
    seed_datalogger(st, dl_id=DL, username=USER)
    app, records, _ = _app(monkeypatch)
    with linked(st, monkeypatch), caplog.at_level(logging.DEBUG):
        c = app.test_client()
        code_resp = c.post(CODE_URL, headers=AUTH, content_type="application/json", data="{}")
        assert code_resp.status_code == 201
        code = code_resp.get_json()["code"]
        pair_resp = c.post(PAIR, headers={"X-Internal-Service-Secret": SECRET},
                           content_type="application/json",
                           data=json.dumps({"code": code, "installId": "inst-1", "mqttUsername": None,
                                            "software": {"name": "datak", "version": "1.0"}}))
        assert pair_resp.status_code == 200
        body = pair_resp.get_json()
        credential, mqtt_password, apikey = body["credential"], body["mqtt"]["password"], body.get("apikey")
        decl_resp = c.put("/internal/datalogger-link/v1/declaration",
                          headers={"X-Internal-Service-Secret": SECRET, "X-Datalogger-Credential": credential},
                          content_type="application/json", data=json.dumps(decl()))
        assert decl_resp.status_code == 200, decl_resp.get_json()
        creds = {"X-Internal-Service-Secret": SECRET, "X-Datalogger-Credential": credential}
        poll = c.get("/internal/datalogger-link/v1/routing", headers=creds,
                     query_string={"declarationHash": GOLDEN["declarationHash"]})
        assert poll.status_code == 200, poll.get_json()
        applied = c.post("/internal/datalogger-link/v1/applied", headers=creds, content_type="application/json",
                         data=json.dumps({"version": 1, "hash": "a" * 64, "result": "applied",
                                          "reason": None, "details": []}))
        assert applied.status_code == 204
        bad = {"X-Internal-Service-Secret": SECRET, "X-Datalogger-Credential": CRED + "-bad"}
        assert c.get("/internal/datalogger-link/v1/routing", headers=bad).status_code == 401
        assert c.post("/internal/datalogger-link/v1/applied", headers=bad, content_type="application/json",
                      data="{}").status_code == 401
        # a refused pairing and a refused credential go through the same middleware and loggers
        assert c.post(PAIR, headers={"X-Internal-Service-Secret": SECRET}, content_type="application/json",
                      data=json.dumps({"code": code, "installId": "inst-1", "mqttUsername": None,
                                       "software": {"name": "datak", "version": "1.0"}})).status_code == 401
        assert c.put("/internal/datalogger-link/v1/declaration",
                     headers={"X-Internal-Service-Secret": SECRET, "X-Datalogger-Credential": CRED + "-bad"},
                     content_type="application/json", data=json.dumps(decl())).status_code == 401

    secrets = [code, code.replace("NKZ-", "").replace("-", ""), credential, mqtt_password, apikey]
    assert all(secrets[:3]) and mqtt_password and len(credential) > 20
    assert records, "the middleware must have audited the pairing-code request (path only)"
    assert any(r["resource_id"] == CODE_URL for r in records)
    assert _leaks(secrets, caplog, records) == []
    assert _leaks([CRED + "-bad", SECRET], caplog, records) == []


def test_the_scan_would_catch_a_secret_in_an_audit_record(monkeypatch, caplog):
    """Negative control: a secret put in an audit record is found by the same check."""
    app, records, audit_logger = _app(monkeypatch)
    with caplog.at_level(logging.DEBUG), app.test_request_context("/api/sensors/x"):
        g.tenant = TENANT
        audit_logger.audit_log(action="api.request", metadata={"leak": "planted-secret-value"})
    assert _leaks(["planted-secret-value"], caplog, records) == ["planted-secret-value"]
