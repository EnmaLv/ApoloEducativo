"""Pruebas unitarias de flujos visibles tipo Skydive (buscador Windows, navegador y puntero)."""
from __future__ import annotations

import ctypes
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
from asistente.herramientas import Contexto
from asistente.herramientas import pantalla as herr_pantalla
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
            patch.object(herr_pantalla, "enfocar_ventana", return_value=True) as mock_enfocar,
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

        mock_tecla.assert_called_once_with("win+s")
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


if __name__ == "__main__":
    unittest.main()
