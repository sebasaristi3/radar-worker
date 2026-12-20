"""Lanza gosom como proceso y lee el CSV que deja."""

from __future__ import annotations

import csv
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass

csv.field_size_limit(sys.maxsize)

MAX_CONSULTA = 200


class GosomError(RuntimeError):
    """gosom falló. El mensaje es seguro de guardar: nunca lleva datos de negocios."""


@dataclass
class Resultado:
    filas: list[dict]
    parcial: bool = False  # True si se cortó por tiempo y solo hay lo que alcanzó a salir


def armar_consulta(query: str, location_text: str) -> str:
    """'odontólogos' + 'Laureles, Medellín, Colombia' -> 'odontólogos en Laureles Medellín Colombia'.

    Sin comas ni saltos de línea: gosom lee una consulta por línea.
    """
    ubicacion = re.sub(r"[\s,;]+", " ", location_text or "").strip()
    consulta = re.sub(r"\s+", " ", f"{(query or '').strip()} en {ubicacion}".strip())
    return consulta.replace(",", " ")[:MAX_CONSULTA].strip()


def armar_comando(
    gosom_bin: str,
    entrada: str,
    salida: str,
    *,
    depth: int,
    lang: str,
    emails: bool,
    concurrencia: int,
    inactividad: str,
) -> list[str]:
    cmd = [
        gosom_bin,
        "-input", entrada,
        "-results", salida,
        "-depth", str(max(1, int(depth))),
        "-lang", (lang or "es").strip()[:8],
        "-c", str(max(1, int(concurrencia))),
        "-exit-on-inactivity", inactividad,
    ]
    if emails:
        cmd.append("-email")
    return cmd


def leer_csv(ruta: str) -> list[dict]:
    if not os.path.exists(ruta) or os.path.getsize(ruta) == 0:
        return []
    with open(ruta, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def ejecutar(
    busqueda: dict,
    *,
    gosom_bin: str,
    carpeta_base: str,
    concurrencia: int,
    inactividad: str,
    timeout_s: int,
    proceso_hook=None,
) -> Resultado:
    """Corre gosom para una búsqueda. Borra siempre sus archivos temporales.

    `proceso_hook(proc)` se llama con el proceso recién lanzado, para que el bucle principal
    pueda detenerlo si el servicio recibe la orden de apagarse.
    """
    os.makedirs(carpeta_base, exist_ok=True)
    trabajo = tempfile.mkdtemp(prefix="busqueda-", dir=carpeta_base)
    try:
        entrada = os.path.join(trabajo, "consultas.txt")
        salida = os.path.join(trabajo, "resultados.csv")
        registro = os.path.join(trabajo, "gosom.log")
        with open(entrada, "w", encoding="utf-8") as f:
            f.write(armar_consulta(busqueda["query"], busqueda["location_text"]) + "\n")

        cmd = armar_comando(
            gosom_bin, entrada, salida,
            depth=busqueda.get("depth") or 1,
            lang=busqueda.get("lang") or "es",
            emails=bool(busqueda.get("extract_email")),
            concurrencia=concurrencia,
            inactividad=inactividad,
        )
        entorno = dict(os.environ, DISABLE_TELEMETRY="1")
        parcial = False
        with open(registro, "wb") as log:
            try:
                proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, env=entorno)
            except FileNotFoundError as e:
                raise GosomError(f"No se encontró gosom en '{gosom_bin}'.") from e
            if proceso_hook:
                proceso_hook(proc)
            try:
                codigo = proc.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                codigo = None
                parcial = True

        filas = leer_csv(salida)
        if codigo not in (0, None) and not filas:
            raise GosomError(f"gosom terminó con código {codigo} y sin resultados. {_ultimo_error(registro)}")
        if codigo is None and not filas:
            raise GosomError(f"gosom no terminó en {timeout_s // 60} minutos y no dejó resultados.")
        if not filas:
            raise GosomError("No llegaron negocios: puede que no haya para esa búsqueda o que Google la haya bloqueado. Prueba de nuevo o cambia la zona.")
        return Resultado(filas=filas, parcial=parcial)
    finally:
        shutil.rmtree(trabajo, ignore_errors=True)


def _ultimo_error(ruta_log: str) -> str:
    """Última línea que parezca error, sin comillas ni URLs: el log puede traer nombres de negocios."""
    try:
        with open(ruta_log, encoding="utf-8", errors="replace") as f:
            lineas = f.readlines()[-200:]
    except OSError:
        return ""
    for linea in reversed(lineas):
        if re.search(r"error|panic|fatal", linea, re.I) and not re.search(r"https?://|title|phone", linea, re.I):
            return re.sub(r"\s+", " ", linea.strip())[:200]
    return ""
