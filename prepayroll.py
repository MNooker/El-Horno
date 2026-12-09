"""Prenómina: horas trabajadas × tarifa vigente + permisos + comisión por entrega, todo en servidor."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from attendance import attendance_journeys
from core import Forbidden, Invalid, LOCAL_TZ, MAX_ID, integer, money, request_id, require, text
from database import read
from staff import staff_date


def pay_cents(rate_cents: int, seconds: int) -> int:
    """Importe de un renglón: tarifa por hora × tiempo, a centavos (mitad hacia arriba), sin float."""
    return int((Decimal(rate_cents) * seconds / 3600).quantize(Decimal(1), ROUND_HALF_UP))


def lines_digest(employee: int, starts: str, ends: str, lines: list[dict[str, Any]]) -> str:
    """Huella del desglose que Administración revisó: aprobar solo vale para ese cálculo exacto."""
    return hashlib.sha256(json.dumps([employee, starts, ends, lines], sort_keys=True).encode()).hexdigest()[:16]


def chosen_orders(a: dict[str, Any]) -> set[str]:
    """Entregas sin empleado que Administración eligió pagar en esta prenómina (lista o texto separado por comas)."""
    raw = a.get("include") or []
    raw = [x.strip() for x in raw.split(",") if x.strip()] if isinstance(raw, str) else raw
    require(isinstance(raw, list) and len(raw) <= 200, "La lista de entregas elegidas no es válida.")
    for order_id in raw:
        require(isinstance(order_id, str), f"{text(order_id, 40)} no es una entrega sin empleado de este periodo.")
    return set(raw)


def prepayroll_view(db: sqlite3.Connection, a: dict[str, Any]) -> dict[str, Any]:
    employee = integer(a.get("employee"), 1, MAX_ID)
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
    unlinked: list[dict[str, Any]] = []  # entregas de un repartidor sin empleado (perfil integrado): nadie las paga salvo que Administración elija
    if person[3]:
        usernames = {r[0] for r in db.execute("SELECT username FROM employees WHERE username IS NOT NULL")}
        for o in read(db)["orders"]:
            when = datetime.fromtimestamp(o["completedAt"] / 1000, LOCAL_TZ).date().isoformat() if "completedAt" in o else ""
            payable = (o["type"] == "delivery" and o["status"] == "done" and not o.get("demo")
                       and starts <= when <= ends and o["id"] not in claimed)
            if payable and o.get("driver") == person[3]:
                lines.append({"kind": "delivery", "day": when, "order": o["id"],
                              "amountCents": int(Decimal(str(o["driverPay"])) * 100)})  # driverPay quedó congelado al aceptar
            elif payable and person[2] == "repartidor" and o.get("driver") and o["driver"] not in usernames:
                unlinked.append(o | {"day": when})
    chosen = chosen_orders(a)
    for order_id in sorted(chosen):
        require(any(o["id"] == order_id for o in unlinked), f"{text(order_id, 40)} no es una entrega sin empleado de este periodo.")
    pay = lambda o: int(Decimal(str(o.get("driverPay") or 0)) * 100)  # noqa: E731
    unlinked.sort(key=lambda o: (o["day"], o["id"]))
    lines += [{"kind": "delivery", "day": o["day"], "order": o["id"], "amountCents": pay(o), "driver": o["driver"]}
              for o in unlinked if o["id"] in chosen]  # elegidas por Administración: entran al desglose y a la huella
    pending = [o for o in unlinked if o["id"] not in chosen]
    lines.sort(key=lambda x: (x["day"], x["kind"], x.get("order", "")))
    return {"employee": {"id": person[0], "name": person[1], "role": person[2]}, "starts": starts, "ends": ends,
            "lines": lines, "totalCents": sum(x["amountCents"] for x in lines), "blockers": blockers, "approved": False,
            "digest": lines_digest(person[0], starts, ends, lines),
            "included": sorted(chosen),
            **({"unlinked": {"count": len(pending), "drivers": sorted({o["driver"] for o in pending}), "cents": sum(pay(o) for o in pending),
                             "orders": [{"id": o["id"], "day": o["day"], "driver": o["driver"], "cents": pay(o), "included": o["id"] in chosen}
                                        for o in unlinked]}} if unlinked else {}),
            "rates": [{"from": f, "hourlyCents": c} for f, c in rates],
            "absences": [{"day": r[0], "paid": bool(r[1]), "reason": r[2]} for r in absences.values()]}


def prepayroll_action(db: sqlite3.Connection, a: dict[str, Any], actor: dict[str, Any]) -> dict[str, Any]:
    if actor["role"] != "admin":
        raise Forbidden("Acceso reservado para Administración.")
    op, now = a.get("action"), datetime.now().isoformat(timespec="seconds")
    if op in ("rate", "absence", "approve"):
        require(db.execute("SELECT 1 FROM employees WHERE id=?", (integer(a.get("employee"), 1, MAX_ID),)).fetchone(), "Empleado no encontrado.")
    if op == "rate":
        hourly, since = money(a.get("hourly")), staff_date(a.get("from"), False)
        require(hourly > 0, "Escribe una tarifa por hora mayor que cero.")
        saved = db.execute("SELECT hourly_cents FROM pay_rates WHERE employee_id=? AND effective_from=?", (a["employee"], since)).fetchone()
        if saved and saved[0] == int(hourly * 100):  # misma tarifa ya guardada: reintento tras una respuesta perdida, no un conflicto
            return {"rate": {"from": since, "hourlyCents": saved[0]}, "replayed": True}
        require(not saved, "Ya hay una tarifa con esa fecha de inicio.")
        db.execute("INSERT INTO pay_rates(employee_id,hourly_cents,effective_from,created_by,created_at) VALUES(?,?,?,?,?)",
                   (a["employee"], int(hourly * 100), since, actor["label"], now))
        return {"rate": {"from": since, "hourlyCents": int(hourly * 100)}}
    if op == "absence":
        day, reason, paid = staff_date(a.get("day"), False), text(a.get("reason"), 200), a.get("paid")
        require(isinstance(paid, bool), "Elige si el permiso es con goce o sin goce.")
        require(len(reason) >= 3, "Escribe el motivo del permiso.")
        saved = db.execute("SELECT paid,reason FROM absences WHERE employee_id=? AND day=?", (a["employee"], day)).fetchone()
        if saved and (bool(saved[0]), saved[1]) == (paid, reason):  # mismo permiso ya guardado: reintento tras una respuesta perdida
            return {"absence": {"day": day, "paid": paid, "reason": reason}, "replayed": True}
        require(not saved, "Ese empleado ya tiene un permiso ese día.")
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
    rid = request_id(a)
    prior = db.execute("SELECT id,employee_id,starts,ends,detail FROM prepayrolls WHERE request_id=?", (rid,)).fetchone()
    if prior:
        require(prior[1:4] == (a["employee"], staff_date(a.get("starts"), False), staff_date(a.get("ends"), False)),
                "Ese identificador ya se usó en otra operación.")
        return json.loads(prior[4]) | {"approved": True, "id": prior[0], "replayed": True}
    view = prepayroll_view(db, a)
    require(not view["approved"], "Ese periodo ya está aprobado.")
    if view["blockers"]:
        raise Invalid("Resuelve los pendientes antes de aprobar: " + view["blockers"][0])
    require(view["lines"], "No hay nada que pagar en ese periodo.")
    require(a.get("digest") == view["digest"], "El cálculo cambió desde que lo revisaste. Vuelve a calcular el periodo antes de aprobar.")
    detail = json.dumps(view | {"approvedBy": actor["label"], "approvedAt": now}, ensure_ascii=False)
    pid = db.execute("INSERT INTO prepayrolls(employee_id,starts,ends,total_cents,detail,approved_by,approved_at,request_id) VALUES(?,?,?,?,?,?,?,?)",
                     (a["employee"], view["starts"], view["ends"], view["totalCents"], detail, actor["label"], now, rid)).lastrowid
    db.executemany("INSERT INTO prepayroll_deliveries(order_id,prepayroll_id) VALUES(?,?)",
                   [(x["order"], pid) for x in view["lines"] if x["kind"] == "delivery"])
    return json.loads(detail) | {"approved": True, "id": pid, "replayed": False}
