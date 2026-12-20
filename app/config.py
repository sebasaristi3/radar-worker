"""Configuración del worker. Todo viene de variables de entorno; nada va escrito en el código."""

from __future__ import annotations

import os
from dataclasses import dataclass


class ConfigError(RuntimeError):
    pass


def _entero(nombre: str, defecto: int, minimo: int = 1) -> int:
    crudo = os.environ.get(nombre, "").strip()
    if not crudo:
        return defecto
    try:
        valor = int(crudo)
    except ValueError as e:
        raise ConfigError(f"{nombre} debe ser un número entero, no '{crudo}'.") from e
    if valor < minimo:
        raise ConfigError(f"{nombre} debe ser {minimo} o más.")
    return valor


@dataclass(frozen=True)
class Config:
    supabase_url: str
    service_key: str
    gosom_bin: str = "gosom"
    gosom_concurrency: int = 2
    gosom_inactivity: str = "3m"
    poll_seconds: int = 10
    search_timeout_min: int = 25
    stale_running_min: int = 45
    cache_days: int = 30
    workdir: str = "/tmp/radar"


def cargar() -> Config:
    """Lee las variables. Falla con un mensaje claro si falta alguna obligatoria."""
    url = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    clave = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    faltan = [n for n, v in (("SUPABASE_URL", url), ("SUPABASE_SERVICE_ROLE_KEY", clave)) if not v]
    if faltan:
        raise ConfigError("Faltan variables de entorno: " + ", ".join(faltan))
    if not url.startswith("https://"):
        raise ConfigError("SUPABASE_URL debe empezar por https://")
    return Config(
        supabase_url=url,
        service_key=clave,
        gosom_bin=os.environ.get("GOSOM_BIN", "gosom").strip() or "gosom",
        gosom_concurrency=_entero("GOSOM_CONCURRENCY", 2),
        gosom_inactivity=os.environ.get("GOSOM_INACTIVITY", "3m").strip() or "3m",
        poll_seconds=_entero("POLL_SECONDS", 10),
        search_timeout_min=_entero("SEARCH_TIMEOUT_MIN", 25),
        stale_running_min=_entero("STALE_RUNNING_MIN", 45),
        cache_days=_entero("CACHE_DAYS", 30, minimo=0),
        workdir=os.environ.get("RADAR_WORKDIR", "/tmp/radar").strip() or "/tmp/radar",
    )
