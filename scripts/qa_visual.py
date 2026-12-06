#!/usr/bin/env python3
"""QA visual opcional: capturas, desbordamiento horizontal, errores de consola y axe.

Requiere `pip install playwright` (solo para QA; el proyecto no lo necesita para correr).
Levanta el servidor con una base temporal: nunca toca data/ ni sus claves.

    python scripts/qa_visual.py --out /tmp/qa [--axe ruta/a/axe.min.js] [--sizes 390,1440]
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
HEIGHTS = {320: 640, 390: 844, 768: 1024, 1440: 900}
ROLE_OF = {"index": None, "pos": "caja", "admin": "admin", "repartidor": "repartidor"}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_server(data_dir: str, port: int) -> subprocess.Popen[bytes]:
    env = {**os.environ, "HORNO_DATA_DIR": data_dir}
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "server.py"), "--port", str(port), "--host", "127.0.0.1"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(50):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=1).read()
            return proc
        except OSError:
            time.sleep(0.2)
    proc.kill()
    raise SystemExit("El servidor de QA no arrancó.")


def settle(page: Page) -> None:
    page.wait_for_load_state("networkidle")
    page.evaluate("DB.ready")
    page.wait_for_timeout(900)  # deja terminar las animaciones de entrada


def steps(name: str, page: Page) -> list[tuple[str, None]]:
    """Estados interactivos útiles para revisar, además de la vista inicial."""
    out: list[tuple[str, None]] = []
    if name == "index":
        page.locator("[data-a]:not([disabled])").first.click()
        page.locator("#cb").click()
        page.wait_for_timeout(400)
        out.append(("bolsa", None))
    elif name == "pos":
        page.locator(".pp:not([disabled])").first.click()
        page.wait_for_timeout(300)
        out.append(("ticket", None))
    elif name == "admin":
        for tab, label in (("inv", "inventario"), ("ven", "ventas"), ("sit", "sitio")):
            page.locator(f'[data-t="{tab}"]').first.click()
            page.wait_for_timeout(500)
            out.append((label, None))
    return out


def audit(page: Page, axe: Path | None) -> list[str]:
    problems: list[str] = []
    if page.evaluate("document.documentElement.scrollWidth > innerWidth + 1"):
        problems.append("desbordamiento horizontal")
    if axe:
        page.add_script_tag(path=str(axe))
        result = page.evaluate("axe.run(document, {resultTypes:['violations']}).then(r=>r.violations.map(v=>v.impact+':'+v.id+'×'+v.nodes.length))")
        problems += [f"axe {v}" for v in result]
    return problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="qa-out")
    ap.add_argument("--axe", type=Path)
    ap.add_argument("--sizes", default="320,390,768,1440")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    widths = [int(w) for w in args.sizes.split(",")]
    failures = 0
    with tempfile.TemporaryDirectory(prefix="horno-qa-") as data, sync_playwright() as pw:
        port = free_port()
        server = start_server(data, port)
        base = f"http://127.0.0.1:{port}"
        keys = json.loads((Path(data) / "accesos.json").read_text())
        browser = pw.chromium.launch()
        try:
            for name, role in ROLE_OF.items():
                for width in widths:
                    ctx = browser.new_context(viewport={"width": width, "height": HEIGHTS.get(width, 900)}, locale="es-MX", bypass_csp=True)
                    if role:
                        ctx.request.post(f"{base}/api/login", data={"role": role + ("1" if role == "repartidor" else ""), "password": keys[role + ("1" if role == "repartidor" else "")]})
                    page = ctx.new_page()
                    errors: list[str] = []
                    page.on("pageerror", lambda e: errors.append(f"pageerror {e}"))
                    page.on("console", lambda m: m.type == "error" and errors.append(f"console {m.text}"))
                    page.goto(f"{base}/{name}.html" if name != "index" else f"{base}/")
                    settle(page)
                    page.screenshot(path=out / f"{name}-{width}.png", full_page=True)
                    problems = audit(page, args.axe)
                    for label, _ in steps(name, page):
                        page.screenshot(path=out / f"{name}-{label}-{width}.png", full_page=False)
                    problems += errors
                    status = "OK " if not problems else "!! "
                    failures += bool([p for p in problems if not p.startswith("axe ")])
                    print(f"{status}{name:<10} {width:>4}px  " + ("; ".join(problems) or "sin hallazgos"))
                    ctx.close()
        finally:
            browser.close()
            server.terminate()
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
