"""Convierte una fila del CSV de gosom en un negocio limpio, con puntaje.

No hace ninguna visita de red: gosom ya visitó el sitio del negocio cuando se pidió `-email`.
Aquí solo se limpia y se clasifica lo que gosom entrega, que a veces trae basura (correos
de la plantilla web, de la plataforma de reservas o de otros negocios).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timezone
from urllib.parse import urlparse

from radar.procesar import a_numero, normalizar_telefono, sin_tildes, tipo_web

from . import score

# --------------------------------------------------------------------------- correos

_CORREO = re.compile(r"^[a-z0-9._%+\-]{1,64}@([a-z0-9\-]+(?:\.[a-z0-9\-]+)+)$")
_SEPARADORES = re.compile(r"[,;\s]+")

# Correos que nunca son del negocio: plataformas, plantillas, proveedores de diseño.
DOMINIOS_BASURA = {
    "linktr.ee", "linkin.bio", "beacons.ai", "instagram.com", "facebook.com", "fb.com",
    "wixpress.com", "wix.com", "sentry.io", "sentry-next.wixpress.com", "squarespace.com",
    "godaddy.com", "wordpress.com", "wordpress.org", "shopify.com", "example.com",
    "domain.com", "yourdomain.com", "email.com", "latofonts.com", "mesa247.co",
    "google.com", "gstatic.com", "w3.org", "schema.org", "jotform.com",
}
_TLD_DE_ARCHIVO = {"png", "jpg", "jpeg", "gif", "svg", "webp", "css", "js", "ico"}
DOMINIOS_GRATIS = {
    "gmail.com", "googlemail.com", "hotmail.com", "hotmail.es", "outlook.com", "outlook.es",
    "yahoo.com", "yahoo.es", "yahoo.com.co", "icloud.com", "live.com", "msn.com", "proton.me",
    "protonmail.com",
}
_SEGUNDO_NIVEL = {"com", "co", "org", "net", "edu", "gov", "gob", "mil", "ac"}
MAX_CORREOS = 3


def _etiqueta(dominio: str) -> str:
    """Nombre del dominio sin TLD: 'www.clinicadentalhome.com.co' -> 'clinicadentalhome'."""
    partes = [p for p in dominio.lower().split(".") if p and p != "www"]
    if len(partes) > 1:
        partes.pop()  # TLD
    if len(partes) > 1 and partes[-1] in _SEGUNDO_NIVEL:
        partes.pop()  # com.co, org.co, etc.
    return partes[-1] if partes else ""


def _mismo_sitio(dominio_correo: str, dominio_web: str) -> bool:
    a, b = _etiqueta(dominio_correo), _etiqueta(dominio_web)
    if not a or not b:
        return False
    if a == b:
        return True
    corto, largo = sorted((a, b), key=len)
    return len(corto) >= 5 and largo.startswith(corto)


def limpiar_correos(crudo: str, website: str, website_kind: str) -> list[str]:
    """Deja solo correos que probablemente son del negocio (máximo MAX_CORREOS)."""
    candidatos: list[str] = []
    for pieza in _SEPARADORES.split((crudo or "").strip().lower()):
        pieza = pieza.strip(" <>()[]\"'.")
        if pieza.startswith("mailto:"):
            pieza = pieza[7:]
        m = _CORREO.match(pieza)
        if not m:
            continue
        dominio = m.group(1)
        if dominio.rsplit(".", 1)[-1] in _TLD_DE_ARCHIVO:
            continue
        if dominio in DOMINIOS_BASURA or any(dominio.endswith("." + d) for d in DOMINIOS_BASURA):
            continue
        if pieza not in candidatos:
            candidatos.append(pieza)
    if not candidatos:
        return []

    host = (urlparse(website if "://" in website else "http://" + website).hostname or "") if website else ""
    if website_kind == "own" and host:
        propios = [c for c in candidatos if _mismo_sitio(c.split("@", 1)[1], host)]
        if propios:
            return propios[:MAX_CORREOS]
    # Sin correo del dominio propio: solo se aceptan correos gratuitos y si no es un montón
    # (un montón de correos distintos casi siempre son de otros negocios de la misma plataforma).
    if len(candidatos) > MAX_CORREOS:
        return []
    gratis = [c for c in candidatos if c.split("@", 1)[1] in DOMINIOS_GRATIS]
    return gratis[:MAX_CORREOS]


# --------------------------------------------------------------------------- WhatsApp y redes

_ENLACE = re.compile(r"https?://[^\s\"'<>\\]+", re.I)
_WHATSAPP = re.compile(r"(?:wa\.me|api\.whatsapp\.com|web\.whatsapp\.com|wa\.link|chat\.whatsapp\.com)/", re.I)
_REDES = {
    "instagram": re.compile(r"instagram\.com/", re.I),
    "facebook": re.compile(r"(?:facebook\.com|fb\.me)/", re.I),
    "tiktok": re.compile(r"tiktok\.com/", re.I),
    "youtube": re.compile(r"youtube\.com/", re.I),
    "x": re.compile(r"(?:twitter|x)\.com/", re.I),
}
_CAMPOS_CON_ENLACES = ("website", "order_online", "menu", "reservations", "descriptions")


def _enlaces(fila: dict) -> list[str]:
    encontrados: list[str] = []
    for campo in _CAMPOS_CON_ENLACES:
        for e in _ENLACE.findall(fila.get(campo) or ""):
            e = e.rstrip(".,;)")
            if e not in encontrados:
                encontrados.append(e)
    return encontrados


def buscar_whatsapp(enlaces: list[str]) -> str | None:
    for e in enlaces:
        if _WHATSAPP.search(e):
            return e[:300]
    return None


def buscar_redes(enlaces: list[str]) -> dict[str, str]:
    redes: dict[str, str] = {}
    for e in enlaces:
        for nombre, patron in _REDES.items():
            if nombre not in redes and patron.search(e):
                redes[nombre] = e[:300]
    return redes


# --------------------------------------------------------------------------- teléfono

CODIGOS_PAIS = {"CO": "57"}  # Solo Colombia por ahora: sabemos cuándo un número es celular.


def telefono(crudo: str, pais_iso: str | None) -> tuple[str | None, str | None, bool | None]:
    """Devuelve (telefono_original, e164, es_celular). es_celular None si no se puede saber."""
    original = (crudo or "").strip()
    if not original:
        return None, None, None
    if pais_iso in CODIGOS_PAIS:
        nacional, tipo = normalizar_telefono(original)
        if tipo in ("celular", "fijo") and len(nacional) == 10:
            return original, "+" + CODIGOS_PAIS[pais_iso] + nacional, tipo == "celular"
        return original, None, (False if tipo else None)
    if original.startswith("+"):
        digitos = re.sub(r"\D", "", original)
        if 8 <= len(digitos) <= 15:
            return original, "+" + digitos, None
    return original, None, None


# --------------------------------------------------------------------------- negocio

def _json(valor: str):
    try:
        return json.loads(valor) if valor else None
    except (json.JSONDecodeError, ValueError):
        return None


def _numero_finito(valor, tipo):
    n = a_numero(valor, float, None)
    if n is None or not math.isfinite(n):
        return None
    return tipo(n)


def _coordenada(valor, limite: float) -> float | None:
    n = _numero_finito(valor, float)
    return n if n is not None and abs(n) <= limite else None


def _ciudad(valor) -> str | None:
    """gosom a veces entrega 'Medellín, Laureles, Medellín': la ciudad es el primer tramo."""
    primero = str(valor or "").split(",")[0].strip()
    return primero[:100] or None


def id_externo(fila: dict) -> str | None:
    if (fila.get("place_id") or "").strip():
        return fila["place_id"].strip()
    if (fila.get("cid") or "").strip():
        return "cid:" + fila["cid"].strip()
    if (fila.get("link") or "").strip():
        return "link:" + hashlib.sha1(fila["link"].strip().encode()).hexdigest()[:20]
    return None


def estado_negocio(fila: dict) -> str | None:
    texto = sin_tildes(fila.get("status") or "")
    if "permanently closed" in texto or "cerrado permanentemente" in texto or "closed_permanently" in texto:
        return "CLOSED_PERMANENTLY"
    if "temporarily closed" in texto or "cerrado temporalmente" in texto or "closed_temporarily" in texto:
        return "CLOSED_TEMPORARILY"
    return None


def clasificar_web(url: str) -> str:
    return {"sin_web": "none", "red_social": "social", "propia": "own"}[tipo_web(url)]


def procesar_fila(
    fila: dict,
    *,
    busqueda: dict,
    emails_pedidos: bool,
    previo: dict | None = None,
    ahora: datetime | None = None,
) -> dict | None:
    """Devuelve el registro para `businesses`, o None si la fila no sirve.

    `previo` es el negocio ya guardado (si existe): evita perder correos que una búsqueda
    anterior sí pidió cuando esta no los pidió.
    """
    ahora = ahora or datetime.now(timezone.utc)
    externo = id_externo(fila)
    nombre = (fila.get("title") or "").strip()
    if not externo or not nombre:
        return None

    direccion = _json(fila.get("complete_address") or "") or {}
    pais_iso = (direccion.get("country") or "").strip().upper() or None

    web = (fila.get("website") or "").strip()[:500]
    kind = clasificar_web(web)
    enlaces = _enlaces(fila)
    whatsapp = buscar_whatsapp(enlaces)
    redes = buscar_redes(enlaces)

    tel, e164, celular = telefono(fila.get("phone", ""), pais_iso)

    if emails_pedidos:
        correos = limpiar_correos(fila.get("emails", ""), web, kind)
        conocidos = True
        enriquecido = ahora.isoformat()
    else:
        correos = list((previo or {}).get("emails") or [])
        enriquecido = (previo or {}).get("enriched_at")
        conocidos = bool(enriquecido)

    rating = _numero_finito(fila.get("review_rating"), float)
    rating = rating if rating and 0 < rating <= 5 else None
    resenas = max(0, _numero_finito(fila.get("review_count"), int) or 0)

    puntos, razones = score.calcular(
        website_kind=kind,
        tiene_whatsapp=bool(whatsapp),
        rating=rating,
        review_count=resenas,
        is_mobile=celular,
        emails=correos,
        emails_conocidos=conocidos,
    )

    lat = _coordenada(fila.get("latitude"), 90)
    lng = _coordenada(fila.get("longitude"), 180)

    return {
        "external_id": externo,
        "place_id": (fila.get("place_id") or "").strip() or None,
        "cid": (fila.get("cid") or "").strip() or None,
        "name": nombre[:300],
        "category": (fila.get("category") or "").strip()[:200] or None,
        "address": (fila.get("address") or "").strip()[:400] or None,
        "city": _ciudad(direccion.get("city")) or (busqueda.get("city") or "").strip() or None,
        "region": (direccion.get("state") or busqueda.get("region") or "").strip() or None,
        "country": pais_iso or (busqueda.get("country") or "").strip() or None,
        "latitude": lat,
        "longitude": lng,
        "google_maps_url": (fila.get("link") or "").strip()[:1000] or None,
        "phone": tel,
        "phone_e164": e164,
        "is_mobile": celular,
        "website": web or None,
        "website_kind": kind,
        "emails": correos,
        "whatsapp_url": whatsapp,
        "social": redes,
        "rating": rating,
        "review_count": resenas,
        "business_status": estado_negocio(fila),
        "score": puntos,
        "score_reasons": razones,
        "score_version": score.SCORE_VERSION,
        "enriched_at": enriquecido,
        "last_seen_at": ahora.isoformat(),
    }
