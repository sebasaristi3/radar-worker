"""Envía los negocios puntuados a la hoja de Google por medio del Apps Script.

Uso:
    RADAR_HOJA_URL=... RADAR_HOJA_TOKEN=... python3 -m radar.enviar_hoja SALIDA.json

Solo imprime conteos (nuevos y repetidos), nunca los datos.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

LOTE = 200


def enviar(url: str, token: str, columnas: list[str], filas: list[dict]) -> dict:
    total = {"nuevos": 0, "repetidos": 0}
    for i in range(0, len(filas), LOTE):
        lote = filas[i : i + LOTE]
        cuerpo = json.dumps(
            {"token": token, "columnas": columnas, "filas": lote}, ensure_ascii=False
        ).encode("utf-8")
        peticion = urllib.request.Request(
            url,
            data=cuerpo,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        # Apps Script responde con una redirección; urllib la sigue y lee el resultado.
        with urllib.request.urlopen(peticion, timeout=120) as respuesta:
            texto = respuesta.read().decode("utf-8")
        try:
            resultado = json.loads(texto)
        except json.JSONDecodeError:
            raise RuntimeError(
                "La hoja no devolvió JSON. Revisa que el Apps Script esté publicado "
                "como aplicación web con acceso para cualquier persona."
            ) from None
        if not resultado.get("ok"):
            raise RuntimeError(f"La hoja rechazó el envío: {resultado.get('error', 'sin detalle')}")
        total["nuevos"] += int(resultado.get("nuevos", 0))
        total["repetidos"] += int(resultado.get("repetidos", 0))
    return total


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("Uso: python3 -m radar.enviar_hoja SALIDA.json", file=sys.stderr)
        return 2
    url = os.environ.get("RADAR_HOJA_URL", "").strip()
    token = os.environ.get("RADAR_HOJA_TOKEN", "").strip()
    if not url or not token:
        print("Faltan los secretos RADAR_HOJA_URL o RADAR_HOJA_TOKEN.", file=sys.stderr)
        return 2
    with open(argv[0], encoding="utf-8") as f:
        datos = json.load(f)
    filas = datos.get("filas", [])
    if not filas:
        print(json.dumps({"nuevos": 0, "repetidos": 0, "nota": "no hubo negocios para enviar"}))
        return 0
    try:
        total = enviar(url, token, datos["columnas"], filas)
    except (urllib.error.URLError, RuntimeError) as error:
        # No se imprime la URL: es un secreto.
        print(f"No se pudo enviar a la hoja: {type(error).__name__}: {getattr(error, 'reason', error)}", file=sys.stderr)
        return 1
    print(json.dumps(total))
    return 0


if __name__ == "__main__":
    sys.exit(main())
