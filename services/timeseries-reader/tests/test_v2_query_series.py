"""POST /api/timeseries/v2/query: names, gaps, extremes and where a sensor's series are kept."""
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

pa = pytest.importorskip("pyarrow")
import app  # noqa: E402

URN = "urn:ngsi-ld:Device:tenant-a:dev-1"
DM = "urn:ngsi-ld:DeviceMeasurement:tenant-a:dev-1:airTemperature"
START = datetime(2026, 11, 1, tzinfo=timezone.utc)
END = datetime(2026, 11, 8, tzinfo=timezone.utc)


def _post(series, **body):
    """The response, and the specs and options the query was built with."""
    with patch("app.get_db_connection"), patch("app.plan_timeseries_read") as plan, patch(
        "app._execute_v2_align_unified_sql"
    ) as align:
        plan.return_value = {"mode": "telemetry", "device_candidates": [URN, "dev-1"]}
        align.return_value = pa.table({"timestamp": [0.0], "value_0": [1.0]})
        with app.app.test_client() as c:
            r = c.post(
                "/api/timeseries/v2/query",
                json={"time_from": "2026-11-01T00:00:00Z", "time_to": "2026-11-08T00:00:00Z",
                      "series": series, **body},
                headers={"X-Tenant-ID": "tenant-a"},
            )
        return r, align


def _series(attr="airTemperature", **extra):
    return {"entity_urn": URN, "attribute": attr, **extra}


def _sql(monkeypatch, spec=None, interval="1 hour", engine="v2", **kwargs):
    monkeypatch.setattr(app, "TIMESERIES_STATS_ENGINE", engine)
    conn = MagicMock()
    cur = conn.cursor.return_value
    cur.fetchall.return_value = []
    app._execute_v2_align_unified_sql(
        conn, "tenant-a", START, END, 300,
        [{"kind": "telemetry", "candidates": [URN, "dev-1"], "attr": "airTemperature", **(spec or {})}],
        bucket_interval_override=interval, **kwargs,
    )
    sql, params = cur.execute.call_args_list[-1].args
    assert sql.count("%s") == len(params)
    return " ".join(sql.split()), params


@pytest.mark.parametrize("attr", ["photosyntheticPhotonFluxDensity", "stemDiameterVariation1Min"])
def test_any_measurement_can_be_asked_for(attr):
    r, align = _post([_series(attr)])
    assert r.status_code == 200, r.get_data(as_text=True)
    assert align.call_args.args[5][0]["attr"] == attr


@pytest.mark.parametrize("attr", ["a b", "a'); DROP TABLE x;--", "a" * 129, "1a"])
def test_a_malformed_name_is_refused_naming_the_series(attr):
    r, align = _post([_series(), _series(attr)])
    assert r.status_code == 400
    assert r.get_json()["error"] == f"series[1]: Invalid telemetry attribute: {attr}"
    align.assert_not_called()


def test_the_series_cap_stays():
    r, align = _post([_series()] * (app.MAX_V2_QUERY_SERIES + 1))
    assert r.status_code == 413
    align.assert_not_called()


@pytest.mark.parametrize("body,fill", [({}, True), ({"fill": "previous"}, True), ({"fill": "none"}, False)])
def test_gaps_are_filled_unless_asked_otherwise(body, fill):
    r, align = _post([_series()], **body)
    assert r.status_code == 200
    assert align.call_args.kwargs["fill_previous"] is fill


@pytest.mark.parametrize("bad", [{"fill": "linear"}, {"fill": None}, {"fill": []}])
def test_an_unknown_fill_is_refused(bad):
    assert _post([_series()], **bad)[0].status_code == 400


@pytest.mark.parametrize("bad", ["sum", "MIN", "min(value); --", None, ["min"], {}])
def test_an_unknown_aggregate_is_refused(bad):
    r, align = _post([_series(), _series(agg=bad)])
    assert r.status_code == 400 and "series[1]" in r.get_json()["error"]
    align.assert_not_called()


def test_the_aggregate_reaches_its_series():
    _, align = _post([_series(), _series(agg="min")])
    assert [s["agg"] for s in align.call_args.args[5]] == ["avg", "min"]


@pytest.mark.parametrize("interval", ["1 minute", "1 hour"])
def test_fill_is_sql(monkeypatch, interval):
    assert "locf(" in _sql(monkeypatch, interval=interval)[0]
    sql, _ = _sql(monkeypatch, interval=interval, fill_previous=False)
    assert "locf(" not in sql and "time_bucket_gapfill(" in sql


def test_the_summaries_are_asked_by_the_measurement_id(monkeypatch):
    sql, params = _sql(monkeypatch)
    assert "FROM telemetry_1h" in sql
    assert params[5] == [URN, "dev-1", DM]


def test_extremes_come_from_the_measurements_not_the_summaries(monkeypatch):
    sql, params = _sql(monkeypatch, {"agg": "min"})
    assert "MIN(value)" in sql and "FROM telemetry_measurements" in sql and "telemetry_1h" not in sql
    assert DM in params[5]


def test_short_buckets_take_the_extremes_of_the_events(monkeypatch):
    sql, _ = _sql(monkeypatch, {"agg": "max"}, interval="1 minute")
    assert f"locf(MAX({' '.join(app._MEASUREMENT_AS_FLOAT_SQL.split())}))" in sql
    assert "FROM telemetry_events" in sql


@pytest.mark.parametrize("agg", ["avg", "min"])
@pytest.mark.parametrize("interval", ["1 minute", "1 hour"])
def test_every_series_is_filtered_by_the_tenant(monkeypatch, interval, agg):
    """Another tenant's URN selects its ids, never its rows."""
    monkeypatch.setattr(app, "TIMESERIES_STATS_ENGINE", "v2")
    conn = MagicMock()
    cur = conn.cursor.return_value
    cur.fetchall.return_value = []
    spec = {"kind": "telemetry", "candidates": ["urn:ngsi-ld:Device:tenant-b:d"], "attr": "x", "agg": agg}
    app._execute_v2_align_unified_sql(
        conn, "tenant-a", START, END, 300, [spec, spec], bucket_interval_override=interval
    )
    sql, params = cur.execute.call_args_list[-1].args
    assert sql.count("tenant_id = %s") == params.count("tenant-a") == 2


@pytest.mark.parametrize("candidates,tails", [
    ([URN, "dev-1"], ["tenant-a:dev-1"]),
    (["dev-1"], ["tenant-a:dev-1"]),
    # The last segment alone would name another device.
    (["urn:ngsi-ld:Device:tenant-a:gw:dev-1", "dev-1"], ["tenant-a:gw:dev-1"]),
    (["urn:ngsi-ld:ManufacturingMachine:tenant-a:m1", "m1"], ["tenant-a:m1"]),
    # Not a device: no reading is stored in its name.
    (["urn:ngsi-ld:AgriParcel:p1", "p1"], []),
])
def test_only_the_devices_own_measurement(candidates, tails):
    ids = app._measurement_entity_ids("tenant-a", candidates, "t")
    assert ids == candidates + [f"urn:ngsi-ld:DeviceMeasurement:{x}:t" for x in tails]


def test_extremes_are_bounded(monkeypatch):
    with pytest.raises(ValueError, match="shorter than a day"):
        _sql(monkeypatch, {"agg": "min"}, interval="1 day")
    monkeypatch.setitem(globals(), "END", datetime(2027, 3, 1, tzinfo=timezone.utc))
    with pytest.raises(ValueError, match="92 days"):
        _sql(monkeypatch, {"agg": "max"})
    _sql(monkeypatch)  # the mean has no such limit


def test_extremes_cover_the_rows_of_the_mean(monkeypatch):
    start = datetime(2026, 11, 1, 10, 7, tzinfo=timezone.utc)
    end = datetime(2026, 11, 1, 18, 7, tzinfo=timezone.utc)
    monkeypatch.setitem(globals(), "START", start)
    monkeypatch.setitem(globals(), "END", end)
    _, params = _sql(monkeypatch, {"agg": "min"})
    assert params[2:4] == [start.replace(hour=11, minute=0), end.replace(hour=19, minute=0)]
    _, params = _sql(monkeypatch)
    assert params[2:4] == [start, end]
