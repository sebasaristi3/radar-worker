"""Cliente mínimo de Supabase (PostgREST) con la clave service_role. Solo biblioteca estándar."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

LOTE_ESCRITURA = 200
LOTE_IDS = 100
PAGINA = 1000
REINTENTOS = (1, 3, 7)  # segundos de espera entre intentos


class DbError(RuntimeError):
    """Error de la base. El mensaje no incluye datos de negocios."""

    def __init__(self, mensaje: str, status: int | None = None):
        super().__init__(mensaje)
        self.status = status


def _comillas(valor: str) -> str:
    """Valor para un filtro in.(...) de PostgREST: entre comillas y con escapes."""
    return '"' + valor.replace("\\", "\\\\").replace('"', '\\"') + '"'


class Db:
    def __init__(self, url: str, service_key: str, *, timeout: int = 30, dormir=time.sleep):
        self.base = url.rstrip("/") + "/rest/v1"
        self.timeout = timeout
        self._dormir = dormir
        self._cabeceras = {"apikey": service_key, "Content-Type": "application/json"}
        # Las claves nuevas (sb_secret_...) no son JWT: solo van en `apikey`.
        if service_key.startswith("eyJ"):
            self._cabeceras["Authorization"] = "Bearer " + service_key

    # ------------------------------------------------------------------ HTTP

    def request(
        self,
        metodo: str,
        ruta: str,
        *,
        params: dict[str, str] | None = None,
        cuerpo: Any = None,
        prefer: str | None = None,
    ) -> Any:
        url = self.base + ruta
        if params:
            url += "?" + urllib.parse.urlencode(params, safe="(),.:*\"")
        datos = None if cuerpo is None else json.dumps(cuerpo, ensure_ascii=False, allow_nan=False).encode()
        cabeceras = dict(self._cabeceras)
        if prefer:
            cabeceras["Prefer"] = prefer

        ultimo: DbError | None = None
        for espera in (*REINTENTOS, None):
            try:
                req = urllib.request.Request(url, data=datos, headers=cabeceras, method=metodo)
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    texto = r.read().decode("utf-8")
                return json.loads(texto) if texto.strip() else None
            except urllib.error.HTTPError as e:
                detalle = _mensaje_error(e)
                ultimo = DbError(f"Supabase respondió {e.code} en {metodo} {ruta}: {detalle}", e.code)
                if e.code not in (408, 425, 429, 500, 502, 503, 504):
                    raise ultimo from None
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
                ultimo = DbError(f"No se pudo hablar con Supabase en {metodo} {ruta}: {type(e).__name__}")
            if espera is None:
                break
            self._dormir(espera)
        assert ultimo is not None
        raise ultimo

    # ------------------------------------------------------------------ cola

    def tomar_busqueda(self) -> dict | None:
        """Toma la búsqueda en cola más antigua y la marca running (sin pisarse con otro worker)."""
        filas = self.request("POST", "/rpc/claim_next_search", cuerpo={})
        if isinstance(filas, list):
            return filas[0] if filas else None
        return filas or None

    def terminar(self, busqueda_id: str, estado: str, *, total: int = 0, error: str | None = None) -> bool:
        """Cierra la búsqueda solo si sigue en running (si el usuario la canceló, se respeta)."""
        cuerpo = {
            "status": estado,
            "total_found": total,
            "error": error,
            "finished_at": _ahora(),
        }
        filas = self.request(
            "PATCH", "/searches",
            params={"id": f"eq.{busqueda_id}", "status": "eq.running"},
            cuerpo=cuerpo, prefer="return=representation",
        )
        return bool(filas)

    def devolver_a_cola(self, busqueda_id: str) -> None:
        self.request(
            "PATCH", "/searches",
            params={"id": f"eq.{busqueda_id}", "status": "eq.running"},
            cuerpo={"status": "queued", "started_at": None},
        )

    def cancelada(self, busqueda_id: str) -> bool:
        filas = self.request("GET", "/searches", params={"id": f"eq.{busqueda_id}", "select": "status"})
        return bool(filas) and filas[0]["status"] == "canceled"

    def marcar_atascadas(self, antes_de_iso: str, mensaje: str) -> int:
        """Búsquedas en running desde antes de la hora dada: el worker que las llevaba murió."""
        filas = self.request(
            "PATCH", "/searches",
            params={"status": "eq.running", "started_at": f"lt.{antes_de_iso}"},
            cuerpo={"status": "failed", "error": mensaje, "finished_at": _ahora()},
            prefer="return=representation",
        )
        return len(filas or [])

    # ------------------------------------------------------------------ caché

    def candidatas_cache(self, lang: str, desde_iso: str, excluir_id: str) -> list[dict]:
        return self.request(
            "GET", "/searches",
            params={
                "select": "id,query,location_text,lang,depth,max_results,extract_email,total_found",
                "status": "eq.completed",
                "lang": f"eq.{lang}",
                "error": "is.null",
                "total_found": "gt.0",
                "finished_at": f"gte.{desde_iso}",
                "id": f"neq.{excluir_id}",
                "order": "finished_at.desc",
                "limit": "300",
            },
        ) or []

    def copiar_resultados(self, origen_id: str, destino_id: str, user_id: str, limite: int) -> int:
        """Copia las filas de search_results de una búsqueda a otra. Devuelve cuántas copió."""
        copiadas = 0
        pagina = 0
        while copiadas < limite:
            tam = min(PAGINA, limite - copiadas)
            filas = self.request(
                "GET", "/search_results",
                params={
                    "select": "business_id,result_rank",
                    "search_id": f"eq.{origen_id}",
                    "order": "result_rank.asc.nullslast,id.asc",
                    "limit": str(tam),
                    "offset": str(pagina * PAGINA),
                },
            ) or []
            if not filas:
                break
            self.guardar_resultados(
                destino_id, user_id, [(f["business_id"], f["result_rank"]) for f in filas]
            )
            copiadas += len(filas)
            pagina += 1
            if len(filas) < tam:
                break
        return copiadas

    # ------------------------------------------------------------------ negocios

    def negocios_previos(self, ids_externos: list[str]) -> dict[str, dict]:
        """Lo ya guardado de estos negocios (correos y fecha de enriquecimiento), por external_id."""
        previos: dict[str, dict] = {}
        for i in range(0, len(ids_externos), LOTE_IDS):
            lote = ids_externos[i : i + LOTE_IDS]
            filas = self.request(
                "GET", "/businesses",
                params={
                    "select": "external_id,emails,enriched_at",
                    "external_id": "in.(" + ",".join(_comillas(x) for x in lote) + ")",
                },
            ) or []
            for f in filas:
                previos[f["external_id"]] = f
        return previos

    def guardar_negocios(self, negocios: list[dict]) -> dict[str, str]:
        """Inserta o actualiza negocios por external_id. Devuelve {external_id: id}."""
        ids: dict[str, str] = {}
        for i in range(0, len(negocios), LOTE_ESCRITURA):
            lote = negocios[i : i + LOTE_ESCRITURA]
            filas = self.request(
                "POST", "/businesses",
                params={"on_conflict": "external_id", "select": "id,external_id"},
                cuerpo=lote, prefer="resolution=merge-duplicates,return=representation",
            ) or []
            for f in filas:
                ids[f["external_id"]] = f["id"]
        return ids

    def guardar_resultados(self, busqueda_id: str, user_id: str, pares: list[tuple[str, int | None]]) -> None:
        for i in range(0, len(pares), LOTE_ESCRITURA):
            lote = [
                {"search_id": busqueda_id, "user_id": user_id, "business_id": b, "result_rank": r}
                for b, r in pares[i : i + LOTE_ESCRITURA]
            ]
            self.request(
                "POST", "/search_results",
                params={"on_conflict": "search_id,business_id"},
                cuerpo=lote, prefer="resolution=ignore-duplicates,return=minimal",
            )


def _ahora() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def _mensaje_error(e: urllib.error.HTTPError) -> str:
    try:
        cuerpo = json.loads(e.read().decode("utf-8"))
        return str(cuerpo.get("message") or cuerpo)[:200]
    except Exception:  # noqa: BLE001 - solo es para el mensaje
        return e.reason if isinstance(e.reason, str) else "sin detalle"
