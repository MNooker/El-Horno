#!/usr/bin/env python3
"""Flujos de punta a punta con Playwright (opcional; el proyecto no lo necesita para correr).

Compra web → seguimiento → administración → caja, y aislamiento entre perfiles.
Asistencia diaria: checador móvil, vista de Administración (móvil y escritorio), permisos y
reglas por API. Los casos con hora fija se capturan como Administración (hora de Chihuahua) y se
revisan en la vista; la hora simulada del servidor se prueba en test_attendance.py.
Usa una base temporal; nunca toca data/.   python scripts/qa_flows.py   (QA_SHOTS=dir guarda capturas)
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import tempfile
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from playwright.sync_api import BrowserContext, Page, expect, sync_playwright
from qa_visual import free_port, settle, start_server

ZONE = "America/Chihuahua"  # el servidor valida horarios en esta zona; el navegador del QA debe usar la misma
PHONE = "5551234567"
PASS = "clave-de-prueba-12"
SHOTS = os.environ.get("QA_SHOTS")
REPORT: list[tuple[str, str, str]] = []  # caso, esperado, observado


def note(case: str, expected: str, observed: str) -> None:
    REPORT.append((case, expected, observed))
    print(f"OK {case}: {observed}")


def shot(page: Page, name: str) -> None:
    if SHOTS:
        page.screenshot(path=f"{SHOTS}/{name}.png", full_page=True)


def login(ctx: BrowserContext, base: str, role: str, password: str) -> None:
    ctx.request.post(f"{base}/api/login", data={"role": role, "password": password})


def state(ctx: BrowserContext, base: str) -> dict:
    return ctx.request.get(f"{base}/api/state").json()


def shop_flow(page: Page, base: str) -> str:
    page.goto(base + "/")
    settle(page)
    expect(page.locator(".hub")).to_have_count(0)  # el público no ve la suite de personal
    page.locator("[data-a]:not([disabled])").first.click()
    page.locator("#cb").click()
    form = page.locator("#f")
    form.locator('[name="nom"]').fill("Cliente de prueba")
    form.locator('[name="tel"]').fill(PHONE)
    form.locator('input[type="checkbox"]').check()
    form.locator("#go").click()
    expect(page.locator("#ok")).to_be_visible()
    folio = page.locator("#okm b").inner_text()
    page.locator("#ok [data-close]").click()
    page.locator("#trk").click()
    expect(page.locator("#fo")).to_have_value(folio)  # recuerda el último folio
    page.locator("#track-phone").fill(PHONE)
    page.locator("#tf button:not([type=button])").click()
    expect(page.locator(".timeline li.current")).to_have_text("Recibido")
    return folio


def shop_zone_flow(browser, base: str) -> None:
    """Un cliente cuyo navegador no está en Chihuahua ve y puede elegir solo horarios válidos de la tienda."""
    for n, zone in enumerate(("UTC", "Pacific/Auckland")):
        ctx = browser.new_context(viewport={"width": 390, "height": 844}, locale="es-MX", timezone_id=zone)
        page = ctx.new_page()
        page.goto(base + "/")
        settle(page)
        site = state(ctx, base)["site"]
        page.locator("[data-a]:not([disabled])").first.click()
        page.locator("#cb").click()
        page.locator('#f input[name="ty"][value="delivery"]').check()
        slots = page.locator("#sl option").evaluate_all("els => els.map(e => [Number(e.value), e.textContent])")
        assert slots, f"{zone}: sin horarios"
        for ms, label in slots:
            local = datetime.fromtimestamp(ms / 1000, ZoneInfo(ZONE))
            assert site["open"] <= local.hour < site["close"] and local.minute in (0, 30), f"{zone}: {label} cae a las {local:%H:%M} en Chihuahua"
            assert label.endswith(local.strftime("%H:%M")), f"{zone}: la etiqueta {label} no es la hora de Chihuahua ({local:%H:%M})"
        form = page.locator("#f")
        form.locator('[name="nom"]').fill("Cliente de otra zona")
        form.locator('[name="tel"]').fill(f"555123456{n + 1}")
        form.locator('[name="adr"]').fill("Calle Falsa 123, Colonia Centro")
        form.locator('input[type="checkbox"]').check()
        form.locator("#go").click()
        expect(page.locator("#ok")).to_be_visible()  # el servidor aceptó el primer horario ofrecido
        ctx.close()
        note(f"Tienda con el navegador en {zone}", "todos los horarios son de atención en Chihuahua, con su hora en la etiqueta, y el servidor acepta el primero",
             f"{len(slots)} horarios válidos; pedido a domicilio aceptado")


def admin_flow(page: Page, base: str, folio: str, password: str) -> None:
    page.goto(base + "/admin.html")
    page.locator("dialog.login input[name=password]").fill(password)
    page.locator("dialog.login button").click()
    page.locator('.chip[data-t="ped"]').click()
    expect(page.locator(f"article.card:has-text('{folio}')")).to_be_visible()
    page.locator(f"[data-cx='{folio}']").click()
    page.locator("dialog.ask button[value=yes]").click()  # el motivo es obligatorio: no cierra
    expect(page.locator("dialog.ask")).to_be_visible()
    page.locator("dialog.ask textarea").fill("Prueba automática")
    page.locator("dialog.ask button[value=yes]").click()
    expect(page.locator(f"article.card:has-text('{folio}')")).to_have_count(0)  # ya no está entre los activos


def pos_flow(page: Page, base: str, password: str) -> None:
    page.goto(base + "/pos.html")
    page.locator("dialog.login input[name=password]").fill(password)
    page.locator("dialog.login button").click()
    page.locator(".pp:not([disabled])").first.click()
    page.reload()
    settle(page)
    expect(page.locator("#mobile-count")).not_to_have_text("0")  # el ticket sobrevive a recargar
    page.locator('[data-cash="exact"]').click()
    page.locator("#pay").click()
    expect(page.locator("dialog.receipt")).to_be_visible()


def isolation(base: str, keys: dict[str, str], pw_ctx) -> None:
    caja, driver = pw_ctx(), pw_ctx()
    login(caja, base, "caja", keys["caja"])
    login(driver, base, "repartidor2", keys["repartidor2"])
    assert all(o["type"] == "pos" for o in state(caja, base)["orders"]), "caja ve pedidos que no son suyos"
    view = state(driver, base)
    assert view["waiting"] >= 1 and view["me"], "reparto no recibe conteo/identidad"
    for o in view["orders"]:
        assert not {"phone", "name", "note"} & o.keys(), f"oferta con datos personales: {o}"
    denied = caja.request.post(f"{base}/api/action", data={"action": "price", "id": "p0", "value": 1})
    assert denied.status == 400, "caja pudo cambiar precios"
    for path in ("/server.py", "/core.py", "/cash.py", "/orders.py", "/data/accesos.json", "/assets/..%2fserver.py"):
        req = urllib.request.Request(base + path, method="HEAD")
        try:
            urllib.request.urlopen(req)
            raise AssertionError(f"HEAD {path} respondió 200")
        except urllib.error.HTTPError as e:
            assert e.code == 404, (path, e.code)
    caja.close()
    driver.close()


# --------------------------------------------------------------------------- #
# Asistencia diaria
# --------------------------------------------------------------------------- #
def send(ctx: BrowserContext, base: str, path: str, **body):
    r = ctx.request.post(f"{base}/api/{path}", data=body)
    return r.status, r.json()


def fetch(ctx: BrowserContext, base: str, path: str):
    r = ctx.request.get(f"{base}/api/{path}")
    return r.status, r.json()


def count(data: str, sql: str = "SELECT COUNT(*) FROM attendance_events") -> int:
    with sqlite3.connect(Path(data) / "elhorno.sqlite3") as db:
        return db.execute(sql).fetchone()[0]


def person_login(page: Page, user: str) -> None:
    page.locator("dialog.login select[name=role]").select_option("individual")
    page.locator("dialog.login input[name=username]").fill(user)
    page.locator("dialog.login input[name=password]").fill(PASS)
    page.locator("dialog.login button").click()


def admin_login(page: Page, base: str, key: str) -> None:
    page.goto(base + "/admin.html")
    page.locator("dialog.login input[name=password]").fill(key)
    page.locator("dialog.login button").click()
    page.locator('.chip[data-t="asist"]').click()
    expect(page.locator("#att-day-title")).to_be_visible()


def open_day(page: Page, day: str) -> None:
    page.locator("[data-attendance-day] input[name=date]").fill(day)
    page.locator("[data-attendance-day]").evaluate("f => f.requestSubmit()")
    expect(page.locator("#att-day-title")).to_have_text("Asistencia del " + "/".join(reversed(day.split("-"))))


def day_row(page: Page, name: str):
    return page.locator("tbody tr", has=page.locator("th", has_text=name))


def capture(page: Page, name: str, kind: str, at: str | None = None) -> None:
    form = page.locator("[data-attendance-capture]")
    form.locator("select[name=employee]").select_option(label=form.locator("option", has_text=name).inner_text())
    form.locator("select[name=kind]").select_option(label=kind)
    if at:
        form.locator("input[name=at]").fill(at)
    page.locator("[data-attendance-status]").evaluate("n => { n.textContent = ''; }")
    form.locator("button[type=submit]").click()
    expect(page.locator("[data-attendance-status]")).to_have_text("Movimiento registrado.")


def attendance_flows(browser, make, base: str, keys: dict[str, str], data: str) -> None:
    admin = make()
    send(admin, base, "login", role="admin", password=keys["admin"])
    hires = [("Ana Caja", "caja", "ana.qa"), ("Beto Caja", "caja", "beto.qa"), ("Luis Producción", "produccion", None),
             ("Marta Producción", "produccion", None), ("Noemi Producción", "produccion", None),
             ("Paco Producción", "produccion", None), ("Olga Producción", "produccion", None)]
    for name, role, user in hires:
        status, res = send(admin, base, "staff", action="hire", name=name, role=role,
                           **({"username": user, "password": PASS} if user else {}))
        assert status == 200, res
    ids = {e["name"]: e["id"] for e in res["employees"]}
    for name, a, b in (("Marta Producción", "2026-12-06T08:00", "2026-12-06T16:00"),
                       ("Noemi Producción", "2026-12-05T22:00", "2026-12-06T06:00"),
                       ("Olga Producción", "2026-12-06T09:00", "2026-12-06T17:00")):
        assert send(admin, base, "staff", action="shift", employee=ids[name], starts=a, ends=b)[0] == 200
    payroll_before = fetch(admin, base, "staff")[1]

    # Administración: turno diurno capturado desde el formulario y revisado en la vista (escritorio)
    desk = browser.new_context(viewport={"width": 1280, "height": 900}, locale="es-MX", timezone_id=ZONE)
    ap = desk.new_page()
    admin_login(ap, base, keys["admin"])
    for kind, at in (("Entrada", "2026-12-06T08:03"), ("Inicio de descanso", "2026-12-06T12:00"),
                     ("Fin de descanso", "2026-12-06T12:30"), ("Salida", "2026-12-06T16:07")):
        capture(ap, "Marta", kind, at)
    open_day(ap, "2026-12-06")
    row = day_row(ap, "Marta")
    expect(row).to_contain_text("08:00–16:00")
    expect(row).to_contain_text("7 h 34 min")
    expect(row).to_contain_text("0 h 30 min")
    note("Turno diurno 08:03 · descanso 12:00–12:30 · salida 16:07", "7 h 34 min trabajados, 30 min de descanso, turno 08:00–16:00",
         "fila con turno 08:00–16:00, 7 h 34 min trabajados y 0 h 30 min de descanso")
    shot(ap, "admin-escritorio-dia")

    # Turno nocturno: una sola jornada, el día en que empezó
    for kind, at in (("in", "2026-12-05T22:00"), ("break_start", "2026-12-06T02:00"),
                     ("break_end", "2026-12-06T02:20"), ("out", "2026-12-06T06:00")):
        status, res = send(admin, base, "attendance", action="punch", kind=kind, employee=ids["Noemi Producción"],
                           at=at, requestId=f"qa-noemi-{kind}")
        assert status == 200, res
    open_day(ap, "2026-12-05")
    expect(day_row(ap, "Noemi")).to_contain_text("7 h 40 min")
    expect(day_row(ap, "Noemi")).to_contain_text("22:00–06:00 (+1 día)")
    open_day(ap, "2026-12-06")
    expect(day_row(ap, "Noemi")).to_have_count(0)
    note("Turno nocturno 22:00 → 06:00 con descanso 02:00–02:20", "Una jornada, 7 h 40 min, en el 05/12 y no en el 06/12",
         "05/12 muestra 7 h 40 min con el turno «22:00–06:00 (+1 día)»; 06/12 no la repite")

    # Entrada sin turno
    status, res = send(admin, base, "attendance", action="punch", kind="in", employee=ids["Paco Producción"],
                       at="2026-12-06T10:00", requestId="qa-paco-in")
    assert status == 200, res
    open_day(ap, "2026-12-06")
    review = ap.locator(".att-review li", has_text="Paco")
    expect(review).to_contain_text("Sin turno")
    expect(review).to_contain_text("Jornada abierta")
    note("Entrada sin turno programado", "Aparece «Sin turno» en Por revisar", "Paco: «Sin turno» y «Jornada abierta» en Por revisar")

    # Salida olvidada: jornada abierta visible hoy y corrección que conserva el original
    send(admin, base, "attendance", action="punch", kind="in", employee=ids["Olga Producción"], at="2026-12-06T09:00", requestId="qa-olga-in")
    open_day(ap, "2026-12-07")
    expect(ap.locator(".att-review li", has_text="Olga")).to_contain_text("Jornada abierta")
    open_day(ap, "2026-12-06")
    expect(day_row(ap, "Olga")).to_contain_text("Pendiente")
    day_row(ap, "Olga").locator("summary").click()
    day_row(ap, "Olga").locator("[data-correct]").first.click()
    ap.locator("dialog.ask textarea").fill("Llegó antes; se escribió mal la hora")
    ap.locator("dialog.ask [name=at]").fill("2026-12-06T08:55")
    ap.locator("dialog.ask button[value=yes]").click()
    expect(ap.locator("[data-attendance-status]")).to_have_text("Corrección guardada.")
    event = next(e for r in fetch(admin, base, "attendance/day?date=2026-12-06")[1]["rows"]
                 if r["employee"]["name"].startswith("Olga") for e in r["events"])
    fix = event["corrections"][0]
    assert event["originalLocal"].startswith("2026-12-06T09:00") and fix["to"].startswith("2026-12-06T08:55"), event
    assert fix["reason"] and fix["by"] and fix["at"], fix
    open_day(ap, "2026-12-06")
    day_row(ap, "Olga").locator("summary").click()
    expect(day_row(ap, "Olga")).to_contain_text("original 06/12 09:00")
    expect(day_row(ap, "Olga")).to_contain_text("Llegó antes")
    note("Salida olvidada y corrección", "Pendiente visible; la corrección guarda original, nueva hora, motivo, quién y cuándo",
         f"Jornada abierta en 06 y 07/12; original 09:00 → 08:55, motivo «{fix['reason']}», por {fix['by']}")
    shot(ap, "admin-escritorio-correccion")

    # Producción registrada por Administración: movimiento con empleado y capturista
    capture(ap, "Luis", "Entrada")    # sin hora: usa el reloj del servidor, así que la fila es la de hoy en Chihuahua
    open_day(ap, datetime.now(ZoneInfo(ZONE)).date().isoformat())
    day_row(ap, "Luis").locator("summary").click()
    expect(day_row(ap, "Luis")).to_contain_text("Capturó: admin")
    luis_events = count(data, f"SELECT COUNT(*) FROM attendance_events WHERE employee_id={ids['Luis Producción']}")
    assert luis_events == 1

    # Reparto: «En pausa» no genera descanso laboral
    before = count(data)
    rider = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True, locale="es-MX", timezone_id=ZONE)
    rp = rider.new_page()
    rp.goto(base + "/repartidor.html")
    rp.locator("dialog.login input[name=password]").fill(keys["repartidor1"])
    rp.locator("dialog.login button").click()
    expect(rp.locator("#availability")).to_have_text("Disponible")
    rp.locator("#availability").click()
    expect(rp.locator("#availability")).to_have_text("En pausa")
    assert rp.evaluate("sessionStorage.getItem('driver-online')") == "false"
    assert count(data) == before, "la pausa de Reparto generó movimientos de asistencia"
    note("Admin registra a Producción · Repartidor pulsa «En pausa»", "Movimiento con empleado y administrador; la pausa no crea descanso",
         f"Luis: 1 movimiento «Capturó: admin»; pausa de Reparto: sesión «false», {before} movimientos antes y después")

    # Checador móvil: doble toque, respuesta perdida y recarga
    mob = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, has_touch=True, locale="es-MX", timezone_id=ZONE)
    page = mob.new_page()
    page.goto(base + "/checador.html")
    person_login(page, "ana.qa")
    page.wait_for_url("**/checador.html")
    settle(page)
    expect(page.locator("#clock-primary")).to_have_text("Registrar entrada")
    posts: list[str] = []

    def slow(route):
        if route.request.method == "POST":
            posts.append(route.request.post_data)
        page.wait_for_timeout(700)
        route.continue_()

    page.route("**/api/attendance", slow)
    page.locator("#clock-primary").dblclick()
    expect(page.locator(".clock-state")).to_have_text("En jornada")
    page.unroute("**/api/attendance")
    assert len(posts) == 1, posts
    request_id = json.loads(posts[0])["requestId"]
    shown = page.locator(".clock-note.ok").inner_text()
    assert count(data, f"SELECT COUNT(*) FROM attendance_events WHERE employee_id={ids['Ana Caja']}") == 1

    def lose(route):  # el servidor guarda, el navegador nunca recibe la respuesta
        if route.request.method == "POST":
            route.fetch()
            route.abort("connectionreset")
        else:
            route.continue_()

    page.route("**/api/attendance", lose)
    page.locator("[data-kind=break_start]").first.click()
    expect(page.locator(".clock-note")).to_contain_text("Sí se guardó")
    page.unroute("**/api/attendance")
    expect(page.locator(".clock-state")).to_have_text("En descanso")
    expect(page.locator("#clock-primary")).to_have_text("Terminar descanso")
    assert count(data, f"SELECT COUNT(*) FROM attendance_events WHERE employee_id={ids['Ana Caja']}") == 2
    page.reload()
    settle(page)
    expect(page.locator(".clock-state")).to_have_text("En descanso")
    assert page.locator(".clock-list li").count() == 2
    assert not page.evaluate("document.documentElement.scrollWidth > innerWidth"), "el checador desborda a 390 px"
    shot(page, "checador-movil")
    status, again = send(mob, base, "attendance", action="punch", kind="in", requestId=request_id)
    assert status == 200 and again.get("replayed") is True and count(data, f"SELECT COUNT(*) FROM attendance_events WHERE employee_id={ids['Ana Caja']}") == 2, again
    note("Doble toque en Entrada / respuesta perdida", "Una sola entrada; tras recargar aparece lo que confirmó el servidor",
         f"1 solicitud con dos toques; «{shown}»; respuesta perdida → «Sí se guardó», 2 movimientos y mismo estado tras recargar; mismo requestId → replayed=true, sin movimiento nuevo")

    mob.set_offline(True)
    page.evaluate("window.dispatchEvent(new Event('offline'))")
    expect(page.locator("#clock-primary")).to_be_disabled()
    expect(page.locator(".clock-note")).to_contain_text("Sin conexión")
    mob.set_offline(False)
    page.evaluate("window.dispatchEvent(new Event('online'))")
    expect(page.locator("#clock-primary")).to_be_enabled()
    note("Sin conexión en el checador", "Botón bloqueado y mensaje visible; se reactiva al volver", "deshabilitado con «Sin conexión»; habilitado al reconectar")

    # Permisos y reglas por API
    beto = make()
    page_b = beto.new_page()
    page_b.goto(base + "/checador.html")
    person_login(page_b, "beto.qa")
    page_b.wait_for_url("**/checador.html")
    stamp = fetch(beto, base, "attendance")[1]["now"]
    status, res = send(beto, base, "attendance", action="punch", kind="in", requestId="qa-beto-in", at="2020-01-01T03:00")
    assert status == 200, res
    saved = res["movement"]["local"]
    assert saved[:10] == stamp[:10] and not saved.startswith("2020"), (saved, stamp)
    note("El empleado envía su propia hora", "El servidor usa la suya", f"se envió 2020-01-01T03:00; quedó {saved}")

    n = count(data)
    status, res = send(beto, base, "attendance", action="punch", kind="in", requestId="qa-beto-in-2")
    assert status == 400 and "jornada" in res["error"].lower(), res
    msg_in = res["error"]
    send(beto, base, "attendance", action="punch", kind="break_start", requestId="qa-beto-bs")
    status, res = send(beto, base, "attendance", action="punch", kind="out", requestId="qa-beto-out")
    assert status == 400, res
    assert count(data) == n + 1, "una operación rechazada cambió datos"
    note("Segunda entrada con jornada abierta / salida con descanso abierto", "Rechazo con mensaje claro y nada cambia",
         f"400 «{msg_in}» y «{res['error']}»; solo se guardó el descanso válido")

    ana_ctx = make()
    page_a = ana_ctx.new_page()
    page_a.goto(base + "/checador.html")
    person_login(page_a, "ana.qa")
    page_a.wait_for_url("**/checador.html")
    n = count(data)
    target = ids["Beto Caja"]
    one = fetch(ana_ctx, base, f"attendance?employee={target}")[0]
    two = send(ana_ctx, base, "attendance", action="punch", kind="break_end", employee=target, requestId="qa-ana-pirate")[0]
    some = fetch(admin, base, "attendance/day?date=" + stamp[:10])[1]["rows"]
    event_id = next(e["id"] for r in some if r["employee"]["name"].startswith("Beto") for e in r["events"])
    three = send(ana_ctx, base, "attendance", action="correct", event=event_id, at="2026-12-07T01:00", reason="intento")[0]
    four = fetch(ana_ctx, base, "attendance/day?date=" + stamp[:10])[0]
    assert (one, two, three, four) == (403, 403, 403, 403) and count(data) == n, (one, two, three, four)
    note("Una persona consulta o modifica la asistencia de otra", "El servidor lo rechaza", "consultar, registrar, corregir y ver el día de otro: 403 en los cuatro; sin cambios")

    # Administración en móvil: sin desborde de la página
    am = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, locale="es-MX", timezone_id=ZONE)
    mp = am.new_page()
    admin_login(mp, base, keys["admin"])
    open_day(mp, "2026-12-06")
    overflow = mp.evaluate("document.documentElement.scrollWidth - innerWidth")
    shot(mp, "admin-movil-dia")
    note("Vista de Administración a 390 px", "Sin desborde horizontal de la página", f"desborde de página: {overflow} px")
    assert overflow <= 0, overflow

    assert fetch(admin, base, "staff")[1] == payroll_before, "la asistencia modificó empleados, turnos o nómina"
    prepayroll_flow(browser, base, keys, admin, ids, ana_ctx)


def prepayroll_flow(browser, base: str, keys: dict[str, str], admin: BrowserContext, ids: dict[str, int], outsider: BrowserContext) -> None:
    """Prenómina: sin tarifa no se aprueba; tarifa + permiso con goce explican cada importe; lo aprobado se conserva."""
    assert send(admin, base, "staff", action="shift", employee=ids["Marta Producción"], starts="2026-12-04T08:00", ends="2026-12-04T16:00")[0] == 200
    ctx = browser.new_context(viewport={"width": 1280, "height": 900}, locale="es-MX", timezone_id=ZONE)
    page = ctx.new_page()
    page.goto(base + "/admin.html")
    page.locator("dialog.login input[name=password]").fill(keys["admin"])
    page.locator("dialog.login button").click()
    page.locator('.chip[data-t="pre"]').click()
    form = page.locator("[data-prepayroll-period]")
    form.locator("select[name=employee]").select_option(label="Marta Producción")
    form.locator("input[name=starts]").fill("2026-12-01")
    form.locator("input[name=ends]").fill("2026-12-07")
    form.locator("button[type=submit]").click()
    expect(page.locator("[data-prepayroll-content] [role=alert]")).to_contain_text("No hay tarifa vigente para el 2026-12-06.")
    expect(page.locator("[data-prepayroll-approve]")).to_be_disabled()
    rate = page.locator("[data-prepayroll-rate]")
    rate.locator("input[name=hourly]").fill("120.00")
    rate.locator("input[name=from]").fill("2026-12-01")
    rate.locator("button[type=submit]").click()
    expect(page.locator("[data-prepayroll-status]")).to_have_text("Tarifa guardada.")
    expect(page.locator("tbody tr", has_text="Trabajado 7 h 34 min × $120.00/h")).to_contain_text("$908.00")
    leave = page.locator("[data-prepayroll-leave]")
    leave.locator("input[name=day]").fill("2026-12-04")
    leave.locator("input[name=reason]").fill("Trámite personal")
    leave.locator("button[type=submit]").click()
    expect(page.locator("[data-prepayroll-status]")).to_have_text("Permiso registrado.")
    expect(page.locator("tbody tr", has_text="Permiso con goce · turno de 8 h 00 min × $120.00/h")).to_contain_text("$960.00")
    expect(page.locator("tfoot")).to_contain_text("$1,868.00")
    shot(page, "prenomina-escritorio")
    page.locator("[data-prepayroll-approve]").click()
    expect(page.locator("[data-prepayroll-status]")).to_have_text("Prenómina aprobada.")
    expect(page.locator("[data-prepayroll-approve]")).to_have_count(0)
    expect(page.locator("[data-prepayroll-content]")).to_contain_text("Aprobada por admin")
    send(admin, base, "prepayroll", action="rate", employee=ids["Marta Producción"], hourly=999.0, **{"from": "2026-12-02"})
    page.reload()
    page.locator('.chip[data-t="pre"]').click()
    form = page.locator("[data-prepayroll-period]")
    form.locator("select[name=employee]").select_option(label="Marta Producción")
    form.locator("input[name=starts]").fill("2026-12-01")
    form.locator("input[name=ends]").fill("2026-12-07")
    form.locator("button[type=submit]").click()
    expect(page.locator("tfoot")).to_contain_text("$1,868.00")
    assert fetch(outsider, base, "prepayroll?employee=1&starts=2026-12-01&ends=2026-12-07")[0] == 403
    phone = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, locale="es-MX", timezone_id=ZONE).new_page()
    phone.goto(base + "/admin.html")
    phone.locator("dialog.login input[name=password]").fill(keys["admin"])
    phone.locator("dialog.login button").click()
    phone.locator('.chip[data-t="pre"]').click()
    f2 = phone.locator("[data-prepayroll-period]")
    f2.locator("select[name=employee]").select_option(label="Marta Producción")
    f2.locator("input[name=starts]").fill("2026-12-01")
    f2.locator("input[name=ends]").fill("2026-12-07")
    f2.locator("button[type=submit]").click()
    expect(phone.locator("tfoot")).to_contain_text("$1,868.00")
    overflow = phone.evaluate("document.documentElement.scrollWidth - innerWidth")
    shot(phone, "prenomina-movil")
    assert overflow <= 0, overflow
    note("Prenómina: tarifa conocida + permiso con goce", "Sin tarifa no se aprueba; con tarifa $120/h cada renglón explica su importe; lo aprobado se conserva",
         "bloqueo «No hay tarifa vigente»; 7 h 34 min × $120.00/h = $908.00 y permiso 8 h × $120.00/h = $960.00 (total $1,868.00); aprobada; una tarifa posterior no la cambia; otro rol: 403; móvil sin desborde")


def cash_flow(browser, make, base: str, keys: dict[str, str], data: str) -> None:
    """Corte de caja en Administración: cálculo en vivo, cierre con motivo, conciliación parcial, móvil y permisos."""
    import time
    admin = make()
    send(admin, base, "login", role="admin", password=keys["admin"])
    # Se parte de un corte limpio: las compras de los flujos anteriores no deben mezclarse con este caso.
    seen = fetch(admin, base, "cash")[1]
    assert send(admin, base, "cash", action="close", float=0, counted=seen["cashSalesCents"] / 100, windowEnd=seen["windowEnd"],
                requestId="qa-baseline-0001")[0] == 200
    now = int(time.time() * 1000)
    sales = [("QA-C1", "pos", "cash", 50.0), ("QA-C2", "pickup", "cash", 20.5), ("QA-C3", "pos", "card", 120.5),
             ("QA-C4", "delivery", "transfer", 60.0), ("QA-C5", "delivery", "cash", 80.0)]
    with sqlite3.connect(Path(data) / "elhorno.sqlite3") as db:
        for oid, typ, pay, total in sales:
            db.execute("INSERT INTO orders VALUES(?,?)", (oid, json.dumps(dict(
                id=oid, type=typ, status="done", pay=pay, total=total, paid=True, paymentStatus="pagado", at=now, completedAt=now,
                name="QA", phone="", addr="", slot="", note="", items=[], sub=total, fee=0))))
    page = browser.new_context(viewport={"width": 1280, "height": 900}, locale="es-MX", timezone_id=ZONE).new_page()
    page.goto(base + "/admin.html")
    page.locator("dialog.login input[name=password]").fill(keys["admin"])
    page.locator("dialog.login button").click()
    page.locator('.chip[data-t="cash"]').click()
    expect(page.locator("#cash-open-title")).to_be_visible()
    methods = page.locator("[data-cash-content] tbody tr")
    expect(methods.nth(0)).to_contain_text("Efectivo3$150.50")
    expect(methods.nth(1)).to_contain_text("Tarjeta1$120.50")
    expect(methods.nth(2)).to_contain_text("Transferencia1$60.00")
    expect(page.locator("[data-cash-content]")).to_contain_text("$80.00 lo cobraron repartidores")
    close = page.locator("[data-cash-close]")
    expect(close).to_be_enabled()  # el envío siempre se puede pulsar: los errores salen en cada campo
    expect(page.locator("[data-cash-readout]")).to_have_text("Escribe el fondo inicial para ver el esperado en caja.")
    assert page.evaluate("getComputedStyle(document.querySelector('#cash-panel td')).fontSize") == "14px"  # texto principal, no meta
    form = page.locator("[data-cash-form]")
    close.click()
    expect(page.locator("#cash-err-float")).to_have_text("Escribe el fondo inicial; si no había, escribe 0.")
    expect(page.locator("#cash-err-counted")).to_have_text("Escribe el efectivo contado.")
    expect(form.locator("input[name=float]")).to_be_focused()
    expect(page.locator("dialog.ask")).to_have_count(0)
    form.locator("input[name=float]").fill("100")
    expect(page.locator("#cash-err-float")).to_have_text("")  # se limpia al editar
    expect(page.locator("[data-cash-readout]")).to_have_text("Esperado en caja: $170.50 (fondo $100.00 + ventas en efectivo $70.50).")
    form.locator("input[name=counted]").fill("abc")
    form.locator("input[name=note]").focus()  # salir del campo valida
    expect(page.locator("#cash-err-counted")).to_have_text("Escribe un importe con hasta 2 decimales, por ejemplo 150.50.")
    form.locator("input[name=counted]").fill("168.50")
    expect(page.locator("[data-cash-readout]")).to_have_text("Esperado en caja: $170.50 (fondo $100.00 + ventas en efectivo $70.50). Faltan $2.00.")
    close.click()
    expect(page.locator("#cash-err-note")).to_have_text("Escribe el motivo de la diferencia.")
    expect(form.locator("input[name=note]")).to_be_focused()
    expect(page.locator("dialog.ask")).to_have_count(0)
    form.locator("input[name=note]").fill("Cambio dado de más")
    shot(page, "corte-escritorio")
    close.click()
    page.locator("dialog.ask").get_by_text("Esperado $170.50, contado $168.50: Faltan $2.00.").wait_for()
    page.locator("dialog.ask button[value=yes]").click()
    expect(page.locator("[data-cash-status]")).to_contain_text("cerrado: Faltan $2.00.")
    first = page.locator("[data-cash-content] tbody tr", has_text="Faltan $2.00").first
    expect(first).to_contain_text("2 por verificar ($180.50)")
    row_id = first.locator("th").inner_text().split()[-1]
    # Conciliación parcial: se verifica la tarjeta; la transferencia queda pendiente.
    first.get_by_role("button", name=f"Ver y conciliar el corte {row_id}").click()
    expect(page.locator("#cash-rec-title")).to_be_focused()
    expect(page.locator("[data-cash-status]")).to_have_text("")  # «Procesando…» no se queda pegado
    verify = page.locator("[data-cash-verify]")
    expect(verify).to_be_disabled()
    page.get_by_label("QA-C3").check()
    expect(verify).to_be_enabled()
    shot(page, "corte-conciliacion")
    verify.click()
    expect(page.locator("[data-cash-status]")).to_contain_text("1 venta(s) verificada(s). Quedan 1 por verificar.")
    page.locator("[data-cash-all]").click()
    page.locator("[data-cash-verify]").click()
    expect(page.locator("[data-cash-status]")).to_have_text(f"Corte {row_id} conciliado.")
    expect(page.locator("[data-cash-rec]")).to_contain_text("Todas las ventas con tarjeta y transferencia de este corte están verificadas.")
    # Los cierres no se pueden modificar desde el navegador: reenviar el mismo requestId conserva el original.
    again = send(admin, base, "cash", action="close", float=0, counted=seen["cashSalesCents"] / 100, windowEnd=seen["windowEnd"], requestId="qa-baseline-0001")
    assert again[0] == 200 and again[1]["replayed"] is True, again
    page.reload()
    expect(page.locator("#cash-open-title")).to_be_visible()  # la pestaña se conserva con #corte
    expect(page.locator("[data-cash-content] tbody tr", has_text="Faltan $2.00")).to_contain_text("Sin pendientes")
    # Móvil: las tablas pasan a tarjetas, sin desborde horizontal.
    phone = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, locale="es-MX", timezone_id=ZONE).new_page()
    phone.goto(base + "/admin.html")
    phone.locator("dialog.login input[name=password]").fill(keys["admin"])
    phone.locator("dialog.login button").click()
    phone.locator('.chip[data-t="cash"]').click()
    expect(phone.locator("#cash-open-title")).to_be_visible()
    phone.locator("[data-cash-form] input[name=float]").fill("100")
    overflow = phone.evaluate("document.documentElement.scrollWidth - innerWidth")
    shot(phone, "corte-movil")
    assert overflow <= 0, overflow
    # Permisos reales: caja ve su corte pero no el historial ni la conciliación; reparto no entra.
    caja, rider = make(), make()
    login(caja, base, "caja", keys["caja"])
    status, view = fetch(caja, base, "cash")
    assert status == 200 and "closings" not in view, (status, view.keys())
    assert fetch(caja, base, "cash?closing=1")[0] == 403
    assert send(caja, base, "cash", action="verify", closing=1, orders=["QA-C3"])[0] == 403
    login(rider, base, "repartidor1", keys["repartidor1"])
    assert fetch(rider, base, "cash")[0] == 403
    note("Corte de caja en Administración", "Esperado = fondo + efectivo de mostrador/recoger; diferencia exige motivo; cierre confirmado; conciliación parcial y total; caja y reparto limitados",
         "efectivo $150.50 con $80.00 de reparto aparte; esperado $170.50, contado $168.50 → faltan $2.00 con motivo; 2 por verificar → 1 → conciliado; reenvío conserva el original; recarga conserva la pestaña; móvil sin desborde; caja 200 sin historial y 403 al conciliar; reparto 403")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="horno-flows-") as data, sync_playwright() as pw:
        port = free_port()
        server = start_server(data, port)
        base = f"http://127.0.0.1:{port}"
        keys = json.loads((Path(data) / "accesos.json").read_text())
        browser = pw.chromium.launch()
        make = lambda: browser.new_context(viewport={"width": 1280, "height": 900}, locale="es-MX", timezone_id=ZONE)  # noqa: E731
        try:
            ctx = make()
            page = ctx.new_page()
            folio = shop_flow(page, base)
            print("OK compra y seguimiento", folio)
            shop_zone_flow(browser, base)
            isolation(base, keys, make)
            print("OK aislamiento entre perfiles")
            admin_flow(make().new_page(), base, folio, keys["admin"])
            print("OK administración: cancelación con motivo")
            pos_flow(make().new_page(), base, keys["caja"])
            print("OK caja: ticket persistente y cobro exacto")
            attendance_flows(browser, make, base, keys, data)
            cash_flow(browser, make, base, keys, data)
            print("\n| Caso | Esperado | Observado |\n|---|---|---|")
            for row in REPORT:
                print("| " + " | ".join(row) + " |")
        finally:
            browser.close()
            server.terminate()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
