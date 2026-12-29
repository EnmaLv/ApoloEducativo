"""Pruebas unitarias del motor de escritorio (captura, accesibilidad, acción) y herramientas de pantalla."""
from __future__ import annotations

import ctypes
import random
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PIL import Image

from asistente.escritorio import accesibilidad, accion, captura
from asistente.escritorio.accesibilidad import ElementoUI, TablaElementos, inspeccionar_ventana
from asistente.escritorio.accion import (
    AccionAbortada,
    FRENO,
    FrenoEmergencia,
    OUR_TAG,
    _INPUT,
    _KEYEVENTF_KEYUP,
    _KEYEVENTF_UNICODE,
    clic_elemento,
    escribir_texto,
    parsear_combinacion,
    presionar_combinacion,
)
from asistente.escritorio.captura import Fotograma, ajustar_fotograma_live, capturar_pantalla, diferencia
from asistente.herramientas import Contexto, REGISTRO
from asistente.herramientas import pantalla as herr_pantalla


class _MssFalso:
    """Context manager fake de mss.mss() que devuelve una imagen sintética de 1920x1080."""

    def __init__(self, img: Image.Image, left: int = 0, top: int = 0) -> None:
        self._img = img.convert("RGB")
        w, h = self._img.size
        self.monitors = [
            {"left": left, "top": top, "width": w, "height": h},
            {"left": left, "top": top, "width": w, "height": h},
        ]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def grab(self, monitor):
        return SimpleNamespace(size=self._img.size, rgb=self._img.tobytes())


class TestCaptura(unittest.TestCase):
    def test_a_pantalla_escala_y_origen(self):
        f = Fotograma(
            jpeg=b"fake",
            ancho=1280,
            alto=720,
            origen_x=1920,
            origen_y=100,
            ancho_real=2560,
            alto_real=1440,
            marca=1.0,
            miniatura=bytes(1024),
        )
        self.assertAlmostEqual(f.escala_x, 2.0)
        self.assertAlmostEqual(f.escala_y, 2.0)
        self.assertEqual(f.a_pantalla(0, 0), (1920, 100))
        self.assertEqual(f.a_pantalla(640, 360), (1920 + 1280, 100 + 720))
        self.assertEqual(f.a_pantalla(1280, 720), (1920 + 2560, 100 + 1440))

    def test_diferencia_change_gating(self):
        negro = Fotograma(b"", 100, 100, 0, 0, 100, 100, 1.0, bytes([0] * 1024))
        negro2 = Fotograma(b"", 100, 100, 0, 0, 100, 100, 2.0, bytes([0] * 1024))
        blanco = Fotograma(b"", 100, 100, 0, 0, 100, 100, 3.0, bytes([255] * 1024))
        parcial = Fotograma(b"", 100, 100, 0, 0, 100, 100, 4.0, bytes([0] * 512 + [128] * 512))

        self.assertEqual(diferencia(None, negro), 1.0)
        self.assertEqual(diferencia(negro, negro2), 0.0)
        self.assertAlmostEqual(diferencia(negro, blanco), 1.0)
        self.assertGreater(diferencia(negro, parcial), 0.05)

    def test_capturar_pantalla_respeta_max_bytes_con_ruido(self):
        # Imagen de alta entropía que sin recorte excedería holgadamente 46 KB
        rng = random.Random(42)
        w, h = 1600, 900
        # Bloques de ruido reproducible rápido de construir
        fila = bytes(rng.randrange(256) for _ in range(w * 3))
        datos = bytearray()
        for i in range(h):
            despl = (i * 97) % (w * 3)
            datos.extend(fila[despl:])
            datos.extend(fila[:despl])
        img_ruidosa = Image.frombytes("RGB", (w, h), bytes(datos))

        with patch.object(captura, "asegurar_dpi"), patch.object(
            captura.mss, "MSS", return_value=_MssFalso(img_ruidosa, left=10, top=20), create=True
        ):
            foto = capturar_pantalla(max_lado=1280, calidad=80, max_bytes=46_000)

        self.assertLessEqual(len(foto.jpeg), 46_000)
        self.assertTrue(foto.jpeg.startswith(b"\xff\xd8"))
        self.assertEqual(len(foto.miniatura), 32 * 32)
        self.assertEqual(foto.origen_x, 10)
        self.assertEqual(foto.origen_y, 20)
        self.assertEqual((foto.ancho_real, foto.alto_real), (w, h))
        # El centro de la imagen final siempre debe mapear al centro físico real
        cx, cy = foto.a_pantalla(foto.ancho / 2, foto.alto / 2)
        self.assertAlmostEqual(cx, 10 + w // 2, delta=3)
        self.assertAlmostEqual(cy, 20 + h // 2, delta=3)

    def test_captura_real_smoke(self):
        try:
            foto = capturar_pantalla(max_lado=640, calidad=60, max_bytes=60_000)
        except Exception as e:
            self.skipTest(f"Sin pantalla disponible en este entorno: {e}")
        self.assertGreater(len(foto.jpeg), 100)
        self.assertLessEqual(max(foto.ancho, foto.alto), 640)
        self.assertEqual(len(foto.miniatura), 1024)

    def test_ajustar_fotograma_live_mantiene_escala_fisica(self):
        import io
        rng = random.Random(7)
        w, h = 1400, 800
        fila = bytes(rng.randrange(256) for _ in range(w * 3))
        datos = bytearray()
        for i in range(h):
            despl = (i * 89) % (w * 3)
            datos.extend(fila[despl:])
            datos.extend(fila[:despl])
        img = Image.frombytes("RGB", (w, h), bytes(datos))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=92)
        grande = Fotograma(
            jpeg=buf.getvalue(),
            ancho=w,
            alto=h,
            origen_x=100,
            origen_y=50,
            ancho_real=2800,
            alto_real=1600,
            marca=1.0,
            miniatura=bytes(1024),
        )
        self.assertGreater(len(grande.jpeg), 100_000)
        ajustado = ajustar_fotograma_live(grande, max_bytes=46_000)
        self.assertLessEqual(len(ajustado.jpeg), 46_000)
        self.assertEqual((ajustado.ancho_real, ajustado.alto_real), (2800, 1600))
        self.assertEqual((ajustado.origen_x, ajustado.origen_y), (100, 50))
        cx, cy = ajustado.a_pantalla(ajustado.ancho / 2, ajustado.alto / 2)
        self.assertAlmostEqual(cx, 100 + 1400, delta=4)
        self.assertAlmostEqual(cy, 50 + 800, delta=4)


class TestAccesibilidad(unittest.TestCase):
    def _tabla_youtube(self) -> TablaElementos:
        elementos = {
            1: ElementoUI(1, "Campo de texto", "Buscar", "python", (400, 80, 500, 40)),
            2: ElementoUI(2, "Botón", "Buscar", "", (910, 80, 60, 40)),
            3: ElementoUI(3, "Botón", "Suscripciones", "", (20, 200, 180, 40)),
            4: ElementoUI(4, "Enlace", "Tutorial Rust desde cero - 15 minutos", "", (300, 220, 420, 60)),
            5: ElementoUI(5, "Enlace", "Curso de Python avanzado en acción", "", (300, 320, 420, 60)),
            6: ElementoUI(
                6,
                "Campo de texto",
                "Contraseña",
                "SECRETO_SUPER_PRIVADO_123",
                (400, 450, 300, 40),
                es_password=True,
            ),
        }
        return TablaElementos(
            ventana_titulo="YouTube - Google Chrome",
            proceso="chrome.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos=elementos,
        )

    def test_formatear_nunca_filtra_password(self):
        tabla = self._tabla_youtube()
        texto = tabla.formatear()
        self.assertIn("Ventana: YouTube - Google Chrome (chrome.exe)", texto)
        self.assertIn('#1 [Campo de texto] "Buscar" valor="python"', texto)
        self.assertIn("[campo protegido]", texto)
        self.assertNotIn("SECRETO_SUPER_PRIVADO_123", texto)

    def test_buscar_por_id_exacto_parcial_tildes_y_ordinales(self):
        tabla = self._tabla_youtube()

        self.assertEqual(tabla.buscar("#3").id, 3)
        self.assertEqual(tabla.buscar("3").id, 3)
        self.assertEqual(tabla.buscar("elemento 4").id, 4)

        # Coincidencia insensible a tildes y mayúsculas
        self.assertEqual(tabla.buscar("SUSCRIPCIONES").id, 3)
        self.assertEqual(tabla.buscar("python avanzado en accion").id, 5)
        self.assertEqual(tabla.buscar("tutorial rust").id, 4)

        # Ordinales en español
        self.assertEqual(tabla.buscar("primer video").id, 4)
        self.assertEqual(tabla.buscar("segundo video").id, 5)
        self.assertEqual(tabla.buscar("segundo botón").id, 3)
        self.assertEqual(tabla.buscar("primer enlace").id, 4)

        # Sin coincidencia
        self.assertIsNone(tabla.buscar("zzzz_inexistente_12345"))

    def test_is_password_fail_closed_en_edit_control(self):
        class _RectFalso:
            left, top, right, bottom = 10, 20, 210, 50

        class _EditRoto:
            ControlTypeName = "EditControl"
            IsOffscreen = False
            BoundingRectangle = _RectFalso()
            Name = "Clave"
            IsEnabled = True

            @property
            def IsPassword(self):
                raise RuntimeError("COM failure")

            def GetPattern(self, _pid):
                raise AssertionError("No debe leer ValuePattern si IsPassword falló en EditControl")

            def GetChildren(self):
                return []

        class _RaizFalsa:
            def GetChildren(self):
                return [_EditRoto()]

        class _InitCtx:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        auto_falso = SimpleNamespace(
            UIAutomationInitializerInThread=_InitCtx,
            ControlFromHandle=lambda _hwnd: _RaizFalsa(),
            PatternId=SimpleNamespace(ValuePattern=10002),
        )
        with (
            patch.object(accesibilidad, "asegurar_dpi"),
            patch.object(accesibilidad, "_buscar_hwnd_win", return_value=12345),
            patch.object(accesibilidad, "_info_hwnd_win", return_value=("Login", "app.exe", (0, 0, 800, 600))),
            patch.dict(sys.modules, {"uiautomation": auto_falso}),
        ):
            tabla = accesibilidad._inspeccionar_windows("", max_elementos=10)
        self.assertEqual(len(tabla.elementos), 1)
        el = tabla.elementos[1]
        self.assertTrue(el.es_password)
        self.assertEqual(el.valor, "")
        self.assertIn("[campo protegido]", tabla.formatear())

    @unittest.skipUnless(sys.platform == "win32", "Solo aplica a UI Automation en Windows")
    def test_inspeccionar_ventana_smoke_en_hilo_windows(self):
        """Verifica UIAutomationInitializerInThread() desde un hilo secundario en Python 3.14."""
        resultado: dict[str, object] = {}

        def _worker():
            try:
                resultado["tabla"] = inspeccionar_ventana(max_elementos=15)
            except Exception as e:
                resultado["error"] = e

        hilo = threading.Thread(target=_worker)
        hilo.start()
        hilo.join(timeout=8.0)
        self.assertFalse(hilo.is_alive(), "inspeccionar_ventana se quedó colgado")
        self.assertNotIn("error", resultado, f"Error COM/UIA inesperado: {resultado.get('error')}")
        self.assertIsInstance(resultado["tabla"], TablaElementos)


class TestAccion(unittest.TestCase):
    def setUp(self):
        FRENO.armar()

    def test_tamano_struct_input_win64(self):
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            self.assertEqual(ctypes.sizeof(_INPUT), 40)

    def test_parsear_combinacion(self):
        mods, key = parsear_combinacion("ctrl+shift+tab")
        self.assertEqual([m[0] for m in mods], ["ctrl", "shift"])
        self.assertEqual(key[0], "tab")

        mods2, key2 = parsear_combinacion("alt+izquierda")
        self.assertEqual([m[0] for m in mods2], ["alt"])
        self.assertEqual(key2[0], "left")

        mods3, key3 = parsear_combinacion("ctrl++")
        self.assertEqual([m[0] for m in mods3], ["ctrl"])
        self.assertEqual(key3[0], "plus")

        mods4, key4 = parsear_combinacion("espacio")
        self.assertEqual(mods4, [])
        self.assertEqual(key4[0], "space")

        with self.assertRaises(ValueError):
            parsear_combinacion("ctrl+tecla_inventada_xyz")

    def test_modificadores_se_liberan_en_finally_si_falla_sendinput(self):
        enviados: list[tuple[int, int, int]] = []
        llamadas = {"n": 0}

        def _fake_send(eventos):
            llamadas["n"] += 1
            for ev in eventos:
                enviados.append((ev.u.ki.wVk, ev.u.ki.dwFlags, ev.u.ki.dwExtraInfo))
            # 1: ctrl down, 2: shift down, 3: tab down+up -> falla aquí
            if llamadas["n"] == 3:
                raise OSError("Fallo simulado de SendInput")
            return len(eventos)

        with patch.object(accion, "ES_WINDOWS", True), patch.object(
            FRENO, "iniciar"
        ), patch.object(accion, "_enviar_inputs", side_effect=_fake_send):
            with self.assertRaises(OSError):
                presionar_combinacion("ctrl+shift+tab")

        # Deben haberse enviado KEYUP para shift (0x10) y luego ctrl (0x11) con OUR_TAG
        keyups = [(vk, tag) for vk, flags, tag in enviados if flags & _KEYEVENTF_KEYUP]
        self.assertIn((0x10, OUR_TAG), keyups)
        self.assertIn((0x11, OUR_TAG), keyups)
        # Orden inverso de liberación: shift antes que ctrl
        idx_shift = next(i for i, (vk, _) in enumerate(keyups) if vk == 0x10)
        idx_ctrl = next(i for i, (vk, _) in enumerate(keyups) if vk == 0x11)
        self.assertLess(idx_shift, idx_ctrl)

    def test_freno_emergencia_doble_esc(self):
        freno = FrenoEmergencia(ventana_segundos=1.0)
        self.assertFalse(freno.abortado())

        # Mantener pulsada la tecla Esc una vez NO debe disparar doble Esc
        self.assertFalse(freno._procesar_estado_esc(True, ahora=10.0))
        self.assertFalse(freno._procesar_estado_esc(True, ahora=10.1))
        self.assertFalse(freno._procesar_estado_esc(False, ahora=10.2))
        self.assertFalse(freno.abortado())

        # Segunda pulsación > 1.0 s después NO dispara
        self.assertFalse(freno._procesar_estado_esc(True, ahora=11.5))
        self.assertFalse(freno._procesar_estado_esc(False, ahora=11.6))
        self.assertFalse(freno.abortado())

        # Dos pulsaciones en 0.4 s SÍ disparan
        self.assertTrue(freno._procesar_estado_esc(True, ahora=11.9))
        self.assertTrue(freno.abortado())
        with self.assertRaises(AccionAbortada):
            freno.verificar()

        # Re-armar limpia el estado
        with patch.object(freno, "iniciar"):
            freno.armar()
        self.assertFalse(freno.abortado())
        freno.verificar()  # No lanza

    def test_clic_elemento_fallback_si_uia_falla(self):
        nativo_roto = MagicMock()
        nativo_roto.GetPattern.side_effect = RuntimeError("COMError simulado")
        el = ElementoUI(1, "Botón", "Aceptar", "", (100, 200, 80, 40), _nativo=nativo_roto)

        with patch.object(accion, "clic_punto", return_value="Clic izquierdo en (140, 220).") as mock_cp:
            res = clic_elemento(el, modo="auto")

        mock_cp.assert_called_once_with(140, 220, boton="izquierdo", doble=False)
        self.assertIn('#1 "Aceptar"', res)

    def test_escribir_texto_unicode_y_password_seguro(self):
        codigos_enviados: list[int] = []

        def _fake_send(eventos):
            for ev in eventos:
                if (ev.u.ki.dwFlags & _KEYEVENTF_UNICODE) and not (ev.u.ki.dwFlags & _KEYEVENTF_KEYUP):
                    codigos_enviados.append(ev.u.ki.wScan)
            return len(eventos)

        el_pass = ElementoUI(9, "Campo de texto", "Clave", "", (10, 10, 200, 30), es_password=True)
        with patch.object(accion, "ES_WINDOWS", True), patch.object(
            FRENO, "iniciar"
        ), patch.object(accion, "clic_punto", return_value="ok"), patch.object(
            accion, "_enviar_inputs", side_effect=_fake_send
        ), patch.object(accion.time, "sleep"):
            res = escribir_texto("ñ🚀", el=el_pass, limpiar=False, enter=False)

        # 'ñ' = 0x00F1; '🚀' (U+1F680) = surrogate pair (0xD83D, 0xDE80)
        self.assertEqual(codigos_enviados, [0x00F1, 0xD83D, 0xDE80])
        self.assertIn("protegido", res)
        self.assertNotIn("ñ🚀", res)


class TestHerramientasPantalla(unittest.TestCase):
    def setUp(self):
        self.ctx = Contexto(confirmar=lambda _: True)
        herr_pantalla.ULTIMO_FOTOGRAMA = None
        herr_pantalla.ULTIMA_TABLA = None
        self.tabla = TablaElementos(
            ventana_titulo="YouTube - Chrome",
            proceso="chrome.exe",
            rect_ventana=(0, 0, 1920, 1080),
            elementos={
                1: ElementoUI(1, "Campo de texto", "Buscar", "", (400, 80, 500, 40)),
                2: ElementoUI(2, "Enlace", "Tutorial Rust desde cero", "", (300, 250, 400, 60)),
            },
        )
        self.foto = Fotograma(
            jpeg=b"\xff\xd8FAKEJPEG",
            ancho=1280,
            alto=720,
            origen_x=0,
            origen_y=0,
            ancho_real=1920,
            alto_real=1080,
            marca=1.0,
            miniatura=bytes(1024),
        )

    def test_herramientas_registradas(self):
        esperadas = {
            "ver_pantalla",
            "hacer_clic",
            "escribir_en_pantalla",
            "presionar_tecla",
            "desplazar_pantalla",
        }
        self.assertTrue(esperadas.issubset(set(REGISTRO.keys())))
        for nombre in esperadas:
            esquema = REGISTRO[nombre].esquema()
            self.assertEqual(esquema["type"], "function")
            self.assertEqual(esquema["function"]["name"], nombre)

    def test_ver_pantalla_con_y_sin_imagen(self):
        with patch.object(herr_pantalla, "inspeccionar_ventana", return_value=self.tabla), patch.object(
            herr_pantalla, "capturar_pantalla", return_value=self.foto
        ), patch.object(herr_pantalla, "registrar"):
            res = herr_pantalla.ver_pantalla(self.ctx, incluir_imagen=True)
            self.assertIsInstance(res, dict)
            self.assertEqual(res["_imagen_jpeg"], self.foto.jpeg)
            self.assertIn("1280x720 px", res["texto"])
            self.assertIn("Tutorial Rust desde cero", res["texto"])

            res_texto = herr_pantalla.ver_pantalla(self.ctx, incluir_imagen=False)
            self.assertIsInstance(res_texto, str)
            self.assertIn("#1 [Campo de texto]", res_texto)

    def test_hacer_clic_por_objetivo_y_por_coordenadas(self):
        herr_pantalla.ULTIMA_TABLA = self.tabla
        herr_pantalla.ULTIMO_FOTOGRAMA = self.foto

        with patch.object(herr_pantalla, "clic_elemento", return_value="Clic OK") as mock_ce, patch.object(
            herr_pantalla, "registrar"
        ):
            r1 = herr_pantalla.hacer_clic(self.ctx, objetivo="tutorial rust")
        self.assertEqual(r1, "Clic OK")
        self.assertEqual(mock_ce.call_args.args[0].id, 2)

        # Coordenada (640, 360) en JPEG 1280x720 debe mapear a (960, 540) físico
        with patch.object(herr_pantalla, "clic_punto", return_value="Clic coords OK") as mock_cp, patch.object(
            herr_pantalla, "registrar"
        ):
            r2 = herr_pantalla.hacer_clic(self.ctx, x=640, y=360, boton="derecho", doble=True)
        self.assertEqual(r2, "Clic coords OK")
        mock_cp.assert_called_once_with(960, 540, boton="derecho", doble=True)

    def test_escribir_y_desplazar_y_tecla(self):
        herr_pantalla.ULTIMA_TABLA = self.tabla

        with patch.object(herr_pantalla, "escribir_texto", return_value="Escrito OK") as mock_esc, patch.object(
            herr_pantalla, "registrar"
        ):
            r = herr_pantalla.escribir_en_pantalla(
                self.ctx, texto="hola mundo", objetivo="#1", presionar_enter=True, limpiar_antes=True
            )
        self.assertEqual(r, "Escrito OK")
        self.assertEqual(mock_esc.call_args.args[0], "hola mundo")
        self.assertEqual(mock_esc.call_args.kwargs["el"].id, 1)
        self.assertTrue(mock_esc.call_args.kwargs["limpiar"])
        self.assertTrue(mock_esc.call_args.kwargs["enter"])

        with patch.object(herr_pantalla, "desplazar", return_value="Scroll OK") as mock_sc, patch.object(
            herr_pantalla, "registrar"
        ):
            r_sc = herr_pantalla.desplazar_pantalla(self.ctx, direccion="arriba", cantidad=6, objetivo="#2")
        self.assertEqual(r_sc, "Scroll OK")
        mock_sc.assert_called_once_with(dy_lineas=6, dx_lineas=0, x=500, y=280)

        with patch.object(
            herr_pantalla, "presionar_combinacion", side_effect=AccionAbortada("Detenido por emergencia (Esc dos veces).")
        ), patch.object(herr_pantalla, "registrar"):
            r_ab = herr_pantalla.presionar_tecla(self.ctx, teclas="ctrl+t")
        self.assertIn("emergencia", r_ab)


if __name__ == "__main__":
    unittest.main()
