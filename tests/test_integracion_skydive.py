"""Pruebas de integración de extremo a extremo para Apolo 2.0 (Skydive Mode).

Verifican que todas las piezas trabajen juntas sin red, sin micrófono y sin GUI real:
  1. Registro unificado de herramientas de pantalla, sistema y archivos.
  2. Comandos instantáneos (<1 ms) sin invocar al LLM + respaldo al LLM si la app no existe.
  3. Flujo multimodal YouTube (`ver_pantalla` -> `image_url` efímera -> `hacer_clic`).
  4. Streaming LLM -> `ColaHabla` en `SesionVoz.atender` (habla frase 1 antes de terminar frase 2).
  5. Respaldo limpio de `modo_live` / `modo_voz` a `SesionVoz` sin cerrar `Burbuja` antes de tiempo.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import entorno  # noqa: E402, F401
from entorno import TMP  # noqa: E402

from asistente import __main__ as cli  # noqa: E402
from asistente import config, herramientas  # noqa: E402
from asistente.agente import Agente  # noqa: E402
from asistente.escritorio import accion  # noqa: E402
from asistente.escritorio.accesibilidad import ElementoUI, TablaElementos  # noqa: E402
from asistente.escritorio.captura import Fotograma  # noqa: E402
from asistente.herramientas import REGISTRO, pantalla as herr_pantalla, sistema  # noqa: E402
from asistente.voz import ErrorVoz  # noqa: E402
from asistente.voz.hablar import ColaHabla  # noqa: E402
from asistente.voz.sesion import Eventos, SesionVoz  # noqa: E402
from asistente.voz.texto import para_hablar  # noqa: E402

HOME = Path(TMP)


def _pedir(nombre: str, call_id: str, **args) -> dict:
    return {
        "role": "assistant",
        "content": "",
        "_proveedor": "falso-stream",
        "tool_calls": [
            {
                "id": call_id,
                "type": "function",
                "function": {"name": nombre, "arguments": json.dumps(args)},
            }
        ],
    }


class LLMProhibido:
    """Falla si el agente intenta consultar al LLM cuando debía resolver en local."""

    def __init__(self) -> None:
        self.llamadas = 0
        self.ultimo = None

    def completar(self, mensajes, esquemas):
        self.llamadas += 1
        raise AssertionError("No debió llamarse a llm.completar()")

    def completar_stream(self, mensajes, esquemas, al_texto=None):
        self.llamadas += 1
        raise AssertionError("No debió llamarse a llm.completar_stream()")


class LLMStreamGuion:
    """Simula `CadenaLLM.completar_stream` paso a paso registrando los mensajes recibidos."""

    def __init__(self, pasos: list) -> None:
        self._pasos = list(pasos)
        self.recibidos: list[list[dict]] = []
        self.ultimo = "falso-stream"

    def completar(self, mensajes, esquemas):
        return self.completar_stream(mensajes, esquemas, al_texto=None)

    def completar_stream(self, mensajes, esquemas, al_texto=None):
        self.recibidos.append(mensajes)
        paso = self._pasos.pop(0)
        if callable(paso):
            return paso(mensajes, esquemas, al_texto)
        if al_texto is not None and paso.get("content"):
            al_texto(paso["content"])
        return paso


class VozConCola:
    """Doble de `Voz` que soporta `crear_cola` para pruebas de streaming TTS."""

    motor = "edge"

    def __init__(self, al_decir=None) -> None:
        self.dicho: list[str] = []
        self.callada = False
        self._al_decir = al_decir

    def decir(self, texto: str, parar=lambda: False) -> bool:
        limpio = para_hablar(texto)
        self.dicho.append(limpio)
        if self._al_decir is not None:
            self._al_decir(limpio)
        return True

    def callar(self) -> None:
        self.callada = True

    def crear_cola(self, parar=lambda: False) -> ColaHabla:
        return ColaHabla(self, parar=parar)


class BurbujaEspia:
    activa = True
    modo = "ventana"

    def __init__(self) -> None:
        self.estados: list[tuple[str, dict]] = []
        self.cierres = 0

    def mostrar(self, estado: str, **datos) -> None:
        self.estados.append((estado, datos))

    def ocultar(self, espera: float = 0) -> None:
        self.estados.append(("oculto", {"espera": espera}))

    def cerrar(self) -> None:
        self.cierres += 1
        self.activa = False


class ChatEspia:
    abierta = False

    def __init__(self, *args, **kwargs) -> None:
        self.enviado: list[dict] = []
        self.cierres = 0

    def abrir(self) -> bool:
        self.abierta = True
        return True

    def enviar(self, **mensaje) -> None:
        self.enviado.append(mensaje)

    def cerrar(self) -> None:
        self.cierres += 1


class MicSimple:
    def descripcion(self) -> str:
        return "micrófono-falso"

    def medir_ruido(self, segundos: float = 0.6) -> float:
        return 50.0

    def tono(self, tipo: str) -> None:
        pass

    def grabar(self, parar=lambda: False):
        return None


class TestIntegracionSkydive(unittest.TestCase):
    def test_1_herramientas_cargar_registra_gui_sistema_y_archivos(self) -> None:
        herramientas.cargar()
        esperadas_gui = {
            "ver_pantalla",
            "hacer_clic",
            "escribir_en_pantalla",
            "presionar_tecla",
            "desplazar_pantalla",
        }
        esperadas_base = {
            "ejecutar_comando",
            "abrir",
            "abrir_aplicacion",
            "leer_archivo",
            "buscar_archivos",
        }
        registradas = set(REGISTRO.keys())
        self.assertTrue(esperadas_gui.issubset(registradas), f"Faltan herramientas GUI: {esperadas_gui - registradas}")
        self.assertTrue(esperadas_base.issubset(registradas), f"Faltan herramientas base: {esperadas_base - registradas}")

    def test_2_comandos_instantaneos_cero_llm_y_respaldo_si_app_no_existe(self) -> None:
        llm = LLMProhibido()
        avisos: list[tuple[str, str]] = []
        agente = Agente(llm, confirmar=lambda _: True, avisar=lambda n, r: avisos.append((n, r)))

        with (
            patch.object(accion.FRENO, "armar") as mock_armar,
            patch.object(accion, "desplazar", return_value="Scroll OK") as mock_scroll,
            patch.object(accion, "presionar_combinacion", return_value="Tecla OK") as mock_tecla,
            patch.object(sistema, "abrir", return_value="Abierto: https://youtube.com") as mock_abrir,
        ):
            r_scroll = agente.turno("baja un poco")
            r_tab = agente.turno("siguiente pestaña")
            r_url = agente.turno("abre youtube.com")

        self.assertEqual(llm.llamadas, 0)
        self.assertEqual(r_scroll, "Bajando.")
        self.assertEqual(r_tab, "Pestaña siguiente.")
        self.assertEqual(r_url, "Abriendo.")
        mock_scroll.assert_called_once_with(dy_lineas=-2, dx_lineas=0)
        mock_tecla.assert_called_once_with("ctrl+tab")
        mock_abrir.assert_called_once_with(agente.ctx, "https://youtube.com")
        self.assertEqual(mock_armar.call_count, 2)
        self.assertEqual([a[0] for a in avisos], ["instantaneo:scroll", "instantaneo:tecla", "instantaneo:abrir"])

        # Carpeta común del home ("abre descargas") se abre directo con sistema.abrir
        carpeta_desc = HOME / "Downloads"
        carpeta_desc.mkdir(exist_ok=True)
        with (
            patch("asistente.agente.HOME", HOME),
            patch.object(sistema, "abrir", return_value=f"Abierto: {carpeta_desc}") as mock_abrir_dir,
        ):
            r_dir = agente.turno("abre descargas")
        self.assertEqual(r_dir, "Abriendo.")
        self.assertEqual(llm.llamadas, 0)
        mock_abrir_dir.assert_called_once_with(agente.ctx, str(carpeta_desc))

        # Si abrir_aplicacion no encuentra la app, delega al LLM en vez de fallar en instantáneo
        llm_respaldo = LLMStreamGuion([{"role": "assistant", "content": "No la encontré instalada.", "_proveedor": "falso"}])
        agente2 = Agente(llm_respaldo, confirmar=lambda _: True)
        with patch.object(sistema, "abrir_aplicacion", return_value="No encontré ninguna aplicación instalada que coincida con «appinventada»."):
            r_fallback = agente2.turno("abre appinventada")
        self.assertEqual(r_fallback, "No la encontré instalada.")
        self.assertEqual(len(llm_respaldo.recibidos), 1)

    def test_3_flujo_multimodal_youtube_sin_engordar_historial(self) -> None:
        fake_jpeg = b"\xff\xd8\xff\xe0FAKE_YOUTUBE_SCREEN\xff\xd9"
        tabla_yt = TablaElementos(
            ventana_titulo="YouTube - Chrome",
            proceso="chrome.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={
                1: ElementoUI(1, "Campo de texto", "Buscar", "", (400, 80, 500, 40)),
                2: ElementoUI(2, "Enlace", "Tutorial Rust desde cero", "", (300, 260, 420, 60)),
            },
        )
        foto_yt = Fotograma(
            jpeg=fake_jpeg,
            ancho=1280,
            alto=720,
            origen_x=0,
            origen_y=0,
            ancho_real=1920,
            alto_real=1080,
            marca=1.0,
            miniatura=bytes(1024),
        )

        deltas_recibidos: list[str] = []

        def paso_final(mensajes, esquemas, al_texto):
            for trozo in ("Listo, ", "ya abrí el video de Rust."):
                if al_texto:
                    al_texto(trozo)
            return {
                "role": "assistant",
                "content": "Listo, ya abrí el video de Rust.",
                "_proveedor": "falso-stream",
            }

        llm = LLMStreamGuion([
            _pedir("ver_pantalla", "c1", incluir_imagen=True),
            _pedir("hacer_clic", "c2", objetivo="#2"),
            paso_final,
        ])
        agente = Agente(llm, confirmar=lambda _: True)
        herr_pantalla.ULTIMA_TABLA = None
        herr_pantalla.ULTIMO_FOTOGRAMA = None

        with (
            patch.object(accion.FRENO, "armar"),
            patch.object(herr_pantalla, "inspeccionar_ventana", return_value=tabla_yt),
            patch.object(herr_pantalla, "capturar_pantalla", return_value=foto_yt),
            patch.object(herr_pantalla, "clic_elemento", return_value='Clic en #2 "Tutorial Rust desde cero".') as mock_clic,
        ):
            respuesta = agente.turno(
                "abre el video de Rust que estoy viendo en pantalla",
                al_delta=deltas_recibidos.append,
            )

        self.assertEqual(respuesta, "Listo, ya abrí el video de Rust.")
        self.assertEqual("".join(deltas_recibidos), "Listo, ya abrí el video de Rust.")
        self.assertEqual(len(llm.recibidos), 3)
        self.assertEqual(mock_clic.call_args.args[0].id, 2)

        # Paso 2 (justo tras ver_pantalla) recibe el mensaje efímero multimodal con image_url
        msgs_paso_2 = llm.recibidos[1]
        imgs_paso_2 = [
            m for m in msgs_paso_2
            if isinstance(m.get("content"), list)
            and any(isinstance(b, dict) and b.get("type") == "image_url" for b in m["content"])
        ]
        self.assertEqual(len(imgs_paso_2), 1)
        url_img = imgs_paso_2[0]["content"][1]["image_url"]["url"]
        self.assertTrue(url_img.startswith("data:image/jpeg;base64,"))

        # Paso 3 (tras hacer_clic) NO vuelve a cargar la imagen vieja
        msgs_paso_3 = llm.recibidos[2]
        imgs_paso_3 = [
            m for m in msgs_paso_3
            if isinstance(m.get("content"), list)
            and any(isinstance(b, dict) and b.get("type") == "image_url" for b in m["content"])
        ]
        self.assertEqual(imgs_paso_3, [])

        # Y el historial persistente del agente nunca guarda bytes ni base64 de imagen
        for msg in agente.historial:
            contenido = msg.get("content")
            self.assertNotIsInstance(contenido, list)
            self.assertNotIn("data:image/jpeg", str(contenido))

    def test_4_sesion_voz_habla_primera_frase_antes_de_terminar_stream(self) -> None:
        primera_hablada = threading.Event()
        habilitar_chunk_2 = threading.Event()
        hablo_antes_de_chunk_2 = {"ok": False}

        def al_decir(frase: str) -> None:
            if "primera frase" in frase.lower():
                primera_hablada.set()

        def paso_stream(mensajes, esquemas, al_texto):
            assert al_texto is not None
            al_texto("Esta es la primera frase larga. ")
            # Esperamos a que ColaHabla empiece a reproducir frase 1 ANTES de emitir chunk 2
            hablo_antes_de_chunk_2["ok"] = primera_hablada.wait(timeout=1.5)
            habilitar_chunk_2.set()
            al_texto("Y aquí llega la segunda frase.")
            return {
                "role": "assistant",
                "content": "Esta es la primera frase larga. Y aquí llega la segunda frase.",
                "_proveedor": "falso-stream",
            }

        llm = LLMStreamGuion([paso_stream])
        agente = Agente(llm, confirmar=lambda _: True, usar_instantaneo=False)
        voz = VozConCola(al_decir=al_decir)
        ui = BurbujaEspia()
        eventos = Eventos()
        sesion = SesionVoz(
            agente,
            MicSimple(),
            voz,
            lambda _audio: "",
            eventos,
            llm=llm,
            imprimir=lambda *_: None,
            ui=ui,
        )

        sesion.atender("cuéntame algo rápido", origen="voz")

        self.assertTrue(hablo_antes_de_chunk_2["ok"], "La primera frase debió hablarse antes de que terminara el chunk 2")
        self.assertTrue(habilitar_chunk_2.is_set())
        self.assertEqual(
            voz.dicho,
            ["Esta es la primera frase larga.", "Y aquí llega la segunda frase."],
        )
        # La burbuja recibió la respuesta completa final
        respuestas_ui = [d["texto"] for e, d in ui.estados if e == "respuesta"]
        self.assertIn("Esta es la primera frase larga. Y aquí llega la segunda frase.", respuestas_ui[-1])

    def test_5_modo_live_cae_a_sesion_voz_sin_cerrar_burbuja_prematuramente(self) -> None:
        ui = BurbujaEspia()
        chat = ChatEspia()
        eventos_capturados: list[Eventos] = []
        estado_ui_al_iniciar_fallback = {"activa": None, "cierres": None, "chat_cierres": None}
        sesion_voz_ejecutada = {"ok": False}

        class SesionLiveFallaInicio:
            def __init__(self, agente, eventos, ui=None, chat=None, historial=None, cerrar_ui=True, **kwargs):
                self.cerrar_ui = cerrar_ui
                self.ui = ui
                self.chat = chat

            def ejecutar(self) -> int:
                # Simula ErrorVoz al conectar: respeta cerrar_ui=False y no cierra la burbuja
                if self.cerrar_ui:
                    self.ui.cerrar()
                    self.chat.cerrar()
                raise ErrorVoz("Fallo simulado de conexión Gemini Live")

        class SesionVozEspia:
            def __init__(self, agente, microfono, voz, transcribir, eventos, llm=None, ui=None, **kwargs):
                estado_ui_al_iniciar_fallback["activa"] = ui.activa
                estado_ui_al_iniciar_fallback["cierres"] = ui.cierres
                estado_ui_al_iniciar_fallback["chat_cierres"] = kwargs["chat"].cierres

            def ejecutar(self) -> int:
                sesion_voz_ejecutada["ok"] = True
                return 0

        llm = LLMStreamGuion([])
        agente = Agente(llm, confirmar=lambda _: True)

        with (
            patch.object(cli, "ya_en_marcha", return_value=None),
            patch.object(config, "VOZ_MODO", "live"),
            patch.dict(os.environ, {"GEMINI_API_KEY": "clave-live-falsa"}),
            patch("asistente.interfaz.puente.crear", return_value=ui),
            patch("asistente.interfaz.puente.Chat", return_value=chat),
            patch("asistente.voz.sesion.conectar_entradas", side_effect=lambda ev, teclado=True: eventos_capturados.append(ev)),
            patch("asistente.voz.live.SesionLive", SesionLiveFallaInicio),
            patch("asistente.voz.escuchar.Microfono", MicSimple),
            patch("asistente.voz.hablar.Voz", VozConCola),
            patch("asistente.voz.sesion.SesionVoz", SesionVozEspia),
        ):
            rc = cli.modo_voz(agente, llm, servicio=False)

        self.assertEqual(rc, 0)
        self.assertTrue(sesion_voz_ejecutada["ok"], "Debió caer a SesionVoz tras fallar SesionLive")
        self.assertTrue(estado_ui_al_iniciar_fallback["activa"], "Burbuja no debía estar cerrada antes del fallback")
        self.assertEqual(estado_ui_al_iniciar_fallback["cierres"], 0)
        self.assertEqual(estado_ui_al_iniciar_fallback["chat_cierres"], 0)
        # Y al terminar todo, modo_live sí cierra la UI y el chat exactamente una vez
        self.assertEqual(ui.cierres, 1)
        self.assertEqual(chat.cierres, 1)

    def test_6_sesion_live_real_cerrar_ui_false_no_cierra_ui_ni_ensucia_eventos(self) -> None:
        from asistente.voz.live import SesionLive

        class ClienteLiveRoto:
            async def conectar(self, instrucciones_sistema, esquemas_herramientas):
                raise ErrorVoz("Cuota agotada en Gemini Live")

            async def cerrar(self):
                pass

        ui = BurbujaEspia()
        chat = ChatEspia()
        eventos = Eventos()
        agente = Agente(LLMStreamGuion([]), confirmar=lambda _: True)

        sesion = SesionLive(
            agente=agente,
            eventos=eventos,
            api_key="clave-falsa",
            vision=False,
            ui=ui,
            chat=chat,
            imprimir=lambda *_: None,
            cliente_factory=ClienteLiveRoto,
            cerrar_ui=False,
        )
        rc = sesion.ejecutar()

        self.assertEqual(rc, 1)
        self.assertTrue(ui.activa)
        self.assertEqual(ui.cierres, 0)
        self.assertEqual(chat.cierres, 0)
        self.assertFalse(eventos.hay(), "No debe dejar '_fin_live' en la cola si _bucle_eventos_ui nunca inició")


if __name__ == "__main__":
    unittest.main()
