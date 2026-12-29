"""Pruebas de integración de la Fase 2 (Wave 6-8):
- Registro completo de 23 herramientas (incluidas arrastre, enfoque de ventana/pestaña, seguimiento continuo y Modo Drive Visible).
- Flujo Skydive visible de extremo a extremo en YouTube sin capturas lentas.
- Rotación multi-clave en SesionLive (al inicio y en vivo) con preservación de contexto y seguimiento.
- Copiloto continuo en tiempo real en SesionLive (dictado parcial inmediato, autocorrección y parada natural).
- Bucle continuo manos libres en SesionVoz (--voz) sin pulsar atajos extra ni interrupciones habladas.
- Rotación multi-clave en STT (escuchar.py) ante HTTP 429.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import entorno  # noqa: E402, F401
from entorno import TMP  # noqa: E402

from asistente import herramientas  # noqa: E402
from asistente.agente import Agente  # noqa: E402
from asistente.escritorio.accion import FRENO  # noqa: E402
from asistente.herramientas import REGISTRO, herramienta  # noqa: E402
from asistente.herramientas import hyprland  # noqa: E402
from asistente.historial import Historial  # noqa: E402
from asistente.voz import ErrorVoz, escuchar  # noqa: E402
from asistente.voz.live import EventoLive, SesionLive  # noqa: E402
from asistente.voz.seguimiento import SEGUIMIENTO, GestorSeguimiento  # noqa: E402
from asistente.voz.sesion import Eventos, SesionVoz  # noqa: E402
from asistente.voz.texto import para_hablar  # noqa: E402
from test_agente import ModeloFalso, decir, pedir  # noqa: E402
from test_live import (  # noqa: E402
    BurbujaFalsa,
    CapturadorFalso,
    ChatFalso,
    ClienteLiveFalso,
    ReproductorFalso,
    _fotograma,
)

HOME = Path(TMP)


class RegistroHerramientasFase2Tests(unittest.TestCase):
    def test_28_herramientas_registradas_incluyendo_drive_visible(self):
        herramientas.cargar()
        esperadas = {
            # archivos (8)
            "buscar_archivos",
            "leer_archivo",
            "reemplazar_en_archivo",
            "crear_archivo",
            "deshacer_ultimo_cambio",
            "listar_carpeta",
            "mover_archivos",
            "organizar_carpeta",
            # sistema (7)
            "ejecutar_comando",
            "ejecutar_en_terminal",
            "resultado_terminal",
            "ultimos_comandos",
            "info_sistema",
            "abrir_aplicacion",
            "abrir",
            # pantalla (11)
            "ver_pantalla",
            "enfocar_ventana",
            "hacer_clic",
            "escribir_en_pantalla",
            "presionar_tecla",
            "desplazar_pantalla",
            "arrastrar_en_pantalla",
            "mover_raton",
            "buscar_en_navegador",
            "crear_mapa_mental_paint",
            "dibujar_figura_paint",
            # seguimiento (2)
            "iniciar_seguimiento_en_vivo",
            "detener_seguimiento_en_vivo",
        }
        self.assertEqual(len(esperadas), 28)
        self.assertTrue(esperadas.issubset(set(REGISTRO.keys())))
        if not hyprland.en_hyprland():
            self.assertEqual(set(REGISTRO.keys()), esperadas)

    def test_flujo_skydive_youtube_visible_sin_capturas(self):
        from asistente import config
        from asistente.escritorio import accion
        from asistente.escritorio.accesibilidad import ElementoUI, TablaElementos
        from asistente.herramientas import pantalla as herr_pantalla
        from test_integracion_skydive import LLMStreamGuion, _pedir

        herramientas.cargar()
        herr_pantalla.ULTIMA_TABLA = None
        herr_pantalla.ULTIMO_FOTOGRAMA = None

        tabla_yt_inicio = TablaElementos(
            ventana_titulo="YouTube - Google Chrome",
            proceso="chrome.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={
                1: ElementoUI(
                    1,
                    "Campo de texto",
                    "Barra de direcciones y búsqueda",
                    "https://www.youtube.com/",
                    (120, 48, 800, 34),
                ),
                2: ElementoUI(
                    2,
                    "Campo de texto",
                    "Buscar",
                    "",
                    (420, 115, 500, 40),
                ),
            },
        )
        tabla_yt_resultados = TablaElementos(
            ventana_titulo="curso de rust - YouTube - Google Chrome",
            proceso="chrome.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={
                1: ElementoUI(
                    1,
                    "Campo de texto",
                    "Buscar",
                    "curso de rust",
                    (420, 115, 500, 40),
                ),
                2: ElementoUI(
                    2,
                    "Enlace",
                    "Curso de Rust completo desde cero",
                    "",
                    (320, 260, 440, 60),
                ),
                3: ElementoUI(
                    3,
                    "Enlace",
                    "Rust en 100 segundos",
                    "",
                    (320, 360, 440, 60),
                ),
            },
        )

        llm = LLMStreamGuion([
            _pedir("buscar_en_navegador", "c1", consulta="curso de rust", sitio="youtube"),
            _pedir("hacer_clic", "c2", objetivo="primer video"),
            {
                "role": "assistant",
                "content": "Listo, ya puse el primer video de Rust.",
                "_proveedor": "falso-stream",
            },
        ])
        agente = Agente(llm, confirmar=lambda _: True, usar_instantaneo=False)

        deslizamientos: list[tuple[int, int]] = []
        unicode_tecleado: list[int] = []

        def _fake_send(eventos):
            for ev in eventos:
                if (
                    ev.type == accion._INPUT_KEYBOARD
                    and (ev.u.ki.dwFlags & accion._KEYEVENTF_UNICODE)
                    and not (ev.u.ki.dwFlags & accion._KEYEVENTF_KEYUP)
                ):
                    unicode_tecleado.append(ev.u.ki.wScan)
            return len(eventos)

        with (
            patch.object(config, "GUI_MODO", "visible"),
            patch.object(accion, "ES_WINDOWS", True),
            patch.object(accion.FRENO, "armar"),
            patch.object(accion.FRENO, "iniciar"),
            patch.object(
                accion,
                "deslizar_cursor",
                side_effect=lambda x, y, **kw: deslizamientos.append((int(x), int(y))),
            ),
            patch.object(accion, "_enviar_inputs", side_effect=_fake_send),
            patch.object(accion.time, "sleep"),
            patch.object(herr_pantalla.time, "sleep"),
            patch.object(herr_pantalla, "registrar"),
            patch.object(herr_pantalla, "capturar_pantalla") as mock_captura,
            patch.object(
                herr_pantalla,
                "inspeccionar_ventana",
                side_effect=[tabla_yt_inicio, tabla_yt_resultados],
            ),
        ):
            respuesta = agente.turno("busca curso de rust en youtube y abre el primer video")

        self.assertEqual(respuesta, "Listo, ya puse el primer video de Rust.")
        mock_captura.assert_not_called()
        # 1º deslizamiento al centro de "Buscar" (670, 135), 2º al centro del primer video #2 (540, 290)
        self.assertEqual(deslizamientos, [(670, 135), (540, 290)])
        texto_enviado = "".join(chr(c) for c in unicode_tecleado)
        self.assertEqual(texto_enviado, "curso de rust")
        resultados_tools = [m["content"] for m in agente.historial if m["role"] == "tool"]
        self.assertEqual(len(resultados_tools), 2)
        self.assertIn("Curso de Rust completo desde cero", resultados_tools[0])
        self.assertIn('#2 "Curso de Rust completo desde cero"', resultados_tools[1])


class LiveMulticlaveYSeguimientoTests(unittest.IsolatedAsyncioTestCase):
    async def test_rotacion_multiclave_inicio_y_en_vivo_con_contexto_y_seguimiento(self):
        # --- Subtest A: rotación al inicio con historial sembrado en system_instruction ---
        with self.subTest("rotacion_inicio"):
            hist_inicio = Historial(HOME / "f2_live_inicio.db")
            hist_inicio.agregar("usuario", "Prepara el informe semanal de ventas", "voz")
            hist_inicio.agregar("asistente", "Claro, ya tengo la estructura lista.", "voz")

            claves_pedidas: list[str] = []
            cli_bueno = ClienteLiveFalso()

            class ClienteFallaCuota(ClienteLiveFalso):
                async def conectar(self, instrucciones_sistema: str, esquemas_herramientas: list[dict]) -> None:
                    raise ErrorVoz("429 RESOURCE_EXHAUSTED: quota exceeded")

            def factory_inicio(clave: str):
                claves_pedidas.append(clave)
                if clave == "clave-agotada":
                    return ClienteFallaCuota()
                return cli_bueno

            eventos = Eventos()
            sesion = SesionLive(
                agente=types.SimpleNamespace(avisar=lambda *a: None, turno=lambda t: "ok"),
                eventos=eventos,
                api_key="clave-agotada,clave-buena",
                vision=False,
                historial=hist_inicio,
                imprimir=lambda *_: None,
                cliente_factory=factory_inicio,
                reproductor_factory=ReproductorFalso,
                capturador_factory=CapturadorFalso,
            )

            async def guion():
                await asyncio.sleep(0.03)
                eventos.poner("salir")

            t = asyncio.create_task(guion())
            rc = await sesion.ejecutar_async()
            await t

            self.assertEqual(rc, 0)
            self.assertEqual(claves_pedidas, ["clave-agotada", "clave-buena"])
            self.assertEqual(sesion.api_key, "clave-buena")
            self.assertIsNotNone(cli_bueno.conectado_con)
            prompt_recibido = cli_bueno.conectado_con[0]
            self.assertIn("Prepara el informe semanal de ventas", prompt_recibido)
            self.assertIn("Claro, ya tengo la estructura lista.", prompt_recibido)

        # --- Subtest B: rotación en vivo preservando turno reciente + GestorSeguimiento ---
        with self.subTest("rotacion_en_vivo"):
            hist_vivo = Historial(HOME / "f2_live_mid.db")
            seg = GestorSeguimiento(intervalo_parcial=0.0)
            seg.iniciar("Dictado de acta", modo="dictado_vivo", texto_inicial="Acuerdo inicial aprobado.")

            cli1 = ClienteLiveFalso()
            cli2 = ClienteLiveFalso()
            claves_vivo: list[str] = []

            def factory_vivo(clave: str):
                claves_vivo.append(clave)
                return cli1 if clave == "clave-agotada" else cli2

            eventos = Eventos()
            agente = types.SimpleNamespace(
                llm=ModeloFalso(
                    decir(json.dumps({
                        "decision": "detener",
                        "texto_actualizado": "Acuerdo inicial aprobado. Fecha límite viernes",
                        "respuesta_voz": "Listo.",
                    })),
                ),
                avisar=lambda *a: None,
                turno=lambda t: "ok",
            )
            pantalla = {"texto": "Acuerdo inicial aprobado."}

            def sync_falso(anterior: str, nuevo: str) -> str:
                pantalla["texto"] = nuevo
                return nuevo

            sesion = SesionLive(
                agente=agente,
                eventos=eventos,
                api_key="clave-agotada,clave-buena",
                vision=False,
                historial=hist_vivo,
                imprimir=lambda *_: None,
                cliente_factory=factory_vivo,
                reproductor_factory=ReproductorFalso,
                capturador_factory=CapturadorFalso,
                seguimiento=seg,
                sincronizar_fn=sync_falso,
            )

            async def guion():
                await asyncio.sleep(0.02)
                cli1.inyectar(EventoLive(tipo="transcripcion_usuario", texto="Fecha límite viernes", final=True))
                await asyncio.sleep(0.05)
                # Cuota agotada a mitad de sesión -> rotación automática a clave-buena
                cli1.inyectar(EventoLive(tipo="error", texto="429 quota_exceeded"))
                cli1.inyectar(EventoLive(tipo="cerrado"))
                await asyncio.sleep(0.06)
                # Ya en cli2, el seguimiento sigue activo y la sesión NO cerró
                cli2.inyectar(EventoLive(tipo="transcripcion_usuario", texto="ya terminé", final=True))
                await asyncio.sleep(0.04)
                eventos.poner("salir")

            t = asyncio.create_task(guion())
            rc = await sesion.ejecutar_async()
            await t

            self.assertEqual(rc, 0)
            self.assertEqual(claves_vivo, ["clave-agotada", "clave-buena"])
            self.assertTrue(cli1.cerrado)
            self.assertIsNotNone(cli2.conectado_con)
            prompt_cli2 = cli2.conectado_con[0]
            # Contexto reciente y estado activo de seguimiento inyectados en la clave 2
            self.assertIn("Fecha límite viernes", prompt_cli2)
            self.assertIn("Seguimiento continuo activo", prompt_cli2)
            self.assertIn("Dictado de acta", prompt_cli2)
            self.assertIn("dictado_vivo", prompt_cli2)
            self.assertIn("Acuerdo inicial aprobado. Fecha límite viernes", prompt_cli2)
            # La sesión siguió recibiendo eventos en cli2 y detuvo naturalmente el seguimiento
            self.assertFalse(seg.activo)

    async def test_dictado_vivo_parcial_autocorreccion_silencio_modelo_y_parada_natural(self):
        seg = GestorSeguimiento(intervalo_parcial=0.0)
        seg.iniciar("Escribir lo que dicta", modo="dictado_vivo")

        pantalla = {"texto": ""}
        llamadas_sync: list[tuple[str, str]] = []

        def sincronizar_falso(anterior: str, nuevo: str) -> str:
            llamadas_sync.append((anterior, nuevo))
            pantalla["texto"] = nuevo
            return nuevo

        llm_falso = ModeloFalso(
            decir(json.dumps({
                "decision": "actualizar",
                "texto_actualizado": "Comprar leche y café.",
                "respuesta_voz": "",
            })),
            decir(json.dumps({
                "decision": "detener",
                "texto_actualizado": "Comprar leche y café.",
                "respuesta_voz": "Listo.",
            })),
        )
        agente = types.SimpleNamespace(llm=llm_falso, avisar=lambda *a: None, turno=lambda t: "ok")
        cli = ClienteLiveFalso()
        rep = ReproductorFalso()
        ui = BurbujaFalsa()
        hist = Historial(HOME / "f2_live_dictado.db")
        eventos = Eventos()

        sesion = SesionLive(
            agente=agente,
            eventos=eventos,
            api_key="clave-test",
            vision=False,
            ui=ui,
            chat=ChatFalso(),
            historial=hist,
            imprimir=lambda *_: None,
            cliente_factory=lambda: cli,
            reproductor_factory=lambda: rep,
            capturador_factory=CapturadorFalso,
            seguimiento=seg,
            sincronizar_fn=sincronizar_falso,
        )

        estado_parcial = {"texto": ""}

        async def guion():
            await asyncio.sleep(0.02)
            # 1) Parcial mid-sentence: debe teclearse al instante ANTES de final=True
            cli.inyectar(EventoLive(tipo="transcripcion_usuario", texto="Comprar leche y pan ", final=False))
            await asyncio.sleep(0.04)
            estado_parcial["texto"] = pantalla["texto"]

            # 2) Audio de charla del modelo mientras dictamos: debe silenciarse
            cli.inyectar(EventoLive(tipo="audio", audio=b"\x55\x66\x77\x88"))
            await asyncio.sleep(0.02)

            # 3) Cláusula final con autocorrección hablada
            cli.inyectar(
                EventoLive(
                    tipo="transcripcion_usuario",
                    texto="Comprar leche y pan ah no perdón pan y café",
                    final=True,
                )
            )
            await asyncio.sleep(0.06)

            # 4) Cierre natural sin dejar las palabras de cierre en pantalla
            cli.inyectar(EventoLive(tipo="transcripcion_usuario", texto="para ahora de escribir porfa", final=True))
            await asyncio.sleep(0.06)
            eventos.poner("salir")

        t = asyncio.create_task(guion())
        rc = await sesion.ejecutar_async()
        await t

        self.assertEqual(rc, 0)
        self.assertEqual(estado_parcial["texto"], "Comprar leche y pan")
        self.assertEqual(rep.encolados, [])
        self.assertEqual(pantalla["texto"], "Comprar leche y café.")
        self.assertFalse(seg.activo)
        self.assertNotIn("para ahora", pantalla["texto"].lower())
        self.assertGreaterEqual(len(llamadas_sync), 2)

    async def test_ignora_herramientas_no_solicitadas_durante_seguimiento_activo(self):
        seg = GestorSeguimiento(intervalo_parcial=0.0)
        seg.iniciar("Dictado continuo", modo="dictado_vivo")

        escribir_llamado = {"n": 0}
        original_escribir = REGISTRO.get("escribir_en_pantalla")
        try:
            @herramienta("escribir_en_pantalla", "Prueba bloqueo seguimiento")
            def _escribir_prueba(ctx, texto: str = "") -> str:
                escribir_llamado["n"] += 1
                return f"Escrito: {texto}"

            cli = ClienteLiveFalso()
            eventos = Eventos()
            sesion = SesionLive(
                agente=types.SimpleNamespace(avisar=lambda *a: None, turno=lambda t: "ok"),
                eventos=eventos,
                api_key="clave-test",
                vision=False,
                imprimir=lambda *_: None,
                cliente_factory=lambda: cli,
                reproductor_factory=ReproductorFalso,
                capturador_factory=CapturadorFalso,
                seguimiento=seg,
            )

            async def guion():
                await asyncio.sleep(0.02)
                cli.inyectar(
                    EventoLive(
                        tipo="herramienta",
                        call_id="call-dup-1",
                        nombre="escribir_en_pantalla",
                        args={"texto": "texto duplicado"},
                    )
                )
                await asyncio.sleep(0.04)
                eventos.poner("salir")

            t = asyncio.create_task(guion())
            rc = await sesion.ejecutar_async()
            await t
        finally:
            if original_escribir is not None:
                REGISTRO["escribir_en_pantalla"] = original_escribir
            seg.detener()

        self.assertEqual(rc, 0)
        self.assertEqual(escribir_llamado["n"], 0)
        self.assertEqual(len(cli.resultados_herramientas), 1)
        call_id, nombre, salida, es_error = cli.resultados_herramientas[0]
        self.assertEqual((call_id, nombre, es_error), ("call-dup-1", "escribir_en_pantalla", False))
        self.assertIn("modo seguimiento continuo", salida.lower())

    async def test_turno_activacion_no_se_filtra_al_seguimiento_pero_el_siguiente_si(self):
        herramientas.cargar()
        SEGUIMIENTO.detener()
        try:
            pantalla = {"texto": ""}
            llamadas_sync: list[tuple[str, str]] = []

            def sync_falso(anterior: str, nuevo: str) -> str:
                llamadas_sync.append((anterior, nuevo))
                pantalla["texto"] = nuevo
                return nuevo

            llm_falso = ModeloFalso(
                decir(json.dumps({
                    "decision": "actualizar",
                    "texto_actualizado": "Hola mundo.",
                    "respuesta_voz": "",
                })),
            )
            agente = types.SimpleNamespace(llm=llm_falso, avisar=lambda *a: None, turno=lambda t: "ok")
            cli = ClienteLiveFalso()
            hist = Historial(HOME / "f2_live_orden_activacion.db")
            eventos = Eventos()

            sesion = SesionLive(
                agente=agente,
                eventos=eventos,
                api_key="clave-test",
                vision=False,
                historial=hist,
                imprimir=lambda *_: None,
                cliente_factory=lambda: cli,
                reproductor_factory=ReproductorFalso,
                capturador_factory=CapturadorFalso,
                seguimiento=SEGUIMIENTO,
                sincronizar_fn=sync_falso,
            )

            async def guion():
                await asyncio.sleep(0.02)
                # 1) Parcial del turno de activación
                cli.inyectar(
                    EventoLive(
                        tipo="transcripcion_usuario",
                        texto="escribe lo que digo",
                        final=False,
                        transcript_id="t1",
                    )
                )
                await asyncio.sleep(0.01)
                # 2) Gemini activa seguimiento ANTES de que cierre t1
                cli.inyectar(
                    EventoLive(
                        tipo="herramienta",
                        call_id="call-start-1",
                        nombre="iniciar_seguimiento_en_vivo",
                        args={"objetivo": "Dictar en vivo", "modo": "dictado_vivo"},
                    )
                )
                await asyncio.sleep(0.03)
                # 3) Llega el final de t1: NO debe escribirse en el documento
                cli.inyectar(
                    EventoLive(
                        tipo="transcripcion_usuario",
                        texto="escribe lo que digo",
                        final=True,
                        transcript_id="t1",
                    )
                )
                await asyncio.sleep(0.04)
                # 4) Nuevo turno t2: SÍ debe escribirse
                cli.inyectar(
                    EventoLive(
                        tipo="transcripcion_usuario",
                        texto="Hola mundo",
                        final=True,
                        transcript_id="t2",
                    )
                )
                await asyncio.sleep(0.06)
                eventos.poner("salir")

            t = asyncio.create_task(guion())
            rc = await sesion.ejecutar_async()
            await t
        finally:
            SEGUIMIENTO.detener()

        self.assertEqual(rc, 0)
        self.assertEqual(pantalla["texto"], "Hola mundo")
        self.assertNotIn("escribe lo que digo", pantalla["texto"].lower())
        # El turno de activación sí se guarda normalmente en el historial
        msgs_usr = [m["texto"] for m in hist.pagina() if m["rol"] == "usuario"]
        self.assertIn("escribe lo que digo", msgs_usr)
        self.assertIn("Hola mundo", msgs_usr)

    async def test_rotar_clave_live_resetea_fotograma_y_envia_captura_a_nueva_clave(self):
        cli1 = ClienteLiveFalso()
        cli2 = ClienteLiveFalso()
        claves_pedidas: list[str] = []

        def factory(clave: str):
            claves_pedidas.append(clave)
            return cli1 if clave == "clave-uno" else cli2

        foto_constante = _fotograma(90, b"JPEG_PANTALLA_ACTUAL")

        def capturar_constante(**kwargs):
            return foto_constante

        eventos = Eventos()
        sesion = SesionLive(
            agente=types.SimpleNamespace(avisar=lambda *a: None, turno=lambda t: "ok"),
            eventos=eventos,
            api_key="clave-uno,clave-dos",
            vision=True,
            fps=20.0,
            imprimir=lambda *_: None,
            cliente_factory=factory,
            reproductor_factory=ReproductorFalso,
            capturador_factory=CapturadorFalso,
            capturar_fn=capturar_constante,
        )

        async def guion():
            await asyncio.sleep(0.08)
            # Cuota agotada en cli1 -> rotar a cli2 debe forzar envío inmediato aunque la pantalla no cambió
            cli1.inyectar(EventoLive(tipo="error", texto="429 RESOURCE_EXHAUSTED"))
            cli1.inyectar(EventoLive(tipo="cerrado"))
            await asyncio.sleep(0.10)
            eventos.poner("salir")

        t = asyncio.create_task(guion())
        rc = await sesion.ejecutar_async()
        await t

        self.assertEqual(rc, 0)
        self.assertEqual(claves_pedidas, ["clave-uno", "clave-dos"])
        self.assertEqual(cli1.fotogramas_enviados, [b"JPEG_PANTALLA_ACTUAL"])
        self.assertGreaterEqual(len(cli2.fotogramas_enviados), 1)
        self.assertEqual(cli2.fotogramas_enviados[0], b"JPEG_PANTALLA_ACTUAL")

    async def test_freno_no_se_desarma_por_deltas_interinos_y_aborta_seguimiento(self):
        seg = GestorSeguimiento(intervalo_parcial=0.0)
        seg.iniciar("Dictado continuo", modo="dictado_vivo")

        from asistente.escritorio.accion import AccionAbortada

        def sync_abortable(anterior: str, nuevo: str) -> str:
            FRENO.verificar()
            return nuevo

        cli = ClienteLiveFalso()
        ui = BurbujaFalsa()
        eventos = Eventos()
        sesion = SesionLive(
            agente=types.SimpleNamespace(avisar=lambda *a: None, turno=lambda t: "ok"),
            eventos=eventos,
            api_key="clave-test",
            vision=False,
            ui=ui,
            imprimir=lambda *_: None,
            cliente_factory=lambda: cli,
            reproductor_factory=ReproductorFalso,
            capturador_factory=CapturadorFalso,
            seguimiento=seg,
            sincronizar_fn=sync_abortable,
        )

        async def guion():
            await asyncio.sleep(0.02)
            FRENO.disparar()
            cli.inyectar(
                EventoLive(
                    tipo="transcripcion_usuario",
                    texto="texto que no debe desarmar freno ",
                    final=False,
                    transcript_id="t-freno",
                )
            )
            await asyncio.sleep(0.06)
            eventos.poner("salir")

        try:
            t = asyncio.create_task(guion())
            rc = await sesion.ejecutar_async()
            await t
            self.assertEqual(rc, 0)
            self.assertTrue(FRENO.abortado())
            self.assertFalse(seg.activo)
            avisos = [d.get("texto", "") for estado, d in ui.vistos if estado == "aviso"]
            self.assertTrue(any("Esc x2" in a for a in avisos), f"Avisos: {avisos}")
        finally:
            FRENO.armar()
            seg.detener()


class SesionVozManosLibresTests(unittest.TestCase):
    def setUp(self):
        herramientas.cargar()
        SEGUIMIENTO.detener()

    def tearDown(self):
        SEGUIMIENTO.detener()

    def test_sintesis_viva_manos_libres_en_sesion_voz(self):
        llm = ModeloFalso(
            pedir("iniciar_seguimiento_en_vivo", objetivo="Resumen por puntos", modo="sintesis_viva"),
            decir("Adelante, te escucho."),
            decir(json.dumps({
                "decision": "actualizar",
                "texto_actualizado": "- Arquitectura modular con pruebas offline",
                "respuesta_voz": "",
            })),
            decir(json.dumps({
                "decision": "actualizar",
                "texto_actualizado": "- Arquitectura modular con pruebas offline\n- Rotación automática de claves API",
                "respuesta_voz": "",
            })),
            decir(json.dumps({
                "decision": "detener",
                "texto_actualizado": "- Arquitectura modular con pruebas offline\n- Rotación automática de claves API",
                "respuesta_voz": "Listo.",
            })),
        )
        agente = Agente(llm, lambda _t: False, usar_instantaneo=False)

        eventos = Eventos()
        eventos.poner("voz")  # UN solo toque de atajo; las siguientes 3 cláusulas son manos libres

        grabaciones_kwargs: list[tuple[float | None, float | None]] = []

        class MicContinuo:
            def __init__(self, cantidad: int):
                self.audios = [np.ones(100, np.int16) for _ in range(cantidad)]
                self.tonos: list[str] = []

            def tono(self, tipo: str):
                self.tonos.append(tipo)

            def grabar(self, parar=lambda: False, silencio: float | None = None, espera: float | None = None):
                grabaciones_kwargs.append((silencio, espera))
                return self.audios.pop(0) if self.audios else None

        class VozObservadora:
            def __init__(self):
                self.dicho: list[str] = []

            def decir(self, texto: str, parar=lambda: False):
                limpio = para_hablar(texto)
                self.dicho.append(limpio)
                if limpio == "Listo.":
                    eventos.poner("salir")
                return True

            def callar(self):
                pass

        frases = [
            "ve armando un resumen de lo que digo",
            "primero definimos una arquitectura modular con pruebas offline",
            "segundo añadimos rotación automática de claves API",
            "listo ya terminé",
        ]

        pantalla = {"texto": ""}

        def sync_falso(anterior: str, nuevo: str) -> str:
            pantalla["texto"] = nuevo
            return nuevo

        mic = MicContinuo(len(frases))
        voz = VozObservadora()
        ui = BurbujaFalsa()
        hist = Historial(HOME / "f2_sesion_voz.db")

        from asistente.voz import sesion as mod_sesion
        notificar_prev = mod_sesion.notificar
        mod_sesion.notificar = lambda *a, **k: None
        try:
            s = SesionVoz(
                agente=agente,
                microfono=mic,
                voz=voz,
                transcribir=lambda _audio: frases.pop(0),
                eventos=eventos,
                llm=llm,
                imprimir=lambda *_: None,
                ui=ui,
                historial=hist,
                seguimiento=SEGUIMIENTO,
                sincronizar_fn=sync_falso,
            )
            rc = s.ejecutar()
        finally:
            mod_sesion.notificar = notificar_prev

        self.assertEqual(rc, 0)
        self.assertFalse(SEGUIMIENTO.activo)
        self.assertEqual(
            pantalla["texto"],
            "- Arquitectura modular con pruebas offline\n- Rotación automática de claves API",
        )
        # Solo habló al iniciar y al terminar; cero interrupciones durante las 2 cláusulas intermedias
        self.assertEqual(voz.dicho, ["Adelante, te escucho.", "Listo."])
        # Pitidos solo en el turno inicial; el modo continuo no pita entre cláusulas
        self.assertEqual(mic.tonos, ["inicio", "fin"])
        # Las cláusulas continuas usan ventana ágil (silencio=0.42, espera=8.0)
        self.assertEqual(grabaciones_kwargs[1:], [(0.42, 8.0), (0.42, 8.0), (0.42, 8.0)])


class MultiClaveSTTTests(unittest.TestCase):
    def setUp(self):
        escuchar._claves_stt_reposo.clear()

    def tearDown(self):
        escuchar._claves_stt_reposo.clear()

    def test_transcribir_gemini_rota_clave_tras_429_y_oculta_secretos(self):
        import openai

        audio = np.zeros(480, dtype=np.int16)
        claves_probadas: list[str] = []

        class Error429(openai.APIError):
            def __init__(self, msg: str):
                Exception.__init__(self, msg)
                self.status_code = 429

        class OpenAIFalso:
            def __init__(self, api_key: str, **kwargs):
                self.api_key = api_key
                self.chat = types.SimpleNamespace(
                    completions=types.SimpleNamespace(create=self._create)
                )

            def _create(self, **kwargs):
                claves_probadas.append(self.api_key)
                if self.api_key == "mala1":
                    raise Error429("429 quota exceeded for key mala1")
                msg = types.SimpleNamespace(content="hola apolo desde clave dos")
                return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)])

        with patch.dict(os.environ, {"GEMINI_API_KEY": "mala1,buena2"}), patch.object(
            openai, "OpenAI", OpenAIFalso
        ):
            texto1 = escuchar._transcribir_gemini(audio)
            texto2 = escuchar._transcribir_gemini(audio)

        self.assertEqual(texto1, "hola apolo desde clave dos")
        self.assertEqual(texto2, "hola apolo desde clave dos")
        # En la segunda llamada 'mala1' está en reposo y se salta directamente a 'buena2'
        self.assertEqual(claves_probadas, ["mala1", "buena2", "buena2"])
        self.assertIn("gemini:mala1", escuchar._claves_stt_reposo)

        # Si TODAS fallan con 429, el error es ErrorVoz (no permanente) y nunca filtra las claves
        escuchar._claves_stt_reposo.clear()

        class OpenAISiempre429:
            def __init__(self, api_key: str, **kwargs):
                self.api_key = api_key
                self.chat = types.SimpleNamespace(
                    completions=types.SimpleNamespace(create=self._create)
                )

            def _create(self, **kwargs):
                raise Error429(f"429 quota exceeded for {self.api_key}")

        with patch.dict(os.environ, {"GEMINI_API_KEY": "secreta_A,secreta_B"}), patch.object(
            openai, "OpenAI", OpenAISiempre429
        ):
            with self.assertRaises(ErrorVoz) as ctx:
                escuchar._transcribir_gemini(audio)
            self.assertNotIsInstance(ctx.exception, escuchar.ErrorPermanente)
            self.assertNotIn("secreta_A", str(ctx.exception))
            self.assertNotIn("secreta_B", str(ctx.exception))
            self.assertIn("[clave-oculta]", str(ctx.exception))


class RegresionTimeoutYAppsNativasTests(unittest.TestCase):
    def test_cadena_llm_timeout_max_rapido_no_espera_respaldo_lento(self):
        import time
        from asistente import llm as mod_llm
        from asistente.llm import CadenaLLM, ErrorLLM, REPOSO, REPOSO_RAPIDO

        proveedores_prueba = [
            {
                "nombre": "primario_lento",
                "base_url": "https://p1.invalid/v1",
                "clave": "TEST_FAST_P1",
                "modelo": "m1",
            },
            {
                "nombre": "respaldo_40s",
                "base_url": "https://p2.invalid/v1",
                "clave": "TEST_FAST_P2",
                "modelo": "m2",
            },
        ]
        timeouts_recibidos: list[float] = []
        p2_llamado = {"n": 0}

        class _ClienteConOpciones:
            def __init__(self, nombre: str, timeout: float | None = None):
                self._nombre = nombre
                self._timeout = timeout
                self.chat = types.SimpleNamespace(
                    completions=types.SimpleNamespace(create=self._create)
                )

            def with_options(self, timeout: float | None = None):
                if timeout is not None:
                    timeouts_recibidos.append(timeout)
                return _ClienteConOpciones(self._nombre, timeout=timeout)

            def _create(self, **kwargs):
                if self._nombre == "k1":
                    time.sleep(0.45)
                    raise TimeoutError("timed out")
                p2_llamado["n"] += 1
                time.sleep(5.0)
                raise AssertionError("No debió invocar respaldo lento tras vencer timeout_max")

        with patch.object(mod_llm, "PROVEEDORES", proveedores_prueba), patch.object(
            mod_llm,
            "OpenAI",
            side_effect=lambda api_key, **kw: _ClienteConOpciones(api_key),
        ), patch.object(mod_llm, "registrar"), patch.dict(
            os.environ,
            {"TEST_FAST_P1": "k1", "TEST_FAST_P2": "k2"},
            clear=False,
        ):
            cadena = CadenaLLM()
            t0 = time.monotonic()
            antes_epoch = time.time()
            with self.assertRaises(ErrorLLM) as ctx_err:
                cadena.completar([{"role": "user", "content": "borra eso"}], [], timeout_max=0.5)
            duracion = time.monotonic() - t0

        self.assertLess(duracion, 2.5)
        self.assertIn("Tiempo límite rápido agotado", str(ctx_err.exception))
        self.assertEqual(p2_llamado["n"], 0)
        self.assertTrue(timeouts_recibidos)
        self.assertLessEqual(timeouts_recibidos[0], 0.55)
        # Cooldown corto (15s) para timeouts de ruta rápida, no 120s
        reposo_p1 = cadena.en_reposo["primario_lento"] - antes_epoch
        self.assertGreaterEqual(reposo_p1, REPOSO_RAPIDO - 3)
        self.assertLess(reposo_p1, REPOSO - 30)

    def test_abrir_aplicacion_nativas_windows_sin_lnk(self):
        from asistente.herramientas import Contexto, sistema

        lanzados: list[list[str]] = []

        def _fake_popen(argv, **kwargs):
            lanzados.append(list(argv))
            return types.SimpleNamespace(pid=1234)

        ctx = Contexto(confirmar=lambda _: True)
        with patch.object(sistema, "ES_WINDOWS", True), patch.object(
            sistema, "_aplicaciones", return_value=[]
        ), patch.object(sistema.subprocess, "Popen", side_effect=_fake_popen), patch.object(
            sistema, "registrar"
        ):
            r1 = sistema.abrir_aplicacion(ctx, "notepad")
            r2 = sistema.abrir_aplicacion(ctx, "Bloc de notas")
            r3 = sistema.abrir_aplicacion(ctx, "el Paint")

        self.assertEqual(r1, "Abierto: Bloc de notas")
        self.assertEqual(r2, "Abierto: Bloc de notas")
        self.assertEqual(r3, "Abierto: Paint")
        self.assertEqual(lanzados, [["notepad.exe"], ["notepad.exe"], ["mspaint.exe"]])


if __name__ == "__main__":
    unittest.main()
