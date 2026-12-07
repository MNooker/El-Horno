"""Genera el catálogo público de Pages a partir de recursos de muestra."""

import json
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs"
PUBLIC_FILES = (
    "app.css", "premium.css", "ux.css", "motion.js",
    "assets/logo.jpeg", "assets/products.png", "assets/store.jpeg",
    "assets/pages/shop.js",
)
PUBLIC_DIRS = ("assets/fonts", "assets/vendor")
STAFF_PREVIEW_FILES = (
    "admin.html", "pos.html", "repartidor.html",
    "assets/admin/inventario.css", "assets/admin/inventario.js",
    "assets/pages/admin.js", "assets/pages/pos.js", "assets/pages/courier.js",
)


def build(out: Path = OUT) -> None:
    for name in PUBLIC_FILES:
        target = out / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, target)
    for name in PUBLIC_DIRS:
        shutil.copytree(ROOT / name, out / name, dirs_exist_ok=True)
    for name in STAFF_PREVIEW_FILES:
        (out / name).unlink(missing_ok=True)

    source = (ROOT / "index.html").read_text(encoding="utf-8")
    page = re.sub(r"<!-- live:start -->.*?<!-- live:end -->", "", source, flags=re.S)
    page = page.replace("<body>", "<body data-catalog-only>")
    page = page.replace(
        "<!-- catalog:subtitle -->",
        '<p id="sub">Explora panes, pasteles y bebidas en nuestro catálogo de muestra.</p>',
    ).replace(
        "<!-- catalog:noscript -->",
        '<noscript><p class="noscript-note">Activa JavaScript para explorar el catálogo.</p></noscript>',
    )
    page = page.replace(
        "Pan recién horneado. Pide en línea y recoge en tienda o recibe en casa.",
        "Explora el catálogo de muestra de El Horno Panadería.",
    ).replace(
        "Pan recién horneado para recoger o a domicilio.",
        "Panes, pasteles y bebidas de El Horno Panadería.",
    )
    (out / "index.html").write_text(page, encoding="utf-8")

    seed = json.loads((ROOT / "seed.json").read_text(encoding="utf-8"))
    public_fields = ("id", "n", "c", "p", "l", "e", "d", "i", "a", "w")
    products = [{key: product[key] for key in public_fields if key in product}
                for product in seed["products"]]
    data = json.dumps({"products": products, "site": {}}, ensure_ascii=False)
    shared = (ROOT / "store.js").read_text(encoding="utf-8")
    helpers = shared[:shared.index("let state=")]
    media = shared[shared.index("const brand="):shared.index("// Un encabezado")]
    focus = shared[shared.index("function focusKey("):shared.index("function rerender(")]
    dialogs = shared[shared.index("document.addEventListener('click',e=>{const close"):]

    catalog = f"""// Catálogo de muestra. No conecta a la API.
{helpers}
const catalog = {data};
const DB = {{ready: Promise.resolve(), get: () => catalog}};
function hub(page) {{ document.body.dataset.page = page }}
{focus}
{media}
{dialogs}"""
    (out / "store.js").write_text(catalog, encoding="utf-8")
    (out / ".nojekyll").touch()


if __name__ == "__main__":
    build()
    print(OUT)
