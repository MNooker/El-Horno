"""Esquema SQLite, tipos del estado de la tienda y lectura/escritura del estado."""

from __future__ import annotations

import core
import json
import sqlite3
from typing import Any, NotRequired, TypedDict

from core import ROOT, connect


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
        if not core.TURSO_URL:  # Turso ya trabaja en WAL y no acepta cambiarlo
            db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA + "".join(
            f"CREATE TRIGGER IF NOT EXISTS {t}_keep BEFORE UPDATE ON {t} BEGIN SELECT RAISE(ABORT,'Este registro no se modifica.'); END;"
            f"CREATE TRIGGER IF NOT EXISTS {t}_no_delete BEFORE DELETE ON {t} BEGIN SELECT RAISE(ABORT,'Este registro no se borra.'); END;"
            for t in LOCKED))
        if not db.execute("SELECT 1 FROM meta").fetchone():
            db.execute("BEGIN IMMEDIATE")  # la semilla entra completa o no entra, también en Turso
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
    if not core.TURSO_URL:
        core.DB.chmod(0o600)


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


def write(db: sqlite3.Connection, s: State, before: State) -> None:
    """Guarda solo lo que cambió respecto a `before` (el estado leído en la misma transacción)."""
    db.execute("UPDATE meta SET seq=?,rev=rev+1 WHERE id=1", (s["seq"],))
    if s["site"] != before["site"]:
        db.execute("UPDATE settings SET payload=? WHERE id=1", (json.dumps(s["site"]),))
    for table in ("products", "orders"):
        old = {x["id"]: x for x in before[table]}  # type: ignore[literal-required]
        changed = [(x["id"], json.dumps(x, ensure_ascii=False)) for x in s[table] if old.get(x["id"]) != x]  # type: ignore[literal-required]
        if changed:
            db.executemany(
                f"INSERT INTO {table} VALUES(?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload", changed)
