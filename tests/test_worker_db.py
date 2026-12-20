import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

from app.db import Db, DbError


class Servidor:
    """Servidor local que imita PostgREST: guarda lo que recibe y responde lo que se le programe."""

    def __init__(self):
        self.peticiones = []
        self.respuestas = []  # lista de (codigo, cuerpo)
        servidor = self

        class Manejador(BaseHTTPRequestHandler):
            def _atender(self):
                largo = int(self.headers.get("Content-Length") or 0)
                cuerpo = self.rfile.read(largo).decode() if largo else ""
                u = urlparse(self.path)
                servidor.peticiones.append(
                    {
                        "metodo": self.command,
                        "ruta": u.path,
                        "params": parse_qs(u.query),
                        "cuerpo": json.loads(cuerpo) if cuerpo else None,
                        "cabeceras": {k.lower(): v for k, v in self.headers.items()},
                    }
                )
                codigo, resp = servidor.respuestas.pop(0) if servidor.respuestas else (200, [])
                datos = json.dumps(resp).encode()
                self.send_response(codigo)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(datos)))
                self.end_headers()
                self.wfile.write(datos)

            do_GET = do_POST = do_PATCH = _atender

            def log_message(self, *a):
                pass

        self.http = HTTPServer(("127.0.0.1", 0), Manejador)
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=lambda: self.http.serve_forever(poll_interval=0.02), daemon=True).start()

    def cerrar(self):
        self.http.shutdown()
        self.http.server_close()


class TestDb(unittest.TestCase):
    def setUp(self):
        self.s = Servidor()
        self.dormidas = []
        self.db = Db(self.s.url, "eyJclave", dormir=self.dormidas.append)

    def tearDown(self):
        self.s.cerrar()

    def test_cabeceras_jwt_y_clave_nueva(self):
        self.db.tomar_busqueda()
        c = self.s.peticiones[0]["cabeceras"]
        self.assertEqual(c["apikey"], "eyJclave")
        self.assertEqual(c["authorization"], "Bearer eyJclave")
        nuevo = Db(self.s.url, "sb_secret_abc")
        nuevo.tomar_busqueda()
        c = self.s.peticiones[1]["cabeceras"]
        self.assertEqual(c["apikey"], "sb_secret_abc")
        self.assertNotIn("authorization", c)

    def test_tomar_busqueda(self):
        self.s.respuestas = [(200, [{"id": "abc"}]), (200, [])]
        self.assertEqual(self.db.tomar_busqueda(), {"id": "abc"})
        self.assertIsNone(self.db.tomar_busqueda())
        self.assertEqual(self.s.peticiones[0]["metodo"], "POST")
        self.assertEqual(self.s.peticiones[0]["ruta"], "/rest/v1/rpc/claim_next_search")

    def test_terminar_solo_si_sigue_running(self):
        self.s.respuestas = [(200, [{"id": "x"}]), (200, [])]
        self.assertTrue(self.db.terminar("x", "completed", total=7))
        self.assertFalse(self.db.terminar("x", "completed", total=7))
        p = self.s.peticiones[0]
        self.assertEqual(p["metodo"], "PATCH")
        self.assertEqual(p["params"]["id"], ["eq.x"])
        self.assertEqual(p["params"]["status"], ["eq.running"])
        self.assertEqual(p["cuerpo"]["status"], "completed")
        self.assertEqual(p["cuerpo"]["total_found"], 7)
        self.assertIsNone(p["cuerpo"]["error"])

    def test_la_hora_con_mas_llega_bien(self):
        self.db.candidatas_cache("es", "2026-11-19T12:00:00+00:00", "id1")
        p = self.s.peticiones[0]["params"]
        self.assertEqual(p["finished_at"], ["gte.2026-11-19T12:00:00+00:00"])
        self.assertEqual(p["status"], ["eq.completed"])
        self.assertEqual(p["error"], ["is.null"])

    def test_negocios_previos_cita_los_ids(self):
        self.s.respuestas = [(200, [{"external_id": 'a"b', "emails": ["x@y.com"], "enriched_at": None}])]
        previos = self.db.negocios_previos(['a"b', "cid:1"])
        self.assertIn('a"b', previos)
        self.assertEqual(self.s.peticiones[0]["params"]["external_id"], ['in.("a\\"b","cid:1")'])

    def test_guardar_negocios_hace_upsert_por_external_id(self):
        self.s.respuestas = [(201, [{"id": "u1", "external_id": "e1"}, {"id": "u2", "external_id": "e2"}])]
        ids = self.db.guardar_negocios([{"external_id": "e1"}, {"external_id": "e2"}])
        self.assertEqual(ids, {"e1": "u1", "e2": "u2"})
        p = self.s.peticiones[0]
        self.assertEqual(p["params"]["on_conflict"], ["external_id"])
        self.assertIn("merge-duplicates", p["cabeceras"]["prefer"])

    def test_lotes_de_200(self):
        negocios = [{"external_id": f"e{i}"} for i in range(450)]
        self.db.guardar_negocios(negocios)
        self.assertEqual([len(p["cuerpo"]) for p in self.s.peticiones], [200, 200, 50])

    def test_guardar_resultados(self):
        self.db.guardar_resultados("s1", "u1", [("b1", 1), ("b2", 2)])
        p = self.s.peticiones[0]
        self.assertEqual(p["params"]["on_conflict"], ["search_id,business_id"])
        self.assertEqual(
            p["cuerpo"],
            [
                {"search_id": "s1", "user_id": "u1", "business_id": "b1", "result_rank": 1},
                {"search_id": "s1", "user_id": "u1", "business_id": "b2", "result_rank": 2},
            ],
        )

    def test_copiar_resultados_respeta_el_limite(self):
        self.s.respuestas = [(200, [{"business_id": "b1", "result_rank": 1}, {"business_id": "b2", "result_rank": 2}]), (201, None)]
        n = self.db.copiar_resultados("origen", "destino", "u1", 2)
        self.assertEqual(n, 2)
        self.assertEqual(self.s.peticiones[0]["params"]["limit"], ["2"])
        self.assertEqual(self.s.peticiones[1]["cuerpo"][0]["search_id"], "destino")

    def test_reintenta_errores_temporales(self):
        self.s.respuestas = [(503, {"message": "caído"}), (200, [{"id": "abc"}])]
        self.assertEqual(self.db.tomar_busqueda(), {"id": "abc"})
        self.assertEqual(self.dormidas, [1])

    def test_no_reintenta_errores_del_cliente(self):
        self.s.respuestas = [(400, {"message": "columna inexistente"})]
        with self.assertRaises(DbError) as cm:
            self.db.tomar_busqueda()
        self.assertEqual(cm.exception.status, 400)
        self.assertIn("columna inexistente", str(cm.exception))
        self.assertEqual(len(self.s.peticiones), 1)

    def test_se_rinde_tras_los_reintentos(self):
        self.s.respuestas = [(500, {}), (500, {}), (500, {}), (500, {})]
        with self.assertRaises(DbError):
            self.db.tomar_busqueda()
        self.assertEqual(self.dormidas, [1, 3, 7])

    def test_nan_no_se_envia(self):
        with self.assertRaises(ValueError):
            self.db.guardar_negocios([{"external_id": "e", "rating": float("nan")}])


if __name__ == "__main__":
    unittest.main()
