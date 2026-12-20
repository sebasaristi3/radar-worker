import unittest
from datetime import datetime, timezone

from app import score
from app.enrich import (
    buscar_redes,
    buscar_whatsapp,
    clasificar_web,
    id_externo,
    limpiar_correos,
    procesar_fila,
    telefono,
)

AHORA = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
BUSQUEDA = {"city": "Medellín", "region": "Antioquia", "country": "Colombia"}


def fila(**kw):
    base = {
        "title": "Taller Ejemplo",
        "category": "Taller de reparación de motos",
        "address": "Cra. 17 #65a-20, Bogotá",
        "website": "",
        "phone": "310 5550123",
        "review_count": "109",
        "review_rating": "4.600000",
        "latitude": "4.654167",
        "longitude": "-74.066784",
        "cid": "111",
        "place_id": "ChIJabc",
        "status": "",
        "emails": "",
        "link": "https://www.google.com/maps/place/x",
        "complete_address": '{"city":"Bogotá","state":"Bogotá","country":"CO"}',
        "order_online": "null",
        "menu": '{"link":"","source":""}',
    }
    base.update(kw)
    return base


class TestCorreos(unittest.TestCase):
    def test_descarta_plataformas_y_plantillas(self):
        self.assertEqual(limpiar_correos("press@linktr.ee", "https://linktr.ee/x", "social"), [])
        self.assertEqual(limpiar_correos("logo@2x.png", "https://a.com", "own"), [])
        self.assertEqual(limpiar_correos("team@latofonts.com", "https://a.com", "own"), [])

    def test_prefiere_el_dominio_del_sitio(self):
        self.assertEqual(
            limpiar_correos("info@clinica.com, otro@gmail.com", "https://www.clinica.com/", "own"),
            ["info@clinica.com"],
        )

    def test_mismo_nombre_con_otro_tld(self):
        self.assertEqual(
            limpiar_correos("info@clinicasonrisa.net", "https://clinicasonrisa.com/", "own"),
            ["info@clinicasonrisa.net"],
        )

    def test_nombre_abreviado_del_mismo_negocio(self):
        self.assertEqual(
            limpiar_correos("info@sabor.com.co", "http://www.saborcocinatipica.com/", "own"),
            ["info@sabor.com.co"],
        )

    def test_gmail_se_acepta_si_no_hay_del_dominio(self):
        self.assertEqual(
            limpiar_correos("dueno@gmail.com", "https://tienda.wixsite.com/x", "own"), ["dueno@gmail.com"]
        )

    def test_montón_de_otros_negocios_se_descarta(self):
        crudo = "a@uno.pe, b@dos.pe, c@tres.pe, d@cuatro.pe, e@gmail.com"
        self.assertEqual(limpiar_correos(crudo, "https://x.mesa247.co", "own"), [])

    def test_agencia_web_se_descarta(self):
        self.assertEqual(limpiar_correos("info@agencia.com", "https://negocio.com.co/", "own"), [])

    def test_maximo_tres_y_sin_repetidos(self):
        crudo = "a@n.com, a@n.com, b@n.com, c@n.com, d@n.com"
        self.assertEqual(limpiar_correos(crudo, "https://n.com", "own"), ["a@n.com", "b@n.com", "c@n.com"])


class TestTelefono(unittest.TestCase):
    def test_celular_colombiano(self):
        self.assertEqual(telefono("311 5550142", "CO"), ("311 5550142", "+573115550142", True))

    def test_fijo_colombiano(self):
        self.assertEqual(telefono("(604) 444 5566", "CO"), ("(604) 444 5566", "+576044445566", False))

    def test_otro_pais_con_mas(self):
        self.assertEqual(telefono("+52 55 1234 5678", "MX"), ("+52 55 1234 5678", "+525512345678", None))

    def test_otro_pais_sin_indicativo_no_se_inventa(self):
        self.assertEqual(telefono("55 1234 5678", "MX"), ("55 1234 5678", None, None))

    def test_vacio(self):
        self.assertEqual(telefono("", "CO"), (None, None, None))


class TestWebYWhatsapp(unittest.TestCase):
    def test_clasifica(self):
        self.assertEqual(clasificar_web(""), "none")
        self.assertEqual(clasificar_web("http://wa.me/573115550142"), "social")
        self.assertEqual(clasificar_web("https://www.instagram.com/taller"), "social")
        self.assertEqual(clasificar_web("https://motoghofen.com/"), "own")

    def test_whatsapp_y_redes(self):
        enlaces = ["https://wa.me/573115550142", "https://www.instagram.com/taller", "https://x.com/y"]
        self.assertEqual(buscar_whatsapp(enlaces), "https://wa.me/573115550142")
        self.assertEqual(buscar_whatsapp(["https://a.com"]), None)
        self.assertEqual(
            buscar_redes(enlaces), {"instagram": "https://www.instagram.com/taller", "x": "https://x.com/y"}
        )


class TestNegocio(unittest.TestCase):
    def test_id_externo(self):
        self.assertEqual(id_externo(fila()), "ChIJabc")
        self.assertEqual(id_externo(fila(place_id="")), "cid:111")
        self.assertTrue(id_externo(fila(place_id="", cid="")).startswith("link:"))
        self.assertIsNone(id_externo(fila(place_id="", cid="", link="")))

    def test_sin_web_celular_y_pocas_reseñas(self):
        n = procesar_fila(fila(review_count="5"), busqueda=BUSQUEDA, emails_pedidos=True, ahora=AHORA)
        self.assertEqual(n["website_kind"], "none")
        self.assertEqual(n["phone_e164"], "+573105550123")
        self.assertIs(n["is_mobile"], True)
        self.assertEqual(n["country"], "CO")
        self.assertEqual(n["city"], "Bogotá")
        # sin web 35 + sin whatsapp 15 + <20 reseñas 10 + móvil 10 + sin email 5
        self.assertEqual(n["score"], 75)
        self.assertEqual(len(n["score_reasons"]), 5)
        self.assertEqual(n["emails"], [])
        self.assertEqual(n["enriched_at"], AHORA.isoformat())

    def test_web_propia_con_whatsapp_y_correo(self):
        f = fila(website="https://taller.com/", emails="info@taller.com", order_online='{"link":"https://wa.me/573001112233"}')
        n = procesar_fila(f, busqueda=BUSQUEDA, emails_pedidos=True, ahora=AHORA)
        self.assertEqual(n["website_kind"], "own")
        self.assertEqual(n["emails"], ["info@taller.com"])
        self.assertEqual(n["whatsapp_url"], "https://wa.me/573001112233")
        self.assertEqual(n["score"], 10)  # solo móvil

    def test_sin_pedir_correos_conserva_los_previos(self):
        previo = {"emails": ["viejo@taller.com"], "enriched_at": "2026-12-01T00:00:00+00:00"}
        n = procesar_fila(
            fila(website="https://taller.com/"), busqueda=BUSQUEDA, emails_pedidos=False, previo=previo, ahora=AHORA
        )
        self.assertEqual(n["emails"], ["viejo@taller.com"])
        self.assertEqual(n["enriched_at"], "2026-12-01T00:00:00+00:00")

    def test_sin_pedir_correos_y_sin_previo_no_premia_la_ausencia(self):
        n = procesar_fila(fila(website="https://taller.com/"), busqueda=BUSQUEDA, emails_pedidos=False, ahora=AHORA)
        self.assertIsNone(n["enriched_at"])
        self.assertNotIn("Sin email público (+5)", n["score_reasons"])

    def test_filas_inservibles(self):
        self.assertIsNone(procesar_fila(fila(title=""), busqueda=BUSQUEDA, emails_pedidos=True))
        self.assertIsNone(procesar_fila(fila(place_id="", cid="", link=""), busqueda=BUSQUEDA, emails_pedidos=True))

    def test_numeros_raros_no_rompen(self):
        n = procesar_fila(
            fila(review_rating="nan", review_count="", latitude="inf", longitude="abc"),
            busqueda=BUSQUEDA, emails_pedidos=True, ahora=AHORA,
        )
        self.assertIsNone(n["rating"])
        self.assertEqual(n["review_count"], 0)
        self.assertIsNone(n["latitude"])
        self.assertIsNone(n["longitude"])

    def test_cierre_permanente(self):
        n = procesar_fila(fila(status="Cerrado permanentemente"), busqueda=BUSQUEDA, emails_pedidos=True, ahora=AHORA)
        self.assertEqual(n["business_status"], "CLOSED_PERMANENTLY")

    def test_ciudad_con_barrio_se_limpia(self):
        f = fila(complete_address='{"city":"Medellín, Laureles, Medellín","state":"Antioquia","country":"CO"}')
        n = procesar_fila(f, busqueda=BUSQUEDA, emails_pedidos=True, ahora=AHORA)
        self.assertEqual(n["city"], "Medellín")

    def test_sin_direccion_usa_la_busqueda(self):
        n = procesar_fila(fila(complete_address=""), busqueda=BUSQUEDA, emails_pedidos=True, ahora=AHORA)
        self.assertEqual((n["city"], n["region"], n["country"]), ("Medellín", "Antioquia", "Colombia"))
        self.assertIsNone(n["phone_e164"])  # país desconocido: no se inventa el indicativo


class TestScore(unittest.TestCase):
    def base(self, **kw):
        a = dict(website_kind="own", tiene_whatsapp=True, rating=4.8, review_count=300,
                 is_mobile=False, emails=["a@b.com"], emails_conocidos=True)
        a.update(kw)
        return score.calcular(**a)

    def test_cero(self):
        self.assertEqual(self.base(), (0, []))

    def test_cada_regla(self):
        self.assertEqual(self.base(website_kind="none")[0], 35)
        self.assertEqual(self.base(website_kind="social")[0], 30)
        self.assertEqual(self.base(tiene_whatsapp=False)[0], 15)
        self.assertEqual(self.base(rating=3.9)[0], 10)
        self.assertEqual(self.base(rating=4.0)[0], 0)
        self.assertEqual(self.base(rating=None)[0], 0)
        self.assertEqual(self.base(review_count=19)[0], 10)
        self.assertEqual(self.base(review_count=20)[0], 0)
        self.assertEqual(self.base(is_mobile=True)[0], 10)
        self.assertEqual(self.base(emails=[])[0], 5)
        self.assertEqual(self.base(emails=[], emails_conocidos=False)[0], 0)

    def test_maximo_y_no_suma_web_doble(self):
        p, r = self.base(website_kind="none", tiene_whatsapp=False, rating=3.0, review_count=0,
                         is_mobile=True, emails=[])
        self.assertEqual(p, 85)
        self.assertEqual(len(r), 6)
        self.assertLessEqual(p, 100)


if __name__ == "__main__":
    unittest.main()
