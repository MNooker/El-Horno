"""Personal: cuentas individuales, turnos y datos del equipo."""

from __future__ import annotations

import hashlib
import re
import secrets
import sqlite3
from datetime import date, datetime
from typing import Any

from core import Invalid, MAX_ID, PROFILES, ROLES, integer, money, require, text, today
from database import read


def password_digest(password: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 600_000)


def staff_records(db: sqlite3.Connection) -> dict[str, Any]:
    db.row_factory = sqlite3.Row
    return {
        "today": today(),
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
                            (datetime.now().isoformat(timespec="seconds"), integer(data.get("id"), 1, MAX_ID)))
        require(result.rowcount, "Ese pago no existe o ya está registrado.")
        return

    employee = integer(data.get("employee"), 1, MAX_ID)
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
