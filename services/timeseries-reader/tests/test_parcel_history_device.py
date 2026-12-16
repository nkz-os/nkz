"""Parcel series by type: assessments name their stored devices, other types read as before."""
import os
import sys
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("POSTGRES_URL", "postgresql://test:test@localhost:5432/test")
os.environ.setdefault("ORION_URL", "http://orion:1026")

sys.path.insert(0, os.path.normpath(os.path.join(os.path.dirname(__file__), "..")))

if "auth_middleware" not in sys.modules:
    _auth_stub = MagicMock()
    _auth_stub.require_auth = lambda f: f
    _auth_stub.inject_fiware_headers = lambda headers, tenant=None: dict(headers or {})
    _auth_stub.internal_error = lambda e: ({"error": "internal"}, 500)
    sys.modules["auth_middleware"] = _auth_stub

import app  # noqa: E402

PARCEL = "demo-parcel-001"
RANGE = "?from=2026-11-29T00:00:00Z&to=2026-12-02T10:00:00Z"


def _call(query=RANGE, entity_type="CropHealthAssessment", rows=()):
    conn = MagicMock()
    cur = conn.cursor.return_value
    cur.fetchall.return_value = list(rows)
    with patch("app.get_db_connection") as db:
        db.return_value.__enter__.return_value = conn
        with app.app.test_client() as c:
            r = c.get(
                f"/api/timeseries/type/{entity_type}/parcel/{PARCEL}/data{query}",
                headers={"X-Tenant-ID": "tenant-a"},
            )
    sql, params = cur.execute.call_args_list[-1].args
    return r, " ".join(sql.split()), list(params)


def _devices(params):
    return next((p for p in params if isinstance(p, list)), None)


def test_assessments_are_read_by_their_daily_devices_with_a_day_of_margin():
    r, sql, params = _call()
    assert r.status_code == 200
    assert "AND device_id = ANY(%s)" in sql
    assert _devices(params) == [
        f"{PARCEL}-{day}"
        for day in ("20261128", "20261129", "20261130", "20261201", "20261202", "20261203")
    ] + ["aggregated"]


def test_the_parcel_filter_stays_next_to_the_devices():
    """`aggregated` is shared by every parent parcel: only the entity id tells them apart."""
    _, sql, params = _call()
    assert "entity_id LIKE %s" in sql
    assert f"%{PARCEL}%" in params
    assert sql.count("%s") == len(params)


def test_days_are_utc_days():
    _, _, params = _call("?from=2026-12-01T00:30:00%2B02:00&to=2026-12-01T23:30:00-03:00")
    devices = _devices(params)
    assert devices[0] == f"{PARCEL}-20261129"  # 22:30Z on 30 Nov, less one day
    assert devices[-2] == f"{PARCEL}-20261203"  # 02:30Z on 2 Dec, plus one day


def test_default_range_names_its_thirty_days():
    _, _, params = _call("")
    assert len(_devices(params)) == 31 + 2 + 1


@pytest.mark.parametrize("entity_type", ["DeviceMeasurement", "RiskAssessment"])
def test_other_types_are_not_narrowed(entity_type):
    _, sql, params = _call(entity_type=entity_type)
    assert "device_id" not in sql
    assert _devices(params) is None
    assert sql.count("%s") == len(params)


def test_a_range_of_many_years_is_not_listed_day_by_day():
    _, sql, params = _call("?from=0001-01-02T00:00:00Z&to=2026-12-02T00:00:00Z")
    assert "device_id" not in sql
    assert _devices(params) is None


def test_the_answer_keeps_its_shape():
    at = datetime(2026, 12, 1, 3, tzinfo=timezone.utc)
    row = {
        "entity_id": f"urn:ngsi-ld:CropHealthAssessment:{PARCEL}-20261201",
        "entity_type": "CropHealthAssessment",
        "observed_at": at,
        "payload": {"measurements": {"waterBalanceDeficit": 12.5, "cwsiValue": 0.2}},
    }
    r, _, _ = _call(RANGE + "&attrs=waterBalanceDeficit", rows=[row])
    body = r.get_json()
    assert body["count"] == 1
    assert body["data"] == [
        {"entity_id": row["entity_id"], "observed_at": at.isoformat(), "waterBalanceDeficit": 12.5}
    ]
