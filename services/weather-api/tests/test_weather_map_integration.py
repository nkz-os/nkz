"""P1/P2: weather-map integration + altitude-aware station selection."""

import os
import sys
from unittest.mock import MagicMock, patch

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_SVC_DIR = os.path.normpath(os.path.join(_TEST_DIR, ".."))
_SERVICES_DIR = os.path.normpath(os.path.join(_SVC_DIR, ".."))
_COMMON_DIR = os.path.join(_SERVICES_DIR, "common")
for _p in [_SVC_DIR, _SERVICES_DIR, _COMMON_DIR]:
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)


def _today():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).date().isoformat()


def _stats_response(metrics, day=None):
    m = MagicMock()
    m.status_code = 200
    m.json.return_value = {
        "metrics": metrics,
        "parcel_id": "urn:ngsi-ld:AgriParcel:x",
        "date": day or _today(),
    }
    return m


def test_fetch_weather_map_stats_ignores_a_raster_from_another_day():
    from app.routers.parcels import _fetch_weather_map_stats
    for day in ("2000-01-01", None):
        resp = _stats_response({"temperature_avg": {"mean": 18.5}})
        resp.json.return_value["date"] = day
        with patch("app.routers.parcels.settings.weather_map_url", "http://wm:8080"):
            with patch("app.routers.parcels.requests.get", return_value=resp):
                assert _fetch_weather_map_stats("x", "acmefarm") == {}


def test_fetch_weather_map_stats_empty_when_unconfigured():
    from app.routers.parcels import _fetch_weather_map_stats
    with patch("app.routers.parcels.settings.weather_map_url", ""):
        assert _fetch_weather_map_stats("x", "acmefarm") == {}


def test_fetch_weather_map_stats_maps_fields(monkeypatch):
    from nkz_platform_sdk.crypto import verify_hmac_signature

    from app.routers.parcels import _fetch_weather_map_stats
    monkeypatch.setenv("HMAC_SECRET", "s3cret")
    resp = _stats_response({
        "temperature_avg": {"mean": 18.5},
        "temperature_min": {"mean": 9.2},
        "eto": {"mean": 4.1},
        "soil_moisture": {"mean": 22.0},
    })
    with patch("app.routers.parcels.settings.weather_map_url", "http://wm:8080"):
        with patch("app.routers.parcels.requests.get", return_value=resp) as get:
            out = _fetch_weather_map_stats("urn:ngsi-ld:AgriParcel:x", "acmefarm")

    assert "temp_avg" not in out  # the mean of a day is not the present value
    assert out["temp_min"] == 9.2
    assert out["eto_mm"] == 4.1
    assert out["soil_moisture_0_10cm"] == 22.0  # weather-map is already percent
    headers = get.call_args.kwargs["headers"]
    assert headers["X-Tenant-ID"] == "acmefarm"
    # module signature: empty token, bound to the tenant
    assert verify_hmac_signature("s3cret", headers["X-Auth-Signature"], "", "acmefarm")
    assert get.call_args.kwargs["params"]["metrics"] == "temperature_min,eto,soil_moisture"


def test_fetch_weather_map_stats_fails_safe():
    from app.routers.parcels import _fetch_weather_map_stats
    with patch("app.routers.parcels.settings.weather_map_url", "http://wm:8080"):
        with patch("app.routers.parcels.requests.get", side_effect=RuntimeError("down")):
            assert _fetch_weather_map_stats("x", "acmefarm") is None

        # The route has just read this parcel: a 404 is a read that failed in the module.
        for status, expected in ((500, None), (401, None), (404, None)):
            bad = MagicMock()
            bad.status_code = status
            with patch("app.routers.parcels.requests.get", return_value=bad):
                assert _fetch_weather_map_stats("x", "acmefarm") == expected


def test_altitude_weight_constant_defined():
    from app.routers.parcels import ALTITUDE_WEIGHT_KM_PER_100M
    # 100 m altitude == 10 km horizontal (documented heuristic).
    assert ALTITUDE_WEIGHT_KM_PER_100M == 10.0



def test_a_raster_of_today_without_its_minimum_was_not_read():
    from app.routers.parcels import _fetch_weather_map_stats
    for metrics in ({}, {"temperature_min": {"error": "x"}, "eto": {"mean": 3.0}}):
        with patch("app.routers.parcels.settings.weather_map_url", "http://wm:8080"):
            with patch("app.routers.parcels.requests.get", return_value=_stats_response(metrics)):
                assert _fetch_weather_map_stats("x", "acmefarm") is None
