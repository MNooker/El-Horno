"""Admin-only editing of the contact file used by the public storefront."""

import base64
import json
import os
import re
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

CONTACT_FILE = Path(__file__).resolve().parent / "docs/contact.json"
GITHUB_FILE = "https://api.github.com/repos/MNooker/El-Horno/contents/docs/contact.json"
TOKEN_NAME = "HORNO_PAGES_CONTACT_TOKEN"


class ContactError(Exception):
    """An actionable error safe to show to staff."""


def validate_contact(values: dict) -> dict[str, str]:
    whatsapp = str(values.get("whatsapp", "")).strip()
    address = str(values.get("address", "")).strip()
    maps = str(values.get("maps", "")).strip()
    if not re.fullmatch(r"\+[1-9][\d ()-]{7,24}", whatsapp) or not 8 <= len(re.sub(r"\D", "", whatsapp)) <= 15:
        raise ContactError("Escribe el WhatsApp con el código de país, por ejemplo +52.")
    if not 3 <= len(address) <= 220:
        raise ContactError("Escribe la dirección o localidad que se mostrará.")
    try:
        parsed = urlsplit(maps)
    except ValueError as error:
        raise ContactError("Revisa el enlace de Google Maps.") from error
    valid_path = (
        (parsed.hostname == "maps.app.goo.gl" and len(parsed.path) > 1)
        or (parsed.hostname == "maps.google.com" and bool(parsed.path or parsed.query))
        or (
            parsed.hostname in {"www.google.com", "google.com", "www.google.com.mx", "google.com.mx"}
            and (parsed.path == "/maps" or parsed.path.startswith("/maps/"))
        )
    )
    if parsed.scheme != "https" or parsed.netloc.lower() != parsed.hostname or not valid_path or len(maps) > 1800:
        raise ContactError("Usa un enlace de Google Maps que comience con https://.")
    contact = {"whatsapp": whatsapp, "address": address, "maps": maps}
    email = str(values.get("email", "")).strip()
    if email:    # opcional: vacío lo quita de la página pública
        if len(email) > 254 or not re.fullmatch(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}", email):
            raise ContactError("Escribe un correo válido, por ejemplo nombre@dominio.com.")
        contact["email"] = email
    return contact


def github_file(token: str, data: dict | None = None) -> dict:
    body = json.dumps(data).encode("utf-8") if data is not None else None
    request = Request(
        GITHUB_FILE + ("?ref=main" if body is None else ""),
        data=body,
        method="GET" if body is None else "PUT",
        headers={
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "El-Horno-Contacto",
        },
    )
    try:
        with urlopen(request, timeout=7) as response:
            return json.load(response)
    except HTTPError as error:
        error.close()
        if error.code in {409, 422}:
            raise ContactError("La configuración cambió. Vuelve a cargarla antes de publicar.") from error
        if error.code in {401, 403, 404}:
            raise ContactError("Revisa que el acceso de GitHub de la tienda permita editar archivos.") from error
        raise ContactError("GitHub no confirmó el cambio. Consulta los datos antes de reintentar.") from error
    except (URLError, TimeoutError, ValueError) as error:
        raise ContactError("GitHub no respondió. Consulta los datos antes de reintentar.") from error


def read_contact() -> dict:
    token = os.environ.get(TOKEN_NAME)
    if not token:
        data = json.loads(CONTACT_FILE.read_text(encoding="utf-8"))
        return {"contact": data, "can_publish": False}
    entry = github_file(token)
    data = json.loads(base64.b64decode(entry["content"]).decode("utf-8"))
    return {"contact": data, "can_publish": True, "sha": entry["sha"]}


def publish_contact(values: dict) -> dict:
    token = os.environ.get(TOKEN_NAME)
    if not token:
        raise ContactError("La publicación directa aún no está configurada en este servidor.")
    contact = validate_contact(values)
    sha = values.get("sha")
    if not isinstance(sha, str) or not re.fullmatch(r"[a-f0-9]{40}", sha):
        raise ContactError("Carga la configuración actual antes de publicar.")
    payload = json.dumps(contact, ensure_ascii=False, indent=2) + "\n"
    result = github_file(token, {
        "message": "Actualizar el contacto de la tienda pública",
        "branch": "main",
        "sha": sha,
        "content": base64.b64encode(payload.encode("utf-8")).decode("ascii"),
    })
    return {"contact": contact, "sha": result["content"]["sha"]}
