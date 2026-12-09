#!/usr/bin/env python3
"""El Horno: servidor local, API y SQLite; solo biblioteca estándar de Python."""

from __future__ import annotations

import argparse
import copy
import core
import hmac
import json
import os
import sqlite3
import traceback
from collections.abc import Callable
from http.cookies import SimpleCookie
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from attendance import attendance_action, attendance_day, attendance_status, attendance_target
from cash import cash_action, cash_view
from core import CREDENTIALS, Forbidden, Invalid, KEYS, LOCK, PROFILES, ROLES, ROOT, TooMany, connect, digits, require, text
from database import initialize, read, write
from orders import action, view_for
from prepayroll import prepayroll_action, prepayroll_view
from public_contact import ContactError, publish_contact, read_contact
from sessions import SESSION_SECONDS, check_limit, close_session, forgive, open_session, session_actor, session_role, session_who, strike
from staff import password_digest, staff_action, staff_records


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


def read_cash(db: sqlite3.Connection, query: dict[str, list[str]], actor: dict[str, Any]) -> dict[str, Any]:
    asked: dict[str, Any] = {}
    try:
        if "closing" in query:
            asked["closing"] = int(query["closing"][0])
        if "float" in query:
            asked["float"] = float(query["float"][0])
    except ValueError as error:
        raise Invalid("Consulta de caja inválida.") from error
    return cash_view(db, asked, actor)


def read_prepayroll(db: sqlite3.Connection, query: dict[str, list[str]], actor: dict[str, Any]) -> dict[str, Any]:
    if actor["role"] != "admin":
        raise Forbidden("Acceso reservado para Administración.")
    asked: dict[str, Any] = {k: v[0] for k, v in query.items()}
    asked["employee"] = int(asked["employee"]) if asked.get("employee", "").isdigit() else None
    return prepayroll_view(db, asked)


def read_attendance_day(db: sqlite3.Connection, query: dict[str, list[str]], actor: dict[str, Any]) -> dict[str, Any]:
    if actor["role"] != "admin":
        raise Forbidden("Acceso reservado para Administración.")
    return attendance_day(db, query.get("date", [None])[0])


def read_attendance(db: sqlite3.Connection, query: dict[str, list[str]], actor: dict[str, Any]) -> dict[str, Any]:
    wanted = query.get("employee", [None])[0]
    try:
        wanted = int(wanted) if wanted is not None else None
    except ValueError as error:
        raise Invalid("Empleado inválido.") from error
    return attendance_status(db, attendance_target(db, {"employee": wanted}, actor))


class Handler(SimpleHTTPRequestHandler):
    timeout = 15  # corta conexiones que no completan la petición: cada una ocupa un hilo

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
            require(0 < size < 100000, "Petición inválida. Recarga la página e inténtalo de nuevo.")
            body = json.loads(self.rfile.read(size))
        except (ValueError, TimeoutError) as e:
            raise Invalid("Petición inválida.") from e
        require(isinstance(body, dict), "Petición inválida.")
        return body

    # -- GET / HEAD ---------------------------------------------------------- #
    def read_as_actor(self, url: Any, reader: Callable[[sqlite3.Connection, dict[str, list[str]], dict[str, Any]], dict[str, Any]]) -> None:
        """Lectura con sesión: 401 sin sesión, 403 sin permiso, 400 si la consulta es inválida."""
        actor = session_actor(self.token())
        if not actor:
            return self.response({"error": "Tu sesión venció. Inicia sesión de nuevo."}, 401)
        try:
            with LOCK, connect() as db:  # espera a que termine una escritura en curso
                return self.response(reader(db, parse_qs(url.query), actor))
        except Forbidden as error:
            return self.response({"error": str(error)}, 403)
        except Invalid as error:
            return self.response({"error": str(error)}, 400)

    def get_state(self, url: Any) -> None:
        since = parse_qs(url.query).get("since", [None])[0]
        with LOCK, connect() as db:
            rev = db.execute("SELECT rev FROM meta WHERE id=1").fetchone()[0]
            s = None if since == str(rev) else read(db)  # sin cambios no se leen pedidos ni productos
        role = self.role()
        if s is None:
            return self.response({"rev": rev, "role": role, "unchanged": True})
        return self.response(view_for(s, role, self.who()[1]))

    def get_staff(self, url: Any) -> None:
        if self.role() != "admin":
            return self.response({"error": "Acceso reservado para Administración."}, 403)
        with connect() as db:
            return self.response(staff_records(db))

    def get_public_contact(self, url: Any) -> None:
        if self.role() != "admin":
            return self.response({"error": "Acceso reservado para Administración."}, 403)
        try:
            return self.response(read_contact())
        except ContactError as error:
            return self.response({"error": str(error)}, 400)

    def get_attendance(self, url: Any) -> None:
        return self.read_as_actor(url, read_attendance)

    def get_attendance_day(self, url: Any) -> None:
        return self.read_as_actor(url, read_attendance_day)

    def get_prepayroll(self, url: Any) -> None:
        return self.read_as_actor(url, read_prepayroll)

    def get_cash(self, url: Any) -> None:
        return self.read_as_actor(url, read_cash)

    def serve(self, head: bool) -> None:
        url = urlparse(self.path)
        handler = GET_ROUTES.get(url.path)
        if handler:
            return handler(self, url)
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
            return self.response({"error": "Revisa los datos e inténtalo de nuevo."}, 400)
        except Exception:
            traceback.print_exc()
            return self.response({"error": "No se pudo guardar. Inténtalo de nuevo en un momento."}, 500)

    def route(self, path: str, a: dict[str, Any]) -> None:
        handler = POST_ROUTES.get(path)
        require(handler, "Ruta no encontrada.")
        return handler(self, a)

    def post_login(self, a: dict[str, Any]) -> None:
        ip = self.client_ip()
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

    def post_logout(self, a: dict[str, Any]) -> None:
        close_session(self.token())
        return self.response({"ok": True}, cookie=self.session_cookie("", 0))

    def post_track(self, a: dict[str, Any]) -> None:
        ip = self.client_ip()
        folio = text(a.get("id")).upper()
        check_limit(f"track:{ip}", 40, 300)
        check_limit(f"track-folio:{folio}", 20, 300)
        strike(f"track:{ip}", f"track-folio:{folio}")
        with LOCK, connect() as db:
            s = read(db)
        o = next((o for o in s["orders"] if o["id"] == folio and o["phone"] == digits(a.get("phone"))), None)
        require(o is not None, "No encontramos un pedido con ese folio y teléfono.")
        return self.response({k: o.get(k) for k in ("id", "status", "slot", "total", "type", "picked")})

    def post_public_contact(self, a: dict[str, Any]) -> None:
        if self.role() != "admin":
            return self.response({"error": "Acceso reservado para Administración."}, 403)
        try:
            return self.response(publish_contact(a))
        except ContactError as error:
            return self.response({"error": str(error)}, 400)

    def post_staff(self, a: dict[str, Any]) -> None:
        with LOCK, connect() as db:
            if self.role() != "admin":
                return self.response({"error": "Acceso reservado para Administración."}, 403)
            db.execute("BEGIN IMMEDIATE")
            staff_action(db, a)
            records = staff_records(db)
        return self.response(records)

    def write_as_actor(self, a: dict[str, Any], operation: Callable[[sqlite3.Connection, dict[str, Any], dict[str, Any]], dict[str, Any]]) -> None:
        """Escritura atómica con sesión: 401 sin sesión; la operación recibe (db, datos, quién actúa)."""
        actor = session_actor(self.token())
        if not actor:
            return self.response({"error": "Tu sesión venció. Inicia sesión de nuevo."}, 401)
        with LOCK, connect() as db:
            db.execute("BEGIN IMMEDIATE")
            result = operation(db, a, actor)
        return self.response(result)

    def post_attendance(self, a: dict[str, Any]) -> None:
        return self.write_as_actor(a, attendance_action)

    def post_prepayroll(self, a: dict[str, Any]) -> None:
        return self.write_as_actor(a, prepayroll_action)

    def post_cash(self, a: dict[str, Any]) -> None:
        return self.write_as_actor(a, cash_action)

    def post_action(self, a: dict[str, Any]) -> None:
        order = a.get("order")
        if a.get("action") == "place" and isinstance(order, dict) and order.get("type") != "pos":
            ip = self.client_ip()
            check_limit(f"place:{ip}", 12, 600)
            strike(f"place:{ip}")
        with LOCK, connect() as db:
            db.execute("BEGIN IMMEDIATE")
            s = read(db)
            before = copy.deepcopy(s)
            result = action(s, a, *self.who())
            write(db, s, before)
        return self.response(result)


# Tabla de rutas: cada endpoint de la API y la función que lo atiende. Toda ruta nueva se agrega aquí.
GET_ROUTES = {
    "/api/state": Handler.get_state,
    "/api/staff": Handler.get_staff,
    "/api/public-contact": Handler.get_public_contact,
    "/api/attendance": Handler.get_attendance,
    "/api/attendance/day": Handler.get_attendance_day,
    "/api/prepayroll": Handler.get_prepayroll,
    "/api/cash": Handler.get_cash,
}
POST_ROUTES = {
    "/api/login": Handler.post_login,
    "/api/logout": Handler.post_logout,
    "/api/track": Handler.post_track,
    "/api/public-contact": Handler.post_public_contact,
    "/api/staff": Handler.post_staff,
    "/api/attendance": Handler.post_attendance,
    "/api/prepayroll": Handler.post_prepayroll,
    "/api/cash": Handler.post_cash,
    "/api/action": Handler.post_action,
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=int(os.environ.get("HORNO_PORT", "8000")))
    parser.add_argument("--host", default=os.environ.get("HORNO_HOST", "0.0.0.0"))
    args = parser.parse_args()
    initialize()
    print(f"El Horno: http://localhost:{args.port} · SQLite: {core.DB}", flush=True)
    print(f"Claves del personal: {KEYS} (no se sirven por HTTP)", flush=True)
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
