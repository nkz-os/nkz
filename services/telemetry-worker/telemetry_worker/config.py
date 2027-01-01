"""
Application settings.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Optional

from pydantic import Field
from pydantic_settings import BaseSettings


# Limit of every Redis connection and command. They run at start and once per reading:
# a hung Redis must not hold either.
REDIS_TIMEOUT_SECONDS = 2


class Settings(BaseSettings):
    api_prefix: str = "/api"
    postgres_url: str
    redis_url: str = "redis://redis-service:6379/0"
    # Redis requires auth in this cluster (redis-secret/password). Empty = no auth
    # (local dev); wired via REDIS_PASSWORD env in gitops-config overlays.
    redis_password: str = ""
    enable_queue: bool = True
    queue_dsn: Optional[str] = None
    log_level: str = "INFO"
    orion_url: str = "http://orion-ld-service:1026"
    context_url: str = "http://api-gateway-service:5000/ngsi-ld-context.json"
    telemetry_dedup_enabled: bool = True
    # Consumer of the late queue (readings of already compressed weeks): off unless switched on.
    late_queue_enabled: bool = False
    # UTC intervals in which it never starts a week (the backups); "HH:MM-HH:MM,..."
    late_queue_blackouts_utc: str = "04:45-05:15,10:45-11:15,16:45-17:15"
    # Load gate: minimum CPU idle (%) in each of three 5 s samples before a week starts.
    late_queue_min_cpu_idle: float = 40.0

    model_config = {"env_prefix": "", "case_sensitive": False}


@lru_cache()
def get_settings() -> Settings:
    return Settings()

