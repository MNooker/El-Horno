#!/usr/bin/env python3
"""Imágenes para el manual de El Horno: recorre cada pantalla y proceso con datos de ejemplo y numera las capturas.

Levanta el servidor con una base temporal (nunca toca data/ ni sus claves) y escribe en `manual/imagenes/`
los archivos NN-seccion-paso.png y un INDICE.md con lo que muestra cada uno. Requiere `pip install playwright`
(solo para QA, como qa_visual.py). Escritorio a 1280 px; móvil a 390 px con doble densidad.

    python scripts/manual_shots.py [--out manual/imagenes]
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from playwright.sync_api import Page, expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qa_flows as Q  # noqa: E402  (reutiliza los accesos y ayudas ya probadas del QA)
from qa_visual import free_port, settle, start_server  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DESK = {"viewport": {"width": 1280, "height": 800}, "locale": "es-MX", "timezone_id": Q.ZONE}
PHONE = {"viewport": {"width": 390, "height": 844}, "device_scale_factor": 2, "has_touch": True, "locale": "es-MX", "timezone_id": Q.ZONE}


class Album:
    """Numera las capturas y apunta qué muestra cada una."""

    def __init__(self, out: Path) -> None:
        self.out, self.n, self.rows = out, 0, []
        out.mkdir(parents=True, exist_ok=True)
        for old in out.glob("[0-9][0-9]-*.png"):
            old.unlink()  # carpeta generada: no deja imágenes de una corrida anterior

    def section(self, title: str) -> None:
        self.rows.append(("#", title))

    def __call__(self, page: Page, slug: str, caption: str, full: bool = True, tall: bool | int = False) -> None:
        page.evaluate("document.querySelector('#toast')?.style.setProperty('visibility', 'hidden', 'important')")  # los avisos pasajeros no son parte del manual
        page.wait_for_timeout(600)  # deja terminar animaciones
        if full or tall:  # sin esto el encabezado fijo se cuela a mitad de la imagen
            page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
            page.wait_for_timeout(300)
        size = page.viewport_size
        if tall:  # paneles largos (bolsa, diálogos): ventana alta para que se vean completos
            page.set_viewport_size({"width": size["width"], "height": 1250 if tall is True else tall})
            page.wait_for_timeout(300)
        self.n += 1
        name = f"{self.n:02d}-{slug}.png"
        page.screenshot(path=str(self.out / name), full_page=full)
        if tall:
            page.set_viewport_size(size)
        self.rows.append((name, caption))
        print("  ", name)

    def index(self) -> None:
        lines = ["# Imágenes del manual", "", "Generadas con `python scripts/manual_shots.py` (datos de ejemplo, base temporal).", ""]
        for name, caption in self.rows:
            lines += [f"\n## {caption}\n"] if name == "#" else [f"- `{name}` — {caption}"]
        (self.out / "INDICE.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def admin_page(ctx, base: str, key: str, tab: str | None = None) -> Page:
    page = ctx.new_page()
    page.goto(base + "/admin.html")
    page.locator("dialog.login input[name=password]").fill(key)
    page.locator("dialog.login button").click()
    settle(page)
    if tab:
        page.locator(f'.chip[data-t="{tab}"]').click()
        page.wait_for_timeout(500)
    return page


def shop_order(ctx, base: str, phone: str, name: str, delivery: bool, album: Album | None = None) -> str:
    """Un pedido de cliente por la tienda; con `album` deja las capturas del proceso."""
    page = ctx.new_page()
    page.goto(base + "/")
    settle(page)
    if album:
        album(page, "tienda-inicio", "Inicio de la tienda", full=False)
        page.locator("#grid").scroll_into_view_if_needed()
        album(page, "tienda-catalogo", "Catálogo: categorías, buscador y botón «Agregar» en cada producto", full=False)
        page.evaluate("window.scrollTo(0, 0)")
        page.locator("[data-v]").first.click()
        page.wait_for_timeout(400)
        album(page, "tienda-detalle-producto", "Detalle de un producto (clic en la foto o en «Ver detalle»)", full=False)
        page.keyboard.press("Escape")
    adds = page.locator("[data-a]:not([disabled])")
    adds.nth(0).click()
    adds.nth(1).click()
    page.locator("#cb").click()
    form = page.locator("#f")
    if album:
        album(page, "tienda-bolsa", "La bolsa: cantidades, subtotal y total", full=False, tall=True)
    if delivery:
        form.locator('input[name="ty"][value="delivery"]').check()
        form.locator('[name="adr"]').fill("Calle Álamo 123, Colonia Centro")
    form.locator('[name="nom"]').fill(name)
    form.locator('[name="tel"]').fill(phone)
    form.locator('input[type="checkbox"]').check()
    if album:
        album(page, "tienda-datos-entrega", "Datos del cliente, dirección, fecha y hora de entrega y forma de pago", full=False, tall=True)
    form.locator("#go").click()
    expect(page.locator("#ok")).to_be_visible()
    folio = page.locator("#okm b").inner_text()
    if album:
        album(page, "tienda-pedido-confirmado", "Confirmación con el folio del pedido", full=False)
    page.locator("#ok [data-close]").click()
    if album:
        page.locator("#trk").click()
        page.locator("#track-phone").fill(phone)
        page.locator("#tf button:not([type=button])").click()
        expect(page.locator(".timeline li.current")).to_be_visible()
        album(page, "tienda-seguimiento", "Seguimiento del pedido con folio y teléfono: estado actual en la línea de tiempo", full=False)
    page.close()
    return folio


def seed(admin, base: str, data: str, d) -> dict[str, int]:
    """Personal, turnos, asistencia, entregas de perfiles integrados y ventas de ejemplo."""
    hires = [("Ana Torres", "caja", "ana.torres"), ("Marta Ruiz", "produccion", None), ("Luis Mena", "produccion", None),
             ("Rita Soto", "repartidor", "rita.soto")]
    for name, role, user in hires:
        status, res = Q.send(admin, base, "staff", action="hire", name=name, role=role,
                             **({"username": user, "password": Q.PASS} if user else {}))
        assert status == 200, res
    ids = {e["name"]: e["id"] for e in res["employees"]}
    for day in (d(2), d(1)):  # días ya pasados: el servidor no acepta horas futuras
        for name in ("Marta Ruiz", "Luis Mena"):
            assert Q.send(admin, base, "staff", action="shift", employee=ids[name], starts=f"{day}T08:00", ends=f"{day}T16:00")[0] == 200
            for kind, at in (("in", "08:03"), ("break_start", "12:00"), ("break_end", "12:30"), ("out", "16:07")):
                status, res = Q.send(admin, base, "attendance", action="punch", kind=kind, employee=ids[name], at=f"{day}T{at}",
                                     requestId=f"manual-{ids[name]}-{day}-{kind}")
                assert status == 200, res
    assert Q.send(admin, base, "staff", action="shift", employee=ids["Luis Mena"], starts=f"{d(3)}T08:00", ends=f"{d(3)}T16:00")[0] == 200  # día del permiso
    assert Q.send(admin, base, "prepayroll", action="rate", employee=ids["Marta Ruiz"], hourly=120.0, **{"from": d(10)})[0] == 200
    now = int(time.time() * 1000)
    done = int((datetime.now(ZoneInfo(Q.ZONE)).replace(hour=12, minute=0, second=0, microsecond=0) - timedelta(days=1)).timestamp() * 1000)
    rows = [("EH-9101", "delivery", "cash", 140.0, done, "Repartidor 1", 40.0), ("EH-9102", "delivery", "cash", 95.5, done, "Repartidor 2", 30.0),
            ("EH-9201", "pos", "cash", 50.0, now, None, 0), ("EH-9202", "pickup", "cash", 20.5, now, None, 0),
            ("EH-9203", "pos", "card", 120.5, now, None, 0), ("EH-9204", "delivery", "transfer", 60.0, now, None, 0)]
    with sqlite3.connect(Path(data) / "elhorno.sqlite3") as db:
        for oid, typ, pay, total, at, driver, pay_driver in rows:
            order = dict(id=oid, type=typ, status="done", pay=pay, total=total, paid=True, paymentStatus="pagado", at=at, completedAt=at,
                         name="Cliente de ejemplo", phone="", addr="", slot="", note="", items=[], sub=total, fee=0)
            if driver:
                order |= {"driver": driver, "driverPay": pay_driver}
            db.execute("INSERT INTO orders VALUES(?,?)", (oid, json.dumps(order)))
    return ids


def run(browser, album: Album, base: str, data: str, keys: dict[str, str], d) -> None:
    desk = lambda: browser.new_context(**DESK)  # noqa: E731
    phone = lambda: browser.new_context(**PHONE)  # noqa: E731
    api = desk()
    assert Q.send(api, base, "login", role="admin", password=keys["admin"])[0] == 200
    seed(api, base, data, d)

    album.section("1. Tienda: el cliente hace un pedido")
    folio = shop_order(desk(), base, "5551230001", "María López", True, album)
    shop_order(desk(), base, "5551230002", "Pedro Díaz", False)  # segundo pedido (se anulará en Administración)
    second = "EH-" + str(int(folio.split("-")[1]) + 1)
    mobile = phone().new_page()
    mobile.goto(base + "/")
    settle(mobile)
    album(mobile, "tienda-inicio-movil", "La tienda en el teléfono", full=False)

    album.section("2. Acceso del personal")
    p = desk().new_page()
    p.goto(base + "/personal.html")
    settle(p)
    album(p, "personal-inicio", "Acceso del personal: se elige el perfil y se abre su módulo", full=False)
    p = desk().new_page()
    p.goto(base + "/admin.html")
    settle(p)
    album(p, "admin-clave", "Administración pide su clave al entrar", full=False)

    album.section("3. Administración: pedidos")
    ctx = desk()
    page = admin_page(ctx, base, keys["admin"], "ped")
    album(page, "admin-pedidos", "Pedidos activos: preparar, marcar listo, asignar repartidor o anular")
    page.locator(f'[data-ad="{folio}"]').click()
    page.wait_for_timeout(600)
    album(page, "admin-pedido-preparando", "El pedido pasa a «En preparación»")
    page.locator(f'[data-ad="{folio}"]').click()
    page.wait_for_timeout(600)
    album(page, "admin-pedido-listo", "El pedido a domicilio queda «Listo» y espera repartidor (Asignar repartidor o lo toma Reparto)")
    page.locator(f'[data-cx="{second}"]').click()
    expect(page.locator("dialog.ask")).to_be_visible()
    album(page, "admin-anular-motivo", "Anular un pedido exige escribir el motivo", full=False)
    page.locator("dialog.ask textarea").fill("El cliente canceló por teléfono")
    page.locator("dialog.ask button[value=yes]").click()
    page.wait_for_timeout(600)

    album.section("4. Reparto: la entrega (teléfono)")
    rider = phone().new_page()
    rider.goto(base + "/repartidor.html")
    rider.locator("dialog.login input[name=password]").fill(keys["repartidor1"])
    rider.locator("dialog.login button").click()
    settle(rider)
    album(rider, "reparto-inicio", "Reparto: disponibilidad, ganancias del día y, abajo, las ofertas (entregas listas en tienda)", full=False, tall=1700)
    rider.locator(f'[data-accept="{folio}"]').click()
    rider.wait_for_timeout(700)
    album(rider, "reparto-entrega-aceptada", "Entrega aceptada: dirección, contenido y efectivo por cobrar; primero se recoge el pedido en la tienda", full=False, tall=1700)
    rider.locator("[data-pickup]").first.click()
    rider.wait_for_timeout(700)
    album(rider, "reparto-pedido-recogido", "Pedido recogido: ruta en Maps, llamar al cliente y confirmar la entrega", full=False, tall=1700)
    rider.locator("[data-deliver]").first.click()
    rider.wait_for_timeout(700)
    album(rider, "reparto-confirmar-cobro", "Al entregar se confirma el cobro del pedido", full=False)
    rider.locator("#payment-confirm").check()
    rider.locator("#finish-delivery").click()
    rider.wait_for_timeout(900)
    album(rider, "reparto-entrega-terminada", "Entrega terminada: queda en las ganancias y la siguiente oferta aparece abajo", full=False, tall=1700)
    for screen, slug, caption in (("earnings", "reparto-ganancias", "Ganancias del repartidor"),
                                  ("history", "reparto-actividad", "Actividad: entregas hechas"),
                                  ("profile", "reparto-cuenta", "Cuenta del repartidor")):
        rider.locator(f'[data-screen="{screen}"]').first.click()
        rider.wait_for_timeout(500)
        album(rider, slug, caption, full=False)

    album.section("5. Caja: una venta de mostrador")
    cash = desk().new_page()
    cash.goto(base + "/pos.html")
    cash.locator("dialog.login input[name=password]").fill(keys["caja"])
    cash.locator("dialog.login button").click()
    settle(cash)
    album(cash, "caja-inicio", "Caja: productos a la izquierda y ticket a la derecha", full=False, tall=True)
    items = cash.locator(".pp:not([disabled])")
    items.nth(0).click()
    items.nth(1).click()
    items.nth(1).click()
    album(cash, "caja-ticket", "El ticket suma los productos; los botones − y + cambian cantidades", full=False, tall=True)
    cash.locator('[data-cash="exact"]').click()
    album(cash, "caja-cobro-efectivo", "Cobro en efectivo: «Exacto» o un billete; el cambio se calcula solo", full=False, tall=True)
    cash.locator("#pay").click()
    expect(cash.locator("dialog.receipt")).to_be_visible()
    album(cash, "caja-recibo", "Recibo de la venta, listo para imprimir", full=False, tall=True)

    album.section("6. Administración: inventario, personal, sitio y ventas")
    for tab, slug, caption in (("inv", "admin-inventario", "Inventario: existencias y precios por producto (⚠ marca las bajas)"),
                               ("staff", "admin-personal", "Personal: alta de empleados, puestos, accesos y pagos"),
                               ("sit", "admin-sitio", "Sitio web: textos, horario, envío y contacto público"),
                               ("ven", "admin-ventas", "Ventas: resumen y descarga en CSV")):
        page.locator(f'.chip[data-t="{tab}"]').click()
        page.wait_for_timeout(700)
        album(page, slug, caption)

    album.section("7. Administración: asistencia")
    page.locator('.chip[data-t="asist"]').click()
    Q.open_day(page, d(1))
    album(page, "admin-asistencia-dia", "Asistencia del día: turno, horas trabajadas, descansos y señales por persona")
    Q.day_row(page, "Marta").locator("summary").click()
    page.wait_for_timeout(400)
    album(page, "admin-asistencia-detalle", "Detalle de una persona: cada movimiento, quién lo capturó y el botón para corregir")
    Q.day_row(page, "Marta").get_by_role("button", name="Corregir hora").first.click()
    page.wait_for_timeout(600)
    album(page, "admin-asistencia-corregir", "Corregir un movimiento: hora nueva y motivo obligatorio; queda registrado quién y por qué", full=False, tall=True)
    page.keyboard.press("Escape")

    album.section("8. Administración: prenómina")
    page.locator('.chip[data-t="pre"]').click()
    page.wait_for_timeout(500)
    form = page.locator("[data-prepayroll-period]")
    album(page, "prenomina-inicio", "Prenómina: se elige a la persona y el periodo")
    form.locator("select[name=employee]").select_option(label="Luis Mena")
    form.locator("input[name=starts]").fill(d(7))
    form.locator("input[name=ends]").fill(d(1))
    page.locator("[data-prepayroll-calculate]").click()
    page.wait_for_timeout(800)
    album(page, "prenomina-sin-tarifa", "Sin tarifa vigente no se puede aprobar: el aviso pide registrar la tarifa por hora")
    rate = page.locator("[data-prepayroll-rate]")
    rate.locator("input[name=from]").fill(d(10))
    rate.locator("input[name=hourly]").fill("120")
    page.locator("[data-prepayroll-save-rate]").click()
    page.wait_for_timeout(800)
    leave = page.locator("[data-prepayroll-leave]")
    leave.locator("input[name=day]").fill(d(3))
    leave.locator("select[name=paid]").select_option("true")
    leave.locator("input[name=reason]").fill("Cita médica")
    page.locator("[data-prepayroll-save-leave]").click()
    page.wait_for_timeout(800)
    album(page, "prenomina-desglose", "Desglose con tarifa y permiso con goce: cada renglón explica su importe")
    page.locator("[data-prepayroll-approve]").click()
    page.wait_for_timeout(900)
    album(page, "prenomina-aprobada", "Prenómina aprobada: queda guardada y la asistencia de esos días ya no se puede cambiar")
    form.locator("select[name=employee]").select_option(label="Rita Soto")
    page.locator("[data-prepayroll-calculate]").click()
    page.wait_for_timeout(800)
    album(page, "prenomina-entregas-sin-empleado", "Entregas hechas con un perfil integrado (Repartidor N): Administración elige cuáles se pagan a esta persona")
    page.locator("[data-prepayroll-include] input[name=order]").first.check()
    page.locator("[data-prepayroll-apply-include]").click()
    page.wait_for_timeout(800)
    album(page, "prenomina-entregas-elegidas", "La entrega elegida entra al desglose; las demás siguen pendientes")

    album.section("9. Administración: corte de caja")
    page.locator('.chip[data-t="cash"]').click()
    expect(page.locator("#cash-open-title")).to_be_visible()
    album(page, "corte-inicio", "Corte de caja: ventas por forma de pago desde el último corte")
    page.locator("[data-cash-close]").click()
    page.wait_for_timeout(400)
    album(page, "corte-campos-obligatorios", "Si falta el fondo o el efectivo contado, cada campo explica qué escribir")
    cform = page.locator("[data-cash-form]")
    cform.locator("input[name=float]").fill("100")
    expected = float(page.locator("[data-cash-readout]").inner_text().split("Esperado en caja: $")[1].split(" ")[0].replace(",", ""))
    cform.locator("input[name=counted]").fill(f"{expected - 2:.2f}")
    page.locator("[data-cash-close]").click()
    cform.locator("input[name=note]").fill("Cambio dado de más")
    album(page, "corte-diferencia", "Esperado contra contado: una diferencia obliga a escribir el motivo")
    page.locator("[data-cash-close]").click()
    expect(page.locator("dialog.ask")).to_be_visible()
    album(page, "corte-confirmar", "Antes de cerrar se confirma el resultado; un cierre no se puede modificar", full=False)
    page.locator("dialog.ask button[value=yes]").click()
    expect(page.locator("[data-cash-status]")).to_contain_text("cerrado")
    album(page, "corte-cerrado", "Corte cerrado: aparece en el historial con su diferencia")
    page.locator("[data-cash-content] tbody tr", has_text="por verificar").first.get_by_role("button", name="Ver y conciliar").click()
    page.wait_for_timeout(600)
    page.get_by_label("EH-9203").check()
    album(page, "corte-conciliacion", "Conciliación: se marcan las ventas con tarjeta y transferencia ya verificadas en el banco")
    page.locator("[data-cash-verify]").click()
    page.wait_for_timeout(700)
    page.locator("[data-cash-all]").click()
    page.locator("[data-cash-verify]").click()
    page.wait_for_timeout(700)
    album(page, "corte-conciliado", "Corte conciliado: todo lo cobrado con tarjeta y transferencia quedó verificado")

    album.section("10. Administración en el teléfono")
    for tab, slug, caption in (("asist", "admin-movil-asistencia", "Asistencia del día en el teléfono"),
                               ("pre", "admin-movil-prenomina", "Prenómina en el teléfono"),
                               ("cash", "admin-movil-corte", "Corte de caja en el teléfono")):
        mp = admin_page(phone(), base, keys["admin"], tab)  # contexto nuevo: la sesión anterior no se comparte
        if tab == "asist":
            Q.open_day(mp, d(1))
        elif tab == "pre":
            f = mp.locator("[data-prepayroll-period]")
            f.locator("select[name=employee]").select_option(label="Marta Ruiz")
            f.locator("input[name=starts]").fill(d(7))
            f.locator("input[name=ends]").fill(d(1))
            mp.locator("[data-prepayroll-calculate]").click()
            mp.wait_for_timeout(800)
        album(mp, slug, caption)
        mp.close()

    album.section("11. Checador: la persona registra su jornada (teléfono)")
    clock = phone().new_page()
    clock.goto(base + "/checador.html")
    Q.person_login(clock, "ana.torres")
    clock.wait_for_url("**/checador.html")
    settle(clock)
    album(clock, "checador-inicio", "Checador: estado de la jornada y botón «Registrar entrada»", full=False)
    clock.locator("#clock-primary").click()
    expect(clock.locator(".clock-state")).to_have_text("En jornada")
    album(clock, "checador-en-jornada", "Entrada registrada: la jornada está abierta; se puede iniciar un descanso o registrar la salida", full=False)
    clock.locator("[data-kind=break_start]").first.click()
    expect(clock.locator(".clock-state")).to_have_text("En descanso")
    album(clock, "checador-en-descanso", "Descanso iniciado: el botón principal pasa a «Terminar descanso»", full=False)
    clock.locator("#clock-primary").click()
    expect(clock.locator(".clock-state")).to_have_text("En jornada")
    clock.locator("[data-kind=out]").first.click()
    expect(clock.locator("dialog.ask")).to_be_visible()
    album(clock, "checador-confirmar-salida", "La salida pide confirmación para evitar toques por error", full=False)
    clock.locator("dialog.ask button[value=yes]").click()
    expect(clock.locator(".clock-state")).not_to_have_text("En jornada")
    album(clock, "checador-salida", "Salida registrada: la lista del día muestra cada movimiento con su hora")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "manual" / "imagenes"))
    out = Path(ap.parse_args().out)
    album = Album(out)
    today = datetime.now(ZoneInfo(Q.ZONE)).date()
    d = lambda n: (today - timedelta(days=n)).isoformat()  # noqa: E731
    with tempfile.TemporaryDirectory(prefix="horno-manual-") as data, sync_playwright() as pw:
        port = free_port()
        server = start_server(data, port)
        base = f"http://127.0.0.1:{port}"
        keys = json.loads((Path(data) / "accesos.json").read_text())
        browser = pw.chromium.launch()
        try:
            run(browser, album, base, data, keys, d)
        finally:
            browser.close()
            server.terminate()
    album.index()
    print(f"{album.n} imágenes en {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
