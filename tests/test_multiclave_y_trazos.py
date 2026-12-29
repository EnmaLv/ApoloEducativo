"""Pruebas de claves múltiples con failover, contexto reciente, edición incremental y trazos GUI."""
from __future__ import annotations

import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import entorno  # noqa: F401
from openai import APIError

from asistente import llm
from asistente.config import obtener_claves
from asistente.escritorio import accion
from asistente.escritorio.accesibilidad import ElementoUI, TablaElementos
from asistente.escritorio.accion import (
    AccionAbortada,
    FRENO,
    OUR_TAG,
    _KEYEVENTF_KEYUP,
    _KEYEVENTF_UNICODE,
    _MOUSEEVENTF_LEFTDOWN,
    _MOUSEEVENTF_LEFTUP,
    _VK_BACK,
    _VK_RETURN,
    arrastrar_punto,
    calcular_edicion_incremental,
    dibujar_trazo,
    sincronizar_texto_incremental,
)
from asistente.escritorio.captura import Fotograma
from asistente.herramientas import Contexto, REGISTRO
from asistente.herramientas import pantalla as herr_pantalla
from asistente.llm import (
    CadenaLLM,
    ErrorLLM,
    REPOSO,
    REPOSO_CUOTA,
    _familia_proveedor,
    _limpiar,
    resumir_contexto_reciente,
)


def _error_api(codigo: int, mensaje: str = "error") -> APIError:
    err = APIError(message=mensaje, request=SimpleNamespace(headers={}), body=None)
    err.status_code = codigo
    return err


def _resp_msg(content: str = "", tool_calls: list[dict] | None = None):
    payload: dict = {"role": "assistant", "content": content}
    if tool_calls is not None:
        payload["tool_calls"] = tool_calls

    class _MsgFalso:
        def model_dump(self, exclude_none: bool = False):
            return dict(payload)

    return SimpleNamespace(choices=[SimpleNamespace(message=_MsgFalso())])


def _chunk_texto(texto: str):
    return SimpleNamespace(
        choices=[SimpleNamespace(delta=SimpleNamespace(content=texto, tool_calls=None))]
    )


def _cliente_falso(crear_fn):
    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=crear_fn)))


class TestObtenerClaves(unittest.TestCase):
    def test_clave_unica_y_vacia(self):
        self.assertEqual(obtener_claves("GEMINI_API_KEY", {}), [])
        self.assertEqual(obtener_claves("GEMINI_API_KEY", {"GEMINI_API_KEY": "   "}), [])
        self.assertEqual(obtener_claves("GEMINI_API_KEY", {"GEMINI_API_KEY": "clave-a"}), ["clave-a"])

    def test_separadores_comillas_espacios_y_deduplicacion(self):
        env = {
            "GEMINI_API_KEY": '  "clave-1" , \'clave-2\'; clave-1\n  clave-3 ; \n"clave-2",  '
        }
        self.assertEqual(
            obtener_claves("GEMINI_API_KEY", env),
            ["clave-1", "clave-2", "clave-3"],
        )

    def test_lee_os_environ_por_defecto(self):
        with patch.dict(os.environ, {"TEST_MULTI_KEY": "k1,k2;k3"}, clear=False):
            self.assertEqual(obtener_claves("TEST_MULTI_KEY"), ["k1", "k2", "k3"])


class TestMultiClaveFailover(unittest.TestCase):
    def test_familia_y_limpiar_preserva_extras_en_misma_familia(self):
        self.assertEqual(_familia_proveedor("gemini"), "gemini")
        self.assertEqual(_familia_proveedor("gemini#1"), "gemini")
        self.assertEqual(_familia_proveedor("gemini#2"), "gemini")
        self.assertEqual(_familia_proveedor("groq#1"), "groq")

        historial = [
            {"role": "user", "content": "abre paint"},
            {
                "role": "assistant",
                "_proveedor": "gemini#1",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "extra_content": {"google": {"thought_signature": "sig-abc"}},
                        "function": {"name": "ver_pantalla", "arguments": "{}"},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_1", "content": "Ventana Paint"},
        ]

        misma_familia = _limpiar(historial, "gemini#2")
        self.assertIn("extra_content", misma_familia[1]["tool_calls"][0])
        self.assertEqual(
            misma_familia[1]["tool_calls"][0]["extra_content"],
            {"google": {"thought_signature": "sig-abc"}},
        )
        self.assertTrue(all("_proveedor" not in m for m in misma_familia))

        otra_familia = _limpiar(historial, "groq")
        self.assertNotIn("extra_content", otra_familia[1]["tool_calls"][0])

    def test_init_slot_unico_mantiene_nombre_y_multiclave_numera(self):
        proveedores_prueba = [
            {
                "nombre": "gemini",
                "base_url": "https://example.invalid/openai/",
                "clave": "GEMINI_API_KEY",
                "modelo": "gemini-test",
            }
        ]
        creados: list[str] = []

        def _openai_falso(api_key, base_url, timeout, max_retries):
            creados.append(api_key)
            return SimpleNamespace(api_key=api_key)

        with patch.object(llm, "PROVEEDORES", proveedores_prueba), patch.object(
            llm, "OpenAI", side_effect=_openai_falso
        ):
            with patch.dict(os.environ, {"GEMINI_API_KEY": "solo-una"}, clear=False):
                c1 = CadenaLLM()
            self.assertEqual([n for n, _, _ in c1.clientes], ["gemini"])

            creados.clear()
            with patch.dict(os.environ, {"GEMINI_API_KEY": "k1,k2,k3"}, clear=False):
                c3 = CadenaLLM()
            self.assertEqual([n for n, _, _ in c3.clientes], ["gemini#1", "gemini#2", "gemini#3"])
            self.assertEqual(creados, ["k1", "k2", "k3"])

    def test_failover_completar_preserva_historial_y_thought_signature(self):
        proveedores_prueba = [
            {
                "nombre": "gemini",
                "base_url": "https://example.invalid/openai/",
                "clave": "GEMINI_API_KEY",
                "modelo": "gemini-test",
            }
        ]
        recibidos_k2: list[list[dict]] = []
        turno = {"n": 0}

        def _crear_k1(**kwargs):
            turno["n"] += 1
            if turno["n"] == 1:
                return _resp_msg(
                    content="",
                    tool_calls=[
                        {
                            "id": "tc1",
                            "type": "function",
                            "extra_content": {"google": {"thought_signature": "sig-turno-1"}},
                            "function": {"name": "ver_pantalla", "arguments": "{}"},
                        }
                    ],
                )
            raise _error_api(429, "Resource exhausted: quota exceeded for key SECRET_KEY_1")

        def _crear_k2(**kwargs):
            recibidos_k2.append(kwargs["messages"])
            return _resp_msg(content="Ya veo tu pantalla.")

        def _crear_k3(**kwargs):
            raise AssertionError("No debería llegar a gemini#3 cuando gemini#2 responde bien")

        mapa_clientes = {
            "SECRET_KEY_1": _cliente_falso(_crear_k1),
            "SECRET_KEY_2": _cliente_falso(_crear_k2),
            "SECRET_KEY_3": _cliente_falso(_crear_k3),
        }

        with patch.object(llm, "PROVEEDORES", proveedores_prueba), patch.object(
            llm, "OpenAI", side_effect=lambda api_key, **kw: mapa_clientes[api_key]
        ), patch.object(llm, "registrar") as mock_reg, patch.dict(
            os.environ,
            {"GEMINI_API_KEY": "SECRET_KEY_1, SECRET_KEY_2, SECRET_KEY_3"},
            clear=False,
        ):
            cadena = CadenaLLM()
            mensajes = [{"role": "user", "content": "Mira la pantalla"}]
            r1 = cadena.completar(mensajes, [])
            self.assertEqual(r1["_proveedor"], "gemini#1")

            mensajes.append(r1)
            mensajes.append({"role": "tool", "tool_call_id": "tc1", "content": "Paint abierto"})
            mensajes.append({"role": "user", "content": "¿Qué ves?"})

            antes = time.time()
            r2 = cadena.completar(mensajes, [])

        self.assertEqual(r2["_proveedor"], "gemini#2")
        self.assertEqual(r2["content"], "Ya veo tu pantalla.")
        self.assertEqual(len(recibidos_k2), 1)
        self.assertEqual(len(recibidos_k2[0]), 4)
        self.assertEqual(recibidos_k2[0][0]["content"], "Mira la pantalla")
        self.assertEqual(recibidos_k2[0][3]["content"], "¿Qué ves?")
        self.assertEqual(
            recibidos_k2[0][1]["tool_calls"][0]["extra_content"],
            {"google": {"thought_signature": "sig-turno-1"}},
        )
        # Cooldown de cuota largo (>= REPOSO_CUOTA)
        self.assertGreaterEqual(cadena.en_reposo["gemini#1"], antes + REPOSO_CUOTA - 5)
        # La clave secreta nunca aparece en el registro
        for call in mock_reg.call_args_list:
            self.assertNotIn("SECRET_KEY_1", str(call))

    def test_failover_completar_stream_preserva_contexto_y_oculta_claves(self):
        proveedores_prueba = [
            {
                "nombre": "gemini",
                "base_url": "https://example.invalid/openai/",
                "clave": "GEMINI_API_KEY",
                "modelo": "gemini-test",
            }
        ]
        recibidos_k2: list[list[dict]] = []

        def _crear_k1(**kwargs):
            raise _error_api(429, "Quota exceeded for key TOPSECRET_G1")

        def _crear_k2(**kwargs):
            recibidos_k2.append(kwargs["messages"])
            return iter([_chunk_texto("Continuando "), _chunk_texto("sin perder contexto.")])

        def _crear_k3(**kwargs):
            raise AssertionError("No debería invocarse gemini#3")

        mapa_clientes = {
            "TOPSECRET_G1": _cliente_falso(_crear_k1),
            "TOPSECRET_G2": _cliente_falso(_crear_k2),
            "TOPSECRET_G3": _cliente_falso(_crear_k3),
        }
        historial = [
            {"role": "user", "content": "Turno uno"},
            {
                "role": "assistant",
                "_proveedor": "gemini#1",
                "content": "Listo",
                "tool_calls": [
                    {
                        "id": "c1",
                        "type": "function",
                        "extra_content": {"google": {"thought_signature": "sig-stream"}},
                        "function": {"name": "info_sistema", "arguments": "{}"},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "c1", "content": "Windows 11"},
            {"role": "user", "content": "Turno dos"},
        ]
        deltas: list[str] = []

        with patch.object(llm, "PROVEEDORES", proveedores_prueba), patch.object(
            llm, "OpenAI", side_effect=lambda api_key, **kw: mapa_clientes[api_key]
        ), patch.object(llm, "registrar") as mock_reg, patch.dict(
            os.environ,
            {"GEMINI_API_KEY": "TOPSECRET_G1,TOPSECRET_G2,TOPSECRET_G3"},
            clear=False,
        ):
            cadena = CadenaLLM()
            antes = time.time()
            resp = cadena.completar_stream(historial, [], al_texto=deltas.append)

        self.assertEqual(resp["_proveedor"], "gemini#2")
        self.assertEqual(resp["content"], "Continuando sin perder contexto.")
        self.assertEqual(deltas, ["Continuando ", "sin perder contexto."])
        self.assertEqual(len(recibidos_k2[0]), 4)
        self.assertEqual(
            recibidos_k2[0][1]["tool_calls"][0]["extra_content"],
            {"google": {"thought_signature": "sig-stream"}},
        )
        self.assertGreaterEqual(cadena.en_reposo["gemini#1"], antes + REPOSO_CUOTA - 5)
        for call in mock_reg.call_args_list:
            self.assertNotIn("TOPSECRET_G1", str(call))

    def test_reposo_corto_para_error_transitorio_y_scrub_en_error_llm(self):
        proveedores_prueba = [
            {
                "nombre": "gemini",
                "base_url": "https://example.invalid/openai/",
                "clave": "GEMINI_API_KEY",
                "modelo": "gemini-test",
            }
        ]

        def _crear_500(**kwargs):
            raise _error_api(500, "internal failure near KEY_ULTRA_SECRET")

        with patch.object(llm, "PROVEEDORES", proveedores_prueba), patch.object(
            llm, "OpenAI", return_value=_cliente_falso(_crear_500)
        ), patch.object(llm, "registrar"), patch.dict(
            os.environ, {"GEMINI_API_KEY": "KEY_ULTRA_SECRET"}, clear=False
        ):
            cadena = CadenaLLM()
            antes = time.time()
            with self.assertRaises(ErrorLLM) as ctx_err:
                cadena.completar([{"role": "user", "content": "hola"}], [])

        self.assertNotIn("KEY_ULTRA_SECRET", str(ctx_err.exception))
        self.assertIn("[clave-oculta]", str(ctx_err.exception))
        delta_reposo = cadena.en_reposo["gemini"] - antes
        self.assertGreaterEqual(delta_reposo, REPOSO - 5)
        self.assertLess(delta_reposo, REPOSO_CUOTA - 100)


class TestResumirContexto(unittest.TestCase):
    def test_vacio(self):
        self.assertEqual(resumir_contexto_reciente([]), "")
        self.assertEqual(resumir_contexto_reciente([{"role": "system", "content": "sys"}]), "")

    def test_formato_openai_y_multimodal(self):
        msgs = [
            {"role": "system", "content": "Reglas internas"},
            {"role": "user", "content": "Hola Apolo"},
            {"role": "assistant", "content": "Hola, ¿qué necesitas?"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "1"}]},
            {"role": "tool", "content": "salida cruda"},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Mira esto"},
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AAA"}},
                ],
                "_efimero_imagen": True,
            },
            {"role": "user", "content": "Abre mi calendario"},
        ]
        resumen = resumir_contexto_reciente(msgs)
        self.assertTrue(
            resumen.startswith("## Contexto reciente de esta conversación (continúa con naturalidad desde aquí)")
        )
        self.assertIn("- Usuario: Hola Apolo", resumen)
        self.assertIn("- Asistente: Hola, ¿qué necesitas?", resumen)
        self.assertIn("- Usuario: Abre mi calendario", resumen)
        self.assertNotIn("Reglas internas", resumen)
        self.assertNotIn("salida cruda", resumen)
        self.assertNotIn("Mira esto", resumen)

    def test_formato_historial_y_limites(self):
        pagina = [
            {"rol": "usuario", "texto": f"Mensaje {i}"} if i % 2 == 0 else {"rol": "asistente", "texto": f"Respuesta {i}"}
            for i in range(10)
        ]
        resumen = resumir_contexto_reciente(pagina, max_mensajes=3, max_chars=2400)
        self.assertNotIn("Mensaje 0", resumen)
        self.assertIn("- Asistente: Respuesta 7", resumen)
        self.assertIn("- Usuario: Mensaje 8", resumen)
        self.assertIn("- Asistente: Respuesta 9", resumen)

        corto = resumir_contexto_reciente(pagina, max_mensajes=10, max_chars=130)
        self.assertLessEqual(len(corto), 130)
        self.assertIn("Respuesta 9", corto)


class TestEdicionIncremental(unittest.TestCase):
    def setUp(self):
        FRENO.armar()

    def test_calcular_edicion_incremental_casos(self):
        self.assertEqual(calcular_edicion_incremental("Hola mundo", "Hola mundo cruel"), (0, " cruel"))
        self.assertEqual(
            calcular_edicion_incremental("Nos vemos el martes", "Nos vemos el jueves a las 5"),
            (6, "jueves a las 5"),
        )
        self.assertEqual(calcular_edicion_incremental("Hola ya termine", "Hola"), (11, ""))
        self.assertEqual(calcular_edicion_incremental("igual", "igual"), (0, ""))
        self.assertEqual(calcular_edicion_incremental("a\r\nb", "a\nb\nc"), (0, "\nc"))

    def test_sincronizar_texto_incremental_windows(self):
        eventos: list[tuple[str, int]] = []

        def _fake_send(evs):
            for ev in evs:
                if ev.type == 1 and not (ev.u.ki.dwFlags & _KEYEVENTF_KEYUP):
                    if ev.u.ki.dwFlags & _KEYEVENTF_UNICODE:
                        eventos.append(("CHAR", ev.u.ki.wScan))
                    else:
                        eventos.append(("VK", ev.u.ki.wVk))
            return len(evs)

        with patch.object(accion, "ES_WINDOWS", True), patch.object(
            FRENO, "iniciar"
        ), patch.object(accion, "_enviar_inputs", side_effect=_fake_send), patch.object(
            accion.time, "sleep"
        ):
            # 1) Append puro -> cero backspaces
            estado = sincronizar_texto_incremental("Hola mundo", "Hola mundo cruel")
            self.assertEqual(estado, "Hola mundo cruel")
            self.assertEqual([k for k in eventos if k == ("VK", _VK_BACK)], [])
            self.assertEqual(
                "".join(chr(v) for t, v in eventos if t == "CHAR"),
                " cruel",
            )

            # 2) Autocorrección en mitad de frase
            eventos.clear()
            estado = sincronizar_texto_incremental("Nos vemos el martes", "Nos vemos el jueves a las 5")
            self.assertEqual(estado, "Nos vemos el jueves a las 5")
            self.assertEqual(len([k for k in eventos if k == ("VK", _VK_BACK)]), 6)
            self.assertEqual(
                "".join(chr(v) for t, v in eventos if t == "CHAR"),
                "jueves a las 5",
            )

            # 3) Rollback de frase de cierre
            eventos.clear()
            estado = sincronizar_texto_incremental("Hola ya termine", "Hola")
            self.assertEqual(estado, "Hola")
            self.assertEqual(len([k for k in eventos if k == ("VK", _VK_BACK)]), 11)
            self.assertEqual([v for t, v in eventos if t == "CHAR"], [])

            # 4) Multilínea \r\n -> \n envía VK_RETURN
            eventos.clear()
            estado = sincronizar_texto_incremental("uno", "uno\r\ndos")
            self.assertEqual(estado, "uno\ndos")
            self.assertEqual(eventos[0], ("VK", _VK_RETURN))
            self.assertEqual(
                "".join(chr(v) for t, v in eventos if t == "CHAR"),
                "dos",
            )

            # 5) Sin cambios -> no-op
            eventos.clear()
            estado = sincronizar_texto_incremental("igual", "igual")
            self.assertEqual(estado, "igual")
            self.assertEqual(eventos, [])


class TestArrastreYTrazos(unittest.TestCase):
    def setUp(self):
        FRENO.armar()

    def test_arrastrar_y_trazo_validan_minimo_puntos(self):
        with self.assertRaises(ValueError):
            dibujar_trazo([(10, 10)])
        with self.assertRaises(ValueError):
            dibujar_trazo([])

    def test_arrastrar_punto_envia_down_movimientos_y_up(self):
        flags_raton: list[int] = []
        movimientos: list[tuple[int, int]] = []

        def _fake_send(evs):
            for ev in evs:
                if ev.type == 0:
                    flags_raton.append(ev.u.mi.dwFlags)
            return len(evs)

        with patch.object(accion, "ES_WINDOWS", True), patch.object(
            accion, "asegurar_dpi"
        ), patch.object(FRENO, "iniciar"), patch.object(
            accion, "_enviar_inputs", side_effect=_fake_send
        ), patch.object(
            accion, "mover_cursor", side_effect=lambda x, y: movimientos.append((x, y))
        ), patch.object(accion.time, "sleep"):
            res = arrastrar_punto(100, 100, 200, 300, boton="izquierdo", pasos=4, duracion=0.04)

        self.assertIn("Arrastre izquierdo", res)
        self.assertEqual(flags_raton, [_MOUSEEVENTF_LEFTDOWN, _MOUSEEVENTF_LEFTUP])
        self.assertEqual(movimientos[0], (100, 100))
        self.assertEqual(movimientos[-1], (200, 300))
        self.assertEqual(len(movimientos), 5)

    def test_freno_a_mitad_de_arrastre_siempre_suelta_boton(self):
        eventos_raton: list[tuple[int, int]] = []
        movimientos = {"n": 0}

        def _fake_send(evs):
            for ev in evs:
                if ev.type == 0:
                    eventos_raton.append((ev.u.mi.dwFlags, ev.u.mi.dwExtraInfo))
            return len(evs)

        def _fake_mover(x, y):
            movimientos["n"] += 1
            if movimientos["n"] == 3:
                FRENO.disparar()
            FRENO.verificar()

        with patch.object(accion, "ES_WINDOWS", True), patch.object(
            accion, "asegurar_dpi"
        ), patch.object(FRENO, "iniciar"), patch.object(
            accion, "_enviar_inputs", side_effect=_fake_send
        ), patch.object(accion, "mover_cursor", side_effect=_fake_mover), patch.object(
            accion.time, "sleep"
        ):
            with self.assertRaises(AccionAbortada):
                arrastrar_punto(0, 0, 500, 500, boton="izquierdo", pasos=10, duracion=0.05)

        self.assertEqual(
            eventos_raton,
            [(_MOUSEEVENTF_LEFTDOWN, OUR_TAG), (_MOUSEEVENTF_LEFTUP, OUR_TAG)],
        )

    def test_freno_a_mitad_de_dibujar_trazo_siempre_suelta_boton(self):
        eventos_raton: list[int] = []
        movimientos = {"n": 0}

        def _fake_send(evs):
            for ev in evs:
                if ev.type == 0:
                    eventos_raton.append(ev.u.mi.dwFlags)
            return len(evs)

        def _fake_mover(x, y):
            movimientos["n"] += 1
            if movimientos["n"] == 2:
                FRENO.disparar()

        with patch.object(accion, "ES_WINDOWS", True), patch.object(
            accion, "asegurar_dpi"
        ), patch.object(FRENO, "iniciar"), patch.object(
            accion, "_enviar_inputs", side_effect=_fake_send
        ), patch.object(accion, "mover_cursor", side_effect=_fake_mover), patch.object(
            accion.time, "sleep"
        ):
            with self.assertRaises(AccionAbortada):
                dibujar_trazo([(10, 10), (100, 10), (100, 100)], boton="izquierdo", duracion_segmento=0.02)

        self.assertEqual(eventos_raton, [_MOUSEEVENTF_LEFTDOWN, _MOUSEEVENTF_LEFTUP])

    def test_herramienta_arrastrar_en_pantalla(self):
        self.assertIn("arrastrar_en_pantalla", REGISTRO)
        ctx = Contexto(confirmar=lambda _: True)
        herr_pantalla.ULTIMO_FOTOGRAMA = Fotograma(
            jpeg=b"\xff\xd8FAKE",
            ancho=1280,
            alto=720,
            origen_x=0,
            origen_y=0,
            ancho_real=1920,
            alto_real=1080,
            marca=1.0,
            miniatura=bytes(1024),
        )
        herr_pantalla.ULTIMA_TABLA = TablaElementos(
            ventana_titulo="Paint",
            proceso="mspaint.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={
                1: ElementoUI(1, "Botón", "Origen", "", (100, 100, 40, 40)),
                2: ElementoUI(2, "Botón", "Destino", "", (300, 200, 40, 40)),
            },
        )

        # 1) Por coordenadas escaladas desde ULTIMO_FOTOGRAMA (1280x720 -> 1920x1080, factor 1.5)
        with patch.object(herr_pantalla, "arrastrar_punto", return_value="Arrastre OK") as mock_arr, patch.object(
            herr_pantalla, "registrar"
        ):
            r1 = herr_pantalla.arrastrar_en_pantalla(ctx, x1=100, y1=200, x2=640, y2=360, pasos=10)
        self.assertEqual(r1, "Arrastre OK")
        mock_arr.assert_called_once_with(150, 300, 960, 540, boton="izquierdo", pasos=10)

        # 2) Entre objetivos #N
        with patch.object(herr_pantalla, "arrastrar_punto", return_value="Arrastre obj OK") as mock_arr2, patch.object(
            herr_pantalla, "registrar"
        ):
            r2 = herr_pantalla.arrastrar_en_pantalla(ctx, desde_objetivo="#1", hasta_objetivo="#2")
        self.assertEqual(r2, "Arrastre obj OK")
        mock_arr2.assert_called_once_with(120, 120, 320, 220, boton="izquierdo", pasos=16)

        # 3) Trazo multipunto escalado y acotado a los píxeles válidos del monitor (0..1919, 0..1079)
        with patch.object(herr_pantalla, "dibujar_trazo", return_value="Trazo OK") as mock_tr, patch.object(
            herr_pantalla, "registrar"
        ):
            r3 = herr_pantalla.arrastrar_en_pantalla(
                ctx, puntos=[[0, 0], [640, 360], [1280, 720]], boton="derecho"
            )
        self.assertEqual(r3, "Trazo OK")
        mock_tr.assert_called_once_with([(0, 0), (960, 540), (1919, 1079)], boton="derecho")

        # 4) Captura AccionAbortada en texto limpio
        with patch.object(
            herr_pantalla,
            "arrastrar_punto",
            side_effect=AccionAbortada("Detenido por emergencia (Esc dos veces)."),
        ), patch.object(herr_pantalla, "registrar"):
            r4 = herr_pantalla.arrastrar_en_pantalla(ctx, x1=10, y1=10, x2=50, y2=50)
        self.assertIn("emergencia", r4)


if __name__ == "__main__":
    unittest.main()
