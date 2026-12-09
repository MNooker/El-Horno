"""Build the static storefront from its template and sample catalog."""

import json
import shutil
from decimal import Decimal
from hashlib import sha256
from html import escape
from pathlib import Path
from string import Template

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs"
SOURCE = ROOT / "public-site"
PUBLIC_FILES = (
    "assets/logo.jpeg", "assets/products.png", "assets/store.jpeg",
    "assets/impresos/El-Horno-Tarjetas-QR.pdf",
    "assets/vendor/gsap.min.js", "assets/icons/storefront.svg", "assets/icons/SOURCES.txt",
)
STAFF_PREVIEW_FILES = (
    "admin.html", "pos.html", "repartidor.html", "personal.html", "checador.html",
    "assets/admin/inventario.css", "assets/admin/inventario.js", "assets/admin/contacto.js", "assets/pages/staff.js",
    "assets/pages/admin.js", "assets/pages/pos.js", "assets/pages/courier.js",
    "assets/pages/checador.js", "assets/pages/asistencia.js", "assets/pages/asistencia.css", "assets/pages/prenomina.js",
    "assets/pages/corte.js", "assets/pages/corte.css",
)
OLD_STOREFRONT_FILES = (
    "app.css", "premium.css", "ux.css", "motion.js", "store.js", "assets/pages/shop.js",
)
PRODUCT_PHOTOS = Path("assets/productos")


def product_photo(product: dict) -> str:
    photo = product["photo"]
    if photo is None:
        return f'<span class="food-placeholder" aria-hidden="true">{escape(product["c"])}</span>'
    return (f'<img class="food-photo" src="{escape(photo)}" width="380" height="506"'
            ' alt="" loading="lazy" decoding="async">')


def photo_button(product: dict, caption: str = "") -> str:
    key = escape(product["id"])
    name = escape(product["n"])
    return (
        f'<button class="product-trigger" type="button" data-preview="{key}" disabled'
        f' aria-haspopup="dialog" aria-label="Ver ficha de {name}">{product_photo(product)}{caption}</button>'
    )


def shop_card(product: dict) -> str:
    name = escape(product["n"])
    key = escape(product["id"])
    category = escape(product["c"])
    price = Decimal(str(product["p"]))
    return (
        f'<article class="shop-card" data-product="{key}">{photo_button(product)}'
        f'<div class="product-copy"><small>{category}</small><h2>{name}</h2>'
        f'<div class="product-action"><strong>${price:,.2f}</strong>'
        f'<button type="button" class="add" data-add="{key}" data-enhanced'
        f' aria-label="Agregar {name} a la bolsa">+</button></div></div></article>'
    )


def menu_card(product: dict) -> str:
    name = escape(product["n"])
    key = escape(product["id"])
    caption = f'<span class="menu-name">{name}</span>'
    return (
        f'<article class="menu-card" data-product="{key}">'
        f'{photo_button(product, caption)}'
        f'<p class="no-js-description">{escape(product["d"])}</p></article>'
    )


def build(out: Path = OUT) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for name in PUBLIC_FILES:
        target = out / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, target)
    shutil.copytree(ROOT / "assets/fonts", out / "assets/fonts", dirs_exist_ok=True)
    shutil.copytree(ROOT / PRODUCT_PHOTOS, out / PRODUCT_PHOTOS, dirs_exist_ok=True)
    for name in (*STAFF_PREVIEW_FILES, *OLD_STOREFRONT_FILES):
        (out / name).unlink(missing_ok=True)
    if out.resolve() != OUT.resolve():
        for name in ("tienda.css", "tienda.js", "acceso.js", "contact.json"):
            shutil.copy2(OUT / name, out / name)

    seed = json.loads((ROOT / "seed.json").read_text(encoding="utf-8"))
    public_fields = ("id", "n", "c", "p", "l", "d", "i", "a", "w")
    products = [{key: product[key] for key in public_fields} for product in seed["products"]]
    for product in products:
        photo = PRODUCT_PHOTOS / f'{product["id"]}.webp'
        product["photo"] = photo.as_posix() if (ROOT / photo).is_file() else None
    categories = dict.fromkeys(product["c"] for product in products)
    options = "".join(f'<option>{escape(category)}</option>' for category in categories)
    menu_categories = "".join(
        f'<button type="button" data-category="{escape(category)}" aria-pressed="false">{escape(category)}</button>'
        for category in categories
    )
    data = json.dumps(products, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    page = Template((SOURCE / "index.html").read_text(encoding="utf-8")).substitute(
        categories=options, menu_categories=menu_categories,
        shop_items="\n".join(map(shop_card, products)),
        menu_items="\n".join(map(menu_card, products)),
        product_data=data,
        style_revision=sha256((out / "tienda.css").read_bytes()).hexdigest()[:12],
        script_revision=sha256((out / "tienda.js").read_bytes()).hexdigest()[:12],
    )
    (out / "index.html").write_text(page, encoding="utf-8")
    access = Template((SOURCE / "acceso.html").read_text(encoding="utf-8")).substitute(
        style_revision=sha256((out / "tienda.css").read_bytes()).hexdigest()[:12],
        access_revision=sha256((out / "acceso.js").read_bytes()).hexdigest()[:12],
    )
    access_dir = out / "acceso"
    access_dir.mkdir(exist_ok=True)
    (access_dir / "index.html").write_text(access, encoding="utf-8")
    (out / ".nojekyll").touch()


if __name__ == "__main__":
    build()
    print(OUT)
