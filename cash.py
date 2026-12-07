"""Corte de caja y conciliación de tarjeta y transferencias."""

from __future__ import annotations

import core
import json
import sqlite3
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from core import Forbidden, LOCAL_TZ, integer, money, require, text
from database import read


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
    end = core.now_ms() if end is None else end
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
