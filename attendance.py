"""Asistencia diaria: movimientos inmutables, correcciones aparte, jornadas derivadas."""

from __future__ import annotations

import re
import sqlite3
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any

from core import Forbidden, Invalid, LOCAL_TZ, MAX_ID, integer, request_id, require, text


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
        wanted = integer(wanted, 1, MAX_ID)
        if actor["role"] != "admin" and wanted != actor["employee"]:
            raise Forbidden("Solo puedes consultar y registrar tu propia asistencia.")
        require(db.execute("SELECT 1 FROM employees WHERE id=?", (wanted,)).fetchone(), "Empleado no encontrado.")
        return wanted
    require(actor["employee"], "Este perfil compartido no tiene cuenta individual para checar. "
                               "Pide a Administración que registre tu asistencia.")
    return actor["employee"]


def require_unapproved(db: sqlite3.Connection, employee: int, days: set[str]) -> None:
    """Lo aprobado en prenómina no se reescribe: no se cambia la asistencia de un día que ya está en una."""
    for day in sorted(days):
        hit = db.execute("SELECT starts,ends FROM prepayrolls WHERE employee_id=? AND starts<=? AND ends>=?", (employee, day, day)).fetchone()
        if hit:
            raise Invalid(f"El {day} ya está en la prenómina aprobada del {hit[0]} al {hit[1]}: su asistencia ya no se puede cambiar.")


def record_punch(db: sqlite3.Connection, a: dict[str, Any], actor: dict[str, Any]) -> dict[str, Any]:
    kind = a.get("kind")
    require(isinstance(kind, str) and kind in ("in", "break_start", "break_end", "out"), "Movimiento inválido.")
    rid = request_id(a)
    employee = attendance_target(db, a, actor)
    prior = db.execute("SELECT id,employee_id,kind FROM attendance_events WHERE request_id=?", (rid,)).fetchone()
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
    rows = attendance_journeys(db, employee)[0]
    require_unapproved(db, employee, {local_iso(iso_utc(moment))[:10]} | ({rows[-1]["day"]} if rows and state != "off" else set()))
    cursor = db.execute(
        "INSERT INTO attendance_events(employee_id,kind,at,manual,captured_by,captured_by_employee,request_id,created_at)"
        " VALUES(?,?,?,?,?,?,?,?)",
        (employee, kind, iso_utc(moment), int(manual), actor["label"], actor["employee"], rid, iso_utc(utcnow())))
    movement = next(e for e in attendance_events(db, employee) if e["id"] == cursor.lastrowid)
    return attendance_status(db, employee) | {"movement": event_view(movement), "replayed": False}


def correct_attendance(db: sqlite3.Connection, a: dict[str, Any], actor: dict[str, Any]) -> dict[str, Any]:
    if actor["role"] != "admin":
        raise Forbidden("Acceso reservado para Administración.")
    owner = db.execute("SELECT employee_id FROM attendance_events WHERE id=?",
                       (integer(a.get("event"), 1, MAX_ID),)).fetchone()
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
    journey = next(r for r in attendance_journeys(db, owner[0])[0] if any(e["id"] == a["event"] for e in r["events"]))
    require_unapproved(db, owner[0], {journey["day"], local_iso(events[index]["at"])[:10], local_iso(new)[:10]})
    db.execute(
        "INSERT INTO attendance_corrections(event_id,old_at,new_at,reason,corrected_by,corrected_by_employee,corrected_at)"
        " VALUES(?,?,?,?,?,?,?)",
        (a["event"], events[index]["at"], new, reason, actor["label"], actor["employee"], iso_utc(utcnow())))
    return attendance_status(db, owner[0])


def attendance_action(db: sqlite3.Connection, a: dict[str, Any], actor: dict[str, Any]) -> dict[str, Any]:
    operation = {"punch": record_punch, "correct": correct_attendance}.get(a.get("action"))
    require(operation, "Operación de asistencia desconocida.")
    return operation(db, a, actor)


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
    # Una jornada abierta sigue en curso hasta ahora: no se liga a un turno que aún no empieza.
    fits = [s for s in data["shifts"][employee] if s["start"] < (end or utcnow()) and s["end"] > start]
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
