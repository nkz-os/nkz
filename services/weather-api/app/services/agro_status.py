"""
Agronomic status calculation for parcels.

Fuses sensor data with weather observations (from weather-worker) to calculate
spraying, workability, and irrigation semaphores. No direct Open-Meteo dependency
— all weather data comes from the parcel's own WeatherObserved series
(telemetry_events), pre-ingested by weather-worker.
"""

import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Optional

logger = logging.getLogger(__name__)

CLOSED_DAYS = 3
# The series of a parcel is written every 2 hours. Older than this, a write was missed
# and the wind may be another: it can still forbid spraying, not allow it.
MAX_READING_AGE = timedelta(hours=3)
CLOCK_TOLERANCE = timedelta(minutes=5)
_POSSIBLE = {"temperature": (-90, 60), "humidity": (0, 100), "wind_speed": (0,), "wind_gusts": (0,)}


def _number(value, lowest: float, highest: float = math.inf) -> Optional[float]:
    """The value as a number, or None when it is not one or cannot be that magnitude (-999, NaN)."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and lowest <= number <= highest else None


def _is_recent(observed_at) -> bool:
    """Whether the time of the reading is known, not in the future and within MAX_READING_AGE."""
    if isinstance(observed_at, str):
        try:
            observed_at = datetime.fromisoformat(observed_at.strip().replace("Z", "+00:00"))
        except ValueError:
            return False
    if not isinstance(observed_at, datetime):
        return False
    if observed_at.tzinfo is None:
        observed_at = observed_at.replace(tzinfo=timezone.utc)
    return -CLOCK_TOLERANCE <= datetime.now(timezone.utc) - observed_at <= MAX_READING_AGE


def _calc_delta_t(temp_celsius: float, humidity_percent: float) -> Optional[float]:
    """Calculate Delta-T (wet-bulb depression) — delegates to unified psychrometrics."""
    try:
        from weather_utils.psychrometrics import calculate_delta_t

        # 0 is also what it gives when it cannot calculate; with this humidity it is saturated air.
        return calculate_delta_t(temp_celsius, humidity_percent) if 0 < humidity_percent <= 100 else None
    except Exception:
        return None


def _calc_water_balance(
    precip_3d: Optional[float], et0_3d: Optional[float]
) -> Optional[float]:
    """Calculate 3-day water balance (precipitation - ET0)."""
    if precip_3d is not None and et0_3d is not None:
        return round(precip_3d - et0_3d, 2)
    return None


def _extract_float(value, default=0.0):
    """Safely extract a float from a nested NGSI-LD attribute dict."""
    if isinstance(value, dict):
        v = value.get("value")
        if v is not None:
            try:
                return float(v)
            except (ValueError, TypeError):
                pass
    if value is not None:
        try:
            return float(value)
        except (ValueError, TypeError):
            pass
    return default


def _validated_water_content(value, name: str) -> float:
    """Return `value` as a volumetric water content, or raise.

    Volumetric water content is a fraction of soil volume: it lives in (0, 1).
    Anything else is a unit error or a nodata sentinel that survived ingestion,
    and both look like ordinary floats until something divides by them.
    """
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} is not a number: {value!r}")
    if not math.isfinite(v) or not 0.0 < v < 1.0:
        raise ValueError(f"{name} outside (0, 1) cm3/cm3: {v}")
    return v


def _extract_soil_moisture(payload: dict) -> Optional[float]:
    """Pull volumetric soil moisture (cm3/cm3) out of a telemetry payload.

    Real payloads nest their readings: {"measurements": {"soilMoistureTop": 0.099}}.
    This only ever looked at the payload root, so it returned None on all 29849
    telemetry rows in production and the texture-aware workability branch was
    dead code. Measured 2026-09-16: `measurements.soilMoistureTop` present in
    25498 rows, `soilMoistureVwc` in 1147, values 0.067-0.16 (unitCode M3).

    Root-level keys are still honoured so callers that flatten keep working.
    """
    if not isinstance(payload, dict):
        return None
    raw = None
    measurements = payload.get("measurements")
    if isinstance(measurements, dict):
        for key in ("soilMoistureTop", "soilMoistureVwc", "soilMoisture"):
            raw = _extract_float(measurements.get(key), None)
            if raw is not None:
                break
    if raw is None:
        raw = _extract_float(payload.get("soil_moisture"), None)
    if raw is None:
        raw = _extract_float(payload.get("moisture"), None)
    return _as_volumetric_fraction(raw)


def _as_volumetric_fraction(value: Optional[float]) -> Optional[float]:
    """Normalise a soil water content to cm3/cm3, or None if it is not one.

    The two scales in use are distinguishable without guessing: water content is
    a fraction of soil volume, so it cannot exceed 1. Anything in (1, 100] is a
    percentage and is divided; anything above 100, negative, or non-finite is not
    a water content at all and is dropped rather than fed to the semaphore.
    """
    if value is None or not math.isfinite(value) or value < 0.0:
        return None
    if value <= 1.0:
        return value
    if value <= 100.0:
        return value / 100.0
    return None


def _usda_texture_class(sand: float, clay: float) -> str:
    """USDA soil texture classification from sand and clay percentages."""
    silt = 100.0 - sand - clay
    if silt + 1.5 * clay < 15:
        return "sand"
    if silt + 1.5 * clay >= 15 and silt + 2 * clay < 30:
        return "loamy_sand"
    if clay >= 7 and clay <= 20 and sand > 52 and silt + 2 * clay >= 30:
        return "sandy_loam"
    if clay >= 7 and clay <= 27 and silt >= 28 and silt <= 50 and sand <= 52:
        return "loam"
    if silt >= 50 and clay >= 12 and clay <= 27:
        return "silt_loam"
    if silt >= 80 and clay < 12:
        return "silt"
    if clay >= 20 and clay <= 35 and silt < 28 and sand > 45:
        return "sandy_clay_loam"
    if clay >= 27 and clay <= 40 and sand >= 20 and sand <= 45:
        return "clay_loam"
    if clay >= 27 and clay <= 40 and silt >= 40:
        return "silty_clay_loam"
    if clay >= 35 and sand > 45:
        return "sandy_clay"
    if clay >= 40 and silt >= 40:
        return "silty_clay"
    if clay >= 40 and sand <= 45 and silt < 40:
        return "clay"
    return "loam"


def _estimate_recovery_hours(hydrologic_group: str, precip_3d: float) -> int:
    """Estimate hours until soil is trafficable after rain, by hydrologic group."""
    base = {"A": 6, "B": 18, "C": 36, "D": 60}
    hours = base.get(hydrologic_group, 24)
    # Additional delay per mm of recent rain (capped)
    extra = min(precip_3d * 0.5, 48)
    return int(hours + extra)


def _extract_crop_stage(parcel_entity: dict) -> Optional[str]:
    """Extract crop growth stage from AgriParcel entity, normalized to lowercase."""
    cs = parcel_entity.get("cropStatus", {})
    if isinstance(cs, dict):
        val = cs.get("value", "")
        if val:
            return str(val).lower().strip()
    return None


def _crop_spraying_sensitivity(stage: Optional[str]) -> str:
    """Return spraying sensitivity level based on crop phenological stage.

    flowering/fruiting = high sensitivity (avoid spraying)
    vegetative/tillering = normal sensitivity
    """
    if not stage:
        return "normal"
    high_sensitivity = (
        "flowering",
        "bloom",
        "floracion",
        "fruit",
        "fruiting",
        "fructificacion",
        "heading",
        "espigado",
    )
    for kw in high_sensitivity:
        if kw in stage:
            return "high"
    return "normal"


def _water_content_or_none(value) -> Optional[float]:
    try:
        return _validated_water_content(value, "water_content")
    except ValueError:
        return None


def _tillage_limits(wet_limit, dry_limit) -> Optional[tuple[float, float]]:
    """(wet, dry) when both are water contents and dry < wet, else None."""
    if wet_limit is None or dry_limit is None:
        return None
    try:
        wet = _validated_water_content(wet_limit, "wet_tillage_limit")
        dry = _validated_water_content(dry_limit, "dry_tillage_limit")
    except ValueError:
        return None
    return (wet, dry) if dry < wet else None


def classify_workability(
    soil_moisture: Optional[float],
    wet_limit: Optional[float],
    dry_limit: Optional[float],
) -> tuple[str, Optional[str]]:
    """Workability (tempero) state and, when unknown, why.

    The limits are not computed here: the soil module publishes them per horizon
    (`wetTillageLimit`, `dryTillageLimit`; method and sources in its SDM notes).
    This only compares the soil moisture against them, all in m3/m3.
    """
    if soil_moisture is None:
        return "unknown", "no_soil_moisture"
    if wet_limit is None or dry_limit is None:
        return "unknown", "soil_thresholds_missing"
    limits = _tillage_limits(wet_limit, dry_limit)
    if limits is None:
        return "unknown", "invalid_thresholds"
    wet, dry = limits
    if soil_moisture > wet:
        return "too_wet", None
    if soil_moisture < dry:
        return "too_dry", None
    return "optimal", None

# Above this wind (m/s) spraying is not suitable. The only wind limit for spraying in the
# platform; the API gives it to the screens.
SPRAYING_WIND_LIMIT_MS = 3.0


def classify_spraying(
    wind_ms: Optional[float],
    gusts_kmh: Optional[float],
    delta_t: Optional[float],
    precip: Optional[float],
    rain_forecast: Optional[float],
    precip_prob: Optional[float],
    inversion_risk: bool,
    sensitivity: str,
    recent: bool,
    inversion_known: bool = True,
) -> tuple[str, Optional[str]]:
    """Spraying state and its reason.

    What is known can forbid; what is missing never allows. Gusts are the exception:
    many stations do not give them, so their absence is reported, not decisive.

    `precip` is the rain of the reading; `rain_forecast` is the one still to come today.
    Either one forbids.
    """
    def above(value, limit):
        return value is not None and value > limit

    for forbids, reason in (
        (above(gusts_kmh, 25), "wind_gusts"),
        (inversion_risk, "inversion_risk"),
        (above(wind_ms, SPRAYING_WIND_LIMIT_MS), "wind_speed"),
        (above(delta_t, 10), "delta_t"),
        (above(precip, 0.5), "precipitation"),
        (above(rain_forecast, 0.5), "rain_forecast"),
    ):
        if forbids:
            return "not_suitable", reason
    for value, reason in (
        (wind_ms, "no_wind"),
        (delta_t, "no_temperature_humidity"),
        (precip, "no_rain"),
        (rain_forecast, "no_rain_forecast"),
    ):
        if value is None:
            return "unknown", reason
    if not inversion_known:
        return "unknown", "no_inversion_data"
    if not recent:
        return "unknown", "old_reading"
    if not 2 <= delta_t <= 8:
        return "caution", None
    if above(precip_prob, 50):
        return "caution", "rain_risk"
    if sensitivity == "high":
        return "caution", "crop_sensitive"
    return "optimal", None


def _sum_closed_days(days: list, key: str) -> Optional[float]:
    """Sum over the closed days, or None unless every one of them carries the value."""
    values = [_number(day.get(key), 0) for day in days]
    if len(values) < CLOSED_DAYS or any(v is None for v in values):
        return None
    return sum(values)


def calculate_agro_status(
    lat: float,
    lon: float,
    parcel_entity: dict,
    weather_observation: dict,
    weather_3d: Optional[list] = None,
    sensor_data: Optional[dict] = None,
    soil_texture: Optional[dict] = None,
    parcel_altitude_m: float = 0.0,
    station_altitude_m: float = 0.0,
    parcel_aspect_deg: float = 0.0,
    parcel_slope_deg: float = 0.0,
    nearby_stations: Optional[list] = None,
) -> dict:
    """
    Calculate agronomic status with semaphores for a parcel.

    Uses weather data from the weather-worker (WeatherObserved telemetry). The
    rain forecast of the day comes in `weather_observation["rain_forecast_mm"]`.

    Workability compares soil moisture with the tillage limits of the top soil
    horizon (`soil_texture["wet_tillage_limit"]` / `["dry_tillage_limit"]`,
    published by the soil module). Without them the semaphore is `unknown`.

    Returns a dict with weather, semaphores, and metrics.
    """
    # 1. Extract current conditions from weather observation
    raw_temperature = weather_observation.get("temp_avg")
    raw_humidity = weather_observation.get("humidity_avg")

    # 1.5 — Apply spatial downscaling for parcel-specific microclimate
    # Uses the unified downscale_for_parcel() from common module — same as
    # GET /parcel/{id} endpoint, ensuring consistent temperature/radiation/delta-T
    # across all per-parcel weather endpoints.
    downscaling_applied = False
    need_downscaling = (
        abs(parcel_altitude_m - station_altitude_m) > 10 or parcel_slope_deg >= 1.0
    )
    if need_downscaling or nearby_stations:
        try:
            from weather_utils.spatial_downscaler import downscale_for_parcel

            obs_dt = weather_observation.get("observed_at")
            doy = obs_dt.timetuple().tm_yday if hasattr(obs_dt, "timetuple") else None

            corrected = downscale_for_parcel(
                weather_data=weather_observation,
                parcel_lat=lat,
                parcel_lon=lon,
                parcel_altitude_m=parcel_altitude_m,
                station_altitude_m=station_altitude_m,
                parcel_aspect_deg=parcel_aspect_deg,
                parcel_slope_deg=parcel_slope_deg,
                doy=doy,
                nearby_stations=nearby_stations,
            )
            # Apply corrected values back to the extracted variables
            raw_temperature = corrected.get("temp_avg", raw_temperature)
            raw_humidity = corrected.get("humidity_avg", raw_humidity)
            # Also update the weather_observation dict so downstream uses corrected values
            # (the raster values are already at the parcel).
            raster = weather_observation.get("_weather_map_fields") or ()
            weather_observation.update(
                {k: v for k, v in corrected.items() if k in weather_observation and k not in raster}
            )
            downscaling_applied = True

        except ImportError:
            logger.debug("Spatial downscaler not available for agro-status")
        except Exception as exc:
            logger.warning(f"Agro-status downscaling error: {exc}")

    # 2. Aggregate 3-day precipitation and ET0 from history
    # A sum with a day missing is not a 3-day sum: it is unknown.
    precip_3d = _sum_closed_days(weather_3d or [], "precip_mm")
    et0_3d = _sum_closed_days(weather_3d or [], "eto_mm")

    weather_data = {
        "temperature": raw_temperature,
        "humidity": raw_humidity,
        "wind_speed": weather_observation.get("wind_speed_ms"),
        "wind_direction": weather_observation.get("wind_direction_deg"),
        "pressure": weather_observation.get("pressure_hpa"),
        "precipitation": _number(weather_observation.get("precip_mm"), 0),
        "eto_today": weather_observation.get("eto_mm"),
        "precipitation_3d": round(precip_3d, 2) if precip_3d is not None else None,
        "eto_3d": round(et0_3d, 2) if et0_3d is not None else None,
        "wind_gusts": weather_observation.get("wind_gusts_ms"),
        # Time of the reading itself; never "now" when it is unknown.
        "observed_at": weather_observation.get("observed_at"),
    }

    # 3. Fuse sensor and weather data (Sensor > weather observation)
    fused = {
        "temperature": weather_data.get("temperature"),
        "humidity": weather_data.get("humidity"),
        "wind_speed": weather_data.get("wind_speed"),
        "wind_direction": weather_data.get("wind_direction"),
        "pressure": weather_data.get("pressure"),
        "precipitation": weather_data.get("precipitation"),
        "precipitation_3d": weather_data.get("precipitation_3d"),
        "eto_today": weather_data.get("eto_today"),
        "eto_3d": weather_data.get("eto_3d"),
        "wind_gusts": weather_data.get("wind_gusts"),
        "observed_at": weather_data.get("observed_at"),
        "sources": {
            "temperature": "WEATHER-OBS",
            "humidity": "WEATHER-OBS",
            "wind_speed": "WEATHER-OBS",
            "wind_direction": "WEATHER-OBS",
            "pressure": "WEATHER-OBS",
            "precipitation": "WEATHER-OBS",
            "wind_gusts": "WEATHER-OBS",
        },
        "source_confidence": "WEATHER-OBS",
    }

    if sensor_data and sensor_data.get("payload"):
        payload = sensor_data["payload"]
        # A value that the sensor does not carry, that is impossible or that is old never
        # replaces the one that is known.
        recent = _is_recent(sensor_data.get("observed_at"))
        for field, keys in (
            ("temperature", ("temperature", "temp")),
            ("humidity", ("humidity",)),
            ("wind_speed", ("wind_speed",)),
            ("wind_direction", ("wind_direction",)),
            ("pressure", ("pressure",)),
        ):
            limits = _POSSIBLE.get(field, (-math.inf,))
            value = next((v for k in keys if (v := _number(payload.get(k), *limits)) is not None), None)
            if recent and value is not None:
                fused[field] = value
                fused["sources"][field] = "SENSOR_REAL"
        # A sensor nearby is not the source of a status that took nothing from it.
        if "SENSOR_REAL" in fused["sources"].values():
            fused["source_confidence"] = "SENSOR_REAL"
            fused["sensor"] = {
                "external_id": sensor_data["external_id"],
                "name": sensor_data["name"],
                "distance_m": sensor_data["distance_m"],
                "last_observation": sensor_data["observed_at"],
            }

    for field, limits in _POSSIBLE.items():
        fused[field] = _number(fused[field], *limits)

    # 4. Calculate water balance
    fused["water_balance"] = _calc_water_balance(
        fused.get("precipitation_3d"), fused.get("eto_3d")
    )

    # Last day of the balance: not always yesterday, which is closed some hours into today.
    last_day = max((d["observed_at"] for d in weather_3d or [] if d.get("observed_at")), default=None)
    balance_until = last_day.astimezone(timezone.utc).date().isoformat() if last_day and fused["water_balance"] is not None else None

    # 5. Calculate Delta-T
    delta_t = None
    if fused.get("temperature") is not None and fused.get("humidity") is not None:
        delta_t = _calc_delta_t(fused["temperature"], fused["humidity"])

    # 6. Semaphores
    semaphores = {
        "spraying": "unknown",
        "workability": "unknown",
        "irrigation": "unknown",
    }

    def kmh(ms):
        return None if ms is None else ms * 3.6

    wind_speed_kmh = kmh(fused.get("wind_speed"))
    wind_gusts_kmh = kmh(fused.get("wind_gusts"))
    precip = fused.get("precipitation")

    # 6a. Spraying semaphore
    precip_prob = weather_observation.get("precip_probability")
    rain_forecast = _number(weather_observation.get("rain_forecast_mm"), 0)

    # Phenological stage awareness
    crop_stage = _extract_crop_stage(parcel_entity)
    crop_sensitivity = _crop_spraying_sensitivity(crop_stage)

    # Temperature inversion detection (day/night ΔT > 15°C + low wind)
    temp_min_24h = weather_observation.get("temp_min")
    temp_current = fused.get("temperature")
    inversion_risk = False
    if None not in (temp_min_24h, temp_current, wind_speed_kmh):
        delta_t_daynight = temp_current - temp_min_24h
        if delta_t_daynight > 15 and wind_speed_kmh < 5:
            inversion_risk = True
    # With the raster not read, a calm could hide an inversion; no raster at all is not a failure.
    inversion_known = not (
        weather_observation.get("_weather_map_failed")
        and temp_min_24h is None and wind_speed_kmh is not None and wind_speed_kmh < 5
    )

    semaphores["spraying"], spraying_reason = classify_spraying(
        fused.get("wind_speed"), wind_gusts_kmh, delta_t, precip, rain_forecast, precip_prob,
        inversion_risk, crop_sensitivity, _is_recent(weather_observation.get("observed_at")),
        inversion_known,
    )
    spraying_missing = [
        name
        for name, value in (
            ("wind_speed", wind_speed_kmh),
            ("temperature_humidity", delta_t),
            ("precipitation", precip),
            ("rain_forecast", rain_forecast),
            ("wind_gusts", wind_gusts_kmh),
        )
        if value is None
    ]

    # 6b. Workability (tempero) semaphore: this parcel's soil moisture against the
    # limits the soil module publishes for its top horizon.
    soil_moisture = None
    soil_moisture_provenance = None
    if sensor_data and sensor_data.get("payload"):
        soil_moisture = _extract_soil_moisture(sensor_data["payload"])
        if soil_moisture is not None:
            soil_moisture_provenance = "iot_sensor"
    if soil_moisture is None:
        # Fallback: modelled moisture from the per-parcel virtual station
        # (Open-Meteo ERA5), normalised into weather_observation by the router
        # (percent scale via _soil_percent there). _as_volumetric_fraction
        # resolves percent and fraction alike, so both router paths are safe.
        # NOTE: _extract_float defaults to 0.0 — a missing key must stay None,
        # not read as bone-dry soil (default=None makes absence explicit).
        soil_moisture = _as_volumetric_fraction(
            _extract_float(
                weather_observation.get("soil_moisture_0_10cm"), None
            )
        )
        if soil_moisture is not None:
            soil_moisture_provenance = "parcel_weather"

    recent_precip = fused.get("precipitation_3d")

    soil = soil_texture or {}
    wet_limit = soil.get("wet_tillage_limit")
    dry_limit = soil.get("dry_tillage_limit")
    semaphores["workability"], workability_reason = classify_workability(
        soil_moisture, wet_limit, dry_limit
    )
    limits_applied = _tillage_limits(wet_limit, dry_limit) is not None
    # A sensor measures this parcel's soil; the virtual station's moisture comes
    # from a reanalysis with its own generic soil, so against this parcel's limits
    # it is only a regional estimate.
    workability_source = {
        "iot_sensor": "iot_sensor",
        "parcel_weather": "regional_estimate",
    }.get(soil_moisture_provenance)

    # 6c. Irrigation semaphore
    water_balance = fused.get("water_balance")
    if water_balance is not None:
        if water_balance > 0:
            semaphores["irrigation"] = "satisfied"
        elif water_balance < -5:
            semaphores["irrigation"] = "deficit"
        else:
            semaphores["irrigation"] = "alert"

    # 7. Post-rain workability recovery prediction
    hydrologic_group = soil.get("hydrologic_group")
    recovery_hours = None
    if (
        hydrologic_group
        and semaphores["workability"] == "too_wet"
        and recent_precip is not None
        and recent_precip > 0
    ):
        recovery_hours = _estimate_recovery_hours(hydrologic_group, recent_precip)

    parcel_name = "Unnamed"
    name_attr = parcel_entity.get("name", {})
    if isinstance(name_attr, dict):
        parcel_name = name_attr.get("value", "Unnamed")

    return {
        "parcel_id": parcel_entity.get("id", ""),
        "parcel_name": parcel_name,
        "centroid": {"latitude": lat, "longitude": lon},
        "weather": fused,
        "semaphores": semaphores,
        "metrics": {
            "temperature": fused.get("temperature"),
            "humidity": fused.get("humidity"),
            "delta_t": delta_t,
            "water_balance": fused.get("water_balance"),
            "wind_speed": fused.get("wind_speed"),
            "wind_gusts": fused.get("wind_gusts"),
            "precip_probability": precip_prob,
            "rain_forecast_mm": rain_forecast,
            "spraying_reason": spraying_reason,
            "spraying_wind_limit_ms": SPRAYING_WIND_LIMIT_MS,
            "spraying_missing": spraying_missing,
            "irrigation_reason": "incomplete_days" if water_balance is None else None,
            "balance_until": balance_until,
            "soil_moisture": soil_moisture,
            # The host panel reads `metrics.moisture` as a PERCENT (it appends
            # `%`), while `soil_moisture` is the analytical 0-1 fraction. Keep
            # both: fraction for models, percent for display.
            "moisture": (soil_moisture * 100.0) if soil_moisture is not None else None,
            "soil_moisture_provenance": soil_moisture_provenance,
            "workability_source": workability_source,
            "workability_reason": workability_reason,
            "wet_tillage_limit": wet_limit if limits_applied else None,
            "dry_tillage_limit": dry_limit if limits_applied else None,
        },
        "soil": {
            "texture_applied": limits_applied,
            "field_capacity": _water_content_or_none(soil.get("field_capacity")),
            "wilting_point": _water_content_or_none(soil.get("wilting_point")),
            "ksat": soil.get("ksat"),
            "hydrologic_group": hydrologic_group,
            "recovery_hours": recovery_hours,
            "texture_class": soil.get("texture_class"),
            "source": soil.get("source"),
        }
        if soil_texture
        else None,
        "crop": {
            "stage": crop_stage,
            "spraying_sensitivity": crop_sensitivity,
        }
        if crop_stage
        else None,
        "inversion_risk": inversion_risk,
        "source_confidence": fused.get("source_confidence", "WEATHER-OBS"),
        "downscaling": "applied" if downscaling_applied else "unavailable",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
