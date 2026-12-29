"""Pruebas de streaming LLM multimodal y síntesis de voz frase por frase.

Todo funciona sin claves de API, sin red y sin altavoces.
"""
import json
import sys
import threading
import time
import types
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import entorno  # noqa: F401
from openai import APIError

from asistente.llm import CadenaLLM, _limpiar, _quitar_imagenes, mensaje_imagen_usuario
from asistente.voz import hablar
from asistente.voz.texto import para_hablar


def _error_api(codigo: int, mensaje: str = "error") -> APIError:
    err = APIError(message=mensaje, request=SimpleNamespace(headers={}), body=None)
    err.status_code = codigo
    return err


def _chunk_texto(texto: str):
    return SimpleNamespace(
        choices=[SimpleNamespace(delta=SimpleNamespace(content=texto, tool_calls=None))]
    )


def _chunk_tc(index: int, id: str | None = None, name: str | None = None, arguments: str | None = None, extra=None):
    tc = SimpleNamespace(
        index=index,
        id=id,
        type="function",
        function=SimpleNamespace(name=name, arguments=arguments),
    )
    if extra is not None:
        tc.extra_content = extra
    return SimpleNamespace(
        choices=[SimpleNamespace(delta=SimpleNamespace(content=None, tool_calls=[tc]))]
    )


def _cliente_falso(crear_fn):
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=crear_fn)))


def _cadena(*clientes) -> CadenaLLM:
    cadena = CadenaLLM()
    cadena.clientes = list(clientes)
    cadena.en_reposo.clear()
    cadena.ultimo = None
    return cadena


class StreamingLLM(unittest.TestCase):
    def test_emite_deltas_en_tiempo_real_y_ensambla_respuesta(self):
        eventos: list[str] = []
        visto: list[str] = []

        def crear(**kwargs):
            self.assertTrue(kwargs.get("stream"))
            def gen():
                for parte in ("Hola ", "mundo", ", listo."):
                    eventos.append(f"gen:{parte}")
                    yield _chunk_texto(parte)
            return gen()

        def al_texto(delta: str):
            eventos.append(f"cb:{delta}")
            visto.append(delta)

        cadena = _cadena(("gemini", "modelo-v", _cliente_falso(crear)))
        resp = cadena.completar_stream([{"role": "user", "content": "hola"}], [], al_texto=al_texto)

        self.assertEqual(visto, ["Hola ", "mundo", ", listo."])
        # Confirma que al_texto se llamó antes de que terminara el stream.
        self.assertEqual(eventos, [
            "gen:Hola ", "cb:Hola ",
            "gen:mundo", "cb:mundo",
            "gen:, listo.", "cb:, listo.",
        ])
        self.assertEqual(resp, {
            "role": "assistant",
            "content": "Hola mundo, listo.",
            "_proveedor": "gemini",
        })

    def test_reensambla_tool_calls_fragmentadas(self):
        class ExtraPydanticFalso:
            def model_dump(self, exclude_none: bool = False):
                return {"google": {"thought_signature": "sig123"}}

        def crear(**kwargs):
            return iter([
                SimpleNamespace(choices=[]),  # chunk vacío (ej. usage final)
                _chunk_tc(0, id="call_1", name="buscar_clima", arguments='{"ubic',
                          extra=ExtraPydanticFalso()),
                _chunk_tc(0, arguments='acion": '),
                _chunk_tc(0, arguments='"Caracas"}'),
            ])

        cadena = _cadena(("gemini", "modelo-v", _cliente_falso(crear)))
        resp = cadena.completar_stream([{"role": "user", "content": "clima"}], [])

        self.assertEqual(resp["_proveedor"], "gemini")
        self.assertEqual(resp["content"], "")
        self.assertEqual(len(resp["tool_calls"]), 1)
        tc = resp["tool_calls"][0]
        self.assertEqual(tc["id"], "call_1")
        self.assertEqual(tc["function"]["name"], "buscar_clima")
        self.assertEqual(json.loads(tc["function"]["arguments"]), {"ubicacion": "Caracas"})
        self.assertIsInstance(tc["extra_content"], dict)
        self.assertEqual(tc["extra_content"], {"google": {"thought_signature": "sig123"}})
        # Garantiza serialización JSON pura
        self.assertEqual(json.loads(json.dumps(tc["extra_content"])), {"google": {"thought_signature": "sig123"}})

    def test_failover_automatico_y_reposo(self):
        llamadas: list[str] = []

        def crear_falla(**kwargs):
            llamadas.append("p1")
            raise _error_api(429, "cuota agotada")

        def crear_ok(**kwargs):
            llamadas.append("p2")
            return iter([_chunk_texto("Todo bien.")])

        cadena = _cadena(
            ("p1", "m1", _cliente_falso(crear_falla)),
            ("p2", "m2", _cliente_falso(crear_ok)),
        )
        r1 = cadena.completar_stream([{"role": "user", "content": "hola"}], [])
        r2 = cadena.completar_stream([{"role": "user", "content": "otra vez"}], [])

        self.assertEqual(r1["content"], "Todo bien.")
        self.assertEqual(r1["_proveedor"], "p2")
        self.assertEqual(r2["_proveedor"], "p2")
        self.assertEqual(llamadas, ["p1", "p2", "p2"])
        self.assertGreater(cadena.en_reposo["p1"], time.time())

    def test_multimodal_se_preserva_y_reintenta_sin_imagen_si_400(self):
        msg_usuario = {"role": "user", "content": "¿Qué ves en pantalla?"}
        msg_img = mensaje_imagen_usuario(b"\xff\xd8\xff\xe0TEST", nota="Pantalla actual.")
        self.assertTrue(msg_img.get("_efimero_imagen"))
        limpios = _limpiar([msg_usuario, msg_img], "gemini")
        self.assertNotIn("_efimero_imagen", limpios[1])
        self.assertIsInstance(limpios[1]["content"], list)
        self.assertEqual(limpios[1]["content"][1]["type"], "image_url")
        self.assertTrue(limpios[1]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))

        # Los mensajes efímeros de imagen se descartan completos para no dejar texto huérfano
        sin_img = _quitar_imagenes([msg_usuario, msg_img])
        self.assertEqual(sin_img, [msg_usuario])

        # Un mensaje multimodal normal (no efímero) conserva su parte de texto
        msg_no_efimero = {
            "role": "user",
            "content": [
                {"type": "text", "text": "Describe esta foto."},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AAAA"}},
            ],
        }
        self.assertEqual(_quitar_imagenes([msg_no_efimero]), [{"role": "user", "content": "Describe esta foto."}])

        intentos: list[list[dict]] = []

        def crear_solo_texto(**kwargs):
            intentos.append(kwargs["messages"])
            if len(intentos) == 1:
                raise _error_api(400, "image_url is not supported")
            return iter([_chunk_texto("Usé la tabla de texto.")])

        cadena = _cadena(("groq", "texto-solo", _cliente_falso(crear_solo_texto)))
        resp = cadena.completar_stream([msg_usuario, msg_img], [])

        self.assertEqual(len(intentos), 2)
        self.assertEqual(len(intentos[0]), 2)
        self.assertIsInstance(intentos[0][1]["content"], list)
        self.assertEqual(intentos[1], [msg_usuario])
        self.assertEqual(resp["content"], "Usé la tabla de texto.")
        self.assertNotIn("groq", cadena.en_reposo)


class ColaHablaPruebas(unittest.TestCase):
    def test_empieza_a_hablar_antes_de_finalizar(self):
        primera_hablada = threading.Event()
        dicho: list[str] = []

        class VozGrabadora:
            motor = "edge"

            def decir(self, texto, parar=lambda: False):
                dicho.append(para_hablar(texto))
                primera_hablada.set()
                return True

            def callar(self):
                pass

        cola = hablar.ColaHabla(VozGrabadora())
        cola.alimentar("Hola, ya estoy ")
        cola.alimentar("viendo tu pantalla. ")
        # Debe disparar la primera frase SIN haber llamado finalizar()
        self.assertTrue(primera_hablada.wait(timeout=1.5), "No empezó a hablar antes de finalizar()")
        self.assertTrue(cola.hablo)
        cola.alimentar("Abriendo el navegador")
        self.assertTrue(cola.finalizar())
        self.assertEqual(dicho, ["Hola, ya estoy viendo tu pantalla.", "Abriendo el navegador."])

    def test_no_lee_nada_despues_de_pantalla(self):
        dicho: list[str] = []

        class VozGrabadora:
            motor = "edge"

            def decir(self, texto, parar=lambda: False):
                dicho.append(para_hablar(texto))
                return True

            def callar(self):
                pass

        cola = hablar.ColaHabla(VozGrabadora())
        cola.alimentar("Tienes dos archivos listos. ")
        cola.alimentar("Te los muestro ahora.\n[pan")
        cola.alimentar("talla]\nsecretos.txt\ncomando --peligroso")
        cola.alimentar(" esto tampoco se lee.")
        self.assertTrue(cola.finalizar())

        completo = " ".join(dicho)
        self.assertIn("Tienes dos archivos listos.", completo)
        self.assertIn("Te los muestro ahora.", completo)
        self.assertNotIn("secretos", completo)
        self.assertNotIn("comando", completo)
        self.assertNotIn("pantalla", completo.lower())

    def test_interrupcion_por_parar_y_por_callar(self):
        en_curso = threading.Event()
        callada = threading.Event()

        class VozLenta:
            motor = "edge"

            def decir(self, texto, parar=lambda: False):
                en_curso.set()
                inicio = time.monotonic()
                while time.monotonic() - inicio < 5.0:
                    if parar() or callada.is_set():
                        return False
                    time.sleep(0.02)
                return True

            def callar(self):
                callada.set()

        # Caso 1: interrumpir con callar()
        cola1 = hablar.ColaHabla(VozLenta())
        cola1.alimentar("Una frase bastante larga para empezar. ")
        self.assertTrue(en_curso.wait(timeout=1.5))
        cola1.callar()
        self.assertFalse(cola1.finalizar())
        self.assertTrue(callada.is_set())

        # Caso 2: interrumpir con parar()
        en_curso.clear()
        callada.clear()
        detener = {"activo": False}
        cola2 = hablar.ColaHabla(VozLenta(), parar=lambda: detener["activo"])
        cola2.alimentar("Otra frase suficientemente larga. ")
        self.assertTrue(en_curso.wait(timeout=1.5))
        detener["activo"] = True
        self.assertFalse(cola2.finalizar())

    def test_motor_ninguno_es_noop_rapido(self):
        voz = hablar.Voz("ninguno")
        cola = voz.crear_cola()
        cola.alimentar("Hola mundo. Esto no debería sintetizarse.")
        self.assertTrue(cola.finalizar())
        self.assertFalse(cola.hablo)

    def test_prefetch_edge_win_reproduce_en_orden(self):
        """Comprueba que en modo nativo Windows se sintetiza por adelantado mientras suena la frase anterior."""
        registro: list[str] = []
        primera_en_reproduccion = threading.Event()
        segunda_sintetizada = threading.Event()

        voz = hablar.Voz("edge")

        def sint_falso(texto: str) -> bytes:
            registro.append(f"sint:{texto}")
            if "Segunda" in texto:
                segunda_sintetizada.set()
            return texto.encode("utf-8")

        def dec_falso(datos: bytes):
            return (datos, 24000)

        def rep_falso(datos: bytes, parar, decodificado=None) -> bool:
            texto = datos.decode("utf-8")
            registro.append(f"rep_ini:{texto}")
            if "Primera" in texto:
                primera_en_reproduccion.set()
                segunda_sintetizada.wait(timeout=1.5)
            registro.append(f"rep_fin:{texto}")
            return True

        with (
            patch.object(hablar, "ES_WINDOWS", True),
            patch.object(hablar, "_disponible", return_value=None),
            patch.object(voz, "_sintetizar_edge", side_effect=sint_falso),
            patch.object(voz, "_decodificar_win", side_effect=dec_falso),
            patch.object(voz, "_reproducir_win", side_effect=rep_falso),
        ):
            cola = voz.crear_cola()
            cola.alimentar("Primera frase larga. Segunda frase larga. ")
            self.assertTrue(primera_en_reproduccion.wait(timeout=1.5))
            self.assertTrue(segunda_sintetizada.wait(timeout=1.5))
            self.assertTrue(cola.finalizar())

        self.assertEqual(registro.index("sint:Primera frase larga."), 0)
        self.assertLess(registro.index("sint:Segunda frase larga."), registro.index("rep_fin:Primera frase larga."))
        self.assertLess(registro.index("rep_fin:Primera frase larga."), registro.index("rep_ini:Segunda frase larga."))


if __name__ == "__main__":
    unittest.main()
