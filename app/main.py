"""Bucle del worker: toma búsquedas en cola, las ejecuta con gosom y guarda los resultados.

Sin servidor web ni puertos: solo habla con Supabase y con gosom. Los registros (logs) nunca
llevan nombres, teléfonos ni correos de negocios, solo identificadores y conteos.
"""

from __future__ import annotations

import re
import signal
import sys
import threading
import time
import unicodedata
from datetime import datetime, timedelta, timezone

from . import gosom
from .config import Config, ConfigError, cargar
from .db import Db, DbError
from .enrich import id_externo, procesar_fila

MAX_ERROR = 300
CADA_CUANTO_REVISAR_ATASCADAS_S = 600


def registrar(mensaje: str) -> None:
    print(f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S} {mensaje}", flush=True)


def normalizar(texto: str) -> str:
    """Para comparar consultas: minúsculas, sin tildes ni signos, espacios simples."""
    t = unicodedata.normalize("NFKD", texto or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def sirve_de_cache(nueva: dict, previa: dict) -> bool:
    """¿Los resultados de `previa` valen para `nueva`?

    Misma consulta y lugar (sin importar tildes ni mayúsculas), igual o más profundidad, con
    correos si la nueva los pide, y sin que el tope de resultados de la previa le haya
    recortado lo que la nueva quiere ver.
    """
    if normalizar(previa["query"]) != normalizar(nueva["query"]):
        return False
    if normalizar(previa["location_text"]) != normalizar(nueva["location_text"]):
        return False
    if (previa["depth"] or 0) < (nueva["depth"] or 0):
        return False
    if nueva["extract_email"] and not previa["extract_email"]:
        return False
    recortada = previa["total_found"] >= previa["max_results"]
    return not recortada or previa["max_results"] >= nueva["max_results"]


class Servicio:
    def __init__(self, cfg: Config, db: Db, *, ejecutar_gosom=gosom.ejecutar, log=registrar):
        self.cfg = cfg
        self.db = db
        self._ejecutar_gosom = ejecutar_gosom
        self.log = log
        self.detener = threading.Event()
        self._proc = None
        self._ultima_revision = 0.0

    # ------------------------------------------------------------------ apagado

    def pedir_apagado(self, *_args) -> None:
        self.log("Orden de apagado recibida; termino lo que pueda y devuelvo la búsqueda a la cola.")
        self.detener.set()
        proc = self._proc
        if proc is not None and proc.poll() is None:
            proc.terminate()

    def _guardar_proceso(self, proc) -> None:
        self._proc = proc
        if self.detener.is_set():
            proc.terminate()

    # ------------------------------------------------------------------ una búsqueda

    def procesar(self, b: dict) -> None:
        sid, corto = b["id"], b["id"][:8]
        self.log(f"[{corto}] tomada (profundidad {b['depth']}, correos {'sí' if b['extract_email'] else 'no'}).")
        try:
            total, nota = self._ejecutar(b)
        except gosom.GosomError as e:
            if self.detener.is_set():
                return self._devolver(b)
            self._cerrar(sid, "failed", error=str(e))
            return
        except Exception as e:  # noqa: BLE001 - cualquier fallo debe dejar la búsqueda en failed
            if self.detener.is_set():
                return self._devolver(b)
            self.log(f"[{corto}] error inesperado: {type(e).__name__}")
            self._cerrar(sid, "failed", error="Error interno al procesar la búsqueda. Inténtalo de nuevo.")
            return
        if self.detener.is_set():
            return self._devolver(b)
        self._cerrar(sid, "completed", total=total, error=nota)

    def _devolver(self, b: dict) -> None:
        self.db.devolver_a_cola(b["id"])
        self.log(f"[{b['id'][:8]}] devuelta a la cola por apagado.")

    def _cerrar(self, sid: str, estado: str, *, total: int = 0, error: str | None = None) -> None:
        if error:
            error = error[:MAX_ERROR]
        if self.db.terminar(sid, estado, total=total, error=error):
            self.log(f"[{sid[:8]}] {estado}, {total} negocios.")
        else:
            self.log(f"[{sid[:8]}] ya no estaba en running (¿cancelada?); no se cambia.")

    def _ejecutar(self, b: dict) -> tuple[int, str | None]:
        corto = b["id"][:8]
        copiados = self._intentar_cache(b)
        if copiados:
            self.log(f"[{corto}] resultado copiado de una búsqueda reciente ({copiados}); sin abrir navegador.")
            return copiados, None

        res = self._ejecutar_gosom(
            b,
            gosom_bin=self.cfg.gosom_bin,
            carpeta_base=self.cfg.workdir,
            concurrencia=self.cfg.gosom_concurrency,
            inactividad=self.cfg.gosom_inactivity,
            timeout_s=self.cfg.search_timeout_min * 60,
            proceso_hook=self._guardar_proceso,
        )
        self.log(f"[{corto}] gosom entregó {len(res.filas)} filas{' (parcial)' if res.parcial else ''}.")
        if self.detener.is_set() or self.db.cancelada(b["id"]):
            return 0, None

        vistos: set[str] = set()
        filas: list[dict] = []
        for fila in res.filas:
            ide = id_externo(fila)
            if ide and ide not in vistos:
                vistos.add(ide)
                filas.append(fila)
            if len(filas) >= b["max_results"]:
                break

        # Si esta búsqueda no pidió correos, se conservan los que otra búsqueda ya había encontrado.
        previos = {} if b["extract_email"] else self.db.negocios_previos([id_externo(f) for f in filas])
        negocios: list[dict] = []
        for fila in filas:
            n = procesar_fila(
                fila, busqueda=b, emails_pedidos=bool(b["extract_email"]),
                previo=previos.get(id_externo(fila)),
            )
            if n is None or n["business_status"] == "CLOSED_PERMANENTLY":
                continue
            negocios.append(n)
        if not negocios:
            raise gosom.GosomError("Los negocios encontrados no tenían datos utilizables.")

        ids = self.db.guardar_negocios(negocios)
        pares = [(ids[n["external_id"]], i + 1) for i, n in enumerate(negocios) if n["external_id"] in ids]
        if len(pares) != len(negocios):
            raise DbError("La base no devolvió el id de todos los negocios guardados.")
        self.db.guardar_resultados(b["id"], b["user_id"], pares)
        nota = "Resultados parciales: la búsqueda se cortó por tiempo." if res.parcial else None
        return len(pares), nota

    def _intentar_cache(self, b: dict) -> int:
        if self.cfg.cache_days <= 0:
            return 0
        desde = (datetime.now(timezone.utc) - timedelta(days=self.cfg.cache_days)).isoformat()
        for c in self.db.candidatas_cache(b["lang"], desde, b["id"]):
            if sirve_de_cache(b, c):
                return self.db.copiar_resultados(c["id"], b["id"], b["user_id"], b["max_results"])
        return 0

    # ------------------------------------------------------------------ bucle

    def revisar_atascadas(self, ahora: float) -> None:
        if ahora - self._ultima_revision < CADA_CUANTO_REVISAR_ATASCADAS_S:
            return
        self._ultima_revision = ahora
        antes = (datetime.now(timezone.utc) - timedelta(minutes=self.cfg.stale_running_min)).isoformat()
        n = self.db.marcar_atascadas(antes, "La búsqueda se interrumpió en el servidor. Vuelve a lanzarla.")
        if n:
            self.log(f"{n} búsqueda(s) atascadas marcadas como failed.")

    def paso(self) -> bool:
        """Una vuelta: devuelve True si procesó una búsqueda."""
        b = self.db.tomar_busqueda()
        if not b:
            return False
        self.procesar(b)
        return True

    def correr(self, reloj=time.monotonic) -> None:
        self.log("Worker iniciado. Esperando búsquedas.")
        while not self.detener.is_set():
            try:
                self.revisar_atascadas(reloj())
                if self.paso():
                    continue
                espera = self.cfg.poll_seconds
            except DbError as e:
                self.log(f"Supabase no respondió bien: {e}")
                espera = 30
            self.detener.wait(espera)
        self.log("Worker detenido.")


def main() -> int:
    try:
        cfg = cargar()
    except ConfigError as e:
        print(f"Configuración incompleta: {e}", file=sys.stderr, flush=True)
        return 1
    servicio = Servicio(cfg, Db(cfg.supabase_url, cfg.service_key))
    signal.signal(signal.SIGTERM, servicio.pedir_apagado)
    signal.signal(signal.SIGINT, servicio.pedir_apagado)
    servicio.correr()
    return 0


if __name__ == "__main__":
    sys.exit(main())
