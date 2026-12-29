"""Pruebas unitarias de flujos visibles tipo Skydive (buscador Windows, navegador y puntero)."""
from __future__ import annotations

import asyncio
import ctypes
import sys
import time
import types
import unittest
from unittest.mock import patch

from asistente.agente import _sanitizar_args_log
from asistente.escritorio import accesibilidad, accion
from asistente.escritorio.accesibilidad import (
    ElementoUI,
    TablaElementos,
    buscar_campo_busqueda,
    es_ventana_navegador,
)
from asistente.escritorio.captura import Fotograma
from asistente.herramientas import Contexto, REGISTRO, herramienta
from asistente.herramientas import pantalla as herr_pantalla
from asistente.herramientas import seguimiento as herr_seguimiento
from asistente.herramientas import sistema


class TestFlujosVisiblesSkydive(unittest.TestCase):
    def setUp(self) -> None:
        self.ctx = Contexto(confirmar=lambda _: True)
        herr_pantalla.ULTIMA_TABLA = None
        herr_pantalla.ULTIMO_FOTOGRAMA = None
        with patch.object(accion.FRENO, "iniciar"):
            accion.FRENO.armar()

    def tearDown(self) -> None:
        with patch.object(accion.FRENO, "iniciar"):
            accion.FRENO.armar()

    def _tabla_youtube_abierto(self) -> TablaElementos:
        return TablaElementos(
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
                3: ElementoUI(
                    3,
                    "Enlace",
                    "Tutorial Rust desde cero - 15 minutos",
                    "",
                    (300, 260, 440, 60),
                ),
                4: ElementoUI(
                    4,
                    "Enlace",
                    "Rust avanzado en español",
                    "",
                    (300, 360, 440, 60),
                ),
            },
        )

    def test_buscar_campo_busqueda_distingue_omnibox_y_buscador_pagina(self) -> None:
        tabla = self._tabla_youtube_abierto()
        self.assertTrue(es_ventana_navegador(tabla))

        campo_pag, tipo_pag = buscar_campo_busqueda(tabla, preferir_pagina=True)
        self.assertIsNotNone(campo_pag)
        self.assertEqual(tipo_pag, "pagina")
        self.assertEqual(campo_pag.id, 2)
        self.assertEqual(campo_pag.nombre, "Buscar")

        campo_omni, tipo_omni = buscar_campo_busqueda(tabla, preferir_pagina=False)
        self.assertIsNotNone(campo_omni)
        self.assertEqual(tipo_omni, "omnibox")
        self.assertEqual(campo_omni.id, 1)

    def test_buscar_en_navegador_en_youtube_abierto_usa_buscador_pagina(self) -> None:
        tabla_desktop = TablaElementos(
            ventana_titulo="Explorador de archivos",
            proceso="explorer.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={},
        )
        tabla_yt = self._tabla_youtube_abierto()
        tabla_resultados = TablaElementos(
            ventana_titulo="tutorial rust - YouTube - Google Chrome",
            proceso="chrome.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={
                1: ElementoUI(1, "Campo de texto", "Buscar", "tutorial rust", (420, 115, 500, 40)),
                2: ElementoUI(2, "Enlace", "Aprende Rust en 20 minutos", "", (320, 260, 460, 60)),
            },
        )

        with (
            patch.object(
                herr_pantalla,
                "inspeccionar_ventana",
                side_effect=[tabla_desktop, tabla_yt, tabla_resultados],
            ),
            patch.object(herr_pantalla, "_enfocar_ventana_so", return_value=True) as mock_enfocar,
            patch.object(herr_pantalla, "escribir_texto", return_value="Escrito") as mock_escribir,
            patch.object(herr_pantalla, "capturar_pantalla") as mock_captura,
            patch.object(sistema, "abrir") as mock_abrir,
            patch.object(herr_pantalla.time, "sleep"),
            patch.object(herr_pantalla, "registrar"),
        ):
            res = herr_pantalla.buscar_en_navegador(self.ctx, "tutorial rust", sitio="youtube")

        mock_enfocar.assert_called_once_with("navegador")
        mock_abrir.assert_not_called()
        mock_captura.assert_not_called()
        mock_escribir.assert_called_once()
        self.assertEqual(mock_escribir.call_args.args[0], "tutorial rust")
        self.assertEqual(mock_escribir.call_args.kwargs["el"].id, 2)
        self.assertTrue(mock_escribir.call_args.kwargs["limpiar"])
        self.assertTrue(mock_escribir.call_args.kwargs["enter"])
        self.assertIn('Búsqueda realizada: "tutorial rust" en youtube.', res)
        self.assertIn("#2 [Enlace] \"Aprende Rust en 20 minutos\"", res)
        self.assertIs(herr_pantalla.ULTIMA_TABLA, tabla_resultados)

    def test_buscar_en_navegador_navega_primero_a_sitio_y_luego_busca(self) -> None:
        tabla_nueva = TablaElementos(
            ventana_titulo="Nueva pestaña - Google Chrome",
            proceso="chrome.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={
                1: ElementoUI(
                    1,
                    "Campo de texto",
                    "Barra de direcciones y búsqueda",
                    "",
                    (120, 48, 800, 34),
                ),
            },
        )
        tabla_yt = self._tabla_youtube_abierto()
        tabla_resultados = TablaElementos(
            ventana_titulo="lofi hip hop - YouTube - Google Chrome",
            proceso="chrome.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={
                1: ElementoUI(1, "Enlace", "lofi hip hop radio - beats to relax/study to", "", (320, 260, 460, 60)),
            },
        )

        with (
            patch.object(
                herr_pantalla,
                "inspeccionar_ventana",
                side_effect=[tabla_nueva, tabla_yt, tabla_resultados],
            ),
            patch.object(herr_pantalla, "escribir_texto", return_value="Escrito") as mock_escribir,
            patch.object(herr_pantalla.time, "sleep"),
            patch.object(herr_pantalla, "registrar"),
        ):
            res = herr_pantalla.buscar_en_navegador(self.ctx, "lofi hip hop", sitio="youtube")

        self.assertEqual(mock_escribir.call_count, 2)
        # 1ª escritura: navegar a youtube.com en la omnibox (#1)
        primera = mock_escribir.call_args_list[0]
        self.assertEqual(primera.args[0], "youtube.com")
        self.assertEqual(primera.kwargs["el"].id, 1)
        self.assertTrue(primera.kwargs["enter"])
        # 2ª escritura: buscar "lofi hip hop" en el buscador de YouTube (#2)
        segunda = mock_escribir.call_args_list[1]
        self.assertEqual(segunda.args[0], "lofi hip hop")
        self.assertEqual(segunda.kwargs["el"].id, 2)
        self.assertTrue(segunda.kwargs["enter"])
        self.assertIn("lofi hip hop radio", res)

    def test_mover_raton_por_objetivo_y_coordenadas(self) -> None:
        herr_pantalla.ULTIMA_TABLA = self._tabla_youtube_abierto()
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

        movimientos: list[tuple[int, int]] = []
        with (
            patch.object(
                herr_pantalla,
                "_deslizar_o_mover",
                side_effect=lambda px, py: movimientos.append((px, py)),
            ),
            patch.object(herr_pantalla, "registrar"),
        ):
            r_obj = herr_pantalla.mover_raton(self.ctx, objetivo="primer video")
            r_xy = herr_pantalla.mover_raton(self.ctx, x=640, y=360)

        # Centro de #3 (300, 260, 440, 60) -> (520, 290); (640, 360) en 1280x720 -> (960, 540)
        self.assertEqual(movimientos, [(520, 290), (960, 540)])
        self.assertIn("#3", r_obj)
        self.assertIn("(520, 290)", r_obj)
        self.assertIn("(960, 540)", r_xy)

    def test_abrir_aplicacion_buscador_windows_clic_en_resultado_app(self) -> None:
        tabla_inicio = TablaElementos(
            ventana_titulo="Búsqueda",
            proceso="SearchHost.exe",
            rect_ventana=(500, 300, 800, 700),
            elementos={
                1: ElementoUI(1, "Campo de texto", "Cuadro de búsqueda", "", (540, 340, 600, 36)),
            },
        )
        tabla_resultados = TablaElementos(
            ventana_titulo="Búsqueda",
            proceso="SearchHost.exe",
            rect_ventana=(500, 300, 800, 700),
            elementos={
                1: ElementoUI(1, "Campo de texto", "Cuadro de búsqueda", "Spotify", (540, 340, 600, 36)),
                2: ElementoUI(2, "Elemento", "Spotify - Buscar en la web", "", (540, 420, 420, 44)),
                3: ElementoUI(3, "Elemento", "Spotify Aplicación", "", (540, 470, 420, 48)),
            },
        )

        with (
            patch.object(sistema, "ES_WINDOWS", True),
            patch.object(sistema, "_aplicaciones", return_value=[]),
            patch.object(sistema, "_esperar_ventana_nueva_win"),
            patch.object(sistema, "registrar"),
            patch.object(sistema.time, "sleep"),
            patch.object(accesibilidad, "inspeccionar_ventana", side_effect=[tabla_inicio, tabla_resultados]),
            patch.object(accion, "presionar_combinacion", return_value="ok") as mock_tecla,
            patch.object(accion, "mover_cursor") as mock_mover,
            patch.object(accion, "escribir_texto", return_value="ok") as mock_escribir,
            patch.object(accion, "clic_elemento", return_value="Clic OK") as mock_clic,
        ):
            # Si existe deslizar_cursor en accion (Wave 7A), también lo interceptamos para no mover ratón real
            if hasattr(accion, "deslizar_cursor"):
                with patch.object(accion, "deslizar_cursor"):
                    res = sistema.abrir_aplicacion(self.ctx, "Spotify", modo="buscador")
            else:
                res = sistema.abrir_aplicacion(self.ctx, "Spotify", modo="buscador")

        mock_tecla.assert_called_once_with("win+s")
        mock_escribir.assert_called_once_with("Spotify", enter=False)
        mock_clic.assert_called_once()
        self.assertEqual(mock_clic.call_args.args[0].id, 3)
        self.assertEqual(mock_clic.call_args.kwargs["modo"], "visible")
        self.assertTrue(res.startswith("Abierto desde el buscador: "))
        self.assertIn("Spotify", res)
        if not hasattr(accion, "deslizar_cursor"):
            mock_mover.assert_called_once()

    def test_abrir_aplicacion_buscador_windows_rechaza_resultados_solo_web(self) -> None:
        tabla_inicio = TablaElementos(
            ventana_titulo="Búsqueda",
            proceso="SearchHost.exe",
            rect_ventana=(500, 300, 800, 700),
            elementos={
                1: ElementoUI(1, "Campo de texto", "Cuadro de búsqueda", "", (540, 340, 600, 36)),
            },
        )
        tabla_solo_web = TablaElementos(
            ventana_titulo="Búsqueda",
            proceso="SearchHost.exe",
            rect_ventana=(500, 300, 800, 700),
            elementos={
                1: ElementoUI(1, "Campo de texto", "Cuadro de búsqueda", "appinventada999", (540, 340, 600, 36)),
                2: ElementoUI(2, "Elemento", "appinventada999 - Buscar en la web", "", (540, 420, 420, 44)),
            },
        )

        teclas: list[str] = []
        with (
            patch.object(sistema, "ES_WINDOWS", True),
            patch.object(sistema, "_aplicaciones", return_value=[]),
            patch.object(sistema, "_esperar_ventana_nueva_win"),
            patch.object(sistema, "registrar"),
            patch.object(sistema.time, "sleep"),
            patch.object(accesibilidad, "inspeccionar_ventana", side_effect=[tabla_inicio, tabla_solo_web]),
            patch.object(accion, "presionar_combinacion", side_effect=lambda t: teclas.append(t) or "ok"),
            patch.object(accion, "mover_cursor"),
            patch.object(accion, "escribir_texto", return_value="ok"),
            patch.object(accion, "clic_elemento") as mock_clic,
        ):
            if hasattr(accion, "deslizar_cursor"):
                with patch.object(accion, "deslizar_cursor"):
                    res = sistema.abrir_aplicacion(self.ctx, "appinventada999", modo="buscador")
            else:
                res = sistema.abrir_aplicacion(self.ctx, "appinventada999", modo="buscador")

        self.assertEqual(teclas, ["win+s", "escape"])
        mock_clic.assert_not_called()
        self.assertIn("No encontré ninguna aplicación instalada", res)

    def test_abrir_aplicacion_buscador_cae_a_directo_si_searchhost_no_abre(self) -> None:
        tabla_ajena = TablaElementos(
            ventana_titulo="Visual Studio Code",
            proceso="Code.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={},
        )
        lanzados: list[list[str]] = []

        def _fake_popen(argv, **kwargs):
            lanzados.append(list(argv))
            return types.SimpleNamespace(pid=4321)

        with (
            patch.object(sistema, "ES_WINDOWS", True),
            patch.object(sistema, "_aplicaciones", return_value=[]),
            patch.object(sistema, "_esperar_ventana_nueva_win"),
            patch.object(sistema, "registrar"),
            patch.object(sistema.time, "sleep"),
            patch.object(sistema.subprocess, "Popen", side_effect=_fake_popen),
            patch.object(accesibilidad, "inspeccionar_ventana", return_value=tabla_ajena),
            patch.object(accion, "presionar_combinacion", return_value="ok") as mock_tecla,
            patch.object(accion, "escribir_texto") as mock_escribir,
        ):
            res = sistema.abrir_aplicacion(self.ctx, "notepad", modo="buscador")

        self.assertEqual([c.args[0] for c in mock_tecla.call_args_list], ["win+s", "escape"])
        mock_escribir.assert_not_called()
        self.assertEqual(lanzados, [["notepad.exe"]])
        self.assertEqual(res, "Abierto: Bloc de notas")

    def test_enfocar_ventana_hwnd_win64_grande_sin_overflow(self) -> None:
        hwnd_objetivo = 0x80012345
        hwnd_otro = 0x80099999
        estado = {"fg": hwnd_otro}
        llamadas_attach: list[tuple[int, int, bool]] = []

        class _User32Falso:
            def IsIconic(self, h):
                assert isinstance(h, ctypes.c_void_p) and h.value == hwnd_objetivo
                return 0

            def ShowWindow(self, h, cmd):
                assert isinstance(h, ctypes.c_void_p) and h.value == hwnd_objetivo
                return 1

            def SetForegroundWindow(self, h):
                assert isinstance(h, ctypes.c_void_p) and h.value == hwnd_objetivo
                if llamadas_attach:
                    estado["fg"] = hwnd_objetivo
                return 1

            def BringWindowToTop(self, h):
                assert isinstance(h, ctypes.c_void_p) and h.value == hwnd_objetivo
                return 1

            def GetForegroundWindow(self):
                return estado["fg"]

            def GetWindowThreadProcessId(self, h, _pid_ptr):
                assert isinstance(h, ctypes.c_void_p)
                return 1001 if h.value == hwnd_otro else 2002

            def AttachThreadInput(self, t1, t2, attach):
                assert isinstance(t1, ctypes.c_uint32) and isinstance(t2, ctypes.c_uint32)
                llamadas_attach.append((t1.value, t2.value, bool(attach)))
                return 1

        class _Kernel32Falso:
            def GetCurrentThreadId(self):
                return 3003

        windll_falso = types.SimpleNamespace(user32=_User32Falso(), kernel32=_Kernel32Falso())
        with (
            patch.object(accesibilidad, "ES_WINDOWS", True),
            patch.object(accesibilidad, "_buscar_hwnd_win", return_value=hwnd_objetivo),
            patch.object(accesibilidad.ctypes, "windll", windll_falso, create=True),
        ):
            ok = accesibilidad.enfocar_ventana("chrome")

        self.assertTrue(ok)
        # Se adjuntaron hilos y todos fueron liberados con False en finally
        adj = [(a, b) for a, b, fl in llamadas_attach if fl]
        lib = [(a, b) for a, b, fl in llamadas_attach if not fl]
        self.assertTrue(adj)
        self.assertEqual(lib, list(reversed(adj)))

    def test_freno_durante_buscador_windows_aborta_sin_lanzar_directo(self) -> None:
        tabla_ajena = TablaElementos(
            ventana_titulo="Escritorio",
            proceso="explorer.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={},
        )

        def _inspeccionar_y_disparar_freno(**_kwargs):
            accion.FRENO.disparar()
            return tabla_ajena

        with (
            patch.object(sistema, "ES_WINDOWS", True),
            patch.object(sistema, "_aplicaciones", return_value=[]),
            patch.object(sistema.time, "sleep"),
            patch.object(sistema.subprocess, "Popen") as mock_popen,
            patch.object(accesibilidad, "inspeccionar_ventana", side_effect=_inspeccionar_y_disparar_freno),
            patch.object(accion, "presionar_combinacion", return_value="ok"),
        ):
            res = sistema.abrir_aplicacion(self.ctx, "notepad", modo="buscador")

        mock_popen.assert_not_called()
        self.assertIn("emergencia", res.lower())

    def test_firefox_es_omnibox_pegar_url_y_google_buscando_youtube(self) -> None:
        tabla_firefox = TablaElementos(
            ventana_titulo="Mi herramienta - Mozilla Firefox",
            proceso="firefox.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={
                1: ElementoUI(
                    1,
                    "Campo de texto",
                    "Buscar con Google o introducir una dirección",
                    "https://ejemplo.org",
                    (140, 130, 820, 34),
                ),
                2: ElementoUI(
                    2,
                    "Campo de texto",
                    "Pegar URL del video",
                    "",
                    (400, 300, 480, 40),
                ),
            },
        )
        omni, tipo_omni = buscar_campo_busqueda(tabla_firefox, preferir_pagina=False)
        self.assertIsNotNone(omni)
        self.assertEqual((omni.id, tipo_omni), (1, "omnibox"))

        pag, tipo_pag = buscar_campo_busqueda(tabla_firefox, preferir_pagina=True)
        self.assertIsNotNone(pag)
        self.assertEqual((pag.id, tipo_pag), (2, "pagina"))

        # Google buscando "youtube tutorial" NO debe confundirse con estar ya en YouTube
        tabla_google_yt = TablaElementos(
            ventana_titulo="youtube tutorial - Buscar con Google - Google Chrome",
            proceso="chrome.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={
                1: ElementoUI(
                    1,
                    "Campo de texto",
                    "Barra de direcciones y búsqueda",
                    "https://www.google.com/search?q=youtube",
                    (120, 48, 800, 34),
                ),
                2: ElementoUI(
                    2,
                    "Campo de texto",
                    "Buscar",
                    "youtube tutorial",
                    (320, 135, 520, 40),
                ),
            },
        )
        tabla_yt = self._tabla_youtube_abierto()
        tabla_final = TablaElementos(
            ventana_titulo="rust - YouTube - Google Chrome",
            proceso="chrome.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={
                1: ElementoUI(1, "Enlace", "Rust para principiantes", "", (320, 260, 440, 60)),
            },
        )

        with (
            patch.object(
                herr_pantalla,
                "inspeccionar_ventana",
                side_effect=[tabla_google_yt, tabla_yt, tabla_final],
            ),
            patch.object(herr_pantalla, "escribir_texto", return_value="ok") as mock_escribir,
            patch.object(herr_pantalla.time, "sleep"),
            patch.object(herr_pantalla, "registrar"),
        ):
            res = herr_pantalla.buscar_en_navegador(self.ctx, "rust", sitio="youtube")

        self.assertEqual(mock_escribir.call_count, 2)
        self.assertEqual(mock_escribir.call_args_list[0].args[0], "youtube.com")
        self.assertEqual(mock_escribir.call_args_list[0].kwargs["el"].id, 1)
        self.assertEqual(mock_escribir.call_args_list[1].args[0], "rust")
        self.assertEqual(mock_escribir.call_args_list[1].kwargs["el"].id, 2)
        self.assertIn("Rust para principiantes", res)

    def test_sanitizar_args_log_redacta_consulta_busqueda_web(self) -> None:
        red = _sanitizar_args_log("buscar_en_navegador", {"consulta": "secreto", "sitio": "youtube"})
        self.assertEqual(red["consulta"], "[7 caracteres]")
        self.assertEqual(red["sitio"], "youtube")
        self.assertNotIn("secreto", str(red))

    def test_barra_tareas_windows_brave_y_windows_inicio_exactos(self) -> None:
        tabla = TablaElementos(
            ventana_titulo="YouTube - Brave",
            proceso="brave.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={
                1: ElementoUI(1, "Enlace", "Tutorial de Windows 11 en Brave", "", (300, 240, 420, 40)),
                2: ElementoUI(
                    2,
                    "Botón",
                    accesibilidad._formatear_nombre_barra_tareas("Start"),
                    "",
                    (628, 1032, 45, 48),
                ),
                3: ElementoUI(
                    3,
                    "Botón",
                    accesibilidad._formatear_nombre_barra_tareas("Brave - 2 running windows pinned"),
                    "",
                    (897, 1032, 44, 48),
                ),
                4: ElementoUI(
                    4,
                    "Botón",
                    accesibilidad._formatear_nombre_barra_tareas("Terminal - 1 running window pinned"),
                    "",
                    (985, 1032, 44, 48),
                ),
            },
        )

        self.assertEqual(tabla.elementos[2].nombre, "Inicio / Windows (barra de tareas)")
        self.assertEqual(tabla.elementos[3].nombre, "Brave (barra de tareas)")
        self.assertEqual(tabla.elementos[4].nombre, "Terminal (barra de tareas)")

        brave = tabla.buscar("icono de Brave")
        self.assertIsNotNone(brave)
        self.assertEqual(brave.id, 3)
        self.assertEqual(brave.centro(), (919, 1056))

        win = tabla.buscar("icono de Windows")
        self.assertIsNotNone(win)
        self.assertEqual(win.id, 2)
        self.assertEqual(win.centro(), (650, 1056))

        inicio = tabla.buscar("botón de inicio")
        self.assertIsNotNone(inicio)
        self.assertEqual(inicio.id, 2)
        self.assertEqual(inicio.centro(), (650, 1056))

    def test_a_pantalla_acota_bordes_y_detecta_pixeles_nativos(self) -> None:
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
        self.assertEqual(herr_pantalla._a_pantalla(640, 360), (960, 540))
        self.assertEqual(herr_pantalla._a_pantalla(1500, 500), (1500, 500))
        self.assertEqual(herr_pantalla._a_pantalla(3000, 2000), (1919, 1079))
        self.assertEqual(herr_pantalla._a_pantalla(-100, -50), (0, 0))

    def test_resolver_objetivo_fallback_iconos_escritorio(self) -> None:
        tabla_activa = TablaElementos(
            ventana_titulo="Bloc de notas",
            proceso="notepad.exe",
            rect_ventana=(100, 100, 800, 600),
            elementos={
                1: ElementoUI(1, "Botón", "Inicio / Windows (barra de tareas)", "", (628, 1032, 45, 48)),
            },
        )
        tabla_escritorio = TablaElementos(
            ventana_titulo="Escritorio",
            proceso="explorer.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={
                1: ElementoUI(
                    1,
                    "Elemento",
                    "Papelera de reciclaje / Recycle Bin (escritorio)",
                    "",
                    (20, 20, 74, 86),
                ),
            },
        )
        llamadas: list[str] = []

        def _fake_inspeccionar(ventana: str = "", **_kwargs):
            llamadas.append(ventana)
            return tabla_escritorio if ventana == "escritorio" else tabla_activa

        with patch.object(herr_pantalla, "inspeccionar_ventana", side_effect=_fake_inspeccionar):
            el, tabla = herr_pantalla._resolver_objetivo("icono de papelera de reciclaje")

        self.assertEqual(llamadas, ["", "escritorio"])
        self.assertIsNotNone(el)
        self.assertEqual(el.id, 1)
        self.assertEqual(el.nombre, "Papelera de reciclaje / Recycle Bin (escritorio)")
        self.assertIs(tabla, tabla_escritorio)
        self.assertIs(herr_pantalla.ULTIMA_TABLA, tabla_escritorio)

    def test_chat_propio_apolo_cede_foco_a_ventana_trasera_en_tecla_y_escritura(self) -> None:
        self.assertTrue(accesibilidad.es_ventana_propia_info("Apolo", "python.exe"))
        self.assertTrue(accesibilidad.es_ventana_propia_info("Apolo burbuja", "pythonw.exe"))
        self.assertFalse(accesibilidad.es_ventana_propia_info("YouTube - Brave", "brave.exe"))

        orden: list[tuple] = []
        with (
            patch.object(herr_pantalla, "ventana_activa_es_propia", return_value=True),
            patch.object(
                herr_pantalla,
                "_enfocar_ventana_so",
                side_effect=lambda v="": (orden.append(("enfocar", v)), True)[1],
            ),
            patch.object(
                herr_pantalla,
                "presionar_combinacion",
                side_effect=lambda t: (orden.append(("tecla", t)), f"Pulsado {t}")[1],
            ),
            patch.object(
                herr_pantalla,
                "escribir_texto",
                side_effect=lambda txt, **kw: (orden.append(("escribir", txt, kw.get("enter"))), "Texto escrito.")[1],
            ),
            patch.object(herr_pantalla.time, "sleep"),
            patch.object(herr_pantalla, "registrar"),
        ):
            r_tecla = herr_pantalla.presionar_tecla(self.ctx, "ctrl+t")
            r_esc = herr_pantalla.escribir_en_pantalla(
                self.ctx, "github.com/trending", presionar_enter=True
            )

        self.assertIn("ctrl+t", r_tecla)
        self.assertIn("Texto escrito", r_esc)
        self.assertEqual(
            orden,
            [
                ("enfocar", ""),
                ("tecla", "ctrl+t"),
                ("enfocar", ""),
                ("escribir", "github.com/trending", True),
            ],
        )

    def test_hacer_clic_con_ventana_enfoca_brave_antes_del_clic(self) -> None:
        tabla_brave = TablaElementos(
            ventana_titulo="Trending repositories on GitHub - Brave",
            proceso="brave.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={
                73: ElementoUI(73, "Enlace", "agent-sprite-forge", "", (520, 467, 208, 40)),
                99: ElementoUI(99, "Botón", "Brave (barra de tareas)", "", (897, 1032, 44, 48)),
            },
        )
        orden: list[tuple] = []

        with (
            patch.object(herr_pantalla, "inspeccionar_ventana", return_value=tabla_brave),
            patch.object(
                herr_pantalla,
                "_enfocar_ventana_so",
                side_effect=lambda v="": (orden.append(("enfocar", v)), True)[1],
            ),
            patch.object(
                herr_pantalla,
                "clic_elemento",
                side_effect=lambda el, **kw: (orden.append(("clic", el.id, el.nombre)), "Clic OK")[1],
            ),
            patch.object(herr_pantalla.time, "sleep"),
            patch.object(herr_pantalla, "registrar"),
        ):
            res = herr_pantalla.hacer_clic(self.ctx, objetivo="agent-sprite-forge", ventana="Brave")
            res_tb = herr_pantalla.hacer_clic(self.ctx, objetivo="Brave (barra de tareas)", ventana="Brave")

        self.assertEqual(res, "Clic OK")
        self.assertEqual(res_tb, "Clic OK")
        self.assertEqual(
            orden,
            [
                ("enfocar", "Brave"),
                ("clic", 73, "agent-sprite-forge"),
                ("clic", 99, "Brave (barra de tareas)"),
            ],
        )

    def test_buscador_windows_cierra_escape_en_timeout_y_navegador_no_teclea_en_explorer(self) -> None:
        # 1) _abrir_por_buscador_windows cierra Win+S con Escape cuando SearchHost nunca aparece
        tabla_ajena = TablaElementos(
            ventana_titulo="Windows Search",
            proceso="explorer.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={},
        )
        teclas_buscador: list[str] = []
        with (
            patch.object(sistema, "ES_WINDOWS", True),
            patch.object(sistema, "_aplicaciones", return_value=[]),
            patch.object(sistema.time, "sleep"),
            patch.object(accesibilidad, "inspeccionar_ventana", return_value=TablaElementos("Escritorio", "explorer.exe", None, {})),
            patch.object(accion, "presionar_combinacion", side_effect=lambda t: teclas_buscador.append(t) or "ok"),
        ):
            res_busc = sistema._abrir_por_buscador_windows("Brave")

        self.assertIsNone(res_busc)
        self.assertEqual(teclas_buscador, ["win+s", "escape"])

        # 2) buscar_en_navegador NUNCA teclea ni manda ctrl+l en explorer.exe; cae a sistema.abrir con URL de búsqueda
        abiertos: list[str] = []
        with (
            patch.object(herr_pantalla, "inspeccionar_ventana", return_value=tabla_ajena),
            patch.object(herr_pantalla, "_enfocar_ventana_so", return_value=False),
            patch.object(
                sistema,
                "abrir",
                side_effect=lambda _ctx, url: (abiertos.append(url), f"Abierto: {url}")[1],
            ),
            patch.object(herr_pantalla, "escribir_texto") as mock_escribir,
            patch.object(herr_pantalla, "presionar_combinacion") as mock_tecla,
            patch.object(herr_pantalla.time, "sleep"),
            patch.object(herr_pantalla, "registrar"),
        ):
            res_nav = herr_pantalla.buscar_en_navegador(self.ctx, "Midudev", sitio="youtube")

        mock_escribir.assert_not_called()
        mock_tecla.assert_not_called()
        self.assertIn("https://www.youtube.com/results?search_query=Midudev", abiertos)
        self.assertIn('Búsqueda realizada: "Midudev" en youtube.', res_nav)

    def test_abrir_aplicacion_buscador_linux_rofi_y_hyprland_foco(self) -> None:
        apps_linux = [
            {
                "id": "firefox",
                "nombre": "Firefox",
                "nombre_es": "Firefox",
                "generico": "Navegador web",
                "exec": "firefox %u",
            }
        ]
        lanzados: list[list[str]] = []

        def _fake_which(binario: str) -> str | None:
            if binario in ("rofi", "wtype", "hyprctl"):
                return f"/usr/bin/{binario}"
            return None

        def _fake_popen(argv, **kwargs):
            lanzados.append(list(argv))
            return types.SimpleNamespace(pid=7777)

        # 1) App existente: lanza rofi -show drun y escribe "Firefox" con Enter
        with (
            patch.object(sistema, "ES_WINDOWS", False),
            patch.object(sistema, "_aplicaciones", return_value=apps_linux),
            patch.object(sistema.shutil, "which", side_effect=_fake_which),
            patch.object(sistema.subprocess, "Popen", side_effect=_fake_popen),
            patch.object(sistema.time, "sleep"),
            patch.object(sistema, "registrar"),
            patch.object(accion, "escribir_texto", return_value="ok") as mock_esc,
        ):
            res_ok = sistema.abrir_aplicacion(self.ctx, "firefox", modo="buscador")

        self.assertEqual(lanzados, [["rofi", "-show", "drun"]])
        mock_esc.assert_called_once_with("Firefox", enter=True)
        self.assertEqual(res_ok, "Abierto desde el lanzador: Firefox")

        # 2) App inexistente: NO lanza rofi y devuelve "No encontré ninguna aplicación..."
        lanzados.clear()
        with (
            patch.object(sistema, "ES_WINDOWS", False),
            patch.object(sistema, "_aplicaciones", return_value=apps_linux),
            patch.object(sistema.shutil, "which", side_effect=_fake_which),
            patch.object(sistema.subprocess, "Popen", side_effect=_fake_popen),
            patch.object(sistema.time, "sleep"),
            patch.object(accion, "escribir_texto") as mock_esc_no,
        ):
            res_no = sistema.abrir_aplicacion(self.ctx, "appinventada", modo="buscador")

        self.assertEqual(lanzados, [])
        mock_esc_no.assert_not_called()
        self.assertIn("No encontré ninguna aplicación instalada", res_no)

        # 3) enfocar_ventana("navegador") en Linux con Hyprland salta ventana propia de Apolo y enfoca Brave
        clientes_json = (
            '[{"address":"0xaaa","mapped":true,"title":"Apolo","class":"python3"},'
            '{"address":"0xbbb","mapped":true,"title":"GitHub Trending - Brave","class":"brave-browser"}]'
        )
        comandos_hypr: list[list[str]] = []

        def _fake_correr(argv: list[str], tiempo: float = 2.0) -> tuple[int, str]:
            comandos_hypr.append(list(argv))
            if argv == ["hyprctl", "clients", "-j"]:
                return 0, clientes_json
            return 0, "ok"

        with (
            patch.object(accesibilidad, "ES_WINDOWS", False),
            patch.object(accesibilidad.shutil, "which", side_effect=_fake_which),
            patch.object(accesibilidad, "_correr_corto", side_effect=_fake_correr),
        ):
            ok_nav = accesibilidad.enfocar_ventana("navegador")
            ok_atras = accesibilidad.enfocar_ventana("")

        self.assertTrue(ok_nav)
        self.assertTrue(ok_atras)
        self.assertEqual(
            comandos_hypr,
            [
                ["hyprctl", "clients", "-j"],
                ["hyprctl", "dispatch", "focuswindow", "address:0xbbb"],
                ["hyprctl", "clients", "-j"],
                ["hyprctl", "dispatch", "focuswindow", "address:0xbbb"],
            ],
        )

    def test_formatear_prioriza_campos_texto_profundos_y_barra_tareas(self) -> None:
        elementos = {
            i: ElementoUI(i, "Botón", f"Botón barra {i}", "", (i * 20, 40, 20, 20))
            for i in range(1, 21)
        }
        elementos[108] = ElementoUI(108, "Campo de texto", "Buscar", "", (420, 115, 500, 40))
        elementos[120] = ElementoUI(120, "Botón", "Brave (barra de tareas)", "", (897, 1032, 44, 48))
        tabla = TablaElementos("YouTube - Brave", "brave.exe", (0, 0, 1920, 1080), elementos)

        salida = tabla.formatear(limite=10)
        self.assertIn('#108 [Campo de texto] "Buscar"', salida)
        self.assertIn('#120 [Botón] "Brave (barra de tareas)"', salida)

    def test_enfocar_ventana_multi_brave_y_pestana_por_x_y_nombre_limpio(self) -> None:
        # 1) Limpieza de sufijo "- Memory usage - 68.2 MB" en TabItemControl al inspeccionar
        class _Rect:
            def __init__(self, left, top, right, bottom):
                self.left, self.top, self.right, self.bottom = left, top, right, bottom

        class _TabCtrl:
            ControlTypeName = "TabItemControl"
            IsOffscreen = False
            IsEnabled = True
            IsPassword = False

            def __init__(self, name, x):
                self.Name = name
                self.BoundingRectangle = _Rect(x, 8, x + 180, 38)

            def GetChildren(self):
                return []

        class _Raiz:
            def __init__(self, hijos):
                self._hijos = hijos

            def GetChildren(self):
                return self._hijos

        class _InitCtx:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        raiz_dev = _Raiz([
            _TabCtrl("Desarrollo de Software - Memory usage - 68.2 MB", 60),
            _TabCtrl("Trello - Uso de memoria - 110 MB", 260),
        ])
        auto_falso = types.SimpleNamespace(
            UIAutomationInitializerInThread=_InitCtx,
            ControlFromHandle=lambda _hwnd: raiz_dev,
            PatternId=types.SimpleNamespace(ValuePattern=10002),
        )
        with (
            patch.object(accesibilidad, "_info_hwnd_win", return_value=("Desarrollo de Software - Brave", "brave.exe", (0, 0, 1920, 1080))),
            patch.dict(sys.modules, {"uiautomation": auto_falso}),
        ):
            tabla_limpia = accesibilidad._inspeccionar_hwnd_win(2002, max_elementos=20)
        self.assertEqual(tabla_limpia.elementos[1].rol, "Pestaña")
        self.assertEqual(tabla_limpia.elementos[1].nombre, "Desarrollo de Software")
        self.assertEqual(tabla_limpia.elementos[2].nombre, "Trello")

        # 2) TablaElementos.formatear prioriza controles "Pestaña" aunque haya muchos botones
        muchos = {i: ElementoUI(i, "Botón", f"Btn {i}", "", (i * 15, 100, 15, 15)) for i in range(1, 20)}
        muchos[55] = ElementoUI(55, "Pestaña", "Desarrollo de Software", "", (60, 8, 180, 30))
        tabla_prio = TablaElementos("Brave", "brave.exe", (0, 0, 1920, 1080), muchos)
        self.assertIn('#55 [Pestaña] "Desarrollo de Software"', tabla_prio.formatear(limite=6))

        # 3) Primera pestaña ordenada izquierda->derecha por X (NO por ID UIA)
        tabla_desordenada = TablaElementos(
            ventana_titulo="Trello - Brave",
            proceso="brave.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={
                10: ElementoUI(10, "Pestaña", "Docs", "", (520, 8, 180, 30)),
                11: ElementoUI(11, "Pestaña", "Inicio", "", (80, 8, 180, 30)),
                12: ElementoUI(12, "Pestaña", "Trello", "", (300, 8, 180, 30)),
            },
        )
        enfocados_1: list[int] = []
        clicados_1: list[ElementoUI] = []
        with (
            patch.object(accesibilidad, "ES_WINDOWS", True),
            patch.object(accesibilidad, "_enumerar_ventanas_win", return_value=[(1001, "Trello - Brave", "brave.exe")]),
            patch.object(accesibilidad, "_enfocar_hwnd_win", side_effect=lambda h: (enfocados_1.append(h), True)[1]),
            patch.object(accesibilidad, "_inspeccionar_hwnd_win", return_value=tabla_desordenada),
            patch.object(accesibilidad.time, "sleep"),
            patch.object(herr_pantalla, "clic_elemento", side_effect=lambda el: (clicados_1.append(el), "Clic OK")[1]),
            patch.object(herr_pantalla, "inspeccionar_ventana", return_value=tabla_desordenada),
            patch.object(herr_pantalla.time, "sleep"),
            patch.object(herr_pantalla, "registrar"),
        ):
            res_1 = herr_pantalla.enfocar_ventana(self.ctx, ventana="Brave", pestana="primera pestaña")

        self.assertEqual(enfocados_1, [1001])
        self.assertEqual(len(clicados_1), 1)
        self.assertEqual(clicados_1[0].id, 11)
        self.assertEqual(clicados_1[0].nombre, "Inicio")
        self.assertIn("Inicio", res_1)

        # 4) Dos ventanas de Brave: "(3) WhatsApp - Brave" al frente y "Desarrollo de Software - Brave" atrás
        tabla_whatsapp = TablaElementos(
            ventana_titulo="(3) WhatsApp - Brave",
            proceso="brave.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={1: ElementoUI(1, "Pestaña", "(3) WhatsApp", "", (80, 8, 180, 30))},
        )
        enfocados_2: list[int] = []
        clicados_2: list[ElementoUI] = []
        with (
            patch.object(accesibilidad, "ES_WINDOWS", True),
            patch.object(
                accesibilidad,
                "_enumerar_ventanas_win",
                return_value=[
                    (1001, "(3) WhatsApp - Brave", "brave.exe"),
                    (2002, "Desarrollo de Software - Brave", "brave.exe"),
                ],
            ),
            patch.object(accesibilidad, "_enfocar_hwnd_win", side_effect=lambda h: (enfocados_2.append(h), True)[1]),
            patch.object(
                accesibilidad,
                "_inspeccionar_hwnd_win",
                side_effect=lambda h, **_kw: tabla_whatsapp if h == 1001 else tabla_limpia,
            ),
            patch.object(accesibilidad.time, "sleep"),
            patch.object(herr_pantalla, "clic_elemento", side_effect=lambda el: (clicados_2.append(el), "Clic OK")[1]),
            patch.object(herr_pantalla, "inspeccionar_ventana", return_value=tabla_limpia),
            patch.object(herr_pantalla.time, "sleep"),
            patch.object(herr_pantalla, "registrar"),
        ):
            res_2 = herr_pantalla.enfocar_ventana(self.ctx, ventana="Brave", pestana="Desarrollo de Software")

        self.assertEqual(enfocados_2, [2002])
        self.assertEqual(len(clicados_2), 1)
        self.assertEqual(clicados_2[0].nombre, "Desarrollo de Software")
        self.assertIn("Desarrollo de Software", res_2)
        self.assertIs(herr_pantalla.ULTIMA_TABLA, tabla_limpia)

    def test_arrastrar_en_pantalla_trazos_multiples_escala_y_separa_trazos(self) -> None:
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
        trazos_entrada = [[[100, 100], [200, 200]], [[300, 300], [400, 400]]]
        esperado_fisico = [[(150, 150), (300, 300)], [(450, 450), (600, 600)]]

        # A) Cuando accion.dibujar_trazos existe
        recibido_lote: list = []

        def _fake_dibujar_trazos(trazos_fis, boton="izquierdo"):
            recibido_lote.append((trazos_fis, boton))
            return f"Lote OK ({len(trazos_fis)} trazos)"

        with (
            patch.object(herr_pantalla._accion_mod, "dibujar_trazos", _fake_dibujar_trazos, create=True),
            patch.object(herr_pantalla, "ventana_activa_es_propia", return_value=False),
            patch.object(herr_pantalla, "registrar"),
        ):
            res_lote = herr_pantalla.arrastrar_en_pantalla(self.ctx, trazos=trazos_entrada)

        self.assertEqual(res_lote, "Lote OK (2 trazos)")
        self.assertEqual(recibido_lote, [(esperado_fisico, "izquierdo")])

        # B) Fallback limpio sobre dibujar_trazo si dibujar_trazos no está disponible
        trazos_ind: list = []
        with (
            patch.object(herr_pantalla._accion_mod, "dibujar_trazos", None, create=True),
            patch.object(
                herr_pantalla,
                "dibujar_trazo",
                side_effect=lambda pts, boton="izquierdo": (trazos_ind.append((pts, boton)), "ok")[1],
            ),
            patch.object(herr_pantalla, "ventana_activa_es_propia", return_value=False),
            patch.object(herr_pantalla, "registrar"),
        ):
            res_fb = herr_pantalla.arrastrar_en_pantalla(self.ctx, trazos=trazos_entrada)

        self.assertIn("2 trazos", res_fb)
        self.assertEqual(trazos_ind, [(esperado_fisico[0], "izquierdo"), (esperado_fisico[1], "izquierdo")])

    def test_iniciar_seguimiento_en_vivo_enfoca_ventana_antes_de_fijar_destino(self) -> None:
        orden: list[tuple] = []
        with (
            patch.object(
                accesibilidad,
                "enfocar_ventana",
                side_effect=lambda v="": (orden.append(("enfocar", v)), True)[1],
            ),
            patch.object(
                herr_seguimiento.SEGUIMIENTO,
                "iniciar",
                side_effect=lambda objetivo, modo="dictado_vivo": (
                    orden.append(("iniciar", objetivo, modo)),
                    "Seguimiento iniciado.",
                )[1],
            ),
            patch.object(herr_seguimiento.time, "sleep"),
            patch.object(herr_seguimiento, "registrar"),
        ):
            res = herr_seguimiento.iniciar_seguimiento_en_vivo(
                self.ctx,
                objetivo="dictar",
                modo="dictado_vivo",
                ventana="Notepad",
            )

        self.assertEqual(res, "Seguimiento iniciado.")
        self.assertEqual(orden, [("enfocar", "Notepad"), ("iniciar", "dictar", "dictado_vivo")])

    def test_clic_google_haz_una_pregunta_rechaza_falso_positivo_y_usa_escala_1000(self) -> None:
        tabla_google = TablaElementos(
            ventana_titulo="Google - Brave",
            proceso="brave.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={
                25: ElementoUI(
                    25,
                    "Botón",
                    "Botón de Modo IA, pulsa Intro para preguntar al Modo IA",
                    "",
                    (1823, 43, 40, 40),
                ),
                30: ElementoUI(
                    30,
                    "Enlace",
                    "FORMULARIO - Google Drive",
                    "",
                    (400, 300, 260, 36),
                ),
            },
        )
        # Falsos positivos parciales de 1 palabra deben rechazarse
        self.assertIsNone(tabla_google.buscar("Haz una pregunta"))
        self.assertIsNone(tabla_google.buscar("¡Han hackeado a Google!"))

        foto_1000 = Fotograma(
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
        foto_1000.escala_1000 = True
        herr_pantalla.ULTIMA_TABLA = tabla_google
        herr_pantalla.ULTIMO_FOTOGRAMA = foto_1000

        with (
            patch.object(herr_pantalla, "inspeccionar_ventana", return_value=tabla_google),
            patch.object(herr_pantalla, "ventana_activa_es_propia", return_value=False),
            patch.object(herr_pantalla, "clic_elemento") as mock_ce,
            patch.object(herr_pantalla, "clic_punto", return_value="Clic OK") as mock_cp,
            patch.object(herr_pantalla, "_deslizar_o_mover") as mock_mv,
            patch.object(herr_pantalla, "registrar"),
        ):
            res_clic = herr_pantalla.hacer_clic(self.ctx, objetivo="Haz una pregunta", x=250, y=820)
            res_mov = herr_pantalla.mover_raton(self.ctx, objetivo="Haz una pregunta", x=250, y=820)

        self.assertEqual(res_clic, "Clic OK")
        mock_ce.assert_not_called()
        mock_cp.assert_called_once_with(480, 886, boton="izquierdo", doble=False)
        mock_mv.assert_called_once_with(480, 886)
        self.assertIn("(480, 886)", res_mov)

    def test_primer_video_youtube_ignora_logo_pagina_principal(self) -> None:
        tabla_yt = TablaElementos(
            ventana_titulo="python - YouTube - Brave",
            proceso="brave.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={
                45: ElementoUI(45, "Enlace", "Página principal de YouTube", "", (57, 89, 120, 40)),
                46: ElementoUI(46, "Enlace", "Shorts", "", (20, 220, 180, 40)),
                47: ElementoUI(47, "Enlace", "Suscripciones", "", (20, 270, 180, 40)),
                48: ElementoUI(48, "Enlace", "Tendencias musicales", "", (20, 320, 180, 40)),
                49: ElementoUI(49, "Enlace", "Cómo programar un agente en Python desde cero", "", (320, 240, 420, 60)),
                50: ElementoUI(50, "Enlace", "Arquitectura de modelos multimodales 2026", "", (320, 360, 420, 60)),
            },
        )
        herr_pantalla.ULTIMA_TABLA = tabla_yt

        with (
            patch.object(herr_pantalla, "ventana_activa_es_propia", return_value=False),
            patch.object(herr_pantalla, "clic_elemento", return_value="Clic OK") as mock_ce,
            patch.object(herr_pantalla, "registrar"),
        ):
            res = herr_pantalla.hacer_clic(self.ctx, objetivo="primer video")

        self.assertEqual(res, "Clic OK")
        mock_ce.assert_called_once()
        self.assertEqual(mock_ce.call_args.args[0].id, 49)
        self.assertEqual(mock_ce.call_args.args[0].nombre, "Cómo programar un agente en Python desde cero")

    def test_crear_mapa_mental_paint_usa_formas_colores_y_texto_y_auto_sale_de_select(self) -> None:
        tabla_paint = TablaElementos(
            ventana_titulo="Untitled - Paint",
            proceso="mspaint.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={
                1: ElementoUI(1, "Botón", "Pencil", "", (300, 100, 30, 30)),
                2: ElementoUI(2, "Botón", "Brushes", "", (340, 100, 36, 30)),
                3: ElementoUI(3, "Botón", "Text", "", (380, 100, 30, 30)),
                4: ElementoUI(4, "Botón", "Line", "", (440, 100, 30, 30)),
                5: ElementoUI(5, "Botón", "Rounded rectangle", "", (480, 100, 30, 30)),
                6: ElementoUI(6, "Botón", "Red", "", (600, 100, 24, 24)),
                7: ElementoUI(7, "Botón", "Indigo", "", (630, 100, 24, 24)),
                8: ElementoUI(8, "Botón", "Green", "", (660, 100, 24, 24)),
                9: ElementoUI(9, "Botón", "Orange", "", (690, 100, 24, 24)),
                10: ElementoUI(10, "Botón", "Gray", "", (720, 100, 24, 24)),
            },
        )
        canvas_rect = (255, 200, 1154, 565)
        clics_el: list[str] = []
        arrastres: list[tuple[int, int, int, int]] = []
        textos: list[str] = []
        teclas: list[str] = []

        with (
            patch.object(herr_pantalla, "_enfocar_ventana_so", return_value=True),
            patch.object(herr_pantalla, "inspeccionar_ventana", return_value=tabla_paint),
            patch.object(herr_pantalla, "inspeccionar_lienzo_paint", return_value=(canvas_rect, "Using Select tool on Canvas")),
            patch.object(herr_pantalla, "clic_elemento", side_effect=lambda el, **kw: (clics_el.append(el.nombre), "ok")[1]),
            patch.object(herr_pantalla, "clic_punto", return_value="ok"),
            patch.object(herr_pantalla, "presionar_combinacion", side_effect=lambda t: (teclas.append(t), "ok")[1]),
            patch.object(
                herr_pantalla,
                "arrastrar_punto",
                side_effect=lambda x1, y1, x2, y2, **kw: (arrastres.append((x1, y1, x2, y2)), "ok")[1],
            ),
            patch.object(herr_pantalla, "escribir_texto", side_effect=lambda txt, **kw: (textos.append(txt), "ok")[1]),
            patch.object(herr_pantalla.time, "sleep"),
            patch.object(herr_pantalla, "registrar"),
        ):
            res_mapa = herr_pantalla.crear_mapa_mental_paint(
                self.ctx,
                tema_central="IA Moderna",
                nodos=[
                    {"titulo": "LLMs", "color": "Indigo", "destacado": True},
                    {"titulo": "Visión", "color": "Green"},
                    {"titulo": "Agentes", "color": "Orange"},
                ],
                limpiar_antes=True,
            )

        self.assertIn('Mapa mental "IA Moderna" creado en Paint con 3 ramas', res_mapa)
        self.assertEqual(teclas, ["ctrl+a", "delete"])
        for esperado in ("Line", "Gray", "Rounded rectangle", "Red", "Indigo", "Green", "Orange", "Text"):
            self.assertIn(esperado, clics_el)
        self.assertEqual(clics_el[-1], "Brushes")
        self.assertEqual(textos, ["IA Moderna", "LLMs", "Visión", "Agentes"])
        self.assertGreaterEqual(len(arrastres), 10)
        lx, ly, lw, lh = canvas_rect
        for x1, y1, x2, y2 in arrastres:
            self.assertGreaterEqual(min(x1, x2), lx)
            self.assertLessEqual(max(x1, x2), lx + lw)
            self.assertGreaterEqual(min(y1, y2), ly)
            self.assertLessEqual(max(y1, y2), ly + lh)

        # B) Auto-brush guard en arrastrar_en_pantalla cuando Paint quedó en Select
        foto_1000 = Fotograma(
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
        foto_1000.escala_1000 = True
        herr_pantalla.ULTIMA_TABLA = tabla_paint
        herr_pantalla.ULTIMO_FOTOGRAMA = foto_1000

        orden_guard: list[str] = []
        with (
            patch.object(herr_pantalla, "ventana_activa_es_propia", return_value=False),
            patch.object(herr_pantalla, "inspeccionar_lienzo_paint", return_value=(canvas_rect, "Using Select tool on Canvas")),
            patch.object(herr_pantalla, "inspeccionar_ventana", return_value=tabla_paint),
            patch.object(herr_pantalla, "clic_elemento", side_effect=lambda el, **kw: (orden_guard.append(f"clic:{el.nombre}"), "ok")[1]),
            patch.object(herr_pantalla, "dibujar_trazo", side_effect=lambda pts, **kw: (orden_guard.append("dibujar"), "Trazo OK")[1]),
            patch.object(herr_pantalla.time, "sleep"),
            patch.object(herr_pantalla, "registrar"),
        ):
            res_arr = herr_pantalla.arrastrar_en_pantalla(self.ctx, puntos=[[300, 300], [500, 500]])

        self.assertEqual(res_arr, "Trazo OK")
        self.assertEqual(orden_guard, ["clic:Pencil", "dibujar"])

    def test_buscar_en_navegador_abrir_resultado_y_guardia_foco_antigravity(self) -> None:
        # A) abrir_resultado=1 sondea carga SPA en YouTube, hace clic en el primer video y devuelve confirmación
        tabla_yt = self._tabla_youtube_abierto()
        tabla_cargando = TablaElementos(
            ventana_titulo="Midu Live - YouTube - Brave",
            proceso="brave.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={
                1: ElementoUI(1, "Campo de texto", "Buscar", "Midu Live", (420, 115, 500, 40)),
            },
        )
        tabla_resultados = TablaElementos(
            ventana_titulo="Midu Live - YouTube - Brave",
            proceso="brave.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={
                1: ElementoUI(1, "Campo de texto", "Buscar", "Midu Live", (420, 115, 500, 40)),
                2: ElementoUI(2, "Enlace", "Midu Live - Novedades IA 2026", "", (320, 260, 460, 60)),
            },
        )
        tabla_reproduciendo = TablaElementos(
            ventana_titulo="Midu Live - Novedades IA 2026 - YouTube - Brave",
            proceso="brave.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={
                1: ElementoUI(1, "Botón", "Pausa (k)", "", (100, 600, 40, 40)),
            },
        )
        clicados: list[ElementoUI] = []
        with (
            patch.object(
                herr_pantalla,
                "inspeccionar_ventana",
                side_effect=[tabla_yt, tabla_cargando, tabla_resultados, tabla_reproduciendo],
            ),
            patch.object(herr_pantalla, "escribir_texto", return_value="ok") as mock_esc,
            patch.object(
                herr_pantalla,
                "clic_elemento",
                side_effect=lambda el, **kw: (clicados.append(el), "Clic OK")[1],
            ),
            patch.object(herr_pantalla.time, "sleep"),
            patch.object(herr_pantalla, "registrar"),
        ):
            res_auto = herr_pantalla.buscar_en_navegador(
                self.ctx, "Midu Live", sitio="youtube", abrir_resultado=1
            )

        mock_esc.assert_called_once()
        self.assertEqual(len(clicados), 1)
        self.assertEqual(clicados[0].id, 2)
        self.assertIn('Abierto #2 "Midu Live - Novedades IA 2026".', res_auto)
        self.assertIs(herr_pantalla.ULTIMA_TABLA, tabla_reproduciendo)

        # B) Ventana de Brave sin campos UIA + foco perdido hacia Antigravity.exe: NUNCA pulsa Ctrl+L ni escribe en Antigravity
        tabla_brave_sin_campos = TablaElementos(
            ventana_titulo="Nueva pestaña - Brave",
            proceso="brave.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={},
        )
        tabla_antigravity = TablaElementos(
            ventana_titulo="Antigravity",
            proceso="Antigravity.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={
                1: ElementoUI(1, "Campo de texto", "Chat", "", (600, 900, 700, 60)),
            },
        )
        urls_abiertas: list[str] = []
        with (
            patch.object(
                herr_pantalla,
                "inspeccionar_ventana",
                side_effect=[tabla_brave_sin_campos, tabla_antigravity, tabla_resultados],
            ),
            patch.object(herr_pantalla, "_enfocar_ventana_so", return_value=False),
            patch.object(
                sistema,
                "abrir",
                side_effect=lambda _ctx, u: (urls_abiertas.append(u), f"Abierto: {u}")[1],
            ),
            patch.object(herr_pantalla, "presionar_combinacion") as mock_tecla,
            patch.object(herr_pantalla, "escribir_texto") as mock_esc_anti,
            patch.object(herr_pantalla.time, "sleep"),
            patch.object(herr_pantalla, "registrar"),
        ):
            res_fb = herr_pantalla.buscar_en_navegador(self.ctx, "Midu Live", sitio="youtube")

        mock_tecla.assert_not_called()
        mock_esc_anti.assert_not_called()
        self.assertEqual(urls_abiertas, ["https://www.youtube.com/results?search_query=Midu+Live"])
        self.assertIn('Búsqueda realizada: "Midu Live" en youtube.', res_fb)

        # C) hacer_clic("primer video") desde Paint enfoca el navegador y reintenta si la SPA está cargando
        tabla_paint = TablaElementos("Untitled - Paint", "mspaint.exe", (0, 0, 1920, 1080), {})
        herr_pantalla.ULTIMA_TABLA = tabla_paint
        enfocados_clic: list[str] = []
        clicados_c: list[ElementoUI] = []
        with (
            patch.object(
                herr_pantalla,
                "inspeccionar_ventana",
                side_effect=[tabla_paint, tabla_cargando, tabla_resultados],
            ),
            patch.object(
                herr_pantalla,
                "_enfocar_ventana_so",
                side_effect=lambda v="": (enfocados_clic.append(v), True)[1],
            ),
            patch.object(
                herr_pantalla,
                "clic_elemento",
                side_effect=lambda el, **kw: (clicados_c.append(el), "Clic OK")[1],
            ),
            patch.object(herr_pantalla.time, "sleep"),
            patch.object(herr_pantalla, "registrar"),
        ):
            res_clic = herr_pantalla.hacer_clic(self.ctx, objetivo="primer video")

        self.assertEqual(res_clic, "Clic OK")
        self.assertEqual(enfocados_clic, ["navegador"])
        self.assertEqual(len(clicados_c), 1)
        self.assertEqual(clicados_c[0].id, 2)

    def test_crear_mapa_mental_paint_fija_cajas_y_normaliza_fuente_324_a_14(self) -> None:
        tabla_paint = TablaElementos(
            ventana_titulo="Untitled - Paint",
            proceso="mspaint.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={
                1: ElementoUI(1, "Botón", "Pencil", "", (300, 100, 30, 30)),
                2: ElementoUI(2, "Botón", "Brushes", "", (340, 100, 36, 30)),
                3: ElementoUI(3, "Botón", "Text", "", (380, 100, 30, 30)),
                4: ElementoUI(4, "Botón", "Line", "", (440, 100, 30, 30)),
                5: ElementoUI(5, "Botón", "Rounded rectangle", "", (480, 100, 30, 30)),
                6: ElementoUI(6, "Botón", "Red", "", (600, 100, 24, 24)),
                7: ElementoUI(7, "Botón", "Indigo", "", (630, 100, 24, 24)),
                8: ElementoUI(8, "Botón", "Green", "", (660, 100, 24, 24)),
                9: ElementoUI(9, "Botón", "Gray", "", (720, 100, 24, 24)),
            },
        )
        controles_barra_texto = [
            ElementoUI(98, "Lista desplegable", "Zoom", "100", (1750, 990, 60, 24)),
            ElementoUI(99, "Lista desplegable", "Font size", "324", (520, 210, 64, 28)),
            ElementoUI(100, "Botón", "Center", "", (640, 210, 28, 28)),
        ]
        canvas_rect = (255, 200, 1154, 565)
        traza: list[tuple] = []

        with (
            patch.object(herr_pantalla, "_enfocar_ventana_so", return_value=True),
            patch.object(herr_pantalla, "inspeccionar_ventana", return_value=tabla_paint),
            patch.object(herr_pantalla, "inspeccionar_lienzo_paint", return_value=(canvas_rect, "Using Brushes")),
            patch.object(
                accesibilidad,
                "inspeccionar_controles_proceso_win",
                return_value=controles_barra_texto,
                create=True,
            ),
            patch.object(
                herr_pantalla,
                "clic_elemento",
                side_effect=lambda el, **kw: (traza.append(("clic_el", el.nombre)), "ok")[1],
            ),
            patch.object(
                herr_pantalla,
                "clic_punto",
                side_effect=lambda x, y, **kw: (traza.append(("clic_pt", x, y)), "ok")[1],
            ),
            patch.object(
                herr_pantalla,
                "presionar_combinacion",
                side_effect=lambda t: (traza.append(("tecla", t)), "ok")[1],
            ),
            patch.object(
                herr_pantalla,
                "arrastrar_punto",
                side_effect=lambda x1, y1, x2, y2, **kw: (traza.append(("arrastrar", x1, y1, x2, y2)), "ok")[1],
            ),
            patch.object(
                herr_pantalla,
                "escribir_texto",
                side_effect=lambda txt, **kw: (traza.append(("escribir", txt, kw.get("enter"))), "ok")[1],
            ),
            patch.object(herr_pantalla.time, "sleep"),
            patch.object(herr_pantalla, "registrar"),
        ):
            res = herr_pantalla.crear_mapa_mental_paint(
                self.ctx,
                tema_central="IA Moderna",
                nodos=[
                    {"titulo": "Machine Learning", "color": "Indigo", "destacado": True},
                    {"titulo": "Agentes", "color": "Green"},
                ],
                limpiar_antes=False,
            )

        self.assertIn('Mapa mental "IA Moderna" creado en Paint con 2 ramas', res)

        # 1) Cada arrastre de caja con Rounded rectangle queda fijado con Pencil justo después
        arrastres_cajas: list[tuple[int, int, int, int]] = []
        for i, ev in enumerate(traza):
            if ev == ("clic_el", "Rounded rectangle"):
                self.assertEqual(traza[i + 1][0], "arrastrar")
                self.assertEqual(traza[i + 2], ("clic_el", "Pencil"))
                arrastres_cajas.append(traza[i + 1][1:])

        # Central (2 cajas: interior + doble borde ±7 px), rama 1 destacada (2 cajas ±7 px), rama 2 (1 caja) = 5 cajas
        self.assertEqual(len(arrastres_cajas), 5)
        cx1, cy1, cx2, cy2 = arrastres_cajas[0]
        self.assertEqual(arrastres_cajas[1], (cx1 - 7, cy1 - 7, cx2 + 7, cy2 + 7))
        bx1, by1, bx2, by2 = arrastres_cajas[2]
        self.assertEqual(arrastres_cajas[3], (bx1 - 7, by1 - 7, bx2 + 7, by2 + 7))

        # 2) El control de fuente "324" se reseteó a "14" con Enter, se pulsó Center y luego se escribió cada etiqueta
        self.assertIn(("clic_pt", 552, 224), traza)
        self.assertIn(("tecla", "ctrl+a"), traza)
        self.assertIn(("escribir", "14", True), traza)
        self.assertIn(("clic_el", "Center"), traza)
        idx_14 = traza.index(("escribir", "14", True))
        idx_ia = traza.index(("escribir", "IA Moderna", False))
        self.assertLess(idx_14, idx_ia)
        self.assertEqual(traza[idx_ia + 1], ("clic_el", "Pencil"))
        self.assertEqual(traza[-1], ("clic_el", "Brushes"))

    def test_dibujar_figura_paint_estrella_amarilla_orden_exacto(self) -> None:
        tabla_paint = TablaElementos(
            ventana_titulo="Untitled - Paint",
            proceso="mspaint.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={
                1: ElementoUI(1, "Botón", "Pencil", "", (300, 100, 30, 30)),
                2: ElementoUI(2, "Botón", "Brushes", "", (340, 100, 36, 30)),
                3: ElementoUI(3, "Botón", "Fill", "", (380, 100, 30, 30)),
                4: ElementoUI(4, "Botón", "Five-point star", "", (520, 100, 30, 30)),
                5: ElementoUI(5, "Botón", "Black", "", (600, 100, 24, 24)),
                6: ElementoUI(6, "Botón", "Yellow", "", (660, 100, 24, 24)),
            },
        )
        canvas_rect = (255, 200, 1154, 565)
        traza: list[tuple] = []

        with (
            patch.object(herr_pantalla, "_enfocar_ventana_so", return_value=True),
            patch.object(herr_pantalla, "inspeccionar_ventana", return_value=tabla_paint),
            patch.object(herr_pantalla, "inspeccionar_lienzo_paint", return_value=(canvas_rect, "Using Brushes")),
            patch.object(
                herr_pantalla,
                "clic_elemento",
                side_effect=lambda el, **kw: (traza.append(("clic_el", el.nombre)), "ok")[1],
            ),
            patch.object(
                herr_pantalla,
                "clic_punto",
                side_effect=lambda x, y, **kw: (traza.append(("clic_pt", x, y)), "ok")[1],
            ),
            patch.object(
                herr_pantalla,
                "arrastrar_punto",
                side_effect=lambda x1, y1, x2, y2, **kw: (traza.append(("arrastrar", x1, y1, x2, y2)), "ok")[1],
            ),
            patch.object(herr_pantalla.time, "sleep"),
            patch.object(herr_pantalla, "registrar"),
        ):
            res = herr_pantalla.dibujar_figura_paint(
                self.ctx,
                figura="estrella",
                color="negro",
                color_relleno="amarillo",
            )

        self.assertIn('Figura "estrella" dibujada en Paint', res)
        self.assertIn("amarillo", res)
        self.assertEqual(len(traza), 9)
        self.assertEqual(traza[0], ("clic_el", "Pencil"))
        self.assertEqual(traza[1], ("clic_el", "Black"))
        self.assertEqual(traza[2], ("clic_el", "Five-point star"))
        self.assertEqual(traza[3][0], "arrastrar")
        px1, py1, px2, py2 = traza[3][1:]
        self.assertEqual(traza[4], ("clic_el", "Pencil"))
        self.assertEqual(traza[5], ("clic_el", "Fill"))
        self.assertEqual(traza[6], ("clic_el", "Yellow"))
        self.assertEqual(traza[7], ("clic_pt", (px1 + px2) // 2, (py1 + py2) // 2))
        self.assertEqual(traza[8], ("clic_el", "Brushes"))


class TestWave11BSerializacionLive(unittest.IsolatedAsyncioTestCase):
    async def test_sesion_live_serializa_herramientas_y_aborta_lote_con_freno(self) -> None:
        from asistente.voz.live import EventoLive, SesionLive
        from asistente.voz.sesion import Eventos
        from test_live import CapturadorFalso, ClienteLiveFalso, ReproductorFalso

        # --- Subtest A: dos herramientas simultáneas se ejecutan estrictamente en serie ---
        estado = {"activos": 0, "max_activos": 0, "traza": []}
        orig_clic = REGISTRO.get("hacer_clic")
        orig_arr = REGISTRO.get("arrastrar_en_pantalla")
        try:
            @herramienta("hacer_clic", "Clic lento prueba serialización")
            def _clic_lento(ctx) -> str:
                estado["activos"] += 1
                estado["max_activos"] = max(estado["max_activos"], estado["activos"])
                estado["traza"].append("clic_in")
                time.sleep(0.05)
                estado["traza"].append("clic_out")
                estado["activos"] -= 1
                return "clic_ok"

            @herramienta("arrastrar_en_pantalla", "Arrastre lento prueba serialización")
            def _arr_lento(ctx) -> str:
                estado["activos"] += 1
                estado["max_activos"] = max(estado["max_activos"], estado["activos"])
                estado["traza"].append("arr_in")
                time.sleep(0.05)
                estado["traza"].append("arr_out")
                estado["activos"] -= 1
                return "arr_ok"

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
            )

            async def guion_serie():
                await asyncio.sleep(0.02)
                cli.inyectar(EventoLive(tipo="herramienta", call_id="c1", nombre="hacer_clic", args={}))
                cli.inyectar(EventoLive(tipo="herramienta", call_id="c2", nombre="arrastrar_en_pantalla", args={}))
                await asyncio.sleep(0.18)
                eventos.poner("salir")

            with patch.object(accion.FRENO, "iniciar"):
                t = asyncio.create_task(guion_serie())
                rc = await sesion.ejecutar_async()
                await t

            self.assertEqual(rc, 0)
            self.assertEqual(estado["max_activos"], 1)
            self.assertEqual(estado["traza"], ["clic_in", "clic_out", "arr_in", "arr_out"])

            # --- Subtest B: si herramienta #1 dispara FRENO, herramienta #2 se aborta sin ejecutarse ---
            llamada_segunda = {"n": 0}

            @herramienta("hacer_clic", "Clic que dispara freno")
            def _clic_freno(ctx) -> str:
                time.sleep(0.03)
                accion.FRENO.disparar()
                raise accion.AccionAbortada("Detenido por emergencia (Esc dos veces).")

            @herramienta("arrastrar_en_pantalla", "Arrastre que no debe ejecutarse tras freno")
            def _arr_no_corre(ctx) -> str:
                llamada_segunda["n"] += 1
                return "no_debio_correr"

            cli2 = ClienteLiveFalso()
            eventos2 = Eventos()
            sesion2 = SesionLive(
                agente=types.SimpleNamespace(avisar=lambda *a: None, turno=lambda t: "ok"),
                eventos=eventos2,
                api_key="clave-test",
                vision=False,
                imprimir=lambda *_: None,
                cliente_factory=lambda: cli2,
                reproductor_factory=ReproductorFalso,
                capturador_factory=CapturadorFalso,
            )

            async def guion_freno():
                await asyncio.sleep(0.02)
                cli2.inyectar(EventoLive(tipo="herramienta", call_id="f1", nombre="hacer_clic", args={}))
                cli2.inyectar(EventoLive(tipo="herramienta", call_id="f2", nombre="arrastrar_en_pantalla", args={}))
                await asyncio.sleep(0.12)
                eventos2.poner("salir")

            with patch.object(accion.FRENO, "iniciar"):
                t2 = asyncio.create_task(guion_freno())
                rc2 = await sesion2.ejecutar_async()
                await t2

            self.assertEqual(rc2, 0)
            self.assertEqual(llamada_segunda["n"], 0)
            por_id = {cid: (res, err) for cid, _n, res, err in cli2.resultados_herramientas}
            self.assertTrue(por_id["f1"][1])
            self.assertTrue(por_id["f2"][1])
            self.assertIn("emergencia", por_id["f2"][0].lower())
        finally:
            if orig_clic is not None:
                REGISTRO["hacer_clic"] = orig_clic
            if orig_arr is not None:
                REGISTRO["arrastrar_en_pantalla"] = orig_arr
            with patch.object(accion.FRENO, "iniciar"):
                accion.FRENO.armar()

    async def test_live_cortacircuitos_impide_repetir_misma_herramienta_en_bucle(self) -> None:
        from asistente.voz.live import EventoLive, SesionLive
        from asistente.voz.sesion import Eventos
        from test_live import CapturadorFalso, ClienteLiveFalso, ReproductorFalso

        ejecuciones: list[str] = []
        orig_abrir_app = REGISTRO.get("abrir_aplicacion")
        try:
            @herramienta("abrir_aplicacion", "Prueba cortacircuitos duplicados")
            def _abrir_app_fake(ctx, nombre: str = "") -> str:
                ejecuciones.append(nombre)
                return f"Abierto: {nombre}"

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
            )

            async def guion():
                await asyncio.sleep(0.02)
                # Misma herramienta + mismos args dos veces en el mismo turno -> solo corre 1 vez
                cli.inyectar(EventoLive(tipo="herramienta", call_id="dup-1", nombre="abrir_aplicacion", args={"nombre": "Antigravity"}))
                cli.inyectar(EventoLive(tipo="herramienta", call_id="dup-2", nombre="abrir_aplicacion", args={"nombre": "Antigravity"}))
                await asyncio.sleep(0.08)
                # Nuevo turno de usuario resetea el cortacircuitos
                cli.inyectar(EventoLive(tipo="transcripcion_usuario", texto="abre Antigravity de nuevo", final=True, transcript_id="u-nuevo"))
                await asyncio.sleep(0.03)
                cli.inyectar(EventoLive(tipo="herramienta", call_id="dup-3", nombre="abrir_aplicacion", args={"nombre": "Antigravity"}))
                await asyncio.sleep(0.08)
                eventos.poner("salir")

            with patch.object(accion.FRENO, "iniciar"):
                t = asyncio.create_task(guion())
                rc = await sesion.ejecutar_async()
                await t

            self.assertEqual(rc, 0)
            self.assertEqual(ejecuciones, ["Antigravity", "Antigravity"])
            por_id = {cid: (res, err) for cid, _n, res, err in cli.resultados_herramientas}
            self.assertEqual(por_id["dup-1"], ("Abierto: Antigravity", False))
            self.assertFalse(por_id["dup-2"][1])
            self.assertIn("ya se ejecutó en este turno", por_id["dup-2"][0])
            self.assertEqual(por_id["dup-3"], ("Abierto: Antigravity", False))
        finally:
            if orig_abrir_app is not None:
                REGISTRO["abrir_aplicacion"] = orig_abrir_app
            with patch.object(accion.FRENO, "iniciar"):
                accion.FRENO.armar()


if __name__ == "__main__":
    unittest.main()
