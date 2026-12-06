#!/usr/bin/env python3
"""Flujos de punta a punta con Playwright (opcional; el proyecto no lo necesita para correr).

Compra web → seguimiento → administración → caja, y aislamiento entre perfiles.
Usa una base temporal; nunca toca data/.   python scripts/qa_flows.py
"""

from __future__ import annotations

import json
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import BrowserContext, Page, expect, sync_playwright
from qa_visual import free_port, settle, start_server

PHONE = "5551234567"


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
    for path in ("/server.py", "/data/accesos.json", "/assets/..%2fserver.py"):
        req = urllib.request.Request(base + path, method="HEAD")
        try:
            urllib.request.urlopen(req)
            raise AssertionError(f"HEAD {path} respondió 200")
        except urllib.error.HTTPError as e:
            assert e.code == 404, (path, e.code)
    caja.close()
    driver.close()


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="horno-flows-") as data, sync_playwright() as pw:
        port = free_port()
        server = start_server(data, port)
        base = f"http://127.0.0.1:{port}"
        keys = json.loads((Path(data) / "accesos.json").read_text())
        browser = pw.chromium.launch()
        make = lambda: browser.new_context(viewport={"width": 1280, "height": 900}, locale="es-MX")  # noqa: E731
        try:
            ctx = make()
            page = ctx.new_page()
            folio = shop_flow(page, base)
            print("OK compra y seguimiento", folio)
            isolation(base, keys, make)
            print("OK aislamiento entre perfiles")
            admin_flow(make().new_page(), base, folio, keys["admin"])
            print("OK administración: cancelación con motivo")
            pos_flow(make().new_page(), base, keys["caja"])
            print("OK caja: ticket persistente y cobro exacto")
        finally:
            browser.close()
            server.terminate()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
