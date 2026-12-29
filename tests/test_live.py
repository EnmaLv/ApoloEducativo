"""Pruebas unitarias offline del motor Skydive Live (`asistente/voz/live.py`).

Sin micrófono, sin altavoces y sin red real: usa un WebSocket asíncrono en memoria,
reproductor/capturador falsos y fotogramas sintéticos para verificar protocolo v1beta,
barge-in, visión change-gated, deduplicación de herramientas, reconexión y UI.
"""
from __future__ import annotations

import asyncio
import base64
import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import entorno  # noqa: E402, F401
from entorno import TMP  # noqa: E402

from asistente.escritorio.accion import FRENO
from asistente.escritorio.captura import Fotograma
from asistente.herramientas import REGISTRO, herramienta
from asistente.herramientas import pantalla as herr_pantalla
from asistente.historial import Historial
from asistente.voz import ErrorVoz
from asistente.voz.live import (
    FRECUENCIA_ENTRADA,
    KEEPALIVE_S,
    MAX_JPEG_LIVE,
    MAX_RECONEXIONES_SEGUIDAS,
    URL_LIVE_DEFECTO,
    CapturadorPCM16k,
    ClienteGeminiLive,
    ConnectionClosed,
    EventoLive,
    ReproductorPCM24k,
    SesionLive,
    crear_evento_inicio,
    ws_url,
)
from asistente.voz.sesion import Eventos

HOME = Path(TMP)


def _fotograma(valor_gris: int, jpeg: bytes = b"\xff\xd8FAKEJPEG\xff\xd9") -> Fotograma:
    return Fotograma(
        jpeg=jpeg,
        ancho=1280,
        alto=720,
        origen_x=0,
        origen_y=0,
        ancho_real=1920,
        alto_real=1080,
        marca=1.0,
        miniatura=bytes([valor_gris]) * (32 * 32),
    )


class WebSocketFalso:
    """WebSocket asíncrono en memoria para probar `ClienteGeminiLive`."""

    def __init__(self, mensajes_servidor: list[dict | Exception]) -> None:
        self.cola: asyncio.Queue = asyncio.Queue()
        for m in mensajes_servidor:
            self.cola.put_nowait(m)
        self.enviados: list[dict] = []
        self.cerrado = False

    async def send(self, texto: str) -> None:
        self.enviados.append(json.loads(texto))

    async def recv(self) -> str:
        item = await self.cola.get()
        if isinstance(item, Exception):
            raise item
        return json.dumps(item)

    async def close(self) -> None:
        self.cerrado = True


class ReproductorFalso:
    def __init__(self) -> None:
        self.encolados: list[bytes] = []
        self.vaciados: int = 0
        self.cerrado: bool = False

    def encolar(self, pcm_bytes: bytes) -> None:
        self.encolados.append(pcm_bytes)

    def vaciar(self) -> None:
        self.vaciados += 1

    def cerrar(self) -> None:
        self.cerrado = True


class CapturadorFalso:
    def __init__(self, loop: asyncio.AbstractEventLoop, cola: asyncio.Queue) -> None:
        self.loop = loop
        self.cola = cola
        self.iniciado = False
        self.cerrado = False

    def iniciar(self) -> None:
        self.iniciado = True

    def cerrar(self) -> None:
        self.cerrado = True


class BurbujaFalsa:
    activa = True

    def __init__(self) -> None:
        self.vistos: list[tuple[str, dict]] = []

    def mostrar(self, estado: str, **datos) -> None:
        self.vistos.append((estado, datos))

    def ocultar(self, espera: float = 0) -> None:
        self.vistos.append(("oculto", {"espera": espera}))

    def cerrar(self) -> None:
        self.vistos.append(("cerrada", {}))


class ChatFalso:
    def __init__(self, abierta: bool = True) -> None:
        self.abierta = abierta
        self.enviado: list[dict] = []
        self.aperturas = 0
        self.cerrado = False

    def abrir(self) -> bool:
        self.aperturas += 1
        self.abierta = True
        return True

    def enviar(self, **mensaje) -> None:
        self.enviado.append(mensaje)

    def cerrar(self) -> None:
        self.cerrado = True


class AgenteFalso:
    def __init__(self, respuesta_turno: str = "Respuesta por agente.") -> None:
        self.respuesta_turno = respuesta_turno
        self.turnos: list[str] = []
        self.avisos: list[tuple[str, str]] = []

    def avisar(self, nombre: str, resumen: str) -> None:
        self.avisos.append((nombre, resumen))

    def turno(self, texto: str) -> str:
        self.turnos.append(texto)
        return self.respuesta_turno


class ClienteLiveFalso:
    """Cliente Live simulado para probar la orquestación de `SesionLive`."""

    def __init__(self, acepta_texto: bool = True) -> None:
        self.acepta_texto = acepta_texto
        self.cola_eventos: asyncio.Queue[EventoLive] = asyncio.Queue()
        self.conectado_con: tuple[str, list[dict]] | None = None
        self.audios_enviados: list[bytes] = []
        self.fotogramas_enviados: list[bytes] = []
        self.textos_enviados: list[tuple[str, bool]] = []
        self.resultados_herramientas: list[tuple[str, str, str, bool]] = []
        self.cerrado = False

    def inyectar(self, ev: EventoLive) -> None:
        self.cola_eventos.put_nowait(ev)

    async def conectar(self, instrucciones_sistema: str, esquemas_herramientas: list[dict]) -> None:
        self.conectado_con = (instrucciones_sistema, esquemas_herramientas)

    async def enviar_audio(self, pcm16_16k: bytes) -> None:
        self.audios_enviados.append(pcm16_16k)

    async def enviar_fotograma(self, jpeg_bytes: bytes) -> None:
        self.fotogramas_enviados.append(jpeg_bytes)

    async def enviar_texto(self, texto: str, inmediato: bool = True) -> bool:
        if not self.acepta_texto:
            return False
        self.textos_enviados.append((texto, inmediato))
        return True

    async def enviar_resultado_herramienta(
        self,
        call_id: str,
        nombre: str,
        resultado: str,
        es_error: bool = False,
    ) -> None:
        self.resultados_herramientas.append((call_id, nombre, resultado, es_error))

    async def eventos(self):
        while not self.cerrado:
            ev = await self.cola_eventos.get()
            yield ev
            if ev.tipo == "cerrado":
                return

    async def cerrar(self) -> None:
        self.cerrado = True


class ProtocoloHelpersTests(unittest.TestCase):
    def test_ws_url_conversiones(self):
        self.assertEqual(ws_url(None), URL_LIVE_DEFECTO)
        self.assertEqual(ws_url(""), URL_LIVE_DEFECTO)
        self.assertEqual(
            ws_url("https://generativelanguage.googleapis.com/v1beta/openai/"),
            "wss://generativelanguage.googleapis.com/v1beta/interactions/live",
        )
        self.assertEqual(
            ws_url("http://127.0.0.1:9000/v1beta"),
            "ws://127.0.0.1:9000/v1beta/interactions/live",
        )
        self.assertEqual(
            ws_url("wss://mi-proxy.local/v1beta/interactions/live"),
            "wss://mi-proxy.local/v1beta/interactions/live",
        )

    def test_crear_evento_inicio_contrato_v1beta(self):
        esquemas_openai = [
            {
                "type": "function",
                "function": {
                    "name": "ver_pantalla",
                    "description": "Captura la pantalla.",
                    "parameters": {
                        "type": "object",
                        "properties": {"ventana": {"type": "string"}},
                        "required": [],
                    },
                },
            }
        ]
        ev = crear_evento_inicio(
            modelo="gemini-live-1",
            instrucciones_sistema="Eres Apolo.",
            esquemas_herramientas=esquemas_openai,
            voz=None,
            nivel_pensamiento="LOW",
        )
        self.assertEqual(ev["event_type"], "interaction.create")
        self.assertEqual(ev["model"], "gemini-live-1")
        self.assertIs(ev["store"], False)
        self.assertEqual(ev["system_instruction"], "Eres Apolo.")
        self.assertEqual(ev["generation_config"]["thinking_level"], "low")
        self.assertEqual(
            ev["generation_config"]["audio_config"],
            {"input_stream": "audio/pcm;rate=16000"},
        )
        self.assertNotIn("speech_config", ev["generation_config"])
        self.assertEqual(
            ev["tools"],
            [
                {
                    "type": "function",
                    "name": "ver_pantalla",
                    "description": "Captura la pantalla.",
                    "parameters": {
                        "type": "object",
                        "properties": {"ventana": {"type": "string"}},
                        "required": [],
                    },
                }
            ],
        )

    def test_crear_evento_inicio_duplex_coacciona_minimal_y_speech_config_lista(self):
        ev_live1 = crear_evento_inicio("gemini-live-1", "sys", [], voz="Fola", nivel_pensamiento="MINIMAL")
        self.assertEqual(ev_live1["generation_config"]["thinking_level"], "minimal")
        self.assertEqual(ev_live1["generation_config"]["speech_config"], [{"voice": "Fola"}])

        ev_duplex = crear_evento_inicio("gemini-live-duplex-1", "sys", [], voz="Fola", nivel_pensamiento="minimal")
        self.assertEqual(ev_duplex["generation_config"]["thinking_level"], "low")
        self.assertIsInstance(ev_duplex["generation_config"]["speech_config"], list)
        self.assertEqual(ev_duplex["generation_config"]["speech_config"], [{"voice": "Fola"}])


class ClienteGeminiLiveTests(unittest.IsolatedAsyncioTestCase):
    async def test_handshake_audio_video_texto_y_cierre(self):
        ws = WebSocketFalso([
            {"event_type": "interaction.created", "interaction": {"id": "inter-123"}},
            {"event_type": "interaction.completed"},
        ])
        llamadas_conector: list[tuple[str, dict]] = []

        async def conector(url: str, **kwargs):
            llamadas_conector.append((url, kwargs))
            return ws

        cli = ClienteGeminiLive("mi-clave-secreta", modelo="gemini-live-1", conector=conector)
        await cli.conectar("Sistema Apolo", [])

        self.assertEqual(cli.interaction_id, "inter-123")
        self.assertEqual(llamadas_conector[0][0], URL_LIVE_DEFECTO)
        self.assertEqual(llamadas_conector[0][1]["additional_headers"], {"x-goog-api-key": "mi-clave-secreta"})
        self.assertEqual(llamadas_conector[0][1]["max_size"], 16 << 20)
        self.assertIsNotNone(llamadas_conector[0][1]["ssl"])
        self.assertEqual(ws.enviados[0]["event_type"], "interaction.create")

        await cli.enviar_audio(b"\x01\x02\x03\x04")
        self.assertEqual(ws.enviados[1]["event_type"], "input.audio.append")
        self.assertEqual(base64.b64decode(ws.enviados[1]["data"]), b"\x01\x02\x03\x04")

        await cli.enviar_fotograma(b"\xff\xd8IMG")
        self.assertEqual(ws.enviados[2]["event_type"], "input.video.append")
        self.assertEqual(ws.enviados[2]["mime_type"], "image/jpeg")
        self.assertEqual(ws.enviados[2]["stream_id"], "screen")
        self.assertEqual(base64.b64decode(ws.enviados[2]["data"]), b"\xff\xd8IMG")

        ok_texto = await cli.enviar_texto("Hola Apolo", inmediato=True)
        self.assertTrue(ok_texto)
        self.assertEqual(ws.enviados[3]["event_type"], "input")
        self.assertEqual(ws.enviados[3]["mode"], "immediate")
        self.assertEqual(ws.enviados[3]["content"], [{"type": "text", "text": "Hola Apolo"}])

        await cli.enviar_resultado_herramienta("c1", "abrir", "Listo", es_error=False)
        self.assertEqual(
            ws.enviados[4],
            {"event_type": "function_result", "call_id": "c1", "name": "abrir", "result": {"salida": "Listo"}},
        )

        recibidos = [ev async for ev in cli.eventos()]
        self.assertEqual([e.tipo for e in recibidos], ["cerrado"])

        await cli.cerrar()
        self.assertEqual(ws.enviados[-1], {"event_type": "interaction.complete"})
        self.assertTrue(ws.cerrado)

    async def test_audio_filtra_ceros_cortos_y_deduplica_herramientas(self):
        pcm_valido = b"\x10\x00\x20\x00\x30\x00"
        ws = WebSocketFalso([
            {"event_type": "interaction.created", "id": "inter-1"},
            # Paquetes vacíos o <= 4 bytes todos en cero deben descartarse
            {"event_type": "output.audio.append", "data": ""},
            {"event_type": "output.audio.append", "data": base64.b64encode(b"\x00\x00").decode()},
            {"event_type": "output.audio.append", "data": base64.b64encode(b"\x00\x00\x00\x00").decode()},
            # Audio válido pasa intacto
            {"event_type": "output.audio.append", "data": base64.b64encode(pcm_valido).decode()},
            # Servidor emite primero step.start(function_call) y luego function_call con el mismo call_id
            {
                "event_type": "step.start",
                "step": {"type": "function_call", "call_id": "call-42", "name": "hacer_clic", "arguments": {"objetivo": "#3"}},
            },
            {
                "event_type": "function_call",
                "call_id": "call-42",
                "name": "hacer_clic",
                "arguments": {"objetivo": "#3"},
            },
            # Otra llamada distinta sí debe pasar
            {
                "event_type": "function_call",
                "call_id": "call-43",
                "name": "presionar_tecla",
                "arguments": '{"teclas": "enter"}',
            },
            {"event_type": "interaction.completed"},
        ])

        async def conector(url: str, **kwargs):
            return ws

        cli = ClienteGeminiLive("clave-1", modelo="gemini-live-1", conector=conector)
        await cli.conectar("sys", [])
        eventos = [ev async for ev in cli.eventos()]
        await cli.cerrar()

        audios = [e for e in eventos if e.tipo == "audio"]
        self.assertEqual(len(audios), 1)
        self.assertEqual(audios[0].audio, pcm_valido)

        herrs = [e for e in eventos if e.tipo == "herramienta"]
        self.assertEqual(len(herrs), 2)
        self.assertEqual((herrs[0].call_id, herrs[0].nombre, herrs[0].args), ("call-42", "hacer_clic", {"objetivo": "#3"}))
        self.assertEqual((herrs[1].call_id, herrs[1].nombre, herrs[1].args), ("call-43", "presionar_tecla", {"teclas": "enter"}))

    async def test_transcripciones_interim_y_barge_in_en_live1_y_duplex(self):
        # 1) gemini-live-1: output.interrupted + interim sin duplicar texto final
        ws1 = WebSocketFalso([
            {"event_type": "interaction.created", "id": "i-live1"},
            {"event_type": "output.transcript.start", "transcript_id": "m1", "source": "model"},
            {"event_type": "output.transcript.delta", "transcript_id": "m1", "transcription_type": "interim", "text": "Hola"},
            {"event_type": "output.transcript.delta", "transcript_id": "m1", "transcription_type": "interim", "text": "Hola mundo"},
            {"event_type": "output.transcript.delta", "transcript_id": "m1", "transcription_type": "final", "text": "Hola mundo."},
            {"event_type": "output.transcript.stop", "transcript_id": "m1"},
            {"event_type": "output.interrupted"},
            {"event_type": "interaction.completed"},
        ])

        async def conector1(url: str, **kwargs):
            return ws1

        cli1 = ClienteGeminiLive("k", modelo="gemini-live-1", conector=conector1)
        await cli1.conectar("sys", [])
        evs1 = [ev async for ev in cli1.eventos()]
        await cli1.cerrar()

        finales_modelo = [e for e in evs1 if e.tipo == "transcripcion_modelo" and e.final]
        self.assertEqual(len(finales_modelo), 1)
        self.assertEqual(finales_modelo[0].texto, "Hola mundo.")
        self.assertIn("turno_completo", [e.tipo for e in evs1])
        self.assertIn("interrumpido", [e.tipo for e in evs1])

        # 2) gemini-live-duplex-1: user transcript.start dispara barge-in y enviar_texto devuelve False
        ws2 = WebSocketFalso([
            {"event_type": "interaction.created", "id": "i-duplex"},
            {"event_type": "output.transcript.start", "transcript_id": "u1", "source": "user"},
            {"event_type": "output.transcript.delta", "transcript_id": "u1", "text": "espera"},
            {"event_type": "output.transcript.stop", "transcript_id": "u1"},
            {"event_type": "interaction.completed"},
        ])

        async def conector2(url: str, **kwargs):
            return ws2

        cli2 = ClienteGeminiLive("k", modelo="gemini-live-duplex-1", conector=conector2, intervalo_keepalive=1.0)
        await cli2.conectar("sys", [])
        self.assertFalse(await cli2.enviar_texto("hola"))
        evs2 = [ev async for ev in cli2.eventos()]
        await cli2.cerrar()

        self.assertEqual(evs2[0].tipo, "interrumpido")
        finales_usuario = [e for e in evs2 if e.tipo == "transcripcion_usuario" and e.final]
        self.assertEqual(finales_usuario[0].texto, "espera")

    async def test_reconexion_automatica_en_requires_reconnection_y_cierre_inesperado(self):
        ws_a = WebSocketFalso([
            {"event_type": "interaction.created", "interaction": {"id": "inter-recon"}},
            {"event_type": "interaction.requires_reconnection"},
        ])
        ws_b = WebSocketFalso([
            {"event_type": "interaction.connected", "id": "inter-recon"},
            {"event_type": "output.audio.append", "data": base64.b64encode(b"\x01\x02\x03\x04\x05\x06").decode()},
            ConnectionClosed(None, None),
        ])
        ws_c = WebSocketFalso([
            {"event_type": "interaction.connected", "id": "inter-recon"},
            {"event_type": "output.interrupted"},
            {"event_type": "interaction.completed"},
        ])
        conexiones = [ws_a, ws_b, ws_c]

        async def conector(url: str, **kwargs):
            return conexiones.pop(0)

        cli = ClienteGeminiLive("k", modelo="gemini-live-1", conector=conector)
        await cli.conectar("sys", [])
        eventos = [ev async for ev in cli.eventos()]
        await cli.cerrar()

        self.assertEqual(ws_b.enviados[0], {"event_type": "interaction.connect", "id": "inter-recon"})
        self.assertEqual(ws_c.enviados[0], {"event_type": "interaction.connect", "id": "inter-recon"})
        self.assertEqual([e.tipo for e in eventos], ["audio", "interrumpido", "cerrado"])

    async def test_oculta_api_key_en_errores(self):
        secreto = "AIzaSy-SUPER-SECRETO-999"
        ws = WebSocketFalso([
            {"event_type": "interaction.created", "id": "inter-err"},
            {"event_type": "error", "error": {"code": "auth_failed", "message": f"Clave inválida: {secreto}"}},
            {"event_type": "interaction.completed"},
        ])

        async def conector(url: str, **kwargs):
            return ws

        cli = ClienteGeminiLive(secreto, modelo="gemini-live-1", conector=conector)
        await cli.conectar("sys", [])
        eventos = [ev async for ev in cli.eventos()]
        await cli.cerrar()

        errores = [e for e in eventos if e.tipo == "error"]
        self.assertEqual(len(errores), 1)
        self.assertNotIn(secreto, errores[0].texto)
        self.assertIn("[clave-oculta]", errores[0].texto)

    async def test_duplex_envia_keepalive_silencio_100ms(self):
        self.assertAlmostEqual(KEEPALIVE_S, 0.10)
        cli_defecto = ClienteGeminiLive("k", modelo="gemini-live-duplex-1")
        self.assertEqual(len(cli_defecto._silencio_keepalive), int(FRECUENCIA_ENTRADA * 0.10) * 2)

        ws = WebSocketFalso([
            {"event_type": "interaction.created", "id": "inter-ka"},
        ])

        async def conector(url: str, **kwargs):
            return ws

        cli = ClienteGeminiLive("k", modelo="gemini-live-duplex-1", conector=conector, intervalo_keepalive=0.02)
        await cli.conectar("sys", [])
        await asyncio.sleep(0.07)
        await cli.cerrar()

        keepalives = [m for m in ws.enviados if m.get("event_type") == "input.audio.append"]
        self.assertGreaterEqual(len(keepalives), 1)
        pcm = base64.b64decode(keepalives[0]["data"])
        self.assertEqual(len(pcm), int(FRECUENCIA_ENTRADA * cli.intervalo_keepalive) * 2)
        self.assertEqual(pcm, bytes(len(pcm)))

    async def test_conectar_envuelve_oserror_en_error_voz_y_oculta_clave(self):
        secreto = "AIzaSy-CLAVE-DE-RED-777"

        async def conector_roto(url: str, **kwargs):
            raise OSError(f"network unreachable para {secreto}")

        cli = ClienteGeminiLive(secreto, modelo="gemini-live-1", conector=conector_roto)
        with self.assertRaises(ErrorVoz) as ctx:
            await cli.conectar("sys", [])
        self.assertIn("network unreachable", str(ctx.exception))
        self.assertNotIn(secreto, str(ctx.exception))
        self.assertIn("[clave-oculta]", str(ctx.exception))

    async def test_reconexion_se_detiene_tras_max_reconexiones_seguidas(self):
        intentos = {"n": 0}

        async def conector_siempre_cierra(url: str, **kwargs):
            intentos["n"] += 1
            if intentos["n"] == 1:
                return WebSocketFalso([
                    {"event_type": "interaction.created", "id": "inter-muerta"},
                    ConnectionClosed(None, None),
                ])
            return WebSocketFalso([
                {"event_type": "interaction.connected", "id": "inter-muerta"},
                ConnectionClosed(None, None),
            ])

        cli = ClienteGeminiLive("k", modelo="gemini-live-1", conector=conector_siempre_cierra)
        await cli.conectar("sys", [])
        eventos = [ev async for ev in cli.eventos()]
        await cli.cerrar()

        # 1 conexión inicial + MAX_RECONEXIONES_SEGUIDAS reconexiones; la siguiente corta el bucle
        self.assertEqual(intentos["n"], 1 + MAX_RECONEXIONES_SEGUIDAS)
        self.assertEqual([e.tipo for e in eventos], ["error", "cerrado"])


class AudioIOTests(unittest.TestCase):
    def test_reproductor_buffer_y_vaciado_instantaneo(self):
        rep = ReproductorPCM24k()
        rep._stream = object()  # evita abrir dispositivo real

        rep.encolar(b"\x01\x02\x03\x04\x05\x06")
        salida = bytearray(4)
        rep._callback(salida, 2, None, None)
        self.assertEqual(bytes(salida), b"\x01\x02\x03\x04")

        rep.vaciar()
        salida2 = bytearray(4)
        rep._callback(salida2, 2, None, None)
        self.assertEqual(bytes(salida2), b"\x00\x00\x00\x00")

        # Bytes impares se alinean a muestras int16 pares para no desfasar el audio
        rep.encolar(b"\xaa")
        self.assertEqual(len(rep._buffer), 0)
        rep.encolar(b"\x10\x20\x30")
        self.assertEqual(bytes(rep._buffer), b"\x10\x20")

    def test_reproductor_degrada_sin_romper_si_falla_dispositivo(self):
        avisos: list[str] = []

        class SdRoto:
            @staticmethod
            def RawOutputStream(*args, **kwargs):
                raise OSError("Sin tarjeta de sonido")

        with patch.dict(sys.modules, {"sounddevice": SdRoto}):
            rep = ReproductorPCM24k(imprimir=avisos.append)
            rep.encolar(b"\x01\x02")
            rep.encolar(b"\x03\x04")
        self.assertEqual(len(avisos), 1)
        self.assertIn("sin salida de audio", avisos[0])

    def test_capturador_cola_acotada_descarta_el_mas_viejo(self):
        loop = asyncio.new_event_loop()
        try:
            cola: asyncio.Queue[bytes] = asyncio.Queue(maxsize=2)
            cap = CapturadorPCM16k(loop, cola)
            cap._encolar_seguro(b"A")
            cap._encolar_seguro(b"B")
            cap._encolar_seguro(b"C")
            self.assertEqual(cola.get_nowait(), b"B")
            self.assertEqual(cola.get_nowait(), b"C")
        finally:
            loop.close()


class SesionLiveTests(unittest.IsolatedAsyncioTestCase):
    async def test_barge_in_vacia_reproductor_y_guarda_transcripciones_en_historial(self):
        cli = ClienteLiveFalso()
        rep = ReproductorFalso()
        ui = BurbujaFalsa()
        chat = ChatFalso()
        hist = Historial(HOME / "live_hist.db")
        eventos = Eventos()
        agente = AgenteFalso()

        sesion = SesionLive(
            agente=agente,
            eventos=eventos,
            api_key="clave-test",
            vision=False,
            ui=ui,
            chat=chat,
            historial=hist,
            imprimir=lambda *_: None,
            cliente_factory=lambda: cli,
            reproductor_factory=lambda: rep,
            capturador_factory=CapturadorFalso,
        )

        async def guion():
            await asyncio.sleep(0.02)
            cli.inyectar(EventoLive(tipo="audio", audio=b"\x11\x22\x33\x44"))
            cli.inyectar(EventoLive(tipo="interrumpido"))
            cli.inyectar(EventoLive(tipo="transcripcion_usuario", texto="abre youtube", final=True))
            cli.inyectar(EventoLive(tipo="transcripcion_modelo", texto="Listo, ya lo abrí.", final=True))
            cli.inyectar(EventoLive(tipo="turno_completo"))
            await asyncio.sleep(0.03)
            eventos.poner("salir")

        t_guion = asyncio.create_task(guion())
        rc = await sesion.ejecutar_async()
        await t_guion

        self.assertEqual(rc, 0)
        self.assertEqual(rep.encolados, [b"\x11\x22\x33\x44"])
        self.assertGreaterEqual(rep.vaciados, 1)
        msgs = [(m["rol"], m["texto"]) for m in hist.pagina()]
        self.assertEqual(msgs, [("usuario", "abre youtube"), ("asistente", "Listo, ya lo abrí.")])
        self.assertTrue(cli.cerrado)
        self.assertTrue(rep.cerrado)

    async def test_vision_change_gated_omite_iguales_y_refresca_tras_hacer_clic(self):
        cli = ClienteLiveFalso()
        rep = ReproductorFalso()
        eventos = Eventos()
        agente = AgenteFalso()

        f1 = _fotograma(20, b"JPEG_1")
        f2_igual = _fotograma(20, b"JPEG_2_IGUAL")
        f3_cambio = _fotograma(200, b"JPEG_3_CAMBIO")
        f4_post_clic = _fotograma(200, b"JPEG_4_POST_CLIC")
        secuencia = [f1, f2_igual, f3_cambio, f4_post_clic]
        idx = {"i": 0}

        def capturar_falsa(**kwargs):
            i = min(idx["i"], len(secuencia) - 1)
            idx["i"] += 1
            return secuencia[i]

        clic_invocado = {"n": 0}
        original_clic = REGISTRO.get("hacer_clic")
        try:
            @herramienta("hacer_clic", "Clic de prueba")
            def _clic_prueba(ctx, objetivo: str = "") -> str:
                clic_invocado["n"] += 1
                return f"Clic en {objetivo}"

            sesion = SesionLive(
                agente=agente,
                eventos=eventos,
                api_key="clave-test",
                vision=True,
                fps=25.0,
                imprimir=lambda *_: None,
                cliente_factory=lambda: cli,
                reproductor_factory=lambda: rep,
                capturador_factory=CapturadorFalso,
                capturar_fn=capturar_falsa,
            )
            sesion._retardo_refresco_vision = 0.02

            async def guion():
                # Deja correr 3 ciclos: f1 (envía), f2_igual (omite), f3_cambio (envía)
                await asyncio.sleep(0.14)
                cli.inyectar(EventoLive(tipo="herramienta", call_id="c-clic", nombre="hacer_clic", args={"objetivo": "#1"}))
                await asyncio.sleep(0.10)
                eventos.poner("salir")

            t_guion = asyncio.create_task(guion())
            rc = await sesion.ejecutar_async()
            await t_guion
        finally:
            if original_clic is not None:
                REGISTRO["hacer_clic"] = original_clic

        self.assertEqual(rc, 0)
        self.assertEqual(clic_invocado["n"], 1)
        # f2_igual fue omitido por change-gating; f4_post_clic se envió aunque tenía el mismo gris que f3_cambio
        self.assertIn(b"JPEG_1", cli.fotogramas_enviados)
        self.assertNotIn(b"JPEG_2_IGUAL", cli.fotogramas_enviados)
        self.assertIn(b"JPEG_3_CAMBIO", cli.fotogramas_enviados)
        self.assertIn(b"JPEG_4_POST_CLIC", cli.fotogramas_enviados)
        self.assertIs(herr_pantalla.ULTIMO_FOTOGRAMA, f4_post_clic)
        self.assertEqual(cli.resultados_herramientas[0], ("c-clic", "hacer_clic", "Clic en #1", False))

    async def test_herramienta_ver_pantalla_envia_imagen_y_texto_y_arma_freno(self):
        cli = ClienteLiveFalso()
        rep = ReproductorFalso()
        eventos = Eventos()
        agente = AgenteFalso()

        original_ver = REGISTRO.get("ver_pantalla")
        try:
            @herramienta("ver_pantalla", "Ver pantalla de prueba")
            def _ver_prueba(ctx, ventana: str = "") -> dict:
                return {"texto": "#1 [Botón] 'Reproducir'", "_imagen_jpeg": b"JPEG_VER_PANTALLA"}

            FRENO.disparar()
            self.assertTrue(FRENO.abortado())

            sesion = SesionLive(
                agente=agente,
                eventos=eventos,
                api_key="clave-test",
                vision=False,
                imprimir=lambda *_: None,
                cliente_factory=lambda: cli,
                reproductor_factory=lambda: rep,
                capturador_factory=CapturadorFalso,
            )

            async def guion():
                await asyncio.sleep(0.02)
                cli.inyectar(EventoLive(tipo="herramienta", call_id="c-ver", nombre="ver_pantalla", args={}))
                await asyncio.sleep(0.05)
                eventos.poner("salir")

            t_guion = asyncio.create_task(guion())
            rc = await sesion.ejecutar_async()
            await t_guion
        finally:
            if original_ver is not None:
                REGISTRO["ver_pantalla"] = original_ver

        self.assertEqual(rc, 0)
        self.assertFalse(FRENO.abortado())
        self.assertIn(b"JPEG_VER_PANTALLA", cli.fotogramas_enviados)
        self.assertEqual(
            cli.resultados_herramientas,
            [("c-ver", "ver_pantalla", "#1 [Botón] 'Reproducir'", False)],
        )

    async def test_atajos_pausa_reanudar_chat_y_respaldo_agente_en_duplex(self):
        # Caso A: gemini-live-1 (acepta enviar_texto)
        cli = ClienteLiveFalso(acepta_texto=True)
        rep = ReproductorFalso()
        ui = BurbujaFalsa()
        chat = ChatFalso(abierta=False)
        hist = Historial(HOME / "live_hotkeys.db")
        eventos = Eventos()
        agente = AgenteFalso()

        sesion = SesionLive(
            agente=agente,
            eventos=eventos,
            api_key="clave-test",
            vision=False,
            ui=ui,
            chat=chat,
            historial=hist,
            imprimir=lambda *_: None,
            cliente_factory=lambda: cli,
            reproductor_factory=lambda: rep,
            capturador_factory=CapturadorFalso,
        )

        estados_escucha: list[bool] = []

        async def guion():
            await asyncio.sleep(0.02)
            estados_escucha.append(sesion.escuchando)  # True al arrancar
            eventos.poner("voz")                       # Pausa
            await asyncio.sleep(0.03)
            estados_escucha.append(sesion.escuchando)  # False
            eventos.poner("voz")                       # Reanuda
            await asyncio.sleep(0.03)
            estados_escucha.append(sesion.escuchando)  # True
            eventos.poner("abrir_chat")
            eventos.poner("chat", "resume el último correo")
            await asyncio.sleep(0.04)
            eventos.poner("salir")

        t_guion = asyncio.create_task(guion())
        rc = await sesion.ejecutar_async()
        await t_guion

        self.assertEqual(rc, 0)
        self.assertEqual(estados_escucha, [True, False, True])
        self.assertGreaterEqual(rep.vaciados, 2)  # pausa + envío de chat
        self.assertEqual(chat.aperturas, 1)
        self.assertEqual(cli.textos_enviados, [("resume el último correo", True)])
        self.assertIn(("usuario", "resume el último correo"), [(m["rol"], m["texto"]) for m in hist.pagina()])

        # Caso B: duplex (acepta_texto=False) delega en agente.turno
        cli_dup = ClienteLiveFalso(acepta_texto=False)
        rep_dup = ReproductorFalso()
        hist_dup = Historial(HOME / "live_duplex_chat.db")
        eventos_dup = Eventos()
        agente_dup = AgenteFalso(respuesta_turno="Respondido por Agente.")

        sesion_dup = SesionLive(
            agente=agente_dup,
            eventos=eventos_dup,
            api_key="clave-test",
            modelo="gemini-live-duplex-1",
            vision=False,
            chat=ChatFalso(),
            historial=hist_dup,
            imprimir=lambda *_: None,
            cliente_factory=lambda: cli_dup,
            reproductor_factory=lambda: rep_dup,
            capturador_factory=CapturadorFalso,
        )

        async def guion_dup():
            await asyncio.sleep(0.02)
            eventos_dup.poner("chat", "consulta escrita")
            await asyncio.sleep(0.05)
            eventos_dup.poner("salir")

        t_dup = asyncio.create_task(guion_dup())
        rc_dup = await sesion_dup.ejecutar_async()
        await t_dup

        self.assertEqual(rc_dup, 0)
        self.assertEqual(agente_dup.turnos, ["consulta escrita"])
        msgs_dup = [(m["rol"], m["texto"]) for m in hist_dup.pagina()]
        self.assertEqual(msgs_dup, [("usuario", "consulta escrita"), ("asistente", "Respondido por Agente.")])

    async def test_permiso_desde_herramienta_en_hilo_se_resuelve_con_evento_permiso(self):
        cli = ClienteLiveFalso()
        rep = ReproductorFalso()
        chat = ChatFalso(abierta=True)
        eventos = Eventos()
        agente = AgenteFalso()

        @herramienta("_prueba_sudo_live", "Herramienta con confirmación")
        def _sudo_prueba(ctx) -> str:
            ok = ctx.confirmar("Ejecutar: sudo apt update")
            return "AUTORIZADO" if ok else "DENEGADO"

        try:
            sesion = SesionLive(
                agente=agente,
                eventos=eventos,
                api_key="clave-test",
                vision=False,
                chat=chat,
                imprimir=lambda *_: None,
                cliente_factory=lambda: cli,
                reproductor_factory=lambda: rep,
                capturador_factory=CapturadorFalso,
            )

            async def guion():
                await asyncio.sleep(0.02)
                cli.inyectar(EventoLive(tipo="herramienta", call_id="c-sudo", nombre="_prueba_sudo_live", args={}))
                await asyncio.sleep(0.04)
                eventos.poner("permiso", True)
                await asyncio.sleep(0.05)
                eventos.poner("salir")

            t_guion = asyncio.create_task(guion())
            rc = await sesion.ejecutar_async()
            await t_guion
        finally:
            REGISTRO.pop("_prueba_sudo_live", None)

        self.assertEqual(rc, 0)
        self.assertEqual(cli.resultados_herramientas, [("c-sudo", "_prueba_sudo_live", "AUTORIZADO", False)])
        self.assertTrue(any(m.get("evento") == "permiso" for m in chat.enviado))

    def test_ejecutar_sincrono_y_clave_faltante(self):
        # Sin API key devuelve código 1 limpiamente
        ui = BurbujaFalsa()
        s_sin_clave = SesionLive(
            agente=AgenteFalso(),
            eventos=Eventos(),
            api_key="",
            vision=False,
            ui=ui,
            imprimir=lambda *_: None,
        )
        self.assertEqual(s_sin_clave.ejecutar(), 1)
        self.assertTrue(any(e == "aviso" for e, _ in ui.vistos))

        # Entrada síncrona normal termina con 0 al recibir "salir"
        cli = ClienteLiveFalso()
        rep = ReproductorFalso()
        eventos = Eventos()
        eventos.poner("salir")
        s_ok = SesionLive(
            agente=AgenteFalso(),
            eventos=eventos,
            api_key="clave-test",
            vision=False,
            imprimir=lambda *_: None,
            cliente_factory=lambda: cli,
            reproductor_factory=lambda: rep,
            capturador_factory=CapturadorFalso,
        )
        self.assertEqual(s_ok.ejecutar(), 0)
        self.assertTrue(cli.cerrado)
        self.assertTrue(rep.cerrado)

    async def test_ver_pantalla_recorta_jpeg_gigante_y_sincroniza_ultimo_fotograma(self):
        import io
        import random
        from PIL import Image
        from asistente.escritorio.accesibilidad import ElementoUI, TablaElementos

        # Genera un JPEG real de alta entropía > 100 KB
        rng = random.Random(123)
        w, h = 1600, 900
        fila = bytes(rng.randrange(256) for _ in range(w * 3))
        datos = bytearray()
        for i in range(h):
            despl = (i * 113) % (w * 3)
            datos.extend(fila[despl:])
            datos.extend(fila[:despl])
        img_ruidosa = Image.frombytes("RGB", (w, h), bytes(datos))
        buf = io.BytesIO()
        img_ruidosa.save(buf, format="JPEG", quality=92)
        jpeg_grande = buf.getvalue()
        self.assertGreater(len(jpeg_grande), 100_000)

        foto_grande = Fotograma(
            jpeg=jpeg_grande,
            ancho=w,
            alto=h,
            origen_x=0,
            origen_y=0,
            ancho_real=1920,
            alto_real=1080,
            marca=1.0,
            miniatura=bytes(1024),
        )
        tabla = TablaElementos(
            ventana_titulo="Navegador",
            proceso="chrome.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={1: ElementoUI(1, "Botón", "Aceptar", "", (100, 100, 80, 30))},
        )

        cli = ClienteLiveFalso()
        rep = ReproductorFalso()
        eventos = Eventos()
        agente = AgenteFalso()
        herr_pantalla.ULTIMO_FOTOGRAMA = None

        sesion = SesionLive(
            agente=agente,
            eventos=eventos,
            api_key="clave-test",
            vision=False,
            imprimir=lambda *_: None,
            cliente_factory=lambda: cli,
            reproductor_factory=lambda: rep,
            capturador_factory=CapturadorFalso,
        )

        async def guion():
            await asyncio.sleep(0.02)
            cli.inyectar(EventoLive(tipo="herramienta", call_id="c-ver-big", nombre="ver_pantalla", args={}))
            await asyncio.sleep(0.08)
            eventos.poner("salir")

        with (
            patch.object(herr_pantalla, "inspeccionar_ventana", return_value=tabla),
            patch.object(herr_pantalla, "capturar_pantalla", return_value=foto_grande),
            patch.object(herr_pantalla, "registrar"),
        ):
            t_guion = asyncio.create_task(guion())
            rc = await sesion.ejecutar_async()
            await t_guion

        self.assertEqual(rc, 0)
        self.assertEqual(len(cli.fotogramas_enviados), 1)
        enviado = cli.fotogramas_enviados[0]
        self.assertLessEqual(len(enviado), MAX_JPEG_LIVE)
        self.assertIsNotNone(herr_pantalla.ULTIMO_FOTOGRAMA)
        self.assertEqual(herr_pantalla.ULTIMO_FOTOGRAMA.jpeg, enviado)
        self.assertIs(sesion._ultimo_fotograma_enviado, herr_pantalla.ULTIMO_FOTOGRAMA)
        self.assertEqual((herr_pantalla.ULTIMO_FOTOGRAMA.ancho_real, herr_pantalla.ULTIMO_FOTOGRAMA.alto_real), (1920, 1080))
        # El centro del fotograma ajustado sigue mapeando al centro físico 1920x1080
        cx, cy = herr_pantalla.ULTIMO_FOTOGRAMA.a_pantalla(
            herr_pantalla.ULTIMO_FOTOGRAMA.ancho / 2,
            herr_pantalla.ULTIMO_FOTOGRAMA.alto / 2,
        )
        self.assertAlmostEqual(cx, 960, delta=3)
        self.assertAlmostEqual(cy, 540, delta=3)

    async def test_confirmar_vinculado_serializacion_agente_y_envios_resilientes(self):
        from asistente.herramientas import Contexto

        class ClienteInestable(ClienteLiveFalso):
            def __init__(self):
                super().__init__(acepta_texto=False)
                self.fallos_audio = 0

            async def enviar_audio(self, pcm16_16k: bytes) -> None:
                if self.fallos_audio == 0:
                    self.fallos_audio += 1
                    raise ConnectionClosed(None, None)
                await super().enviar_audio(pcm16_16k)

        en_ejecucion = {"activos": 0, "max_activos": 0}
        confirmar_original = lambda _t: False

        class AgenteConCtx:
            def __init__(self):
                self.ctx = Contexto(confirmar=confirmar_original)
                self.turnos: list[str] = []
                self.confirmar_visto = None

            def avisar(self, nombre: str, resumen: str) -> None:
                pass

            def turno(self, texto: str) -> str:
                import time
                self.confirmar_visto = self.ctx.confirmar
                en_ejecucion["activos"] += 1
                en_ejecucion["max_activos"] = max(en_ejecucion["max_activos"], en_ejecucion["activos"])
                time.sleep(0.03)
                en_ejecucion["activos"] -= 1
                self.turnos.append(texto)
                return f"ok:{texto}"

        cli = ClienteInestable()
        rep = ReproductorFalso()
        eventos = Eventos()
        agente = AgenteConCtx()
        cap_ref: dict[str, CapturadorFalso] = {}

        def cap_factory(loop, cola):
            c = CapturadorFalso(loop, cola)
            cap_ref["cap"] = c
            return c

        sesion = SesionLive(
            agente=agente,
            eventos=eventos,
            api_key="clave-test",
            vision=False,
            chat=ChatFalso(),
            imprimir=lambda *_: None,
            cliente_factory=lambda: cli,
            reproductor_factory=lambda: rep,
            capturador_factory=cap_factory,
        )

        async def guion():
            await asyncio.sleep(0.02)
            # Envío de audio: el 1o lanza ConnectionClosed, el 2o debe entregarse (bucle sigue vivo)
            cap_ref["cap"].cola.put_nowait(b"\x01\x02")
            cap_ref["cap"].cola.put_nowait(b"\x03\x04")
            # Dos mensajes simultáneos por chat en modo duplex deben serializarse
            eventos.poner("chat", "msg1")
            eventos.poner("chat", "msg2")
            await asyncio.sleep(0.14)
            eventos.poner("salir")

        t_guion = asyncio.create_task(guion())
        rc = await sesion.ejecutar_async()
        await t_guion

        self.assertEqual(rc, 0)
        self.assertEqual(cli.audios_enviados, [b"\x03\x04"])
        self.assertEqual(en_ejecucion["max_activos"], 1)
        self.assertEqual(agente.turnos, ["msg1", "msg2"])
        self.assertEqual(agente.confirmar_visto, sesion._confirmar_desde_hilo)
        self.assertIs(agente.ctx.confirmar, confirmar_original)

    async def test_freno_no_se_desarma_entre_herramientas_del_mismo_turno_y_se_rearma_en_nuevo_turno(self):
        from asistente.escritorio.accion import AccionAbortada

        cli = ClienteLiveFalso()
        rep = ReproductorFalso()
        eventos = Eventos()
        agente = AgenteFalso()

        original_clic = REGISTRO.get("hacer_clic")
        original_tecla = REGISTRO.get("presionar_tecla")
        try:
            @herramienta("hacer_clic", "Clic que dispara freno")
            def _clic_dispara(ctx) -> str:
                FRENO.disparar()
                raise AccionAbortada("Detenido por emergencia (Esc dos veces).")

            @herramienta("presionar_tecla", "Tecla que verifica freno")
            def _tecla_verifica(ctx, teclas: str = "enter") -> str:
                FRENO.verificar()
                return f"Tecla {teclas} OK"

            sesion = SesionLive(
                agente=agente,
                eventos=eventos,
                api_key="clave-test",
                vision=False,
                imprimir=lambda *_: None,
                cliente_factory=lambda: cli,
                reproductor_factory=lambda: rep,
                capturador_factory=CapturadorFalso,
            )

            async def guion():
                await asyncio.sleep(0.02)
                # Herramienta 1 dispara FRENO; herramienta 2 en el mismo turno debe abortar también
                cli.inyectar(EventoLive(tipo="herramienta", call_id="c1", nombre="hacer_clic", args={}))
                await asyncio.sleep(0.03)
                cli.inyectar(EventoLive(tipo="herramienta", call_id="c2", nombre="presionar_tecla", args={"teclas": "enter"}))
                await asyncio.sleep(0.03)
                # Nuevo turno de usuario re-arma FRENO y herramienta 3 vuelve a funcionar
                cli.inyectar(EventoLive(tipo="transcripcion_usuario", texto="dale enter", final=True))
                await asyncio.sleep(0.02)
                cli.inyectar(EventoLive(tipo="herramienta", call_id="c3", nombre="presionar_tecla", args={"teclas": "enter"}))
                await asyncio.sleep(0.04)
                eventos.poner("salir")

            with patch.object(FRENO, "iniciar"):
                t_guion = asyncio.create_task(guion())
                rc = await sesion.ejecutar_async()
                await t_guion
        finally:
            if original_clic is not None:
                REGISTRO["hacer_clic"] = original_clic
            if original_tecla is not None:
                REGISTRO["presionar_tecla"] = original_tecla

        self.assertEqual(rc, 0)
        por_id = {cid: (res, err) for cid, _n, res, err in cli.resultados_herramientas}
        self.assertTrue(por_id["c1"][1])
        self.assertIn("emergencia", por_id["c1"][0].lower())
        self.assertTrue(por_id["c2"][1])
        self.assertIn("emergencia", por_id["c2"][0].lower())
        self.assertFalse(por_id["c3"][1])
        self.assertEqual(por_id["c3"][0], "Tecla enter OK")


if __name__ == "__main__":
    unittest.main()
