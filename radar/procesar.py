"""Lee el CSV de gosom, limpia los datos y puntúa cada negocio por servicio.

Uso:
    python3 -m radar.procesar ENTRADA.csv SALIDA.json --busqueda "texto" [--minimo 40]

Solo imprime conteos. Nunca imprime nombres, teléfonos ni correos, porque los
registros de GitHub Actions de un repositorio público los puede ver cualquiera.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import unicodedata
from datetime import datetime, timezone
from urllib.parse import urlparse

csv.field_size_limit(sys.maxsize)

# ---------------------------------------------------------------------------
# Utilidades de texto
# ---------------------------------------------------------------------------


def sin_tildes(texto: str) -> str:
    """Minúsculas y sin tildes, para comparar palabras sin importar la escritura."""
    texto = unicodedata.normalize("NFKD", texto or "")
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return texto.lower()


def contiene(texto: str, palabras: tuple[str, ...]) -> bool:
    t = sin_tildes(texto)
    return any(p in t for p in palabras)


def tiene_contenido(valor: str) -> bool:
    """True si el campo trae algo útil. gosom guarda listas y objetos como JSON,
    así que un campo "vacío" puede llegar como null, [], {} o {"link":""}."""
    valor = (valor or "").strip()
    if not valor:
        return False
    try:
        datos = json.loads(valor)
    except (json.JSONDecodeError, ValueError):
        return True

    def recorrer(x) -> bool:
        if isinstance(x, str):
            return bool(x.strip())
        if isinstance(x, dict):
            return any(recorrer(v) for v in x.values())
        if isinstance(x, list):
            return any(recorrer(v) for v in x)
        return bool(x)

    return recorrer(datos)


def a_numero(valor: str, tipo=float, defecto=0):
    try:
        return tipo(float(str(valor).replace(",", ".")))
    except (TypeError, ValueError):
        return defecto


# ---------------------------------------------------------------------------
# Teléfono (Colombia)
# ---------------------------------------------------------------------------


def normalizar_telefono(telefono: str) -> tuple[str, str]:
    """Devuelve (numero_nacional, tipo) con tipo 'celular', 'fijo', 'otro' o ''.

    Desde 2022 los fijos tienen 10 dígitos y empiezan por 60; los celulares
    tienen 10 dígitos y empiezan por 3. Se quita el indicativo +57.
    """
    digitos = re.sub(r"\D", "", telefono or "")
    if not digitos:
        return "", ""
    if digitos.startswith("57") and len(digitos) == 12:
        digitos = digitos[2:]
    if len(digitos) == 10 and digitos.startswith("3"):
        return digitos, "celular"
    if len(digitos) == 10 and digitos.startswith("60"):
        return digitos, "fijo"
    if len(digitos) == 7:
        return digitos, "fijo"
    return digitos, "otro"


# ---------------------------------------------------------------------------
# Sitio web
# ---------------------------------------------------------------------------

DOMINIOS_RED_SOCIAL = (
    "facebook.com",
    "fb.me",
    "instagram.com",
    "tiktok.com",
    "linktr.ee",
    "linkin.bio",
    "beacons.ai",
    "wa.me",
    "whatsapp.com",
    "wa.link",
    "twitter.com",
    "x.com",
    "youtube.com",
    "business.site",
)


def tipo_web(url: str) -> str:
    """'sin_web', 'red_social' (o link de WhatsApp/link-in-bio) o 'propia'."""
    url = (url or "").strip()
    if not url:
        return "sin_web"
    if "://" not in url:
        url = "http://" + url
    host = (urlparse(url).hostname or "").lower()
    if not host:
        return "sin_web"
    for dominio in DOMINIOS_RED_SOCIAL:
        if host == dominio or host.endswith("." + dominio):
            return "red_social"
    return "propia"


def web_es_whatsapp(url: str) -> bool:
    return contiene(url, ("wa.me", "whatsapp.com", "wa.link"))


# ---------------------------------------------------------------------------
# Señales del negocio
# ---------------------------------------------------------------------------

PALABRAS_DOMICILIO = ("domicilio", "delivery", "entrega a domicilio", "entregas")
PALABRAS_NO_CONTESTAN = (
    "no contestan",
    "no contesta",
    "no responden",
    "no responde",
    "nadie contesta",
    "nadie responde",
    "no atienden el telefono",
    "no atienden el whatsapp",
    "dificil comunicarse",
    "imposible comunicarse",
    "nunca contestan",
    "no dan respuesta",
)
PALABRAS_PAGO_TRANSFERENCIA = ("transferencia", "nequi", "comprobante", "bre-b", "daviplata")

CATEGORIAS_TRANSFEOK = (
    "restaurante",
    "comida rapida",
    "comidas rapidas",
    "pizzer",
    "hamburgues",
    "asadero",
    "pollo",
    "panader",
    "pasteler",
    "licorer",
    "licores",
    "drogueria",
    "farmacia",
    "fruter",
    "mascota",
    "pet shop",
    "veterinaria",
    "floristeria",
    "flores",
    "supermercado",
    "minimercado",
    "tienda",
    "cafeteria",
    "heladeria",
    "carniceria",
    "fruver",
    "sushi",
    "arepa",
)
CATEGORIAS_COTIZADOR = (
    "malla",
    "vidrier",
    "vidrio",
    "persiana",
    "cortina",
    "aire acondicionado",
    "refrigeracion",
    "fumigac",
    "control de plagas",
    "impermeabiliz",
    "carpinter",
    "ebanister",
    "cerrajer",
    "pisos",
    "drywall",
    "techo",
    "toldo",
    "pintor",
    "remodelac",
    "contratista",
    "electricista",
    "plomer",
    "mantenimiento",
    "instalac",
)
CATEGORIAS_CHATBOT = (
    "odontolog",
    "dental",
    "dentista",
    "estetica",
    "spa",
    "peluquer",
    "barber",
    "salon de belleza",
    "uñas",
    "unas",
    "veterinari",
    "gimnasio",
    "clinica",
    "consultorio",
    "centro medico",
    "fisioterap",
    "inmobiliaria",
    "academia",
    "escuela de",
    "laboratorio",
    "optica",
)


def tiene_domicilio(fila: dict) -> bool:
    texto = " ".join(
        fila.get(c, "") for c in ("about", "title", "descriptions", "category")
    )
    return contiene(texto, PALABRAS_DOMICILIO)


def texto_resenas(fila: dict) -> str:
    return " ".join(fila.get(c, "") for c in ("user_reviews", "user_reviews_extended"))


def esta_cerrado(fila: dict) -> bool:
    estado = sin_tildes(fila.get("status", ""))
    return "closed" in estado or "cerrado permanentemente" in estado or "cerrado temporalmente" in estado


# ---------------------------------------------------------------------------
# Puntajes por servicio (0 a 100, con razones en palabras)
# ---------------------------------------------------------------------------


def _total(partes: list[tuple[int, str]]) -> tuple[int, str]:
    puntos = min(100, sum(p for p, _ in partes))
    razones = "; ".join(r for _, r in partes)
    return puntos, razones


def puntaje_transfeok(n: dict) -> tuple[int, str]:
    partes = []
    if contiene(n["categoria"] + " " + n["nombre"], CATEGORIAS_TRANSFEOK):
        partes.append((30, "vende productos con entrega"))
    if n["domicilio"]:
        partes.append((25, "hace domicilios"))
    if n["pedidos_online"] or n["menu"]:
        partes.append((10, "tiene menú o pedidos en línea"))
    if n["tipo_telefono"] == "celular":
        partes.append((15, "celular visible"))
    if n["resenas"] >= 50:
        partes.append((15, "mucho movimiento (50+ reseñas)"))
    elif n["resenas"] >= 20:
        partes.append((8, "movimiento medio (20+ reseñas)"))
    if contiene(n["_texto_resenas"], PALABRAS_PAGO_TRANSFERENCIA):
        partes.append((5, "reseñas hablan de transferencias"))
    return _total(partes)


def puntaje_cotizador(n: dict) -> tuple[int, str]:
    partes = []
    if contiene(n["categoria"] + " " + n["nombre"], CATEGORIAS_COTIZADOR):
        partes.append((35, "trabaja con personal en campo"))
    if n["tipo_telefono"] == "celular":
        partes.append((20, "celular visible"))
    if n["tipo_web"] == "sin_web":
        partes.append((20, "no tiene web"))
    elif n["tipo_web"] == "red_social":
        partes.append((15, "solo red social"))
    if 10 <= n["resenas"] <= 150:
        partes.append((15, "negocio pequeño activo (10 a 150 reseñas)"))
    if n["calificacion"] >= 4.3:
        partes.append((10, "buena calificación"))
    return _total(partes)


def puntaje_landing(n: dict) -> tuple[int, str]:
    partes = []
    if n["tipo_web"] == "sin_web":
        partes.append((35, "no tiene web"))
    elif n["tipo_web"] == "red_social":
        partes.append((30, "solo red social o link de WhatsApp"))
    if n["calificacion"] >= 4.3:
        partes.append((20, "buena calificación (4,3+)"))
    if n["resenas"] >= 20:
        partes.append((20, "reputación construida (20+ reseñas)"))
    if n["tipo_telefono"] == "celular":
        partes.append((10, "celular visible"))
    if n["tipo_web"] != "propia" and n["emails"]:
        partes.append((10, "tiene correo"))
    # Sin web y sin reputación, la landing no es prioridad.
    if n["tipo_web"] == "propia":
        return 0, "ya tiene web propia"
    return _total(partes)


def puntaje_chatbot(n: dict) -> tuple[int, str]:
    partes = []
    if contiene(n["categoria"] + " " + n["nombre"], CATEGORIAS_CHATBOT):
        partes.append((30, "agenda citas o atiende muchas consultas"))
    if contiene(n["_texto_resenas"], PALABRAS_NO_CONTESTAN):
        partes.append((35, "reseñas dicen que no contestan"))
    if n["resenas"] >= 50:
        partes.append((15, "mucho movimiento (50+ reseñas)"))
    if n["tipo_telefono"] == "celular" or n["web_whatsapp"]:
        partes.append((10, "atiende por celular o WhatsApp"))
    if n["calificacion"] and n["calificacion"] < 4.3:
        partes.append((10, "calificación mejorable"))
    return _total(partes)


SERVICIOS = {
    "TransfeOK": puntaje_transfeok,
    "Cotizador": puntaje_cotizador,
    "Landing": puntaje_landing,
    "Chatbot": puntaje_chatbot,
}


# ---------------------------------------------------------------------------
# Proceso principal
# ---------------------------------------------------------------------------

COLUMNAS_SALIDA = [
    "clave",
    "servicio_sugerido",
    "puntaje",
    "razones",
    "nombre",
    "categoria",
    "telefono",
    "tipo_telefono",
    "whatsapp",
    "web",
    "tipo_web",
    "calificacion",
    "resenas",
    "direccion",
    "maps",
    "emails",
    "puntaje_transfeok",
    "puntaje_cotizador",
    "puntaje_landing",
    "puntaje_chatbot",
    "busqueda",
    "fecha",
    "estado",
    "fecha_contacto",
    "notas",
]


def limpiar(fila: dict) -> dict:
    telefono, tipo_tel = normalizar_telefono(fila.get("phone", ""))
    web = (fila.get("website") or "").strip()
    return {
        "clave": fila.get("place_id") or fila.get("cid") or fila.get("link") or "",
        "nombre": (fila.get("title") or "").strip(),
        "categoria": (fila.get("category") or "").strip(),
        "telefono": telefono,
        "tipo_telefono": tipo_tel,
        "whatsapp": f"https://wa.me/57{telefono}" if tipo_tel == "celular" else "",
        "web": web,
        "tipo_web": tipo_web(web),
        "web_whatsapp": web_es_whatsapp(web),
        "calificacion": a_numero(fila.get("review_rating"), float, 0.0),
        "resenas": a_numero(fila.get("review_count"), int, 0),
        "direccion": (fila.get("address") or "").strip(),
        "maps": (fila.get("link") or "").strip(),
        "emails": (fila.get("emails") or "").strip() if tiene_contenido(fila.get("emails")) else "",
        "domicilio": tiene_domicilio(fila),
        "pedidos_online": tiene_contenido(fila.get("order_online")),
        "menu": tiene_contenido(fila.get("menu")),
        "_texto_resenas": texto_resenas(fila),
        "_cerrado": esta_cerrado(fila),
    }


def procesar(filas: list[dict], busqueda: str, minimo: int) -> tuple[list[dict], dict]:
    fecha = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    vistos: set[str] = set()
    salida: list[dict] = []
    conteo = {"leidos": 0, "repetidos": 0, "cerrados": 0, "bajo_minimo": 0, "sin_contacto": 0}

    for fila in filas:
        conteo["leidos"] += 1
        n = limpiar(fila)
        if not n["clave"] or n["clave"] in vistos:
            conteo["repetidos"] += 1
            continue
        vistos.add(n["clave"])
        if n["_cerrado"]:
            conteo["cerrados"] += 1
            continue
        if not n["telefono"] and not n["emails"]:
            conteo["sin_contacto"] += 1
            continue

        mejores = []
        for servicio, funcion in SERVICIOS.items():
            puntos, razones = funcion(n)
            n[f"puntaje_{servicio.lower()}"] = puntos
            mejores.append((puntos, servicio, razones))
        puntos, servicio, razones = max(mejores, key=lambda x: x[0])
        if puntos < minimo:
            conteo["bajo_minimo"] += 1
            continue

        n.update(
            servicio_sugerido=servicio,
            puntaje=puntos,
            razones=razones,
            busqueda=busqueda,
            fecha=fecha,
            estado="por contactar",
            fecha_contacto="",
            notas="",
        )
        salida.append({c: n.get(c, "") for c in COLUMNAS_SALIDA})

    salida.sort(key=lambda r: r["puntaje"], reverse=True)
    conteo["para_la_hoja"] = len(salida)
    conteo["por_servicio"] = {
        s: sum(1 for r in salida if r["servicio_sugerido"] == s) for s in SERVICIOS
    }
    return salida, conteo


def leer_csv(ruta: str) -> list[dict]:
    with open(ruta, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("entrada")
    parser.add_argument("salida")
    parser.add_argument("--busqueda", default="")
    parser.add_argument("--minimo", type=int, default=40)
    args = parser.parse_args(argv)

    filas = leer_csv(args.entrada)
    salida, conteo = procesar(filas, args.busqueda, args.minimo)
    with open(args.salida, "w", encoding="utf-8") as f:
        json.dump({"columnas": COLUMNAS_SALIDA, "filas": salida}, f, ensure_ascii=False)

    # Solo conteos: nada de datos de negocios en el registro público.
    print(json.dumps(conteo, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
