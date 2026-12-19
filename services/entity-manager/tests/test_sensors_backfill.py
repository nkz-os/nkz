"""sensors_backfill: the sensors row of every registered Device that has none, written as /notify writes it."""
import json

import pytest

import device_models  # noqa: E402
import device_official_backfill  # noqa: E402
import notification_handler as nh  # noqa: E402
import sensors_backfill as backfill  # noqa: E402
from tests.test_device_official_backfill import _real  # noqa: E402

TENANT = "acmefarm"


def urn(external_id):
    return f"urn:ngsi-ld:Device:{TENANT}:{external_id}"


@pytest.fixture
def world(monkeypatch):
    """Devices in the broker, rows in the table, what the row writer was given."""
    w = {"devices": [], "rows": set(), "written": [], "fail_write": set(), "list_error": None, "rows_error": None}

    def list_entities(tenant, entity_type):
        assert (tenant, entity_type) == (TENANT, "Device")
        if w["list_error"]:
            raise w["list_error"]
        return list(w["devices"])

    def existing(tenant):
        assert tenant == TENANT
        if w["rows_error"]:
            raise w["rows_error"]
        return set(w["rows"])

    def registered(tenant, entity):
        ext = entity["id"].rsplit(":", 1)[1]
        return None if ext.startswith("twin") else {"external_id": ext}

    def write(tenant, entities):
        w["written"].append((tenant, [e["id"] for e in entities]))
        return 0 if entities[0]["id"] in w["fail_write"] else len(entities)

    monkeypatch.setattr(device_models, "list_entities", list_entities)
    monkeypatch.setattr(backfill, "existing_external_ids", existing)
    monkeypatch.setattr(nh, "_registered_device", registered)
    monkeypatch.setattr(nh, "_handle_agrisensor", write)
    return w


def _devices(w, *external_ids):
    w["devices"] = [{"id": urn(e), "type": "Device"} for e in external_ids]


def test_a_dry_run_plans_the_missing_rows_and_writes_nothing(world):
    _devices(world, "S1", "S2", "twin-a")
    world["rows"] = {"S1"}
    summary, code = backfill.run(TENANT, apply=False)
    assert code == 0 and world["written"] == []
    assert summary["counts"] == {"planned": 1, "present": 1, "ignored": 1, "written": 0, "failed": 0}
    assert summary["devices"]["planned"] == [urn("S2")]


def test_apply_writes_only_the_missing_rows_with_the_notification_writer(world):
    _devices(world, "S1", "S2", "S3")
    world["rows"] = {"S1"}
    summary, code = backfill.run(TENANT, apply=True)
    assert code == 0
    assert world["written"] == [(TENANT, [urn("S2")]), (TENANT, [urn("S3")])]
    assert summary["counts"]["written"] == 2 and summary["counts"]["present"] == 1


def test_a_row_that_is_not_written_is_counted_and_fails_the_run(world):
    _devices(world, "S2", "S3")
    world["fail_write"] = {urn("S2")}
    summary, code = backfill.run(TENANT, apply=True)
    assert code == 1
    assert summary["devices"]["failed"] == [urn("S2")] and summary["counts"]["written"] == 1


def test_a_second_run_has_nothing_to_do(world):
    _devices(world, "S1")
    backfill.run(TENANT, apply=True)
    world["rows"] = {"S1"}
    world["written"].clear()
    summary, code = backfill.run(TENANT, apply=True)
    assert code == 0 and world["written"] == [] and summary["counts"]["present"] == 1


@pytest.mark.parametrize("which", ["list_error", "rows_error"])
def test_what_cannot_be_read_stops_the_run_before_any_write(world, which):
    _devices(world, "S1")
    world[which] = RuntimeError("down")
    summary, code = backfill.run(TENANT, apply=True)
    assert code == 1 and world["written"] == []
    assert summary["error"]["code"] == ("broker_read" if which == "list_error" else "rows_read")


def test_the_cli_prints_one_json_summary_and_validates_the_tenant(world, capsys, monkeypatch):
    # The suite may have replaced `common` with a MagicMock; the tenant check is the real one.
    monkeypatch.setattr(device_official_backfill, "validate_tenant_id", _real("tenant_utils").validate_tenant_id)
    _devices(world, "S1")
    assert backfill.main(["--tenant", TENANT]) == 0
    assert json.loads(capsys.readouterr().out)["counts"]["planned"] == 1
    with pytest.raises(SystemExit) as bad:
        backfill.main(["--tenant", "Not A Tenant!"])
    assert bad.value.code == 2


class _Cur:
    def __init__(self, setting, rows):
        self.setting, self.rows, self.last = setting, rows, None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        self.last = sql

    def fetchone(self):
        return (self.setting,)

    def fetchall(self):
        return self.rows


class _Conn:
    def __init__(self, setting, rows):
        self.cur, self.closed = _Cur(setting, rows), False

    def cursor(self):
        return self.cur

    def rollback(self):
        pass

    def close(self):
        self.closed = True


@pytest.mark.parametrize("setting", [None, "", "other-tenant"])
def test_rows_are_not_counted_when_the_tenant_context_is_not_applied(monkeypatch, setting):
    """Under row-level security an unapplied context reads as "no rows": that is never an answer."""
    conn = _Conn(setting, [])
    monkeypatch.setattr(nh, "_get_conn", lambda: conn)
    monkeypatch.setattr(nh, "_set_tenant_context", lambda c, t: None)
    with pytest.raises(RuntimeError):
        backfill.existing_external_ids(TENANT)
    assert conn.closed


def test_rows_are_counted_under_the_applied_context(monkeypatch):
    conn = _Conn(TENANT, [("S1",), ("S2",)])
    monkeypatch.setattr(nh, "_get_conn", lambda: conn)
    monkeypatch.setattr(nh, "_set_tenant_context", lambda c, t: None)
    assert backfill.existing_external_ids(TENANT) == {"S1", "S2"}
