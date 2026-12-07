"""Reglas de negocio de pedidos e inventario, y vistas por rol (cada perfil recibe solo lo que necesita)."""

from __future__ import annotations

import core
import re
import secrets
import time
from decimal import Decimal
from typing import Any, TypeVar

from core import DRIVERS, Invalid, ROLES, digits, integer, json_money, money, require, text
from database import Order, State


CATEGORIES = ("Bollería", "Pan dulce", "Pan de mesa", "Pasteles", "Bebidas", "Paquetes")
ACTIVE = ("new", "prep", "ready", "route")
MAX_ACTIVE_PER_PHONE = 3  # pedidos en curso por teléfono
MAX_ONLINE_PIECES = 60  # piezas por pedido web
EXPIRE_AFTER_MS = 30 * 60 * 1000  # un pedido "new" se anula 30 min tras su horario
T = TypeVar("T", bound=dict)


def find(xs: list[T], id: object) -> T:
    x = next((x for x in xs if x["id"] == id), None)
    require(x is not None, "Registro no encontrado.")
    return x


def audit(o: Order, role: str | None, op: str) -> None:
    """Registro de quién hizo qué en cada cambio de un pedido."""
    o.setdefault("log", []).append({"at": core.now_ms(), "by": role or "cliente", "op": op})


def restock(s: State, o: Order) -> None:
    for x in o["items"]:
        find(s["products"], x["id"])["s"] += x["q"]


def expire_stale(s: State) -> None:
    """Anula pedidos web sin atender 30 min después de su horario y devuelve las piezas."""
    limit = core.now_ms() - EXPIRE_AFTER_MS
    for o in s["orders"]:
        if o["status"] == "new" and o["type"] != "pos" and not o.get("demo"):
            if (o.get("scheduledAt") or o["at"]) < limit:
                restock(s, o)
                o["status"], o["expired"] = "cancel", True
                audit(o, "sistema", "expire")


def place_order(s: State, a: dict[str, Any], role: str | None) -> dict[str, Any]:
    o = a.get("order", {})
    require(isinstance(o, dict), "Pedido inválido.")
    typ = o.get("type")
    require(typ in ("pos", "pickup", "delivery"), "Tipo de pedido inválido.")
    require(typ != "pos" or role in ("admin", "caja"), "Acceso de caja requerido.")
    token = text(o.get("requestId"), 80)
    if token:
        previous = next((x for x in s["orders"] if x.get("requestId") == token), None)
        if previous:
            return {"id": previous["id"], "total": previous["total"]}
    cart = o.get("cart")
    require(isinstance(cart, dict) and 0 < len(cart) <= 100, "Agrega productos a tu pedido.")
    expected = o.get("expectedPrices")
    require(typ == "pos" or isinstance(expected, dict), "Actualiza la pantalla para ver los precios vigentes.")
    items: list[dict[str, Any]] = []
    for pid, qty in cart.items():
        p = find(s["products"], pid)
        if isinstance(expected, dict):
            require(expected.get(pid) == p["p"], "Cambió el precio de " + p["n"] + ". Revisa tu pedido.")
        integer(qty, 1, 10000)
        require(p["s"] >= qty, "No hay suficientes piezas de " + p["n"])
        require(typ != "pos" or not p["l"], "Este producto requiere un pedido anticipado desde la web.")
        items.append(dict(id=pid, n=p["n"], p=p["p"], q=qty))
    require(
        typ == "pos" or sum(x["q"] for x in items) <= MAX_ONLINE_PIECES,
        f"Un pedido web admite hasta {MAX_ONLINE_PIECES} piezas. Para más, llámanos.",
    )
    sub = sum((money(x["p"]) * x["q"] for x in items), Decimal("0.00"))
    site = s["site"]
    fee = money(site["fee"]) if typ == "delivery" and sub < money(site["freeFrom"]) else Decimal("0.00")
    total = sub + fee
    pay = o.get("pay")
    allowed_payments = ("cash", "card") if typ == "pos" else ("cash", "transfer")
    require(pay in allowed_payments, "Medio de pago inválido.")
    name, phone, addr = text(o.get("name"), 60), digits(o.get("phone")), text(o.get("addr"), 150)
    if typ != "pos":
        require(len(name) >= 2, "Escribe el nombre del cliente.")
        require(len(phone) == 10, "Escribe un teléfono de 10 dígitos.")
        require(typ != "delivery" or len(addr) >= 8, "Escribe una dirección completa.")
        busy = sum(1 for x in s["orders"] if x["phone"] == phone and x["status"] in ACTIVE and not x.get("demo"))
        require(busy < MAX_ACTIVE_PER_PHONE, "Ya tienes pedidos en curso con este teléfono. Espera a que se completen.")
        at = o.get("scheduledAt")
        require(isinstance(at, (int, float)) and at == at, "Selecciona un horario válido.")
        lead = max(find(s["products"], x["id"])["l"] for x in items)
        require(
            at >= time.time() * 1000 + max(lead * 3600000, 40 * 60000),
            "El horario no cumple la anticipación del pedido.",
        )
        require(at < time.time() * 1000 + 5 * 86400000, "Elige un horario de los próximos cuatro días.")
        tm = time.localtime(at / 1000)
        require(
            site["open"] <= tm.tm_hour < site["close"] and tm.tm_min in (0, 30), "El horario está fuera de atención."
        )
    elif pay == "cash":
        require(money(o.get("received", 0)) >= total, "El efectivo no cubre el total.")
    s["seq"] += 1
    oid, now = f"EH-{s['seq']}", core.now_ms()
    order: Order = dict(  # type: ignore[assignment]
        requestId=token,
        id=oid,
        type=typ,
        status="done" if typ == "pos" else "new",
        name=name or "Mostrador",
        phone=phone,
        addr=addr,
        slot=text(o.get("slot"), 100),
        scheduledAt=o.get("scheduledAt"),
        pay=pay,
        note=text(o.get("note"), 200),
        items=items,
        sub=json_money(sub),
        fee=json_money(fee),
        total=json_money(total),
        at=now,
        paid=typ == "pos",
        paymentStatus="pagado" if typ == "pos" else "pendiente",
    )
    if typ == "pos":
        order["completedAt"] = now
    audit(order, role, "place")
    for x in items:
        find(s["products"], x["id"])["s"] -= x["q"]
    s["orders"].insert(0, order)
    return {"id": oid, "total": order["total"]}


def order_action(s: State, a: dict[str, Any], role: str, op: str, driver: str | None = None) -> dict[str, Any]:
    o = find(s["orders"], a.get("id"))
    if "expectedStatus" in a:
        require(a["expectedStatus"] == o["status"], "El pedido ya cambió de estado. Actualiza la pantalla.")
    if op in ("progress", "cancel", "assign"):
        require(role in ("admin", "caja"), "Acceso de caja requerido.")
    else:
        require(role in ("admin", "repartidor"), "Acceso de repartidor requerido.")
        if role == "repartidor" and op in ("pickup", "deliver"):
            require(o.get("driver") == driver, "Esta entrega es de otro repartidor.")
    if op == "progress":
        following = {"new": "prep", "prep": "ready"}
        if o["status"] == "ready" and o["type"] == "pickup":
            require(a.get("confirmPayment") is True, "Confirma el cobro antes de entregar.")
            o["status"], o["paid"], o["completedAt"] = "done", True, core.now_ms()
            o["paymentStatus"] = "pagado"
        else:
            require(o["status"] in following, "El pedido ya cambió de estado.")
            o["status"] = following[o["status"]]
    elif op == "cancel":
        require(role == "admin", "Acceso de administrador requerido para anular.")
        require(o["status"] in ("new", "prep", "ready"), "Este pedido ya no se puede cancelar.")
        restock(s, o)
        o["status"] = "cancel"
        o["cancelReason"] = text(a.get("reason"), 200)
    elif op in ("assign", "accept"):
        who = driver if role == "repartidor" else a.get("driver", DRIVERS[0])
        require(bool(who) and (role == "repartidor" or who in DRIVERS), "Repartidor no válido.")
        require(
            o["type"] == "delivery" and o["status"] == "ready" and not o.get("driver"), "Este pedido ya fue asignado."
        )
        require(
            not any(x.get("driver") == who and x["status"] == "route" for x in s["orders"]),
            "El repartidor ya tiene una entrega en curso.",
        )
        o["driver"], o["status"], o["driverPay"] = who, "route", s["site"]["driverPay"]
    elif op == "pickup":
        require(o["status"] == "route" and not o.get("picked"), "El pedido ya cambió de estado.")
        o["picked"] = True
    else:  # deliver
        require(o["status"] == "route" and o.get("picked"), "Recoge primero el pedido en tienda.")
        require(a.get("confirmPayment") is True, "Confirma el cobro antes de entregar.")
        o["status"], o["paid"], o["completedAt"] = "done", True, core.now_ms()
        o["paymentStatus"] = "pagado"
    audit(o, role, op)
    return {"id": o["id"]}


def admin_action(s: State, a: dict[str, Any], op: str) -> dict[str, Any]:
    if op == "stock":
        p = find(s["products"], a.get("id"))
        delta = integer(a.get("delta"), -10000, 10000)
        require(p["s"] + delta >= 0, "La existencia no puede ser negativa.")
        p["s"] += delta
    elif op == "price":
        p = find(s["products"], a.get("id"))
        v = money(a.get("value"))
        require(v > 0, "El precio debe ser mayor a cero.")
        p["p"] = json_money(v)
    elif op == "product":
        raw = a.get("product", {})
        require(isinstance(raw, dict), "Producto inválido.")
        require(len(text(raw.get("n"), 100)) >= 2, "Escribe el nombre del producto.")
        price = money(raw.get("p"))
        require(price > 0, "El precio debe ser mayor a cero.")
        stock, lead = integer(raw.get("s")), integer(raw.get("l", 0), 0, 72)
        require(raw.get("c") in CATEGORIES, "Categoría inválida.")
        product: dict[str, Any] = {k: text(raw.get(k)) for k in ("n", "c", "e", "d", "i", "a", "w")}
        product |= {"p": json_money(price), "s": stock, "l": lead, "id": "p" + secrets.token_hex(6)}
        s["products"].append(product)  # type: ignore[arg-type]
    elif op == "site":
        k, v = a.get("key"), a.get("value")
        require(k in s["site"], "Campo inválido.")
        if k in ("fee", "freeFrom", "driverPay"):
            money(v)
        elif k in ("open", "close"):
            integer(v, 0, 23)
            new = s["site"] | {k: v}
            require(new["open"] < new["close"], "La apertura debe ser anterior al cierre.")
        else:
            v = text(v)
            require(bool(v), "El campo no puede estar vacío.")
        s["site"][k] = v  # type: ignore[literal-required]
    else:
        raise Invalid("Acción desconocida.")
    return {"ok": True}


def action(s: State, a: dict[str, Any], role: str | None, driver: str | None = None) -> dict[str, Any]:
    op = a.get("action")
    require(op == "place" or role in ROLES, "Inicia sesión para continuar.")
    if role == "repartidor":
        driver = driver or DRIVERS[0]
    expire_stale(s)
    if op == "place":
        return place_order(s, a, role)
    if op in ("progress", "cancel", "assign", "accept", "pickup", "deliver"):
        return order_action(s, a, role, op, driver)  # type: ignore[arg-type]
    require(role == "admin", "Acceso de administrador requerido.")
    return admin_action(s, a, op)  # type: ignore[arg-type]


def approx_address(addr: str) -> str:
    """Calle o colonia sin número ni referencias: suficiente para decidir si aceptar."""
    return re.split(r"[,#]|\s\d", addr)[0].strip()


def courier_view(orders: list[Order], me: str) -> tuple[list[dict[str, Any]], int]:
    visible: list[dict[str, Any]] = []
    waiting = 0
    for o in orders:
        if o["type"] != "delivery":
            continue
        if o.get("driver") == me:
            own = dict(o)
            if o["status"] == "done":
                own.pop("phone", None)
                own.pop("note", None)
            visible.append(own)
        elif o["status"] == "ready" and not o.get("driver"):
            offer = {k: o[k] for k in ("id", "type", "status", "slot", "pay", "total", "at", "items", "demo") if k in o}
            offer |= {"addr": approx_address(o["addr"]), "approx": True}
            visible.append(offer)
        elif o["status"] in ("new", "prep"):
            waiting += 1
    return visible, waiting


def view_for(s: State, role: str | None, driver: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"rev": s["rev"], "role": role, "site": s["site"], "products": s["products"]}
    if role == "admin":
        out |= {"seq": s["seq"], "orders": s["orders"]}
    elif role == "caja":
        out["orders"] = [o for o in s["orders"] if o["type"] == "pos"]
    elif role == "repartidor":
        me = driver or DRIVERS[0]
        out["orders"], out["waiting"] = courier_view(s["orders"], me)
        out["me"] = me
    else:
        out["orders"] = []
    return out
