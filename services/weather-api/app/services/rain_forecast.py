"""Rain forecast of the day at a point, kept for a few minutes.

A failed read is kept too, for less time: with the provider down, every panel
opened would otherwise wait for it again.
"""

import threading
import time
from typing import Callable, Optional

from app.services.daily_fill import fetch_open_meteo_forecast

KEEP_S = 600
KEEP_FAILED_S = 60

_kept: dict[tuple, tuple[float, Optional[float]]] = {}
_lock = threading.Lock()
_monotonic = time.monotonic


def rain_forecast_today(
    tenant_id: str, lat: float, lon: float, altitude_m: float, http_get: Callable, timeout
) -> Optional[float]:
    """Rain (mm) forecast for the whole local day, hours gone included; None when not read.

    ``timeout`` None means there is no time left to ask: only a kept value answers.
    """
    key = (tenant_id, round(lat, 4), round(lon, 4), altitude_m)
    with _lock:
        until, value = _kept.get(key, (0.0, None))
    if _monotonic() < until:
        return value
    if timeout is None:
        return None
    forecast = fetch_open_meteo_forecast(lat, lon, altitude_m or None, 1, http_get=http_get, timeout=timeout)
    value = (forecast.get("days", {}).get(forecast.get("local_today")) or {}).get("precip_mm")
    now = _monotonic()
    with _lock:
        for old in [k for k, (expires, _) in _kept.items() if expires <= now]:
            del _kept[old]
        _kept[key] = (now + (KEEP_FAILED_S if value is None else KEEP_S), value)
    return value
