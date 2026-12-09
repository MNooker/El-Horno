"""Configuración, errores, conexión a SQLite y validación de entradas: lo que comparten todos los dominios."""

from __future__ import annotations

import json
import os
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo


TZ_NAME = "America/Chihuahua"
MAX_ID = 2**53 - 1    # mayor entero que JSON/JavaScript representa sin perder precisión
os.environ["TZ"] = TZ_NAME
if hasattr(time, "tzset"):
    time.tzset()
ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("HORNO_DATA_DIR", str(ROOT / "data")))
DATA.mkdir(parents=True, exist_ok=True)
os.chmod(DATA, 0o700)
DB = DATA / "elhorno.sqlite3"
KEYS = DATA / "accesos.json"
ROLES = ("admin", "caja", "repartidor")
DRIVERS = tuple(f"Repartidor {i}" for i in range(1, 6))
# Un perfil por persona: cada repartidor tiene su propia clave y solo ve/mueve sus entregas.
PROFILES: dict[str, tuple[str, str | None]] = {
    "admin": ("admin", None),
    "caja": ("caja", None),
    **{f"repartidor{i}": ("repartidor", d) for i, d in enumerate(DRIVERS, 1)},
}


def load_credentials() -> dict[str, str]:
    stored: dict[str, str] = json.loads(KEYS.read_text()) if KEYS.exists() else {}
    if "repartidor" in stored:  # migración: la clave única anterior pasa a Repartidor 1
        stored.setdefault("repartidor1", stored.pop("repartidor"))
    missing = [p for p in PROFILES if p not in stored]
    for profile in missing:
        stored[profile] = secrets.token_urlsafe(12)
    if missing or not KEYS.exists():
        KEYS.write_text(json.dumps(stored, indent=2))
        KEYS.chmod(0o600)
    return {p: stored[p] for p in PROFILES}


CREDENTIALS: dict[str, str] = load_credentials()
LOCK = threading.RLock()  # serializa lecturas y escrituras de SQLite


class Invalid(Exception):
    """Dato o permiso inválido; su mensaje es seguro de mostrar al cliente."""


class Forbidden(Invalid):
    """Permiso insuficiente (HTTP 403)."""


class TooMany(Invalid):
    """Límite de intentos superado (HTTP 429)."""


class ClosingConnection(sqlite3.Connection):
    def __exit__(self, *args: Any) -> Any:
        try:
            return super().__exit__(*args)
        finally:
            self.close()


TURSO_URL = os.environ.get("TURSO_DATABASE_URL", "")


def connect() -> sqlite3.Connection:
    if TURSO_URL:
        import turso  # solo con Turso se necesita la dependencia libsql
        db: Any = turso.connect(TURSO_URL, os.environ.get("TURSO_AUTH_TOKEN", ""))
    else:
        db = sqlite3.connect(DB, timeout=15, factory=ClosingConnection)
    db.execute("PRAGMA foreign_keys=ON")
    return db  # type: ignore[no-any-return]


def require(condition: object, message: str) -> None:
    if not condition:
        raise Invalid(message)


def integer(v: object, lo: int = 0, hi: int = 100000) -> int:
    require(isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi, "Cantidad inválida.")
    return v  # type: ignore[return-value]


def money(v: object) -> Decimal:
    require(isinstance(v, (int, float)) and not isinstance(v, bool), "Importe inválido.")
    amount = Decimal(str(v))
    require(amount.is_finite() and 0 <= amount <= 100000, "Importe inválido.")
    require(amount == amount.quantize(Decimal("0.01")), "Importe inválido.")
    return amount


def json_money(amount: Decimal) -> float:
    """Conservar números JSON heredados; convertir solo al guardar/responder."""
    return float(amount)


def text(v: object, n: int = 250) -> str:
    return str(v or "").strip()[:n]


def request_id(a: dict[str, Any]) -> str:
    """Identificador de idempotencia que manda el cliente en operaciones que escriben (8–80 caracteres seguros)."""
    value = text(a.get("requestId"), 80)
    require(re.fullmatch(r"[A-Za-z0-9_-]{8,80}", value), "Falta el identificador de la operación.")
    return value


def digits(v: object) -> str:
    return "".join(c for c in str(v or "") if c.isdigit())


LOCAL_TZ = ZoneInfo(TZ_NAME)


def now_ms() -> int:
    return int(time.time() * 1000)


def today() -> str:
    """Fecha de hoy en la zona del negocio: la pantalla no calcula fechas de negocio con UTC."""
    return datetime.fromtimestamp(now_ms() / 1000, LOCAL_TZ).date().isoformat()
