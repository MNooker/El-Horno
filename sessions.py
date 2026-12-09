"""Sesiones de personal y límite de intentos (compartidos entre hilos, siempre bajo lock)."""

from __future__ import annotations

import secrets
import threading
import time
from typing import Any

from core import PROFILES, TooMany, connect


SESSION_SECONDS = 12 * 3600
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
