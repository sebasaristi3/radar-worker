import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

from radar import procesar as p

DATOS = pathlib.Path(__file__).parent / "datos" / "ejemplo.csv"


class TestTelefono(unittest.TestCase):
    def test_celular_con_indicativo(self):
        self.assertEqual(p.normalizar_telefono("+57 300 111 2233"), ("3001112233", "celular"))

    def test_fijo_nuevo(self):
        self.assertEqual(p.normalizar_telefono("604 444 5566"), ("6044445566", "fijo"))

    def test_vacio(self):
        self.assertEqual(p.normalizar_telefono(""), ("", ""))


class TestWeb(unittest.TestCase):
    def test_tipos(self):
        self.assertEqual(p.tipo_web(""), "sin_web")
        self.assertEqual(p.tipo_web("https://www.instagram.com/x"), "red_social")
        self.assertEqual(p.tipo_web("wa.me/573001112233"), "red_social")
        self.assertEqual(p.tipo_web("https://negocio.example"), "propia")


class TestProcesar(unittest.TestCase):
    def setUp(self):
        self.salida, self.conteo = p.procesar(p.leer_csv(DATOS), "prueba", 40)
        self.por_nombre = {f["nombre"]: f for f in self.salida}

    def test_conteos(self):
        self.assertEqual(self.conteo["leidos"], 6)
        self.assertEqual(self.conteo["repetidos"], 1)
        self.assertEqual(self.conteo["cerrados"], 1)
        self.assertEqual(self.conteo["sin_contacto"], 1)

    def test_pizzeria_es_transfeok(self):
        f = self.por_nombre["Pizzería Ejemplo Uno"]
        self.assertEqual(f["servicio_sugerido"], "TransfeOK")
        self.assertEqual(f["whatsapp"], "https://wa.me/573001112233")
        self.assertIn("hace domicilios", f["razones"])

    def test_mallas_es_cotizador(self):
        f = self.por_nombre["Mallas Ejemplo Dos"]
        self.assertEqual(f["servicio_sugerido"], "Cotizador")
        self.assertEqual(f["tipo_web"], "red_social")

    def test_clinica_es_chatbot(self):
        f = self.por_nombre["Clínica Dental Ejemplo Tres"]
        self.assertEqual(f["servicio_sugerido"], "Chatbot")
        self.assertIn("no contestan", f["razones"])
        self.assertEqual(f["whatsapp"], "")

    def test_ordenado_por_puntaje(self):
        puntajes = [f["puntaje"] for f in self.salida]
        self.assertEqual(puntajes, sorted(puntajes, reverse=True))

    def test_columnas_completas(self):
        for f in self.salida:
            self.assertEqual(list(f.keys()), p.COLUMNAS_SALIDA)
            self.assertEqual(f["estado"], "por contactar")


class TestLineaDeComandos(unittest.TestCase):
    def test_no_imprime_datos(self):
        with tempfile.TemporaryDirectory() as tmp:
            salida = pathlib.Path(tmp) / "s.json"
            r = subprocess.run(
                [sys.executable, "-m", "radar.procesar", str(DATOS), str(salida), "--busqueda", "x"],
                capture_output=True, text=True, check=True,
            )
            self.assertNotIn("Pizzería", r.stdout)
            self.assertNotIn("300", r.stdout)
            datos = json.loads(salida.read_text(encoding="utf-8"))
            self.assertEqual(len(datos["filas"]), 3)


if __name__ == "__main__":
    unittest.main()
