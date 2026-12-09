"""Corte de caja y conciliación de tarjeta y transferencias."""

from __future__ import annotations

import core
import json
import sqlite3
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from core import Forbidden, LOCAL_TZ, MAX_ID, integer, money, request_id, require, text
from database import read


def cents(amount: object) -> int:
    """Importe heredado (número JSON en pesos) a centavos enteros, sin float."""
    return int((Decimal(str(amount)) * 100).quantize(Decimal(1), ROUND_HALF_UP))


def owed_sales(detail: str) -> list[dict[str, Any]]:
    """Ventas con tarjeta o transferencia de un corte: lo que Administración debe conciliar."""
    return [x for x in json.loads(detail)["sales"] if x["pay"] in ("card", "transfer")]


def cash_reconciliation(db: sqlite3.Connection, closing: int) -> dict[str, Any]:
    row = db.execute("SELECT detail FROM cash_closings WHERE id=?", (closing,)).fetchone()
    require(row, "Corte no encontrado.")
    verified = {r[0] for r in db.execute("SELECT order_id FROM cash_verifications WHERE closing_id=?", (closing,))}
    owed = owed_sales(row[0])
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
        return cash_reconciliation(db, integer(a["closing"], 1, MAX_ID))
    if actor["role"] not in ("admin", "caja"):
        raise Forbidden("Acceso de caja requerido.")
    window = cash_window(db, a) | {"timeZone": core.TZ_NAME}    # el cliente muestra las horas en la zona del negocio
    if actor["role"] != "admin":
        return window
    recent = db.execute("SELECT id,closed_by,closed_at,expected_cents,counted_cents,difference_cents,detail "
                        "FROM cash_closings ORDER BY id DESC LIMIT 20").fetchall()
    verified: dict[int, set[str]] = {r[0]: set() for r in recent}    # una sola consulta para los 20 cortes, no una por corte
    if verified:
        for closing, order in db.execute(f"SELECT closing_id,order_id FROM cash_verifications WHERE closing_id IN ({','.join('?' * len(verified))})", list(verified)):
            verified[closing].add(order)
    history = []
    for r in recent:
        pending = [x for x in owed_sales(r[6]) if x["id"] not in verified[r[0]]]
        history.append({"id": r[0], "closedBy": r[1], "closedAt": r[2], "expectedCents": r[3], "countedCents": r[4], "differenceCents": r[5],
                        "pendingCount": len(pending), "pendingCents": sum(x["totalCents"] for x in pending)})
    return window | {"closings": history}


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
        closing, wanted = integer(a.get("closing"), 1, MAX_ID), a.get("orders")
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
    rid = request_id(a)
    counted, float_cents = cents(money(a.get("counted"))), cents(money(a.get("float", 0)))
    prior = db.execute("SELECT id,float_cents,counted_cents,detail FROM cash_closings WHERE request_id=?", (rid,)).fetchone()
    if prior:
        require(prior[1:3] == (float_cents, counted), "Ese identificador ya se usó en otra operación.")
        return json.loads(prior[3]) | {"id": prior[0], "replayed": True}
    seen = integer(a.get("windowEnd"), 1, MAX_ID) if a.get("windowEnd") is not None else None
    require(seen is not None, "Actualiza el corte antes de cerrarlo.")
    view = cash_window(db, a)
    require(view["windowEnd"] > view["windowStart"], "El reloj del servidor quedó atrás del último corte.")
    last = db.execute("SELECT MAX(window_end) FROM cash_closings").fetchone()[0]
    require(last is None or seen > last, "Este corte ya se cerró desde otra pantalla. Actualiza para ver el corte vigente antes de cerrar.")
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
                      note, json.dumps(detail, ensure_ascii=False), actor["label"], now, rid)).lastrowid
    return detail | {"id": cid, "replayed": False}
