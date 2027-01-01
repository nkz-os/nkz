"""Rain forecast of the day at a point, kept for a few minutes.

A failed read is kept too, for less time: with the provider down, every panel
opened would otherwise wait for it again.
"""

import math
import threading
import time
from datetime import datetime, timedelta
from typing import Callable, Optional

from app.services.daily_fill import fetch_open_meteo_forecast

READ_LIMIT_S = 5
KEEP_S = 600
KEEP_FAILED_S = 60

_kept: dict[tuple, tuple[float, Optional[float]]] = {}
_lock = threading.Lock()
_monotonic = time.monotonic


def _today(forecast: dict) -> tuple[Optional[float], float]:
    """(rain of the local day, seconds it is good for); None when it is not a real amount."""
    value = (forecast.get("days", {}).get(forecast.get("local_today")) or {}).get("precip_mm")
    if value is None or not math.isfinite(value) or value < 0:
        return None, KEEP_FAILED_S
    now = datetime.fromisoformat(forecast["local_now"])
    midnight = datetime.combine(now.date() + timedelta(days=1), datetime.min.time())
    # The next day has its own rain. `local_now` has no seconds: it may be a minute later.
    return value, min(KEEP_S, (midnight - now).total_seconds() - 60)


def rain_forecast_seconds_left(tenant_id: str, lat: float, lon: float, altitude_m: float) -> float:
    """How long the kept value still stands for today; 0 when there is none."""
    with _lock:
        until, _ = _kept.get((tenant_id, round(lat, 4), round(lon, 4), altitude_m), (0.0, None))
    return max(0.0, until - _monotonic())


def rain_forecast_today(
    tenant_id: str, lat: float, lon: float, altitude_m: float, http_get: Callable, timeout: Optional[tuple]
) -> Optional[float]:
    """Rain (mm) forecast for the whole local day, hours gone included; None when not read.

    ``timeout`` is (connect, read), or None when there is no time left to ask: then only
    a kept value answers. A failure is kept only if the provider had its whole time.
    Kept from when it was asked: the time the answer took counts.
    """
    key = (tenant_id, round(lat, 4), round(lon, 4), altitude_m)
    with _lock:
        until, value = _kept.get(key, (0.0, None))
    if _monotonic() < until:
        return value
    if timeout is None:
        return None
    asked = _monotonic()
    value, keep_s = _today(
        fetch_open_meteo_forecast(lat, lon, altitude_m or None, 1, http_get=http_get, timeout=timeout)
    )
    now = _monotonic()
    with _lock:
        for old in [k for k, (expires, _) in _kept.items() if expires <= now]:
            del _kept[old]
        if value is None:
            if key in _kept:  # another request read it meanwhile
                return _kept[key][1]
            if timeout[1] < READ_LIMIT_S:
                return None
        _kept[key] = (asked + keep_s, value)
    return value
