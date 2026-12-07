#!/usr/bin/env python3
"""El Horno: servidor local, API y SQLite; solo biblioteca estándar de Python."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import traceback
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from http.cookies import SimpleCookie
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, NotRequired, TypedDict, TypeVar
from urllib.parse import parse_qs, unquote, urlparse
from zoneinfo import ZoneInfo

from public_contact import ContactError, publish_contact, read_contact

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

CATEGORIES = ("Bollería", "Pan dulce", "Pan de mesa", "Pasteles", "Bebidas", "Paquetes")
ACTIVE = ("new", "prep", "ready", "route")
MAX_ACTIVE_PER_PHONE = 3  # pedidos en curso por teléfono
MAX_ONLINE_PIECES = 60  # piezas por pedido web
EXPIRE_AFTER_MS = 30 * 60 * 1000  # un pedido "new" se anula 30 min tras su horario
SESSION_SECONDS = 12 * 3600

LOCK = threading.RLock()  # serializa lecturas y escrituras de SQLite


class Product(TypedDict):
    id: str
    n: str
    c: str
    p: float
    s: int
    l: int  # noqa: E741 (nombre heredado del contrato JSON)
    e: str
    d: str
    i: str
    a: str
    w: str


class Site(TypedDict):
    hero: str
    sub: str
    promo: str
    addr: str
    phone: str
    wa: str
    ig: str
    open: int
    close: int
    fee: float
    freeFrom: float
    driverPay: float


class Order(TypedDict):
    id: str
    type: str
    status: str
    name: str
    phone: str
    addr: str
    slot: str
    pay: str
    note: str
    items: list[dict[str, Any]]
    sub: float
    fee: float
    total: float
    at: int
    requestId: NotRequired[str]
    scheduledAt: NotRequired[float]
    paid: NotRequired[bool]
    paymentStatus: NotRequired[str]
    completedAt: NotRequired[int]
    driver: NotRequired[str]
    driverPay: NotRequired[float]
    picked: NotRequired[bool]
    demo: NotRequired[bool]
    expired: NotRequired[bool]
    cancelReason: NotRequired[str]
    log: NotRequired[list[dict[str, Any]]]


class State(TypedDict):
    seq: int
    rev: int
    site: Site
    products: list[Product]
    orders: list[Order]


class Invalid(Exception):
    """Dato o permiso inválido; su mensaje es seguro de mostrar al cliente."""


class Forbidden(Invalid):
    """Permiso insuficiente (HTTP 403)."""


class TooMany(Invalid):
    """Límite de intentos superado (HTTP 429)."""


# --------------------------------------------------------------------------- #
# Límite de intentos y sesiones (compartidos entre hilos, siempre bajo lock)
# --------------------------------------------------------------------------- #
_HITS: dict[str, list[float]] = {}
SESSIONS: dict[str, dict[str, Any]] = {}
_GUARD = threading.Lock()


def check_limit(key: str, limit: int, window: int) -> None:
    """Lanza TooMany si `key` ya acumuló `limit` golpes en los últimos `window` s."""
    now = time.time()
    with _GUARD:
        hits = [t for t in _HITS.get(key, ()) if t > now - window]
        _HITS[key] = hits
        if len(hits) >= limit:
            raise TooMany("Demasiados intentos. Espera unos minutos e inténtalo de nuevo.")


def strike(*keys: str) -> None:
    now = time.time()
    with _GUARD:
        for key in keys:
            _HITS.setdefault(key, []).append(now)
        if len(_HITS) > 2000:  # purga claves sin actividad reciente
            for stale in [k for k, v in _HITS.items() if not v or v[-1] < now - 3600]:
                del _HITS[stale]


def forgive(key: str) -> None:
    with _GUARD:
        _HITS.pop(key, None)


def open_session(profile: str, employee_role: str | None = None) -> str:
    token, now = secrets.token_urlsafe(32), time.time()
    with _GUARD:
        for old in [t for t, s in SESSIONS.items() if s["expires"] <= now]:
            del SESSIONS[old]
        role, driver = PROFILES[profile] if employee_role is None else (
            employee_role, profile if employee_role == "repartidor" else None
        )
        SESSIONS[token] = {"role": role, "driver": driver, "employee": profile if employee_role else None,
                           "profile": profile, "expires": now + SESSION_SECONDS}
    return token


def session_who(token: str | None) -> tuple[str | None, str | None]:
    with _GUARD:
        session = SESSIONS.get(token or "")
    if not session or session["expires"] <= time.time():
        return None, None
    if employee := session["employee"]:
        with connect() as db:
            if not db.execute("SELECT 1 FROM employees WHERE username=? AND active=1", (employee,)).fetchone():
                return None, None
    return session["role"], session["driver"]


def session_role(token: str | None) -> str | None:
    return session_who(token)[0]


def session_actor(token: str | None) -> dict[str, Any] | None:
    """Quién actúa: rol, etiqueta de auditoría y employee_id si tiene cuenta individual."""
    with _GUARD:
        session = SESSIONS.get(token or "")
    if not session or session["expires"] <= time.time():
        return None
    employee = None
    if session["employee"]:
        with connect() as db:
            row = db.execute("SELECT id FROM employees WHERE username=? AND active=1", (session["employee"],)).fetchone()
        if not row:
            return None
        employee = row[0]
    return {"role": session["role"], "label": session["profile"], "employee": employee}


def close_session(token: str | None) -> None:
    with _GUARD:
        SESSIONS.pop(token or "", None)


# --------------------------------------------------------------------------- #
# Base de datos
# --------------------------------------------------------------------------- #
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


SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS products (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS orders (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS meta (id INTEGER PRIMARY KEY CHECK(id=1), seq INTEGER NOT NULL, rev INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS employees (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL, username TEXT UNIQUE,
    salt BLOB, password_hash BLOB, active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS shifts (
    id INTEGER PRIMARY KEY, employee_id INTEGER NOT NULL REFERENCES employees(id),
    starts TEXT NOT NULL, ends TEXT NOT NULL, CHECK(starts < ends)
);
CREATE TABLE IF NOT EXISTS payroll (
    id INTEGER PRIMARY KEY, employee_id INTEGER NOT NULL REFERENCES employees(id),
    starts TEXT NOT NULL, ends TEXT NOT NULL, gross_cents INTEGER NOT NULL,
    deductions_cents INTEGER NOT NULL, paid_at TEXT,
    CHECK(starts <= ends), CHECK(gross_cents > 0 AND deductions_cents BETWEEN 0 AND gross_cents),
    UNIQUE(employee_id, starts, ends)
);
-- Asistencia diaria (solo tablas nuevas; las anteriores no cambian). `at` es un instante UTC ISO 8601.
CREATE TABLE IF NOT EXISTS attendance_events (
    id INTEGER PRIMARY KEY, employee_id INTEGER NOT NULL REFERENCES employees(id),
    kind TEXT NOT NULL CHECK(kind IN ('in','break_start','break_end','out')),
    at TEXT NOT NULL, manual INTEGER NOT NULL DEFAULT 0 CHECK(manual IN (0,1)),
    captured_by TEXT NOT NULL, captured_by_employee INTEGER REFERENCES employees(id),
    request_id TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS attendance_events_employee ON attendance_events(employee_id, at);
CREATE TABLE IF NOT EXISTS attendance_corrections (
    id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES attendance_events(id),
    old_at TEXT NOT NULL, new_at TEXT NOT NULL, reason TEXT NOT NULL,
    corrected_by TEXT NOT NULL, corrected_by_employee INTEGER REFERENCES employees(id), corrected_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS attendance_corrections_event ON attendance_corrections(event_id, id);
CREATE TRIGGER IF NOT EXISTS attendance_events_keep_original BEFORE UPDATE ON attendance_events
BEGIN SELECT RAISE(ABORT, 'El registro original de asistencia no se modifica.'); END;
CREATE TRIGGER IF NOT EXISTS attendance_events_no_delete BEFORE DELETE ON attendance_events
BEGIN SELECT RAISE(ABORT, 'El registro original de asistencia no se borra.'); END;
CREATE TRIGGER IF NOT EXISTS attendance_corrections_keep BEFORE UPDATE ON attendance_corrections
BEGIN SELECT RAISE(ABORT, 'Las correcciones no se modifican.'); END;
CREATE TRIGGER IF NOT EXISTS attendance_corrections_no_delete BEFORE DELETE ON attendance_corrections
BEGIN SELECT RAISE(ABORT, 'Las correcciones no se borran.'); END;
-- Prenómina (solo tablas nuevas). Tarifas, permisos y periodos aprobados no se modifican ni se borran.
CREATE TABLE IF NOT EXISTS pay_rates (
    id INTEGER PRIMARY KEY, employee_id INTEGER NOT NULL REFERENCES employees(id),
    hourly_cents INTEGER NOT NULL CHECK(hourly_cents > 0), effective_from TEXT NOT NULL,
    created_by TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(employee_id, effective_from)
);
CREATE TABLE IF NOT EXISTS absences (
    id INTEGER PRIMARY KEY, employee_id INTEGER NOT NULL REFERENCES employees(id),
    day TEXT NOT NULL, paid INTEGER NOT NULL CHECK(paid IN (0,1)), reason TEXT NOT NULL,
    created_by TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(employee_id, day)
);
CREATE TABLE IF NOT EXISTS prepayrolls (
    id INTEGER PRIMARY KEY, employee_id INTEGER NOT NULL REFERENCES employees(id),
    starts TEXT NOT NULL, ends TEXT NOT NULL, total_cents INTEGER NOT NULL, detail TEXT NOT NULL,
    approved_by TEXT NOT NULL, approved_at TEXT NOT NULL, request_id TEXT NOT NULL UNIQUE, CHECK(starts <= ends)
);
CREATE TABLE IF NOT EXISTS prepayroll_deliveries (
    order_id TEXT PRIMARY KEY, prepayroll_id INTEGER NOT NULL REFERENCES prepayrolls(id)
);
-- Corte de caja (solo tablas nuevas). Un corte cerrado no se modifica ni se borra; su fin (ms, exclusivo) es el inicio del siguiente.
CREATE TABLE IF NOT EXISTS cash_closings (
    id INTEGER PRIMARY KEY, window_start INTEGER NOT NULL UNIQUE, window_end INTEGER NOT NULL,
    float_cents INTEGER NOT NULL CHECK(float_cents >= 0), counted_cents INTEGER NOT NULL CHECK(counted_cents >= 0),
    expected_cents INTEGER NOT NULL, difference_cents INTEGER NOT NULL, note TEXT NOT NULL, detail TEXT NOT NULL,
    closed_by TEXT NOT NULL, closed_at TEXT NOT NULL, request_id TEXT NOT NULL UNIQUE, CHECK(window_end > window_start)
);
-- Conciliación: una fila por venta de tarjeta o transferencia que Administración verificó; la primera verificación se conserva.
CREATE TABLE IF NOT EXISTS cash_verifications (
    order_id TEXT PRIMARY KEY, closing_id INTEGER NOT NULL REFERENCES cash_closings(id),
    verified_by TEXT NOT NULL, verified_at TEXT NOT NULL
);
"""
LOCKED = ("pay_rates", "absences", "prepayrolls", "prepayroll_deliveries", "cash_closings", "cash_verifications")


def initialize() -> None:
    with connect() as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA + "".join(
            f"CREATE TRIGGER IF NOT EXISTS {t}_keep BEFORE UPDATE ON {t} BEGIN SELECT RAISE(ABORT,'Este registro no se modifica.'); END;"
            f"CREATE TRIGGER IF NOT EXISTS {t}_no_delete BEFORE DELETE ON {t} BEGIN SELECT RAISE(ABORT,'Este registro no se borra.'); END;"
            for t in LOCKED))
        if not db.execute("SELECT 1 FROM meta").fetchone():
            seed = json.loads((ROOT / "seed.json").read_text())
            # Los pedidos de ejemplo se identifican claramente y reservan sus piezas.
            for o in seed["orders"]:
                o["demo"] = True
                for item in o["items"]:
                    next(p for p in seed["products"] if p["id"] == item["id"])["s"] -= item["q"]
            db.execute("INSERT INTO meta VALUES(1,?,0)", (seed["seq"],))
            db.execute("INSERT INTO settings VALUES(1,?)", (json.dumps(seed["site"]),))
            db.executemany(
                "INSERT INTO products VALUES(?,?)",
                [(p["id"], json.dumps(p)) for p in seed["products"]],
            )
            db.executemany(
                "INSERT INTO orders VALUES(?,?)",
                [(o["id"], json.dumps(o)) for o in seed["orders"]],
            )
    DB.chmod(0o600)


def read(db: sqlite3.Connection) -> State:
    seq, rev = db.execute("SELECT seq,rev FROM meta WHERE id=1").fetchone()
    orders = [json.loads(x[0]) for x in db.execute("SELECT payload FROM orders")]
    return State(
        seq=seq,
        rev=rev,
        site=json.loads(db.execute("SELECT payload FROM settings").fetchone()[0]),
        products=[json.loads(x[0]) for x in db.execute("SELECT payload FROM products")],
        orders=sorted(orders, key=lambda o: o["at"], reverse=True),
    )


def write(db: sqlite3.Connection, s: State) -> None:
    db.execute("UPDATE meta SET seq=?,rev=rev+1 WHERE id=1", (s["seq"],))
    db.execute("UPDATE settings SET payload=? WHERE id=1", (json.dumps(s["site"]),))
    for table in ("products", "orders"):
        db.executemany(
            f"INSERT INTO {table} VALUES(?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
            [(x["id"], json.dumps(x, ensure_ascii=False)) for x in s[table]],  # type: ignore[literal-required]
        )


# --------------------------------------------------------------------------- #
# Validación
# --------------------------------------------------------------------------- #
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


def password_digest(password: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600_000)


def staff_records(db: sqlite3.Connection) -> dict[str, Any]:
    db.row_factory = sqlite3.Row
    return {
        "employees": [dict(row) for row in db.execute(
            "SELECT id,name,role,username,active FROM employees ORDER BY active DESC,name,id"
        )],
        "shifts": [dict(row) for row in db.execute(
            "SELECT id,employee_id,starts,ends FROM shifts ORDER BY starts DESC,id DESC"
        )],
        "payroll": [dict(row) for row in db.execute(
            "SELECT id,employee_id,starts,ends,gross_cents,deductions_cents,paid_at "
            "FROM payroll ORDER BY ends DESC,id DESC"
        )],
    }


def staff_date(value: object, timed: bool) -> str:
    raw = text(value, 25)
    pattern = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
    if timed:
        pattern += r"T[0-9]{2}:[0-9]{2}"
    require(re.fullmatch(pattern, raw), "Escribe una fecha y hora válidas." if timed else "Escribe una fecha válida.")
    try:
        return datetime.fromisoformat(raw).isoformat(timespec="minutes") if timed else date.fromisoformat(raw).isoformat()
    except ValueError as error:
        raise Invalid("La fecha u hora no existe.") from error


def staff_action(db: sqlite3.Connection, data: dict[str, Any]) -> None:
    op = data.get("action")
    if op == "hire":
        name, role = text(data.get("name"), 100), data.get("role")
        require(name and role in (*ROLES, "produccion"), "Escribe el nombre y elige un puesto válido.")
        username = salt = digest = None
        if role != "produccion":
            username = text(data.get("username"), 60).lower()
            require(re.fullmatch(r"[a-z0-9][a-z0-9._-]{2,31}", username), "Usa de 3 a 32 letras sin acentos, números, puntos o guiones para el usuario.")
            require(username not in PROFILES and not db.execute(
                "SELECT 1 FROM employees WHERE username=?", (username,)
            ).fetchone(), "Ese usuario ya existe.")
            password = data.get("password")
            require(isinstance(password, str) and 12 <= len(password) <= 128, "La clave debe tener de 12 a 128 caracteres.")
            salt = secrets.token_bytes(16)
            digest = password_digest(password, salt)
        db.execute("INSERT INTO employees(name,role,username,salt,password_hash) VALUES(?,?,?,?,?)",
                   (name, role, username, salt, digest))
        return
    if op == "pay":
        result = db.execute("UPDATE payroll SET paid_at=? WHERE id=? AND paid_at IS NULL",
                            (datetime.now().isoformat(timespec="seconds"), integer(data.get("id"), 1, 2**53 - 1)))
        require(result.rowcount, "Ese pago no existe o ya está registrado.")
        return

    employee = integer(data.get("employee"), 1, 2**53 - 1)
    record = db.execute("SELECT username,active FROM employees WHERE id=?", (employee,)).fetchone()
    require(record, "Empleado no encontrado.")
    if op == "deactivate":
        username = record[0]
        require(not username or not any(
            order.get("driver") == username and order["status"] == "route" for order in read(db)["orders"]
        ), "Completa la entrega en curso antes de dar de baja al repartidor.")
        db.execute("UPDATE employees SET active=0 WHERE id=?", (employee,))
        return
    if op == "shift":
        require(record[1], "El empleado está dado de baja.")
        starts, ends = staff_date(data.get("starts"), True), staff_date(data.get("ends"), True)
        require(starts < ends, "La salida debe ser posterior a la entrada.")
        require(not db.execute(
            "SELECT 1 FROM shifts WHERE employee_id=? AND starts<? AND ends>?", (employee, ends, starts)
        ).fetchone(), "El empleado ya tiene un turno en ese horario.")
        db.execute("INSERT INTO shifts(employee_id,starts,ends) VALUES(?,?,?)", (employee, starts, ends))
        return
    if op == "payroll":
        starts, ends = staff_date(data.get("starts"), False), staff_date(data.get("ends"), False)
        require(starts <= ends, "El fin del periodo debe ser igual o posterior al inicio.")
        gross, deductions = money(data.get("gross")), money(data.get("deductions"))
        require(0 < gross and deductions <= gross, "Captura un bruto positivo y deducciones que no lo superen.")
        require(not db.execute(
            "SELECT 1 FROM payroll WHERE employee_id=? AND starts<=? AND ends>=?", (employee, ends, starts)
        ).fetchone(), "Ya existe una nómina para ese empleado en ese periodo.")
        db.execute("INSERT INTO payroll(employee_id,starts,ends,gross_cents,deductions_cents) VALUES(?,?,?,?,?)",
                   (employee, starts, ends, int(gross * 100), int(deductions * 100)))
        return
    raise Invalid("Operación de personal desconocida.")


# --------------------------------------------------------------------------- #
# Asistencia diaria: movimientos inmutables, correcciones aparte, jornadas derivadas
# --------------------------------------------------------------------------- #
LOCAL_TZ = ZoneInfo("America/Chihuahua")
PUNCH_FLOW = {  # estado -> {movimiento permitido: estado siguiente}
    "off": {"in": "working"},
    "working": {"break_start": "break", "out": "off"},
    "break": {"break_end": "working"},
}
PUNCH_REFUSAL = {
    "open": "Ya hay una jornada abierta. Registra la salida antes de una nueva entrada.",
    "closed": "No hay una jornada abierta. Registra la entrada primero.",
    ("working", "break_end"): "No hay un descanso abierto.",
    ("break", "break_start"): "El descanso ya está iniciado. Termínalo antes de iniciar otro.",
    ("break", "out"): "Termina el descanso antes de registrar la salida.",
}
EVENT_SQL = """
SELECT e.id, e.employee_id, e.kind, e.at AS original_at, COALESCE(c.new_at, e.at) AS at, e.manual,
       e.captured_by, c.id IS NOT NULL AS corrected
FROM attendance_events e
LEFT JOIN attendance_corrections c ON c.id = (SELECT MAX(id) FROM attendance_corrections WHERE event_id = e.id)
"""


def utcnow() -> datetime:
    """Reloj del servidor; las pruebas lo sustituyen para fijar la hora."""
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso_utc(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def local_iso(instant: str) -> str:
    return datetime.fromisoformat(instant).astimezone(LOCAL_TZ).isoformat(timespec="seconds")


def clock_label(instant: str) -> str:
    return datetime.fromisoformat(instant).astimezone(LOCAL_TZ).strftime("%d/%m %H:%M")


def manual_time(value: object) -> datetime:
    """Hora escrita por Administración: local de Chihuahua si no trae desfase; nunca en el futuro."""
    raw = text(value, 30)
    require(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(:[0-9]{2})?(Z|[+-][0-9]{2}:[0-9]{2})?", raw),
            "Escribe una fecha y hora válidas.")
    try:
        moment = datetime.fromisoformat(raw)
    except ValueError as error:
        raise Invalid("La fecha u hora no existe.") from error
    moment = moment.replace(tzinfo=LOCAL_TZ) if moment.tzinfo is None else moment
    require(moment.year >= 2020, "La fecha es demasiado antigua.")
    require(moment <= utcnow() + timedelta(minutes=5), "La hora no puede estar en el futuro.")
    return moment.astimezone(timezone.utc).replace(microsecond=0)


def attendance_events(db: sqlite3.Connection, employee: int | None = None) -> list[sqlite3.Row]:
    """Movimientos con su hora vigente (la última corrección, si la hay), en orden cronológico."""
    db.row_factory = sqlite3.Row
    where, args = ("WHERE e.employee_id=?", (employee,)) if employee is not None else ("", ())
    return db.execute(f"{EVENT_SQL} {where} ORDER BY at, e.id", args).fetchall()


def event_view(e: sqlite3.Row, history: dict[int, list[dict[str, Any]]] | None = None) -> dict[str, Any]:
    out = {"id": e["id"], "kind": e["kind"], "at": e["at"], "local": local_iso(e["at"]), "corrected": bool(e["corrected"])}
    if history is not None:  # detalle para Administración
        out |= {"manual": bool(e["manual"]), "capturedBy": e["captured_by"]}
        if e["corrected"]:
            out |= {"originalLocal": local_iso(e["original_at"]), "corrections": history[e["id"]]}
    return out


def punch_state(events: list[sqlite3.Row]) -> str:
    state = "off"
    for event in events:
        state = PUNCH_FLOW[state][event["kind"]]
    return state


def attendance_status(db: sqlite3.Connection, employee: int) -> dict[str, Any]:
    events = attendance_events(db, employee)
    person = db.execute("SELECT id,name,role,active FROM employees WHERE id=?", (employee,)).fetchone()
    state = punch_state(events)
    return {
        "employee": {"id": person["id"], "name": person["name"], "role": person["role"]},
        "state": state,
        "next": list(PUNCH_FLOW[state]) if person["active"] else [],
        "last": event_view(events[-1]) if events else None,
        "events": [event_view(e) for e in reversed(events[-40:])],
        "now": local_iso(iso_utc(utcnow())),
    }


def attendance_target(db: sqlite3.Connection, a: dict[str, Any], actor: dict[str, Any]) -> int:
    """Empleado al que se refiere la operación: el propio, o cualquiera si quien actúa es Administración."""
    wanted = a.get("employee")
    if wanted is not None:
        wanted = integer(wanted, 1, 2**53 - 1)
        if actor["role"] != "admin" and wanted != actor["employee"]:
            raise Forbidden("Solo puedes consultar y registrar tu propia asistencia.")
        require(db.execute("SELECT 1 FROM employees WHERE id=?", (wanted,)).fetchone(), "Empleado no encontrado.")
        return wanted
    require(actor["employee"], "Este perfil compartido no tiene cuenta individual para checar. "
                               "Pide a Administración que registre tu asistencia.")
    return actor["employee"]


def record_punch(db: sqlite3.Connection, a: dict[str, Any], actor: dict[str, Any]) -> dict[str, Any]:
    kind = a.get("kind")
    require(isinstance(kind, str) and kind in ("in", "break_start", "break_end", "out"), "Movimiento inválido.")
    request_id = text(a.get("requestId"), 80)
    require(re.fullmatch(r"[A-Za-z0-9_-]{8,80}", request_id), "Falta el identificador de la solicitud.")
    employee = attendance_target(db, a, actor)
    prior = db.execute("SELECT id,employee_id,kind FROM attendance_events WHERE request_id=?", (request_id,)).fetchone()
    if prior:  # reintento: devuelve el movimiento original sin crear otro
        require(prior[1] == employee and prior[2] == kind, "Ese identificador de solicitud ya se usó con otros datos.")
        movement = next(e for e in attendance_events(db, employee) if e["id"] == prior[0])
        return attendance_status(db, employee) | {"movement": event_view(movement), "replayed": True}
    require(db.execute("SELECT active FROM employees WHERE id=?", (employee,)).fetchone()[0], "El empleado está dado de baja.")
    events = attendance_events(db, employee)
    state = punch_state(events)
    if kind not in PUNCH_FLOW[state]:
        raise Invalid(PUNCH_REFUSAL.get((state, kind)) or PUNCH_REFUSAL["open" if kind == "in" else "closed"])
    # La hora del dispositivo se descarta: solo Administración puede escribir una hora a mano.
    manual = actor["role"] == "admin" and a.get("at") not in (None, "")
    moment = manual_time(a["at"]) if manual else utcnow()
    # El orden es (hora, id): dos movimientos del mismo segundo siguen en el orden en que llegaron.
    if events and iso_utc(moment) < events[-1]["at"]:
        raise Invalid(f"Ya hay un movimiento registrado a las {clock_label(events[-1]['at'])}, posterior a esta hora.")
    cursor = db.execute(
        "INSERT INTO attendance_events(employee_id,kind,at,manual,captured_by,captured_by_employee,request_id,created_at)"
        " VALUES(?,?,?,?,?,?,?,?)",
        (employee, kind, iso_utc(moment), int(manual), actor["label"], actor["employee"], request_id, iso_utc(utcnow())))
    movement = next(e for e in attendance_events(db, employee) if e["id"] == cursor.lastrowid)
    return attendance_status(db, employee) | {"movement": event_view(movement), "replayed": False}


def correct_attendance(db: sqlite3.Connection, a: dict[str, Any], actor: dict[str, Any]) -> dict[str, Any]:
    if actor["role"] != "admin":
        raise Forbidden("Acceso reservado para Administración.")
    owner = db.execute("SELECT employee_id FROM attendance_events WHERE id=?",
                       (integer(a.get("event"), 1, 2**53 - 1),)).fetchone()
    require(owner, "Movimiento no encontrado.")
    reason = text(a.get("reason"), 200)
    require(len(reason) >= 3, "Escribe el motivo de la corrección.")
    new = iso_utc(manual_time(a.get("at")))
    events = attendance_events(db, owner[0])
    index = next(i for i, e in enumerate(events) if e["id"] == a["event"])
    require(new != events[index]["at"], "Esa ya es la hora registrada.")
    if index and new < events[index - 1]["at"]:
        raise Invalid(f"La hora no puede ser anterior al movimiento previo ({clock_label(events[index - 1]['at'])}).")
    if index + 1 < len(events) and new > events[index + 1]["at"]:
        raise Invalid(f"La hora no puede ser posterior al movimiento siguiente ({clock_label(events[index + 1]['at'])}).")
    db.execute(
        "INSERT INTO attendance_corrections(event_id,old_at,new_at,reason,corrected_by,corrected_by_employee,corrected_at)"
        " VALUES(?,?,?,?,?,?,?)",
        (a["event"], events[index]["at"], new, reason, actor["label"], actor["employee"], iso_utc(utcnow())))
    return attendance_status(db, owner[0])


def load_attendance(db: sqlite3.Connection, employee: int | None = None) -> dict[str, Any]:
    """Datos para armar jornadas: movimientos por persona, correcciones, personas y turnos (de todos o de un empleado)."""
    db.row_factory = sqlite3.Row  # las filas se leen por nombre
    history: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for c in db.execute("SELECT * FROM attendance_corrections ORDER BY id"):
        history[c["event_id"]].append({"from": local_iso(c["old_at"]), "to": local_iso(c["new_at"]), "reason": c["reason"],
                                       "by": c["corrected_by"], "at": local_iso(c["corrected_at"])})
    shifts: dict[int, list[dict[str, Any]]] = defaultdict(list)
    where, args = ("WHERE employee_id=?", (employee,)) if employee is not None else ("", ())
    for r in db.execute(f"SELECT id,employee_id,starts,ends FROM shifts {where}", args):
        shifts[r["employee_id"]].append({
            "id": r["id"], "starts": r["starts"], "ends": r["ends"],
            "start": datetime.fromisoformat(r["starts"]).replace(tzinfo=LOCAL_TZ),
            "end": datetime.fromisoformat(r["ends"]).replace(tzinfo=LOCAL_TZ)})
    per_person: dict[int, list[sqlite3.Row]] = defaultdict(list)
    for e in attendance_events(db, employee):
        per_person[e["employee_id"]].append(e)
    return {"history": history, "shifts": shifts, "per_person": per_person,
            "people": {r["id"]: r for r in db.execute("SELECT id,name,role,active FROM employees")}}


def group_journeys(events: list[sqlite3.Row]) -> list[dict[str, Any]]:
    """Movimientos de una persona (en orden) agrupados en jornadas: cada una empieza en una entrada."""
    journeys: list[dict[str, Any]] = []
    for e in events:
        if e["kind"] == "in":
            journeys.append({"events": [e], "breaks": []})
            continue
        journeys[-1]["events"].append(e)
        if e["kind"] == "break_start":
            journeys[-1]["breaks"].append([e, None])
        elif e["kind"] == "break_end":
            journeys[-1]["breaks"][-1][1] = e
    return journeys


def journey_row(journey: dict[str, Any], employee: int, data: dict[str, Any]) -> tuple[dict[str, Any], int | None]:
    """Fila de una jornada y el id del turno programado al que se liga (el más cercano a la entrada que se traslape)."""
    start = datetime.fromisoformat(journey["events"][0]["at"])
    closed = journey["events"][-1]["kind"] == "out"
    end = datetime.fromisoformat(journey["events"][-1]["at"]) if closed else None
    # Una jornada abierta sigue en curso: se liga sin límite superior.
    fits = [s for s in data["shifts"][employee] if s["start"] < (end or datetime.max.replace(tzinfo=timezone.utc)) and s["end"] > start]
    shift = min(fits, key=lambda s: (abs(s["start"] - start), s["start"]), default=None)
    shown = shift["start"].date() if shift else start.astimezone(LOCAL_TZ).date()
    pause = sum(int((datetime.fromisoformat(b[1]["at"]) - datetime.fromisoformat(b[0]["at"])).total_seconds())
                for b in journey["breaks"] if b[1])
    flags = ([] if closed else ["open"]) + ([] if shift else ["no_shift"]) + (
        ["corrected"] if any(e["corrected"] for e in journey["events"]) else [])
    person = data["people"][employee]
    return {
        "day": shown.isoformat(), "employee": {k: person[k] for k in ("id", "name", "role")},
        "shift": {k: shift[k] for k in ("id", "starts", "ends")} if shift else None,
        "entry": local_iso(journey["events"][0]["at"]), "exit": local_iso(journey["events"][-1]["at"]) if closed else None,
        "breaks": [{"start": local_iso(b[0]["at"]), "end": local_iso(b[1]["at"]) if b[1] else None} for b in journey["breaks"]],
        "breakSeconds": pause,
        "workedSeconds": int((end - start).total_seconds()) - pause if end else None,
        "open": not closed, "flags": flags, "events": [event_view(e, data["history"]) for e in journey["events"]],
    }, shift["id"] if shift else None


def attendance_journeys(db: sqlite3.Connection, employee: int | None = None) -> tuple[list[dict[str, Any]], set[int], dict[str, Any]]:
    """Todas las jornadas con su turno: no dependen del día que se mire, así que se calculan una sola vez."""
    data = load_attendance(db, employee)
    rows: list[dict[str, Any]] = []
    linked: set[int] = set()
    for person, events in data["per_person"].items():
        for journey in group_journeys(events):
            row, shift_id = journey_row(journey, person, data)
            rows.append(row)
            if shift_id is not None:
                linked.add(shift_id)
    return rows, linked, data


def attendance_day(db: sqlite3.Connection, day_text: str | None) -> dict[str, Any]:
    """Vista diaria. Una jornada va con su turno; un turno nocturno cuenta en el día en que empezó."""
    if day_text:
        require(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day_text), "Escribe una fecha válida.")
        try:
            day = date.fromisoformat(day_text)
        except ValueError as error:
            raise Invalid("La fecha no existe.") from error
    else:
        day = utcnow().astimezone(LOCAL_TZ).date()
    rows, linked, data = attendance_journeys(db)
    people, per_person = data["people"], data["per_person"]
    for employee, plan in data["shifts"].items():
        for s in plan:
            if s["id"] not in linked and s["start"].date() == day:
                rows.append({"day": day.isoformat(), "employee": {k: people[employee][k] for k in ("id", "name", "role")},
                             "shift": {k: s[k] for k in ("id", "starts", "ends")}, "entry": None, "exit": None, "breaks": [],
                             "breakSeconds": 0, "workedSeconds": None, "open": False, "flags": [], "events": []})
    key = lambda r: (r["shift"]["starts"] if r["shift"] else r["entry"][:16], r["employee"]["name"])  # noqa: E731
    today = sorted((r for r in rows if r["day"] == day.isoformat()), key=key)
    # Una jornada abierta de un día anterior sigue pendiente aunque se mire otro día.
    older = sorted((r for r in rows if r["open"] and r["day"] < day.isoformat()), key=key)
    return {
        "date": day.isoformat(), "rows": today,
        "review": [r for r in today if r["flags"]] + older,
        "employees": [{"id": i, "name": p["name"], "role": p["role"], "state": (st := punch_state(per_person.get(i, []))),
                       "next": list(PUNCH_FLOW[st])} for i, p in sorted(people.items(), key=lambda x: x[1]["name"]) if p["active"]],
    }


# --------------------------------------------------------------------------- #
# Prenómina: horas trabajadas × tarifa vigente + permisos + comisión por entrega, todo en servidor
# --------------------------------------------------------------------------- #
def pay_cents(rate_cents: int, seconds: int) -> int:
    """Importe de un renglón: tarifa por hora × tiempo, a centavos (mitad hacia arriba), sin float."""
    return int((Decimal(rate_cents) * seconds / 3600).quantize(Decimal(1), ROUND_HALF_UP))


def prepayroll_view(db: sqlite3.Connection, a: dict[str, Any]) -> dict[str, Any]:
    employee = integer(a.get("employee"), 1, 2**53 - 1)
    person = db.execute("SELECT id,name,role,username FROM employees WHERE id=?", (employee,)).fetchone()
    require(person, "Empleado no encontrado.")
    starts, ends = staff_date(a.get("starts"), False), staff_date(a.get("ends"), False)
    first, last = date.fromisoformat(starts), date.fromisoformat(ends)
    require(first <= last, "El fin del periodo debe ser igual o posterior al inicio.")
    require((last - first).days < 31, "El periodo no puede pasar de 31 días.")
    saved = db.execute("SELECT id,starts,ends,detail FROM prepayrolls WHERE employee_id=? AND starts<=? AND ends>=?",
                       (employee, ends, starts)).fetchone()
    if saved:
        require((saved[1], saved[2]) == (starts, ends), "Ya hay una prenómina aprobada que se traslapa con ese periodo.")
        return json.loads(saved[3]) | {"approved": True, "id": saved[0]}
    rates = [(r[0], r[1]) for r in db.execute(
        "SELECT effective_from,hourly_cents FROM pay_rates WHERE employee_id=? ORDER BY effective_from", (employee,))]
    rate_on = lambda day: next((c for f, c in reversed(rates) if f <= day), None)  # noqa: E731
    absences = {r[0]: r for r in db.execute(
        "SELECT day,paid,reason FROM absences WHERE employee_id=? AND day BETWEEN ? AND ?", (employee, starts, ends))}
    claimed = {r[0] for r in db.execute("SELECT order_id FROM prepayroll_deliveries")}
    lines: list[dict[str, Any]] = []
    blockers: list[str] = []
    worked: dict[str, list[dict[str, Any]]] = defaultdict(list)  # jornadas del empleado por día, calculadas una sola vez
    for journey in attendance_journeys(db, employee)[0]:
        worked[journey["day"]].append(journey)
    for offset in range((last - first).days + 1):
        day = (first + timedelta(days=offset)).isoformat()
        rows = worked[day]
        rate, leave = rate_on(day), absences.get(day)
        if leave and rows:
            blockers.append(f"El {day} tiene permiso y asistencia: Administración debe resolverlo.")
            continue
        for r in rows:
            if r["open"]:
                blockers.append(f"Jornada abierta del {day}: falta la salida.")
            elif rate is None:
                blockers.append(f"No hay tarifa vigente para el {day}.")
            else:
                lines.append({"kind": "worked", "day": day, "seconds": r["workedSeconds"], "rateCents": rate,
                              "amountCents": pay_cents(rate, r["workedSeconds"])})
        if leave:
            planned = sum(int((datetime.fromisoformat(e) - datetime.fromisoformat(b)).total_seconds())
                          for b, e in db.execute("SELECT starts,ends FROM shifts WHERE employee_id=? AND starts LIKE ?",
                                                 (employee, day + "%")))
            if leave[1] and rate is None:
                blockers.append(f"No hay tarifa vigente para el permiso del {day}.")
            else:
                lines.append({"kind": "leave_paid" if leave[1] else "leave_unpaid", "day": day, "reason": leave[2],
                              "seconds": planned if leave[1] else 0, "rateCents": rate if leave[1] else None,
                              "amountCents": pay_cents(rate, planned) if leave[1] else 0})
    if person[3]:
        for o in read(db)["orders"]:
            when = datetime.fromtimestamp(o["completedAt"] / 1000, LOCAL_TZ).date().isoformat() if "completedAt" in o else ""
            if (o.get("driver") == person[3] and o["type"] == "delivery" and o["status"] == "done"
                    and not o.get("demo") and starts <= when <= ends and o["id"] not in claimed):
                lines.append({"kind": "delivery", "day": when, "order": o["id"],
                              "amountCents": int(Decimal(str(o["driverPay"])) * 100)})  # driverPay quedó congelado al aceptar
    lines.sort(key=lambda x: (x["day"], x["kind"], x.get("order", "")))
    return {"employee": {"id": person[0], "name": person[1], "role": person[2]}, "starts": starts, "ends": ends,
            "lines": lines, "totalCents": sum(x["amountCents"] for x in lines), "blockers": blockers, "approved": False,
            "rates": [{"from": f, "hourlyCents": c} for f, c in rates],
            "absences": [{"day": r[0], "paid": bool(r[1]), "reason": r[2]} for r in absences.values()]}


def prepayroll_action(db: sqlite3.Connection, a: dict[str, Any], actor: dict[str, Any]) -> dict[str, Any]:
    if actor["role"] != "admin":
        raise Forbidden("Acceso reservado para Administración.")
    op, now = a.get("action"), datetime.now().isoformat(timespec="seconds")
    if op in ("rate", "absence", "approve"):
        require(db.execute("SELECT 1 FROM employees WHERE id=?", (integer(a.get("employee"), 1, 2**53 - 1),)).fetchone(), "Empleado no encontrado.")
    if op == "rate":
        hourly, since = money(a.get("hourly")), staff_date(a.get("from"), False)
        require(hourly > 0, "Escribe una tarifa por hora mayor que cero.")
        require(not db.execute("SELECT 1 FROM pay_rates WHERE employee_id=? AND effective_from=?", (a["employee"], since)).fetchone(),
                "Ya hay una tarifa con esa fecha de inicio.")
        db.execute("INSERT INTO pay_rates(employee_id,hourly_cents,effective_from,created_by,created_at) VALUES(?,?,?,?,?)",
                   (a["employee"], int(hourly * 100), since, actor["label"], now))
        return {"rate": {"from": since, "hourlyCents": int(hourly * 100)}}
    if op == "absence":
        day, reason, paid = staff_date(a.get("day"), False), text(a.get("reason"), 200), a.get("paid")
        require(isinstance(paid, bool), "Elige si el permiso es con goce o sin goce.")
        require(len(reason) >= 3, "Escribe el motivo del permiso.")
        require(not db.execute("SELECT 1 FROM absences WHERE employee_id=? AND day=?", (a["employee"], day)).fetchone(),
                "Ese empleado ya tiene un permiso ese día.")
        require(not db.execute("SELECT 1 FROM prepayrolls WHERE employee_id=? AND starts<=? AND ends>=?", (a["employee"], day, day)).fetchone(),
                "Ese día está en un periodo ya aprobado.")
        require(not any(r["day"] == day for r in attendance_journeys(db, a["employee"])[0]),
                "Ese día ya tiene asistencia registrada.")
        require(not paid or db.execute("SELECT 1 FROM shifts WHERE employee_id=? AND starts LIKE ?", (a["employee"], day + "%")).fetchone(),
                "Un permiso con goce necesita un turno programado ese día.")
        db.execute("INSERT INTO absences(employee_id,day,paid,reason,created_by,created_at) VALUES(?,?,?,?,?,?)",
                   (a["employee"], day, int(paid), reason, actor["label"], now))
        return {"absence": {"day": day, "paid": paid, "reason": reason}}
    require(op == "approve", "Operación de prenómina desconocida.")
    request_id = text(a.get("requestId"), 80)
    require(len(request_id) >= 8, "Falta el identificador de la operación.")
    prior = db.execute("SELECT id,employee_id,starts,ends,detail FROM prepayrolls WHERE request_id=?", (request_id,)).fetchone()
    if prior:
        require(prior[1:4] == (a["employee"], staff_date(a.get("starts"), False), staff_date(a.get("ends"), False)),
                "Ese identificador ya se usó en otra operación.")
        return json.loads(prior[4]) | {"approved": True, "id": prior[0], "replayed": True}
    view = prepayroll_view(db, a)
    require(not view["approved"], "Ese periodo ya está aprobado.")
    if view["blockers"]:
        raise Invalid("Resuelve los pendientes antes de aprobar: " + view["blockers"][0])
    require(view["lines"], "No hay nada que pagar en ese periodo.")
    detail = json.dumps(view | {"approvedBy": actor["label"], "approvedAt": now}, ensure_ascii=False)
    pid = db.execute("INSERT INTO prepayrolls(employee_id,starts,ends,total_cents,detail,approved_by,approved_at,request_id) VALUES(?,?,?,?,?,?,?,?)",
                     (a["employee"], view["starts"], view["ends"], view["totalCents"], detail, actor["label"], now, request_id)).lastrowid
    db.executemany("INSERT INTO prepayroll_deliveries(order_id,prepayroll_id) VALUES(?,?)",
                   [(x["order"], pid) for x in view["lines"] if x["kind"] == "delivery"])
    return json.loads(detail) | {"approved": True, "id": pid, "replayed": False}


def cents(amount: object) -> int:
    """Importe heredado (número JSON en pesos) a centavos enteros, sin float."""
    return int((Decimal(str(amount)) * 100).quantize(Decimal(1), ROUND_HALF_UP))


def cash_reconciliation(db: sqlite3.Connection, closing: int) -> dict[str, Any]:
    row = db.execute("SELECT detail FROM cash_closings WHERE id=?", (closing,)).fetchone()
    require(row, "Corte no encontrado.")
    verified = {r[0] for r in db.execute("SELECT order_id FROM cash_verifications WHERE closing_id=?", (closing,))}
    owed = [x for x in json.loads(row[0])["sales"] if x["pay"] in ("card", "transfer")]
    by_method = {}
    for m in ("card", "transfer"):
        sold = sum(x["totalCents"] for x in owed if x["pay"] == m)
        done = sum(x["totalCents"] for x in owed if x["pay"] == m and x["id"] in verified)
        by_method[m] = {"soldCents": sold, "verifiedCents": done, "pendingCents": sold - done}
    pending = [x for x in owed if x["id"] not in verified]
    return {"closing": closing, "byMethod": by_method, "pending": pending, "verified": sorted(verified), "complete": not pending}


def cash_view(db: sqlite3.Connection, a: dict[str, Any], actor: dict[str, Any]) -> dict[str, Any]:
    if "closing" in a:
        if actor["role"] != "admin":
            raise Forbidden("Acceso reservado para Administración.")
        return cash_reconciliation(db, integer(a["closing"], 1, 2**53 - 1))
    if actor["role"] not in ("admin", "caja"):
        raise Forbidden("Acceso de caja requerido.")
    window = cash_window(db, a)
    if actor["role"] != "admin":
        return window
    recent = db.execute("SELECT id,closed_by,closed_at,expected_cents,counted_cents,difference_cents "
                        "FROM cash_closings ORDER BY id DESC LIMIT 20").fetchall()
    return window | {"closings": [
        {"id": r[0], "closedBy": r[1], "closedAt": r[2], "expectedCents": r[3], "countedCents": r[4], "differenceCents": r[5],
         "pendingCount": len(pending := cash_reconciliation(db, r[0])["pending"]), "pendingCents": sum(x["totalCents"] for x in pending)}
        for r in recent]}


def cash_window(db: sqlite3.Connection, a: dict[str, Any], end: int | None = None) -> dict[str, Any]:
    """Ventana abierta: desde el último corte (o, si no hay ninguno, desde las 00:00 locales de hoy) hasta `end` (ahora)."""
    end = now_ms() if end is None else end
    last = db.execute("SELECT MAX(window_end) FROM cash_closings").fetchone()[0]
    midnight = datetime.fromtimestamp(end / 1000, LOCAL_TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    start = last if last is not None else max(0, int(midnight.timestamp() * 1000))  # shortcut: sin inicio elegible, con historial antiguo se elegiría
    sales = [{"id": o["id"], "type": o["type"], "pay": o["pay"], "totalCents": cents(o["total"])}
             for o in read(db)["orders"]
             if start <= o.get("completedAt", -1) < end and o["status"] == "done" and not o.get("demo")]
    by_method = {m: {"count": sum(1 for x in sales if x["pay"] == m),
                     "cents": sum(x["totalCents"] for x in sales if x["pay"] == m)} for m in ("cash", "card", "transfer")}
    drawer = sum(x["totalCents"] for x in sales if x["pay"] == "cash" and x["type"] != "delivery")
    float_cents = cents(money(a.get("float", 0)))
    return {"windowStart": start, "windowEnd": end, "floatCents": float_cents, "cashSalesCents": drawer,
            "expectedCents": float_cents + drawer, "courierCashCents": by_method["cash"]["cents"] - drawer,
            "byMethod": by_method, "sales": sales}


def cash_action(db: sqlite3.Connection, a: dict[str, Any], actor: dict[str, Any]) -> dict[str, Any]:
    if a.get("action") == "verify":
        if actor["role"] != "admin":
            raise Forbidden("Acceso reservado para Administración.")
        closing, wanted = integer(a.get("closing"), 1, 2**53 - 1), a.get("orders")
        require(isinstance(wanted, list) and 0 < len(wanted) <= 500, "Elige las ventas que verificaste.")
        known = cash_reconciliation(db, closing)
        allowed = {x["id"] for x in known["pending"]} | set(known["verified"])
        for order_id in wanted:
            require(isinstance(order_id, str) and order_id in allowed, f"{text(order_id, 40)} no es una venta con tarjeta o transferencia de ese corte.")
        now = datetime.now().isoformat(timespec="seconds")
        db.executemany("INSERT OR IGNORE INTO cash_verifications(order_id,closing_id,verified_by,verified_at) VALUES(?,?,?,?)",
                       [(order_id, closing, actor["label"], now) for order_id in wanted])
        return cash_reconciliation(db, closing)
    require(a.get("action") == "close", "Operación de corte desconocida.")
    if actor["role"] not in ("admin", "caja"):
        raise Forbidden("Acceso de caja requerido.")
    request_id = text(a.get("requestId"), 80)
    require(len(request_id) >= 8, "Falta el identificador de la operación.")
    counted, float_cents = cents(money(a.get("counted"))), cents(money(a.get("float", 0)))
    prior = db.execute("SELECT id,float_cents,counted_cents,detail FROM cash_closings WHERE request_id=?", (request_id,)).fetchone()
    if prior:
        require(prior[1:3] == (float_cents, counted), "Ese identificador ya se usó en otra operación.")
        return json.loads(prior[3]) | {"id": prior[0], "replayed": True}
    seen = integer(a.get("windowEnd"), 1, 2**53 - 1) if a.get("windowEnd") is not None else None
    require(seen is not None, "Actualiza el corte antes de cerrarlo.")
    view = cash_window(db, a)
    require(view["windowEnd"] > view["windowStart"], "El reloj del servidor quedó atrás del último corte.")
    require(cash_window(db, a, seen)["sales"] == view["sales"],
            "Hubo ventas nuevas mientras contabas. Revisa el esperado actualizado y vuelve a cerrar.")
    note = text(a.get("note"), 200)
    difference = counted - view["expectedCents"]
    require(difference == 0 or len(note) >= 3, "Escribe el motivo de la diferencia.")
    now = datetime.now().isoformat(timespec="seconds")
    detail = view | {"countedCents": counted, "differenceCents": difference, "note": note, "closedBy": actor["label"], "closedAt": now}
    cid = db.execute("INSERT INTO cash_closings(window_start,window_end,float_cents,counted_cents,expected_cents,difference_cents,"
                     "note,detail,closed_by,closed_at,request_id) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                     (view["windowStart"], view["windowEnd"], view["floatCents"], counted, view["expectedCents"], difference,
                      note, json.dumps(detail, ensure_ascii=False), actor["label"], now, request_id)).lastrowid
    return detail | {"id": cid, "replayed": False}


T = TypeVar("T", bound=dict)


def find(xs: list[T], id: object) -> T:
    x = next((x for x in xs if x["id"] == id), None)
    require(x is not None, "Registro no encontrado.")
    return x


def now_ms() -> int:
    return int(time.time() * 1000)


# --------------------------------------------------------------------------- #
# Reglas de negocio
# --------------------------------------------------------------------------- #
def audit(o: Order, role: str | None, op: str) -> None:
    """Registro de quién hizo qué en cada cambio de un pedido."""
    o.setdefault("log", []).append({"at": now_ms(), "by": role or "cliente", "op": op})


def restock(s: State, o: Order) -> None:
    for x in o["items"]:
        find(s["products"], x["id"])["s"] += x["q"]


def expire_stale(s: State) -> None:
    """Anula pedidos web sin atender 30 min después de su horario y devuelve las piezas."""
    limit = now_ms() - EXPIRE_AFTER_MS
    for o in s["orders"]:
        if o["status"] == "new" and o["type"] != "pos" and not o.get("demo"):
            if (o.get("scheduledAt") or o["at"]) < limit:
                restock(s, o)
                o["status"], o["expired"] = "cancel", True
                audit(o, "sistema", "expire")


def place_order(s: State, a: dict[str, Any], role: str | None) -> dict[str, Any]:
    o = a.get("order", {})
    require(isinstance(o, dict), "Pedido inválido.")
    typ = o.get("type")
    require(typ in ("pos", "pickup", "delivery"), "Tipo de pedido inválido.")
    require(typ != "pos" or role in ("admin", "caja"), "Acceso de caja requerido.")
    token = text(o.get("requestId"), 80)
    if token:
        previous = next((x for x in s["orders"] if x.get("requestId") == token), None)
        if previous:
            return {"id": previous["id"], "total": previous["total"]}
    cart = o.get("cart")
    require(isinstance(cart, dict) and 0 < len(cart) <= 100, "Agrega productos a tu pedido.")
    expected = o.get("expectedPrices")
    require(typ == "pos" or isinstance(expected, dict), "Actualiza la pantalla para ver los precios vigentes.")
    items: list[dict[str, Any]] = []
    for pid, qty in cart.items():
        p = find(s["products"], pid)
        if isinstance(expected, dict):
            require(expected.get(pid) == p["p"], "Cambió el precio de " + p["n"] + ". Revisa tu pedido.")
        integer(qty, 1, 10000)
        require(p["s"] >= qty, "No hay suficientes piezas de " + p["n"])
        require(typ != "pos" or not p["l"], "Este producto requiere un pedido anticipado desde la web.")
        items.append(dict(id=pid, n=p["n"], p=p["p"], q=qty))
    require(
        typ == "pos" or sum(x["q"] for x in items) <= MAX_ONLINE_PIECES,
        f"Un pedido web admite hasta {MAX_ONLINE_PIECES} piezas. Para más, llámanos.",
    )
    sub = sum((money(x["p"]) * x["q"] for x in items), Decimal("0.00"))
    site = s["site"]
    fee = money(site["fee"]) if typ == "delivery" and sub < money(site["freeFrom"]) else Decimal("0.00")
    total = sub + fee
    pay = o.get("pay")
    allowed_payments = ("cash", "card") if typ == "pos" else ("cash", "transfer")
    require(pay in allowed_payments, "Medio de pago inválido.")
    name, phone, addr = text(o.get("name"), 60), digits(o.get("phone")), text(o.get("addr"), 150)
    if typ != "pos":
        require(len(name) >= 2, "Escribe el nombre del cliente.")
        require(len(phone) == 10, "Escribe un teléfono de 10 dígitos.")
        require(typ != "delivery" or len(addr) >= 8, "Escribe una dirección completa.")
        busy = sum(1 for x in s["orders"] if x["phone"] == phone and x["status"] in ACTIVE and not x.get("demo"))
        require(busy < MAX_ACTIVE_PER_PHONE, "Ya tienes pedidos en curso con este teléfono. Espera a que se completen.")
        at = o.get("scheduledAt")
        require(isinstance(at, (int, float)) and at == at, "Selecciona un horario válido.")
        lead = max(find(s["products"], x["id"])["l"] for x in items)
        require(
            at >= time.time() * 1000 + max(lead * 3600000, 40 * 60000),
            "El horario no cumple la anticipación del pedido.",
        )
        require(at < time.time() * 1000 + 5 * 86400000, "Elige un horario de los próximos cuatro días.")
        tm = time.localtime(at / 1000)
        require(
            site["open"] <= tm.tm_hour < site["close"] and tm.tm_min in (0, 30), "El horario está fuera de atención."
        )
    elif pay == "cash":
        require(money(o.get("received", 0)) >= total, "El efectivo no cubre el total.")
    s["seq"] += 1
    oid, now = f"EH-{s['seq']}", now_ms()
    order: Order = dict(  # type: ignore[assignment]
        requestId=token,
        id=oid,
        type=typ,
        status="done" if typ == "pos" else "new",
        name=name or "Mostrador",
        phone=phone,
        addr=addr,
        slot=text(o.get("slot"), 100),
        scheduledAt=o.get("scheduledAt"),
        pay=pay,
        note=text(o.get("note"), 200),
        items=items,
        sub=json_money(sub),
        fee=json_money(fee),
        total=json_money(total),
        at=now,
        paid=typ == "pos",
        paymentStatus="pagado" if typ == "pos" else "pendiente",
    )
    if typ == "pos":
        order["completedAt"] = now
    audit(order, role, "place")
    for x in items:
        find(s["products"], x["id"])["s"] -= x["q"]
    s["orders"].insert(0, order)
    return {"id": oid, "total": order["total"]}


def order_action(s: State, a: dict[str, Any], role: str, op: str, driver: str | None = None) -> dict[str, Any]:
    o = find(s["orders"], a.get("id"))
    if "expectedStatus" in a:
        require(a["expectedStatus"] == o["status"], "El pedido ya cambió de estado. Actualiza la pantalla.")
    if op in ("progress", "cancel", "assign"):
        require(role in ("admin", "caja"), "Acceso de caja requerido.")
    else:
        require(role in ("admin", "repartidor"), "Acceso de repartidor requerido.")
        if role == "repartidor" and op in ("pickup", "deliver"):
            require(o.get("driver") == driver, "Esta entrega es de otro repartidor.")
    if op == "progress":
        following = {"new": "prep", "prep": "ready"}
        if o["status"] == "ready" and o["type"] == "pickup":
            require(a.get("confirmPayment") is True, "Confirma el cobro antes de entregar.")
            o["status"], o["paid"], o["completedAt"] = "done", True, now_ms()
            o["paymentStatus"] = "pagado"
        else:
            require(o["status"] in following, "El pedido ya cambió de estado.")
            o["status"] = following[o["status"]]
    elif op == "cancel":
        require(role == "admin", "Acceso de administrador requerido para anular.")
        require(o["status"] in ("new", "prep", "ready"), "Este pedido ya no se puede cancelar.")
        restock(s, o)
        o["status"] = "cancel"
        o["cancelReason"] = text(a.get("reason"), 200)
    elif op in ("assign", "accept"):
        who = driver if role == "repartidor" else a.get("driver", DRIVERS[0])
        require(bool(who) and (role == "repartidor" or who in DRIVERS), "Repartidor no válido.")
        require(
            o["type"] == "delivery" and o["status"] == "ready" and not o.get("driver"), "Este pedido ya fue asignado."
        )
        require(
            not any(x.get("driver") == who and x["status"] == "route" for x in s["orders"]),
            "El repartidor ya tiene una entrega en curso.",
        )
        o["driver"], o["status"], o["driverPay"] = who, "route", s["site"]["driverPay"]
    elif op == "pickup":
        require(o["status"] == "route" and not o.get("picked"), "El pedido ya cambió de estado.")
        o["picked"] = True
    else:  # deliver
        require(o["status"] == "route" and o.get("picked"), "Recoge primero el pedido en tienda.")
        require(a.get("confirmPayment") is True, "Confirma el cobro antes de entregar.")
        o["status"], o["paid"], o["completedAt"] = "done", True, now_ms()
        o["paymentStatus"] = "pagado"
    audit(o, role, op)
    return {"id": o["id"]}


def admin_action(s: State, a: dict[str, Any], op: str) -> dict[str, Any]:
    if op == "stock":
        p = find(s["products"], a.get("id"))
        delta = integer(a.get("delta"), -10000, 10000)
        require(p["s"] + delta >= 0, "La existencia no puede ser negativa.")
        p["s"] += delta
    elif op == "price":
        p = find(s["products"], a.get("id"))
        v = money(a.get("value"))
        require(v > 0, "El precio debe ser mayor a cero.")
        p["p"] = json_money(v)
    elif op == "product":
        raw = a.get("product", {})
        require(isinstance(raw, dict), "Producto inválido.")
        require(len(text(raw.get("n"), 100)) >= 2, "Escribe el nombre del producto.")
        price = money(raw.get("p"))
        require(price > 0, "El precio debe ser mayor a cero.")
        stock, lead = integer(raw.get("s")), integer(raw.get("l", 0), 0, 72)
        require(raw.get("c") in CATEGORIES, "Categoría inválida.")
        product: dict[str, Any] = {k: text(raw.get(k)) for k in ("n", "c", "e", "d", "i", "a", "w")}
        product |= {"p": json_money(price), "s": stock, "l": lead, "id": "p" + secrets.token_hex(6)}
        s["products"].append(product)  # type: ignore[arg-type]
    elif op == "site":
        k, v = a.get("key"), a.get("value")
        require(k in s["site"], "Campo inválido.")
        if k in ("fee", "freeFrom", "driverPay"):
            money(v)
        elif k in ("open", "close"):
            integer(v, 0, 23)
            new = s["site"] | {k: v}
            require(new["open"] < new["close"], "La apertura debe ser anterior al cierre.")
        else:
            v = text(v)
            require(bool(v), "El campo no puede estar vacío.")
        s["site"][k] = v  # type: ignore[literal-required]
    else:
        raise Invalid("Acción desconocida.")
    return {"ok": True}


def action(s: State, a: dict[str, Any], role: str | None, driver: str | None = None) -> dict[str, Any]:
    op = a.get("action")
    require(op == "place" or role in ROLES, "Inicia sesión para continuar.")
    if role == "repartidor":
        driver = driver or DRIVERS[0]
    expire_stale(s)
    if op == "place":
        return place_order(s, a, role)
    if op in ("progress", "cancel", "assign", "accept", "pickup", "deliver"):
        return order_action(s, a, role, op, driver)  # type: ignore[arg-type]
    require(role == "admin", "Acceso de administrador requerido.")
    return admin_action(s, a, op)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- #
# Vistas por rol: cada perfil recibe solo lo que necesita para su trabajo
# --------------------------------------------------------------------------- #
def approx_address(addr: str) -> str:
    """Calle o colonia sin número ni referencias: suficiente para decidir si aceptar."""
    return re.split(r"[,#]|\s\d", addr)[0].strip()


def courier_view(orders: list[Order], me: str) -> tuple[list[dict[str, Any]], int]:
    visible: list[dict[str, Any]] = []
    waiting = 0
    for o in orders:
        if o["type"] != "delivery":
            continue
        if o.get("driver") == me:
            own = dict(o)
            if o["status"] == "done":
                own.pop("phone", None)
                own.pop("note", None)
            visible.append(own)
        elif o["status"] == "ready" and not o.get("driver"):
            offer = {k: o[k] for k in ("id", "type", "status", "slot", "pay", "total", "at", "items", "demo") if k in o}
            offer |= {"addr": approx_address(o["addr"]), "approx": True}
            visible.append(offer)
        elif o["status"] in ("new", "prep"):
            waiting += 1
    return visible, waiting


def view_for(s: State, role: str | None, driver: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"rev": s["rev"], "role": role, "site": s["site"], "products": s["products"]}
    if role == "admin":
        out |= {"seq": s["seq"], "orders": s["orders"]}
    elif role == "caja":
        out["orders"] = [o for o in s["orders"] if o["type"] == "pos"]
    elif role == "repartidor":
        me = driver or DRIVERS[0]
        out["orders"], out["waiting"] = courier_view(s["orders"], me)
        out["me"] = me
    else:
        out["orders"] = []
    return out


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
PAGES = frozenset(
    {
        "/",
        "/index.html",
        "/personal.html",
        "/pos.html",
        "/admin.html",
        "/repartidor.html",
        "/checador.html",
        "/app.css",
        "/premium.css",
        "/ux.css",
        "/motion.js",
        "/store.js",
    }
)
ASSETS = (ROOT / "assets").resolve()
STAFF_MODULES = {
    "/admin.html": "admin",
    "/pos.html": "caja",
    "/repartidor.html": "repartidor",
    "/checador.html": "*",  # cualquier cuenta individual
}
STAFF_PAGES = {*STAFF_MODULES, "/personal.html"}


def may_open(path: str, role: str | None) -> bool:
    return role == "admin" or (role in ROLES and STAFF_MODULES[path] in ("*", role))
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; style-src-attr 'unsafe-inline'; "
    "img-src 'self' data:; font-src 'self'; connect-src 'self'; object-src 'none'; "
    "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)


def static_ok(raw_path: str) -> bool:
    """Lista blanca sobre la ruta ya decodificada, igual que la que usará translate_path."""
    path = unquote(raw_path)
    if "\x00" in path or "\\" in path:
        return False
    if path in PAGES:
        return True
    if not path.startswith("/assets/"):
        return False
    target = (ROOT / path.lstrip("/")).resolve()
    return target.is_relative_to(ASSETS) and target.is_file()


def cache_policy(path: str) -> str:
    if path in STAFF_PAGES or path.startswith("/api/"):
        return "no-store"
    if path.startswith(("/assets/fonts/", "/assets/icons/", "/assets/vendor/")) or path.endswith(
        (".jpeg", ".jpg", ".png", ".webp", ".avif")
    ):
        return "public, max-age=604800"
    return "no-cache"  # revalida con Last-Modified: cambios de código visibles al instante


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(ROOT), **kwargs)

    # -- utilidades ---------------------------------------------------------- #
    def secure(self) -> bool:
        return os.environ.get("HORNO_SECURE") == "1" or self.headers.get("X-Forwarded-Proto") == "https"

    def end_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy", CSP)
        path = unquote(urlparse(self.path).path)
        self.send_header("Cache-Control", cache_policy(path))
        if path in STAFF_PAGES:  # pantallas de personal fuera de buscadores
            self.send_header("X-Robots-Tag", "noindex, nofollow")
        if self.secure():
            self.send_header("Strict-Transport-Security", "max-age=31536000")
        super().end_headers()

    def response(self, data: dict[str, Any], status: int = 200, cookie: str | None = None) -> None:
        payload = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def session_cookie(self, value: str, max_age: int) -> str:
        parts = [f"horno_session={value}", "HttpOnly", "SameSite=Strict", "Path=/", f"Max-Age={max_age}"]
        return "; ".join(parts + (["Secure"] if self.secure() else []))

    def token(self) -> str | None:
        try:
            return SimpleCookie(self.headers.get("Cookie", ""))["horno_session"].value
        except (KeyError, TypeError):
            return None

    def role(self) -> str | None:
        return session_role(self.token())

    def client_ip(self) -> str:
        """IP real del cliente; solo se confía en X-Forwarded-For si la petición llega del proxy local."""
        peer = self.client_address[0]
        forwarded = self.headers.get("X-Forwarded-For", "")
        if os.environ.get("HORNO_TRUSTED_PROXY") == "1" and peer in ("127.0.0.1", "::1") and forwarded:
            return forwarded.split(",")[-1].strip()[:45]
        return peer

    def who(self) -> tuple[str | None, str | None]:
        return session_who(self.token())

    def read_json(self) -> dict[str, Any]:
        try:
            size = int(self.headers.get("Content-Length", "0"))
            require(0 < size < 100000, "Petición inválida.")
            body = json.loads(self.rfile.read(size))
        except ValueError as e:
            raise Invalid("Petición inválida.") from e
        require(isinstance(body, dict), "Petición inválida.")
        return body

    # -- GET / HEAD ---------------------------------------------------------- #
    def attendance_get(self, url: Any) -> None:
        actor = session_actor(self.token())
        if not actor:
            return self.response({"error": "Tu sesión venció. Inicia sesión de nuevo."}, 401)
        query = parse_qs(url.query)
        try:
            with LOCK, connect() as db:  # espera a que termine una escritura en curso
                if url.path == "/api/cash":
                    asked: dict[str, Any] = {}
                    try:
                        if "closing" in query:
                            asked["closing"] = int(query["closing"][0])
                        if "float" in query:
                            asked["float"] = float(query["float"][0])
                    except ValueError as error:
                        raise Invalid("Consulta de caja inválida.") from error
                    return self.response(cash_view(db, asked, actor))
                if url.path == "/api/prepayroll":
                    if actor["role"] != "admin":
                        raise Forbidden("Acceso reservado para Administración.")
                    asked = {k: v[0] for k, v in query.items()}
                    asked["employee"] = int(asked["employee"]) if asked.get("employee", "").isdigit() else None
                    return self.response(prepayroll_view(db, asked))
                if url.path == "/api/attendance/day":
                    if actor["role"] != "admin":
                        raise Forbidden("Acceso reservado para Administración.")
                    return self.response(attendance_day(db, query.get("date", [None])[0]))
                wanted = query.get("employee", [None])[0]
                try:
                    wanted = int(wanted) if wanted is not None else None
                except ValueError as error:
                    raise Invalid("Empleado inválido.") from error
                return self.response(attendance_status(db, attendance_target(db, {"employee": wanted}, actor)))
        except Forbidden as error:
            return self.response({"error": str(error)}, 403)
        except Invalid as error:
            return self.response({"error": str(error)}, 400)

    def serve(self, head: bool) -> None:
        url = urlparse(self.path)
        if url.path == "/api/state":
            with LOCK, connect() as db:
                s = read(db)
            role = self.role()
            since = parse_qs(url.query).get("since", [None])[0]
            if since == str(s["rev"]):  # nada cambió: respuesta mínima
                return self.response({"rev": s["rev"], "role": role, "unchanged": True})
            return self.response(view_for(s, role, self.who()[1]))
        if url.path == "/api/staff":
            if self.role() != "admin":
                return self.response({"error": "Acceso reservado para Administración."}, 403)
            with connect() as db:
                return self.response(staff_records(db))
        if url.path in ("/api/attendance", "/api/attendance/day", "/api/prepayroll", "/api/cash"):
            return self.attendance_get(url)
        if url.path == "/api/public-contact":
            if self.role() != "admin":
                return self.response({"error": "Acceso reservado para Administración."}, 403)
            try:
                return self.response(read_contact())
            except ContactError as error:
                return self.response({"error": str(error)}, 400)
        if url.path.startswith("/api/") or not static_ok(url.path):
            return self.response({"error": "No encontrado."}, 404)
        path = unquote(url.path)
        if path in STAFF_MODULES and not may_open(path, self.role()):
            self.send_response(303)
            self.send_header("Location", f"/personal.html?modulo={path.removeprefix('/')}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        return super().do_HEAD() if head else super().do_GET()

    def do_GET(self) -> None:
        self.serve(head=False)

    def do_HEAD(self) -> None:
        self.serve(head=True)

    # -- POST ---------------------------------------------------------------- #
    def do_POST(self) -> None:
        # Bloquear peticiones originadas en otro sitio, también en la red local.
        origin = self.headers.get("Origin")
        if origin and urlparse(origin).netloc != self.headers.get("Host"):
            return self.response({"error": "Origen no permitido."}, 403)
        if self.headers.get_content_type() != "application/json":
            return self.response({"error": "Se requiere JSON."}, 415)
        try:
            return self.route(urlparse(self.path).path, self.read_json())
        except TooMany as e:
            return self.response({"error": str(e)}, 429)
        except Forbidden as e:
            return self.response({"error": str(e)}, 403)
        except Invalid as e:
            return self.response({"error": str(e)}, 400)
        except (KeyError, TypeError, ValueError):
            # Payload mal formado que escapó a la validación: se registra para detectar bugs reales.
            traceback.print_exc()
            return self.response({"error": "Datos inválidos."}, 400)
        except Exception:
            traceback.print_exc()
            return self.response({"error": "No se pudo guardar la operación."}, 500)

    def route(self, path: str, a: dict[str, Any]) -> None:
        ip = self.client_ip()
        if path == "/api/login":
            check_limit(f"login:{ip}", 12, 300)
            profile = text(a.get("role"), 60).lower()
            password = a.get("password")
            require(isinstance(password, str) and len(password) <= 128, "Clave incorrecta.")
            check_limit(f"login-role:{profile}", 40, 300)
            employee_role = None
            if profile in CREDENTIALS:
                valid = hmac.compare_digest(password.encode(), CREDENTIALS[profile].encode())
            else:
                with connect() as db:
                    employee = db.execute(
                        "SELECT role,salt,password_hash FROM employees WHERE username=? AND active=1", (profile,)
                    ).fetchone()
                salt = employee[1] if employee else bytes(16)
                expected = employee[2] if employee else bytes(32)
                valid = hmac.compare_digest(password_digest(password, salt), expected) and employee is not None
                if valid:
                    employee_role = employee[0]
            if not valid:
                strike(f"login:{ip}", f"login-role:{profile}")
                raise Invalid("Clave incorrecta.")
            forgive(f"login:{ip}")
            cookie = self.session_cookie(open_session(profile, employee_role), SESSION_SECONDS)
            return self.response({"role": employee_role or PROFILES[profile][0]}, cookie=cookie)
        if path == "/api/logout":
            close_session(self.token())
            return self.response({"ok": True}, cookie=self.session_cookie("", 0))
        if path == "/api/track":
            folio = text(a.get("id")).upper()
            check_limit(f"track:{ip}", 40, 300)
            check_limit(f"track-folio:{folio}", 20, 300)
            strike(f"track:{ip}", f"track-folio:{folio}")
            with LOCK, connect() as db:
                s = read(db)
            o = next((o for o in s["orders"] if o["id"] == folio and o["phone"] == digits(a.get("phone"))), None)
            require(o is not None, "No encontramos un pedido con ese folio y teléfono.")
            return self.response({k: o.get(k) for k in ("id", "status", "slot", "total", "type", "picked")})
        if path == "/api/public-contact":
            if self.role() != "admin":
                return self.response({"error": "Acceso reservado para Administración."}, 403)
            try:
                return self.response(publish_contact(a))
            except ContactError as error:
                return self.response({"error": str(error)}, 400)
        if path == "/api/staff":
            with LOCK, connect() as db:
                if self.role() != "admin":
                    return self.response({"error": "Acceso reservado para Administración."}, 403)
                db.execute("BEGIN IMMEDIATE")
                staff_action(db, a)
                records = staff_records(db)
            return self.response(records)
        if path in ("/api/attendance", "/api/prepayroll", "/api/cash"):
            actor = session_actor(self.token())
            if not actor:
                return self.response({"error": "Tu sesión venció. Inicia sesión de nuevo."}, 401)
            with LOCK, connect() as db:
                db.execute("BEGIN IMMEDIATE")
                operation = ({"/api/prepayroll": prepayroll_action, "/api/cash": cash_action}.get(path) or
                             {"punch": record_punch, "correct": correct_attendance}.get(a.get("action")))
                require(operation, "Operación de asistencia desconocida.")
                result = operation(db, a, actor)
            return self.response(result)
        require(path == "/api/action", "Ruta no encontrada.")
        order = a.get("order")
        if a.get("action") == "place" and isinstance(order, dict) and order.get("type") != "pos":
            check_limit(f"place:{ip}", 12, 600)
            strike(f"place:{ip}")
        with LOCK, connect() as db:
            db.execute("BEGIN IMMEDIATE")
            s = read(db)
            result = action(s, a, *self.who())
            write(db, s)
        return self.response(result)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=int(os.environ.get("HORNO_PORT", "8000")))
    parser.add_argument("--host", default=os.environ.get("HORNO_HOST", "0.0.0.0"))
    args = parser.parse_args()
    initialize()
    print(f"El Horno: http://localhost:{args.port} · SQLite: {DB}", flush=True)
    print(f"Claves del personal: {KEYS} (no se sirven por HTTP)", flush=True)
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
