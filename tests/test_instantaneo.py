"""Pruebas unitarias del motor de comandos instantáneos (sin LLM ni red)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import entorno  # noqa: E402, F401

from asistente.instantaneo import AccionInstantanea, MotorInstantaneo  # noqa: E402


class TestScroll(unittest.TestCase):
    def setUp(self) -> None:
        self.motor = MotorInstantaneo()

    def test_scroll_basico_es_y_en(self) -> None:
        casos = [
            ("baja", -4),
            ("scroll down", -4),
            ("sube", 4),
            ("scroll up", 4),
            ("baja un poco", -2),
            ("sube un poco", 2),
            ("baja mucho", -10),
            ("sube mucho", 10),
            ("baja una página", -14),
            ("página abajo", -14),
            ("pagina abajo", -14),
            ("page down", -14),
            ("sube una página", 14),
            ("página arriba", 14),
            ("page up", 14),
            ("baja media página", -7),
            ("sube media pagina", 7),
        ]
        for frase, dy in casos:
            with self.subTest(frase=frase):
                acc = self.motor.interpretar(frase, ahora=10.0)
                self.assertIsInstance(acc, AccionInstantanea)
                self.assertEqual(acc.tipo, "scroll")
                self.assertEqual(acc.datos, {"dy": dy, "dx": 0})
                self.assertTrue(1 <= len(acc.respuesta.split()) <= 3)

    def test_scroll_numerico_y_limites(self) -> None:
        acc_baja = self.motor.interpretar("baja 5", ahora=1.0)
        self.assertIsNotNone(acc_baja)
        self.assertEqual(acc_baja.datos, {"dy": -5, "dx": 0})

        acc_sube = self.motor.interpretar("sube 12", ahora=2.0)
        self.assertIsNotNone(acc_sube)
        self.assertEqual(acc_sube.datos, {"dy": 12, "dx": 0})

        acc_en = self.motor.interpretar("scroll down 50", ahora=3.0)
        self.assertIsNotNone(acc_en)
        self.assertEqual(acc_en.datos, {"dy": -50, "dx": 0})

        self.assertIsNone(self.motor.interpretar("baja 0", ahora=4.0))
        self.assertIsNone(self.motor.interpretar("baja 51", ahora=4.0))

    def test_repetir_scroll_otra_vez_y_un_poco_mas(self) -> None:
        self.assertIsNone(self.motor.interpretar("otra vez", ahora=10.0))
        self.assertIsNone(self.motor.interpretar("un poco más", ahora=10.0))

        self.motor.interpretar("baja 10", ahora=100.0)

        rep = self.motor.interpretar("otra vez", ahora=114.9)
        self.assertIsNotNone(rep)
        self.assertEqual(rep.tipo, "scroll")
        self.assertEqual(rep.datos, {"dy": -10, "dx": 0})

        # El timestamp se refrescó en 114.9, así que 120.0 sigue dentro de la ventana.
        poco = self.motor.interpretar("un poco más", ahora=120.0)
        self.assertIsNotNone(poco)
        self.assertEqual(poco.datos, {"dy": -5, "dx": 0})

        de_nuevo = self.motor.interpretar("de nuevo", ahora=125.0)
        self.assertIsNotNone(de_nuevo)
        self.assertEqual(de_nuevo.datos, {"dy": -10, "dx": 0})

        mas = self.motor.interpretar("más", ahora=130.0)
        self.assertIsNotNone(mas)
        self.assertEqual(mas.datos, {"dy": -10, "dx": 0})

        sigue = self.motor.interpretar("sigue bajando", ahora=135.0)
        self.assertIsNotNone(sigue)
        self.assertEqual(sigue.datos, {"dy": -10, "dx": 0})

        # Expirado después de > 15s desde 135.0.
        self.assertIsNone(self.motor.interpretar("otra vez", ahora=150.1))
        self.assertIsNone(self.motor.interpretar("un poco mas", ahora=150.1))

    def test_un_poco_mas_hacia_arriba_y_minimo_uno(self) -> None:
        self.motor.interpretar("sube 1", ahora=10.0)
        acc = self.motor.interpretar("un poco más", ahora=12.0)
        self.assertIsNotNone(acc)
        self.assertEqual(acc.datos, {"dy": 1, "dx": 0})

    def test_sigue_bajando_despues_de_subir_baja(self) -> None:
        self.motor.interpretar("sube 6", ahora=10.0)
        acc = self.motor.interpretar("sigue bajando", ahora=12.0)
        self.assertIsNotNone(acc)
        self.assertEqual(acc.datos, {"dy": -6, "dx": 0})


class TestAtajosYTeclas(unittest.TestCase):
    def setUp(self) -> None:
        self.motor = MotorInstantaneo()

    def test_atajos_navegador_y_sistema(self) -> None:
        casos = [
            ("siguiente pestaña", "ctrl+tab"),
            ("proxima pestana", "ctrl+tab"),
            ("next tab", "ctrl+tab"),
            ("pestaña anterior", "ctrl+shift+tab"),
            ("previa pestana", "ctrl+shift+tab"),
            ("previous tab", "ctrl+shift+tab"),
            ("nueva pestaña", "ctrl+t"),
            ("abre una nueva pestaña", "ctrl+t"),
            ("new tab", "ctrl+t"),
            ("cerrar pestaña", "ctrl+w"),
            ("cierra la pestana", "ctrl+w"),
            ("close tab", "ctrl+w"),
            ("recargar", "ctrl+r"),
            ("actualiza la página", "ctrl+r"),
            ("reload", "ctrl+r"),
            ("atrás", "alt+left"),
            ("atras", "alt+left"),
            ("volver atrás", "alt+left"),
            ("go back", "alt+left"),
            ("adelante", "alt+right"),
            ("ve adelante", "alt+right"),
            ("go forward", "alt+right"),
            ("acercar", "ctrl+plus"),
            ("haz zoom", "ctrl+plus"),
            ("más zoom", "ctrl+plus"),
            ("zoom in", "ctrl+plus"),
            ("alejar", "ctrl+minus"),
            ("menos zoom", "ctrl+minus"),
            ("quita zoom", "ctrl+minus"),
            ("zoom out", "ctrl+minus"),
            ("deshacer", "ctrl+z"),
            ("undo", "ctrl+z"),
            ("copiar", "ctrl+c"),
            ("copy", "ctrl+c"),
            ("pegar", "ctrl+v"),
            ("paste", "ctrl+v"),
            ("seleccionar todo", "ctrl+a"),
            ("select all", "ctrl+a"),
            ("pausa", "space"),
            ("pausar", "space"),
            ("reproducir", "space"),
            ("continuar", "space"),
            ("silenciar", "volumemute"),
            ("mute", "volumemute"),
            ("quita el sonido", "volumemute"),
            ("sube el volumen", "volumeup"),
            ("baja el volumen", "volumedown"),
        ]
        for frase, esperado in casos:
            with self.subTest(frase=frase):
                acc = self.motor.interpretar(frase)
                self.assertIsNotNone(acc)
                self.assertEqual(acc.tipo, "tecla")
                self.assertEqual(acc.datos, {"teclas": esperado})

    def test_presiona_teclas_y_combos_seguros(self) -> None:
        casos = [
            ("presiona enter", "enter"),
            ("pulsa intro", "enter"),
            ("presiona espacio", "space"),
            ("press esc", "escape"),
            ("presiona arriba", "up"),
            ("presiona ctrl+shift+tab", "ctrl+shift+tab"),
            ("pulsa control l", "ctrl+l"),
            ("press alt+f4", "alt+f4"),
            ("presiona super+d", "win+d"),
            ("presiona f5", "f5"),
        ]
        for frase, esperado in casos:
            with self.subTest(frase=frase):
                acc = self.motor.interpretar(frase)
                self.assertIsNotNone(acc)
                self.assertEqual(acc.tipo, "tecla")
                self.assertEqual(acc.datos, {"teclas": esperado})

    def test_combos_peligrosos_o_invalidos(self) -> None:
        for frase in [
            "presiona ctrl+alt+delete",
            "presiona ctrl+alt+del",
            "presiona ctrl+alt+suprimir",
            "presiona win+l",
            "presiona ctrl+alt+backspace",
            "presiona ctrl",
            "presiona tecla_inexistente",
        ]:
            with self.subTest(frase=frase):
                self.assertIsNone(self.motor.interpretar(frase))


class TestCortesiaYFiltros(unittest.TestCase):
    def setUp(self) -> None:
        self.motor = MotorInstantaneo()

    def test_prefijos_y_sufijos_de_cortesia(self) -> None:
        acc = self.motor.interpretar("Oye Apolo, baja un poco por favor.")
        self.assertIsNotNone(acc)
        self.assertEqual(acc.tipo, "scroll")
        self.assertEqual(acc.datos, {"dy": -2, "dx": 0})

        acc2 = self.motor.interpretar("Hola Apolo, ¿podrías recargar por favor?")
        self.assertIsNotNone(acc2)
        self.assertEqual(acc2.tipo, "tecla")
        self.assertEqual(acc2.datos, {"teclas": "ctrl+r"})

        acc3 = self.motor.interpretar("Please scroll down!")
        self.assertIsNotNone(acc3)
        self.assertEqual(acc3.tipo, "scroll")
        self.assertEqual(acc3.datos, {"dy": -4, "dx": 0})

    def test_rechaza_multilinea_largo_y_complejo(self) -> None:
        casos = [
            "",
            "   ",
            "por favor",
            "Oye Apolo",
            "baja\nsube",
            "a" * 241,
            "baja y luego sube",
            "abre youtube y busca música",
            "abre youtube, recarga",
            "recarga; cierra la pestaña",
            "explica cómo funciona esto",
            "qué hora es",
            "cuánto espacio queda",
        ]
        for frase in casos:
            with self.subTest(frase=frase[:40]):
                self.assertIsNone(self.motor.interpretar(frase))


class TestClicsEscrituraYApertura(unittest.TestCase):
    def setUp(self) -> None:
        self.motor = MotorInstantaneo()

    def test_clics_simples_y_rechazo_con_objetivo(self) -> None:
        casos = [
            ("clic", {"boton": "izquierdo", "doble": False}),
            ("haz clic", {"boton": "izquierdo", "doble": False}),
            ("click", {"boton": "izquierdo", "doble": False}),
            ("doble clic", {"boton": "izquierdo", "doble": True}),
            ("haz doble clic", {"boton": "izquierdo", "doble": True}),
            ("double click", {"boton": "izquierdo", "doble": True}),
            ("clic derecho", {"boton": "derecho", "doble": False}),
            ("haz clic derecho", {"boton": "derecho", "doble": False}),
            ("right click", {"boton": "derecho", "doble": False}),
        ]
        for frase, datos in casos:
            with self.subTest(frase=frase):
                acc = self.motor.interpretar(frase)
                self.assertIsNotNone(acc)
                self.assertEqual(acc.tipo, "clic")
                self.assertEqual(acc.datos, datos)

        self.assertIsNone(self.motor.interpretar("haz clic en Buscar"))
        self.assertIsNone(self.motor.interpretar("clic en el primer video"))

    def test_escritura_citada_y_palabra_simple(self) -> None:
        casos = [
            ('escribe "hola y adiós"', "hola y adiós"),
            ("escribe 'hola, qué tal'", "hola, qué tal"),
            ("escribe «hola mundo»", "hola mundo"),
            ('type "Hello, world!"', "Hello, world!"),
            ('Oye Apolo, escribe "uno, dos y tres" por favor.', "uno, dos y tres"),
            ("escribe hola", "hola"),
            ("escribe 1234", "1234"),
        ]
        for frase, esperado in casos:
            with self.subTest(frase=frase):
                acc = self.motor.interpretar(frase)
                self.assertIsNotNone(acc)
                self.assertEqual(acc.tipo, "escribir")
                self.assertEqual(acc.datos, {"texto": esperado})

        self.assertIsNone(self.motor.interpretar('escribe ""'))
        self.assertIsNone(self.motor.interpretar("escribe un correo a Juan"))
        self.assertIsNone(self.motor.interpretar("escribe un resumen para mañana"))
        self.assertIsNone(self.motor.interpretar('escribe "hola" y presiona enter'))

    def test_abrir_urls_y_apps(self) -> None:
        urls = [
            ("Abre youtube.com.", "https://youtube.com"),
            ("abre github.com/trending", "https://github.com/trending"),
            ("abre https://example.org/docs", "https://example.org/docs"),
            ("open docs.python.org", "https://docs.python.org"),
            ("abre ucv.edu", "https://ucv.edu"),
            ("abre portal.gob.ve", "https://portal.gob.ve"),
        ]
        for frase, destino in urls:
            with self.subTest(frase=frase):
                acc = self.motor.interpretar(frase)
                self.assertIsNotNone(acc)
                self.assertEqual(acc.tipo, "abrir")
                self.assertEqual(acc.datos, {"destino": destino, "es_url": True})

        apps = [
            ("abre firefox", "firefox"),
            ("abre chrome", "chrome"),
            ("abre bloc de notas", "bloc de notas"),
            ("abre calculadora", "calculadora"),
            ("Oye Apolo, abre la calculadora por favor.", "calculadora"),
            ("abre descargas", "descargas"),
            ("abre documentos", "documentos"),
        ]
        for frase, destino in apps:
            with self.subTest(frase=frase):
                acc = self.motor.interpretar(frase)
                self.assertIsNotNone(acc)
                self.assertEqual(acc.tipo, "abrir")
                self.assertEqual(acc.datos, {"destino": destino, "es_url": False})

        self.assertIsNone(self.motor.interpretar("abre youtube y pon música"))
        self.assertIsNone(self.motor.interpretar("abre chrome en modo incognito"))
        self.assertIsNone(self.motor.interpretar("abre algo con notepad"))


if __name__ == "__main__":
    unittest.main()
