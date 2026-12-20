import os
import stat
import tempfile
import textwrap
import unittest
from types import SimpleNamespace

from app import gosom
from app.config import Config
from app.db import DbError
from app.main import Servicio, normalizar, sirve_de_cache

CFG = Config(supabase_url="https://x.supabase.co", service_key="k", workdir="/tmp/radar-test", cache_days=30)


def fila(i, **kw):
    base = {
        "title": f"Negocio {i}", "category": "Odontólogo", "address": "Calle 1", "website": "",
        "phone": f"310 55500{i:02d}", "review_count": "30", "review_rating": "4.5",
        "latitude": "6.2", "longitude": "-75.5", "cid": f"{i}", "place_id": f"place{i}",
        "status": "", "emails": "", "link": f"https://maps/{i}",
        "complete_address": '{"city":"Medellín","state":"Antioquia","country":"CO"}',
    }
    base.update(kw)
    return base


def busqueda(sid="aaaaaaaa-0000", **kw):
    b = {
        "id": sid, "user_id": "user-1", "query": "odontólogos", "location_text": "Laureles, Medellín",
        "lang": "es", "depth": 3, "max_results": 100, "extract_email": True, "status": "running",
        "city": "Medellín", "region": "Antioquia", "country": "Colombia",
    }
    b.update(kw)
    return b


class FakeDb:
    """Base en memoria con la misma interfaz que app.db.Db."""

    def __init__(self):
        self.cola = []
        self.searches = {}
        self.businesses = {}  # external_id -> fila
        self.results = []  # dicts
        self.cancelar = set()
        self.fallar_en = None

    def tomar_busqueda(self):
        if not self.cola:
            return None
        b = self.cola.pop(0)
        b["status"] = "running"
        self.searches[b["id"]] = b
        return dict(b)

    def terminar(self, sid, estado, *, total=0, error=None):
        s = self.searches[sid]
        if s["status"] != "running":
            return False
        s.update(status=estado, total_found=total, error=error)
        return True

    def devolver_a_cola(self, sid):
        self.searches[sid].update(status="queued")

    def cancelada(self, sid):
        return sid in self.cancelar

    def marcar_atascadas(self, antes, mensaje):
        self.atascadas = (antes, mensaje)
        return 0

    def candidatas_cache(self, lang, desde, excluir):
        return [
            s for s in self.searches.values()
            if s["status"] == "completed" and s["lang"] == lang and s["id"] != excluir
            and not s.get("error") and s.get("total_found", 0) > 0
        ]

    def copiar_resultados(self, origen, destino, user_id, limite):
        filas = [r for r in self.results if r["search_id"] == origen][:limite]
        for r in filas:
            self.results.append({**r, "search_id": destino, "user_id": user_id})
        return len(filas)

    def negocios_previos(self, ids):
        return {i: self.businesses[i] for i in ids if i in self.businesses}

    def guardar_negocios(self, negocios):
        if self.fallar_en == "guardar":
            raise DbError("caída")
        ids = {}
        for n in negocios:
            previo = self.businesses.get(n["external_id"], {})
            self.businesses[n["external_id"]] = {**previo, **n, "id": previo.get("id", f"b-{n['external_id']}")}
            ids[n["external_id"]] = self.businesses[n["external_id"]]["id"]
        return ids

    def guardar_resultados(self, sid, user_id, pares):
        for b, r in pares:
            self.results.append({"search_id": sid, "user_id": user_id, "business_id": b, "result_rank": r})


def gosom_falso(filas=None, error=None, parcial=False, llamadas=None):
    def f(b, **kw):
        if llamadas is not None:
            llamadas.append((b, kw))
        if error:
            raise gosom.GosomError(error)
        return gosom.Resultado(filas=list(filas), parcial=parcial)
    return f


class TestFlujo(unittest.TestCase):
    def setUp(self):
        self.db = FakeDb()
        self.logs = []

    def servicio(self, **kw):
        return Servicio(CFG, self.db, log=self.logs.append, **kw)

    def lanzar(self, b, svc):
        self.db.cola.append(b)
        return svc.paso()

    def test_sin_busquedas(self):
        self.assertFalse(self.servicio(ejecutar_gosom=gosom_falso([])).paso())

    def test_flujo_completo(self):
        filas = [fila(1), fila(2, website="https://n2.com", emails="info@n2.com"), fila(1)]  # 1 repetida
        llamadas = []
        svc = self.servicio(ejecutar_gosom=gosom_falso(filas, llamadas=llamadas))
        self.assertTrue(self.lanzar(busqueda(), svc))
        s = self.db.searches["aaaaaaaa-0000"]
        self.assertEqual((s["status"], s["total_found"], s["error"]), ("completed", 2, None))
        self.assertEqual(sorted(self.db.businesses), ["place1", "place2"])
        self.assertEqual(self.db.businesses["place2"]["emails"], ["info@n2.com"])
        self.assertEqual([(r["business_id"], r["result_rank"]) for r in self.db.results], [("b-place1", 1), ("b-place2", 2)])
        self.assertEqual(llamadas[0][1]["concurrencia"], 2)
        self.assertEqual(llamadas[0][1]["timeout_s"], 25 * 60)

    def test_respeta_max_results(self):
        svc = self.servicio(ejecutar_gosom=gosom_falso([fila(i) for i in range(10)]))
        self.lanzar(busqueda(max_results=4), svc)
        self.assertEqual(self.db.searches["aaaaaaaa-0000"]["total_found"], 4)

    def test_cerrados_permanentemente_se_omiten(self):
        svc = self.servicio(ejecutar_gosom=gosom_falso([fila(1, status="Cerrado permanentemente"), fila(2)]))
        self.lanzar(busqueda(), svc)
        self.assertEqual(self.db.searches["aaaaaaaa-0000"]["total_found"], 1)

    def test_error_de_gosom_deja_failed_con_mensaje(self):
        svc = self.servicio(ejecutar_gosom=gosom_falso(error="gosom terminó con código 2"))
        self.lanzar(busqueda(), svc)
        s = self.db.searches["aaaaaaaa-0000"]
        self.assertEqual(s["status"], "failed")
        self.assertIn("código 2", s["error"])

    def test_error_inesperado_no_filtra_detalles(self):
        def boom(b, **kw):
            raise KeyError("secreto-del-negocio")
        svc = self.servicio(ejecutar_gosom=boom)
        self.lanzar(busqueda(), svc)
        s = self.db.searches["aaaaaaaa-0000"]
        self.assertEqual(s["status"], "failed")
        self.assertNotIn("secreto", s["error"])
        self.assertNotIn("secreto", " ".join(self.logs))

    def test_parcial_queda_completed_con_nota(self):
        svc = self.servicio(ejecutar_gosom=gosom_falso([fila(1)], parcial=True))
        self.lanzar(busqueda(), svc)
        s = self.db.searches["aaaaaaaa-0000"]
        self.assertEqual(s["status"], "completed")
        self.assertIn("parciales", s["error"])

    def test_cancelada_a_mitad_no_se_pisa(self):
        self.db.cancelar.add("aaaaaaaa-0000")

        def cancela(b, **kw):
            self.db.searches[b["id"]]["status"] = "canceled"
            return gosom.Resultado(filas=[fila(1)])
        svc = self.servicio(ejecutar_gosom=cancela)
        self.lanzar(busqueda(), svc)
        self.assertEqual(self.db.searches["aaaaaaaa-0000"]["status"], "canceled")
        self.assertEqual(self.db.businesses, {})  # ni siquiera guardó

    def test_apagado_devuelve_a_la_cola(self):
        svc = self.servicio()

        def apaga(b, **kw):
            svc.pedir_apagado()
            raise gosom.GosomError("gosom terminó con código -15")
        svc._ejecutar_gosom = apaga
        self.lanzar(busqueda(), svc)
        self.assertEqual(self.db.searches["aaaaaaaa-0000"]["status"], "queued")

    def test_apagado_termina_el_proceso_de_gosom(self):
        svc = self.servicio()
        proc = SimpleNamespace(poll=lambda: None, terminated=False)
        proc.terminate = lambda: setattr(proc, "terminated", True)
        svc._guardar_proceso(proc)
        svc.pedir_apagado()
        self.assertTrue(proc.terminated)

    def test_sin_correos_pedidos_conserva_los_previos(self):
        self.db.businesses["place1"] = {"id": "b-place1", "emails": ["viejo@n1.com"], "enriched_at": "2026-12-01T00:00:00+00:00"}
        svc = self.servicio(ejecutar_gosom=gosom_falso([fila(1, website="https://n1.com")]))
        self.lanzar(busqueda(extract_email=False), svc)
        self.assertEqual(self.db.businesses["place1"]["emails"], ["viejo@n1.com"])


class TestCache(unittest.TestCase):
    def setUp(self):
        self.db = FakeDb()
        self.llamadas = []
        self.svc = Servicio(CFG, self.db, log=lambda m: None, ejecutar_gosom=gosom_falso([fila(i) for i in range(3)], llamadas=self.llamadas))

    def correr(self, b):
        self.db.cola.append(b)
        self.svc.paso()
        return self.db.searches[b["id"]]

    def test_segunda_busqueda_igual_no_abre_navegador(self):
        self.correr(busqueda("s1"))
        s2 = self.correr(busqueda("s2", user_id="user-2", query="Odontólogos", location_text="laureles medellin"))
        self.assertEqual(len(self.llamadas), 1)
        self.assertEqual((s2["status"], s2["total_found"]), ("completed", 3))
        copiadas = [r for r in self.db.results if r["search_id"] == "s2"]
        self.assertEqual(len(copiadas), 3)
        self.assertTrue(all(r["user_id"] == "user-2" for r in copiadas))

    def test_otro_lugar_no_usa_cache(self):
        self.correr(busqueda("s1"))
        self.correr(busqueda("s2", location_text="Envigado"))
        self.assertEqual(len(self.llamadas), 2)

    def test_cache_desactivada(self):
        svc = Servicio(Config("https://x.supabase.co", "k", cache_days=0), self.db, log=lambda m: None,
                       ejecutar_gosom=gosom_falso([fila(1)], llamadas=self.llamadas))
        self.db.cola += [busqueda("s1"), busqueda("s2")]
        svc.paso(); svc.paso()
        self.assertEqual(len(self.llamadas), 2)

    def test_regla_de_cache(self):
        previa = {"query": "A b", "location_text": "X", "depth": 5, "extract_email": True, "total_found": 30, "max_results": 100}
        nueva = {"query": "a  B", "location_text": "x", "depth": 5, "extract_email": True, "max_results": 100}
        self.assertTrue(sirve_de_cache(nueva, previa))
        self.assertTrue(sirve_de_cache({**nueva, "depth": 3, "extract_email": False}, previa))
        self.assertFalse(sirve_de_cache({**nueva, "depth": 10}, previa))
        self.assertFalse(sirve_de_cache(nueva, {**previa, "extract_email": False}))
        # la previa topó en su máximo (50 de 50): no sirve para pedir 100
        self.assertFalse(sirve_de_cache(nueva, {**previa, "total_found": 50, "max_results": 50}))
        self.assertTrue(sirve_de_cache({**nueva, "max_results": 50}, {**previa, "total_found": 50, "max_results": 50}))
        self.assertFalse(sirve_de_cache({**nueva, "query": "otro"}, previa))

    def test_normalizar(self):
        self.assertEqual(normalizar(" Odontólogos,  en Medellín! "), "odontologos en medellin")


class TestBucle(unittest.TestCase):
    def test_correr_duerme_sin_trabajo_y_para(self):
        db = FakeDb()
        svc = Servicio(CFG, db, log=lambda m: None, ejecutar_gosom=gosom_falso([fila(1)]))
        esperas = []
        svc.detener.wait = lambda t: (esperas.append(t), svc.detener.set())
        svc.correr(reloj=lambda: 10_000.0)
        self.assertEqual(esperas, [10])
        self.assertTrue(hasattr(db, "atascadas"))

    def test_correr_sigue_si_supabase_falla(self):
        class Rota(FakeDb):
            def tomar_busqueda(self):
                raise DbError("caída")
        svc = Servicio(CFG, Rota(), log=lambda m: None)
        esperas = []
        svc.detener.wait = lambda t: (esperas.append(t), svc.detener.set())
        svc.correr(reloj=lambda: 10_000.0)
        self.assertEqual(esperas, [30])


FALSO_GOSOM = textwrap.dedent(
    """\
    #!/usr/bin/env python3
    import os, sys, time, json
    args = sys.argv[1:]
    get = lambda f: args[args.index(f) + 1]
    open(os.environ["GOSOM_ARGS_OUT"], "w").write(json.dumps({"args": args, "telemetria": os.environ.get("DISABLE_TELEMETRY")}))
    modo = os.environ.get("GOSOM_MODO", "ok")
    if modo == "ok":
        open(get("-results"), "w").write("title,place_id\\nNegocio A,p1\\nNegocio B,p2\\n")
    elif modo == "error":
        print("fatal: error de prueba")
        sys.exit(3)
    elif modo == "vacio":
        pass
    elif modo == "lento":
        open(get("-results"), "w").write("title,place_id\\nNegocio A,p1\\n")
        time.sleep(30)
    """
)


class TestGosomProceso(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.bin = os.path.join(self.dir, "gosom-falso")
        with open(self.bin, "w") as f:
            f.write(FALSO_GOSOM)
        os.chmod(self.bin, os.stat(self.bin).st_mode | stat.S_IEXEC)
        self.salida_args = os.path.join(self.dir, "args.json")
        os.environ["GOSOM_ARGS_OUT"] = self.salida_args

    def tearDown(self):
        os.environ.pop("GOSOM_MODO", None)

    def correr(self, modo="ok", timeout=20, **b):
        os.environ["GOSOM_MODO"] = modo
        return gosom.ejecutar(
            busqueda(**b), gosom_bin=self.bin, carpeta_base=os.path.join(self.dir, "trabajo"),
            concurrencia=2, inactividad="3m", timeout_s=timeout,
        )

    def test_ok_pasa_los_argumentos_y_limpia(self):
        import json
        r = self.correr()
        self.assertEqual([f["title"] for f in r.filas], ["Negocio A", "Negocio B"])
        self.assertFalse(r.parcial)
        datos = json.load(open(self.salida_args))
        a = datos["args"]
        self.assertEqual(datos["telemetria"], "1")
        self.assertEqual(a[a.index("-depth") + 1], "3")
        self.assertEqual(a[a.index("-lang") + 1], "es")
        self.assertEqual(a[a.index("-c") + 1], "2")
        self.assertEqual(a[a.index("-exit-on-inactivity") + 1], "3m")
        self.assertIn("-email", a)
        self.assertEqual(os.listdir(os.path.join(self.dir, "trabajo")), [])  # nada de datos sobrando

    def test_sin_correos_no_pasa_email(self):
        import json
        self.correr(extract_email=False)
        self.assertNotIn("-email", json.load(open(self.salida_args))["args"])

    def test_error_con_codigo(self):
        with self.assertRaises(gosom.GosomError) as cm:
            self.correr("error")
        self.assertIn("código 3", str(cm.exception))
        self.assertEqual(os.listdir(os.path.join(self.dir, "trabajo")), [])

    def test_sin_resultados(self):
        with self.assertRaises(gosom.GosomError) as cm:
            self.correr("vacio")
        self.assertIn("No llegaron negocios", str(cm.exception))

    def test_timeout_devuelve_parcial(self):
        r = self.correr("lento", timeout=2)
        self.assertTrue(r.parcial)
        self.assertEqual(len(r.filas), 1)

    def test_binario_inexistente(self):
        with self.assertRaises(gosom.GosomError):
            gosom.ejecutar(busqueda(), gosom_bin="/no/existe", carpeta_base=self.dir, concurrencia=2,
                           inactividad="3m", timeout_s=5)


if __name__ == "__main__":
    unittest.main()
