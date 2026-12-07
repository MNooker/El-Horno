"""Configuración, errores, conexión a SQLite y validación de entradas: lo que comparten todos los dominios."""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
import threading
import time
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo


os.environ["TZ"] = "America/Chihuahua"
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


def connect() -> sqlite3.Connection:
    db = sqlite3.connect(DB, timeout=15, factory=ClosingConnection)
    db.execute("PRAGMA foreign_keys=ON")
    return db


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


def digits(v: object) -> str:
    return "".join(c for c in str(v or "") if c.isdigit())


LOCAL_TZ = ZoneInfo("America/Chihuahua")


def now_ms() -> int:
    return int(time.time() * 1000)
