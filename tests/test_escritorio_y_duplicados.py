"""Pruebas unitarias para organización del Escritorio (OneDrive), anti-duplicado de apps y grilla 0..1000."""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import entorno  # noqa: F401  # Configura HOME/USERPROFILE/APPDATA temporal antes de importar asistente

from asistente import agente as mod_agente
from asistente import config, seguridad
from asistente.escritorio import accesibilidad, captura
from asistente.escritorio.captura import Fotograma, ajustar_fotograma_live
from asistente.herramientas import Contexto, REGISTRO, archivos, sistema


class TestConfigPensamiento(unittest.TestCase):
    def test_default_voz_live_pensamiento_es_low(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("VOZ_LIVE_PENSAMIENTO", None)
            valor = (os.getenv("VOZ_LIVE_PENSAMIENTO") or "low").strip().lower()
        self.assertEqual(valor, "low")
        env_example = (config.RAIZ / ".env.example").read_text(encoding="utf-8")
        self.assertIn("VOZ_LIVE_PENSAMIENTO=low", env_example)


class TestEscritorioOneDriveYOrganizacion(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        self.desktop = self.home / "OneDrive" / "Desktop"
        self.desktop.mkdir(parents=True)
        self.respaldos = self.home / "respaldos"
        self.pila = self.respaldos / "pila.json"
        self.ctx = Contexto(confirmar=lambda _msg: True)

        self._patches = [
            patch.object(mod_agente, "HOME", self.home),
            patch.object(archivos, "HOME", self.home),
            patch.object(archivos, "DIR_RESPALDOS", self.respaldos),
            patch.object(archivos, "PILA", self.pila),
            patch.object(seguridad, "HOME", self.home),
            patch.object(seguridad, "SEGURIDAD_MODO", "fluido"),
            patch.object(archivos, "registrar"),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()

    def test_herramientas_nuevas_registradas(self):
        for nombre in ("listar_carpeta", "mover_archivos", "organizar_carpeta", "deshacer_ultimo_cambio"):
            self.assertIn(nombre, REGISTRO)

    def test_carpeta_comun_y_resolver_ruta_especial_prefieren_onedrive(self):
        # Aunque exista HOME/Desktop, OneDrive/Desktop tiene prioridad
        (self.home / "Desktop").mkdir()
        self.assertEqual(mod_agente._carpeta_comun("escritorio"), self.desktop)
        self.assertEqual(Path(archivos.resolver_ruta_especial("mi escritorio")), self.desktop)
        self.assertEqual(
            Path(archivos.resolver_ruta_especial("escritorio/Proyectos")),
            self.desktop / "Proyectos",
        )
        self.assertEqual(
            Path(archivos.resolver_ruta_especial("desktop\\Trabajo")),
            self.desktop / "Trabajo",
        )

    def test_organizar_escritorio_y_deshacer_completo(self):
        archivos_prueba = {
            "informe.pdf": "pdf",
            "foto.png": "png",
            "Discord.lnk": "lnk",
            "respaldo.zip": "zip",
            "script.py": "py",
            "desktop.ini": "sistema",
        }
        for nombre, contenido in archivos_prueba.items():
            (self.desktop / nombre).write_text(contenido, encoding="utf-8")

        sub_existente = self.desktop / "MisNotas"
        sub_existente.mkdir()
        (sub_existente / "nota.txt").write_text("no tocar", encoding="utf-8")

        res = archivos.organizar_carpeta(self.ctx, "escritorio")
        self.assertIn("Organizados 5 elementos", res)

        # Verificar que cada archivo fue a su subcarpeta y los de sistema/subcarpetas siguen intactos
        self.assertTrue((self.desktop / "Documentos" / "informe.pdf").is_file())
        self.assertTrue((self.desktop / "Imágenes" / "foto.png").is_file())
        self.assertTrue((self.desktop / "Accesos y Programas" / "Discord.lnk").is_file())
        self.assertTrue((self.desktop / "Comprimidos" / "respaldo.zip").is_file())
        self.assertTrue((self.desktop / "Código y Datos" / "script.py").is_file())
        self.assertTrue((self.desktop / "desktop.ini").is_file())
        self.assertTrue((sub_existente / "nota.txt").is_file())

        # Deshacer debe devolver todos los archivos y eliminar las subcarpetas vacías creadas
        res_undo = archivos.deshacer_ultimo_cambio(self.ctx)
        self.assertIn("Revertido: 5 elementos", res_undo)
        for nombre, contenido in archivos_prueba.items():
            p = self.desktop / nombre
            self.assertTrue(p.is_file(), f"Falta {nombre} tras deshacer")
            self.assertEqual(p.read_text(encoding="utf-8"), contenido)
        for cat in ("Documentos", "Imágenes", "Accesos y Programas", "Comprimidos", "Código y Datos"):
            self.assertFalse((self.desktop / cat).exists(), f"No se limpió carpeta vacía {cat}")
        self.assertTrue((sub_existente / "nota.txt").is_file())

    def test_organizar_respeta_incluir_accesos_false(self):
        (self.desktop / "Juego.lnk").write_text("lnk", encoding="utf-8")
        (self.desktop / "tarea.pdf").write_text("pdf", encoding="utf-8")
        archivos.organizar_carpeta(self.ctx, "escritorio", incluir_accesos=False)
        self.assertTrue((self.desktop / "Juego.lnk").is_file())
        self.assertTrue((self.desktop / "Documentos" / "tarea.pdf").is_file())

    def test_mover_archivos_listar_sin_sobrescribir_y_deshacer(self):
        (self.desktop / "a.txt").write_text("primero", encoding="utf-8")
        (self.desktop / "b.txt").write_text("segundo", encoding="utf-8")
        proj = self.desktop / "Proyectos" / "Sub"

        listado_antes = archivos.listar_carpeta(self.ctx, "escritorio")
        self.assertIn(str(self.desktop.resolve()), listado_antes)
        self.assertIn("[Archivo] a.txt", listado_antes)

        res = archivos.mover_archivos(
            self.ctx,
            destino_carpeta="escritorio/Proyectos/Sub",
            origenes=["a.txt", "b.txt"],
            carpeta_base="escritorio",
        )
        self.assertIn("Movidos 2 elemento(s)", res)
        self.assertTrue((proj / "a.txt").is_file())
        self.assertTrue((proj / "b.txt").is_file())

        # Colisión: crear otro a.txt en escritorio y moverlo no debe sobrescribir el existente
        (self.desktop / "a.txt").write_text("tercero", encoding="utf-8")
        archivos.mover_archivos(self.ctx, "escritorio/Proyectos/Sub", ["a.txt"])
        self.assertEqual((proj / "a.txt").read_text(encoding="utf-8"), "primero")
        self.assertEqual((proj / "a (2).txt").read_text(encoding="utf-8"), "tercero")

        # Deshacer solo la colisión: "tercero" vuelve al escritorio sin sobrescribir "primero"
        archivos.deshacer_ultimo_cambio(self.ctx)
        self.assertEqual((self.desktop / "a.txt").read_text(encoding="utf-8"), "tercero")
        self.assertEqual((proj / "a.txt").read_text(encoding="utf-8"), "primero")

        # Quitamos la copia "tercero" del escritorio para que el undo del lote inicial no colisione
        (self.desktop / "a.txt").unlink()
        archivos.deshacer_ultimo_cambio(self.ctx)
        self.assertFalse((self.desktop / "Proyectos").exists())
        self.assertEqual((self.desktop / "a.txt").read_text(encoding="utf-8"), "primero")
        self.assertEqual((self.desktop / "b.txt").read_text(encoding="utf-8"), "segundo")

        listado_despues = archivos.listar_carpeta(self.ctx, "escritorio")
        self.assertIn("[Archivo] b.txt", listado_despues)

    def test_deshacer_sigue_funcionando_para_archivos_creados(self):
        nuevo = self.desktop / "nota_creada.txt"
        archivos.crear_archivo(self.ctx, str(nuevo), "hola")
        self.assertTrue(nuevo.is_file())
        res = archivos.deshacer_ultimo_cambio(self.ctx)
        self.assertIn("Revertido:", res)
        self.assertFalse(nuevo.exists())


class TestAntiDuplicadoAplicaciones(unittest.TestCase):
    def setUp(self):
        sistema._RECIEN_ABIERTAS.clear()
        self.ctx = Contexto(confirmar=lambda _msg: True)

    def tearDown(self):
        sistema._RECIEN_ABIERTAS.clear()

    def test_reutiliza_ventana_existente_de_notepad_y_antigravity(self):
        with (
            patch.object(sistema, "ES_WINDOWS", True),
            patch.object(sistema, "registrar"),
            patch.object(accesibilidad, "_enumerar_ventanas_win", return_value=[(101, "Sin título: Bloc de notas", "notepad.exe")]) as mock_enum,
            patch.object(accesibilidad, "enfocar_ventana", return_value=True) as mock_focus,
            patch.object(sistema.subprocess, "Popen") as mock_popen,
        ):
            res = sistema.abrir_aplicacion(self.ctx, "Notepad", modo="reutilizar")
        self.assertIn("Enfocado (ya estaba abierto)", res)
        self.assertIn("Bloc de notas", res)
        mock_enum.assert_called()
        mock_focus.assert_called_once()
        mock_popen.assert_not_called()

        sistema._RECIEN_ABIERTAS.clear()
        with (
            patch.object(sistema, "ES_WINDOWS", True),
            patch.object(sistema, "registrar"),
            patch.object(accesibilidad, "_enumerar_ventanas_win", return_value=[(202, "AsistenteApolo - Antigravity", "Antigravity.exe")]),
            patch.object(accesibilidad, "enfocar_ventana", return_value=True) as mock_focus2,
            patch.object(sistema.subprocess, "Popen") as mock_popen2,
        ):
            res2 = sistema.abrir_aplicacion(self.ctx, "Antigravity", modo="reutilizar")
        self.assertIn("Enfocado (ya estaba abierto)", res2)
        self.assertIn("Antigravity", res2)
        mock_focus2.assert_called_once_with("Antigravity")
        mock_popen2.assert_not_called()

    def test_cooldown_seis_segundos_evita_relanzar_seguido(self):
        sistema._RECIEN_ABIERTAS["notepad"] = time.monotonic()
        with (
            patch.object(sistema, "ES_WINDOWS", True),
            patch.object(accesibilidad, "enfocar_ventana", return_value=True) as mock_focus,
            patch.object(sistema.subprocess, "Popen") as mock_popen,
        ):
            res = sistema.abrir_aplicacion(self.ctx, "Notepad", modo="reutilizar")
        self.assertIn("Ya está abriéndose o en primer plano", res)
        mock_focus.assert_called_once()
        mock_popen.assert_not_called()

    def test_nueva_ventana_true_omite_reutilizacion_y_cooldown(self):
        sistema._RECIEN_ABIERTAS["notepad"] = time.monotonic()
        with (
            patch.object(sistema, "ES_WINDOWS", True),
            patch.object(sistema, "registrar"),
            patch.object(accesibilidad, "_enumerar_ventanas_win", return_value=[(101, "Bloc de notas", "notepad.exe")]) as mock_enum,
            patch.object(sistema.subprocess, "Popen") as mock_popen,
        ):
            res = sistema.abrir_aplicacion(self.ctx, "Notepad", modo="directo", nueva_ventana=True)
        self.assertEqual(res, "Abierto: Bloc de notas")
        mock_enum.assert_not_called()
        mock_popen.assert_called_once()


class TestFotogramaEscala1000(unittest.TestCase):
    def test_escala_1000_mapea_a_pixeles_reales(self):
        foto = Fotograma(
            jpeg=b"fake",
            ancho=1280,
            alto=720,
            origen_x=0,
            origen_y=0,
            ancho_real=1920,
            alto_real=1080,
            marca=1.0,
            miniatura=bytes(1024),
            escala_1000=True,
        )
        self.assertEqual(foto.a_pantalla(250, 820), (480, 886))

        # Con offset de monitor secundario
        foto_offset = Fotograma(
            jpeg=b"fake",
            ancho=1280,
            alto=720,
            origen_x=1920,
            origen_y=100,
            ancho_real=1920,
            alto_real=1080,
            marca=1.0,
            miniatura=bytes(1024),
            escala_1000=True,
        )
        self.assertEqual(foto_offset.a_pantalla(250, 820), (1920 + 480, 100 + 886))

    def test_escala_1000_false_mantiene_compatibilidad(self):
        foto = Fotograma(
            b"fake",
            1280,
            720,
            0,
            0,
            1920,
            1080,
            1.0,
            bytes(1024),
        )
        self.assertFalse(foto.escala_1000)
        self.assertEqual(foto.a_pantalla(640, 360), (960, 540))

    def test_ajustar_fotograma_live_preserva_escala_1000(self):
        import io
        import random
        from PIL import Image

        rng = random.Random(11)
        w, h = 1000, 600
        datos = bytes(rng.randrange(256) for _ in range(w * h * 3))
        img = Image.frombytes("RGB", (w, h), datos)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=92)
        grande = Fotograma(
            jpeg=buf.getvalue(),
            ancho=w,
            alto=h,
            origen_x=0,
            origen_y=0,
            ancho_real=1920,
            alto_real=1080,
            marca=1.0,
            miniatura=bytes(1024),
            escala_1000=True,
        )
        ajustado = ajustar_fotograma_live(grande, max_bytes=46_000)
        self.assertTrue(ajustado.escala_1000)
        self.assertEqual(ajustado.a_pantalla(250, 820), (480, 886))

    def test_capturar_pantalla_acepta_escala_1000(self):
        from types import SimpleNamespace
        from PIL import Image

        img = Image.new("RGB", (1920, 1080), (10, 20, 30))

        class _Mss:
            monitors = [
                {"left": 0, "top": 0, "width": 1920, "height": 1080},
                {"left": 0, "top": 0, "width": 1920, "height": 1080},
            ]

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def grab(self, _mon):
                return SimpleNamespace(size=img.size, rgb=img.tobytes())

        with patch.object(captura, "asegurar_dpi"), patch.object(
            captura.mss, "MSS", return_value=_Mss(), create=True
        ):
            foto = captura.capturar_pantalla(max_lado=1280, escala_1000=True)
        self.assertTrue(foto.escala_1000)
        self.assertEqual(foto.a_pantalla(250, 820), (480, 886))


class TestRefrescoEscritorioYAccesibilidadPopups(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        self.desktop = self.home / "OneDrive" / "Desktop"
        self.desktop.mkdir(parents=True)
        self.respaldos = self.home / "respaldos"
        self.pila = self.respaldos / "pila.json"
        self.ctx = Contexto(confirmar=lambda _msg: True)
        self._patches = [
            patch.object(archivos, "HOME", self.home),
            patch.object(archivos, "DIR_RESPALDOS", self.respaldos),
            patch.object(archivos, "PILA", self.pila),
            patch.object(seguridad, "HOME", self.home),
            patch.object(seguridad, "SEGURIDAD_MODO", "fluido"),
            patch.object(archivos, "registrar"),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()

    def test_organizar_mover_y_deshacer_disparan_refrescar_escritorio_so(self):
        (self.desktop / "reporte.pdf").write_text("pdf", encoding="utf-8")
        with patch.object(archivos, "refrescar_escritorio_so", return_value=True) as mock_ref:
            res_org = archivos.organizar_carpeta(self.ctx, "escritorio")
            self.assertIn("Organizados 1 elementos", res_org)
            mock_ref.assert_called_once()
            self.assertEqual(mock_ref.call_args.args[0].resolve(), self.desktop.resolve())

        with patch.object(archivos, "refrescar_escritorio_so", return_value=True) as mock_ref_undo:
            res_undo = archivos.deshacer_ultimo_cambio(self.ctx)
            self.assertIn("Revertido: 1 elementos", res_undo)
            mock_ref_undo.assert_called_once()
            self.assertEqual(mock_ref_undo.call_args.args[0].resolve(), self.desktop.resolve())

        with patch.object(archivos, "refrescar_escritorio_so", return_value=True) as mock_ref_mov:
            res_mov = archivos.mover_archivos(
                self.ctx,
                destino_carpeta="escritorio/Ordenados",
                origenes=["reporte.pdf"],
                carpeta_base="escritorio",
            )
            self.assertIn("Movidos 1 elemento(s)", res_mov)
            mock_ref_mov.assert_called_once()
            self.assertEqual(
                mock_ref_mov.call_args.args[0].resolve(),
                (self.desktop / "Ordenados").resolve(),
            )

        # Deshacer archivo individual en Escritorio también refresca
        nota = self.desktop / "suelta.txt"
        archivos.crear_archivo(self.ctx, str(nota), "hola")
        with patch.object(archivos, "refrescar_escritorio_so", return_value=True) as mock_ref_ind:
            res_undo_ind = archivos.deshacer_ultimo_cambio(self.ctx)
            self.assertIn("Revertido:", res_undo_ind)
            mock_ref_ind.assert_called_once()
            self.assertEqual(mock_ref_ind.call_args.args[0].resolve(), self.desktop.resolve())

    def test_refrescar_escritorio_so_ignora_carpetas_fuera_del_escritorio(self):
        descargas = self.home / "Downloads"
        descargas.mkdir()
        self.assertFalse(archivos.refrescar_escritorio_so(descargas))

    def test_es_ventana_navegador_rechaza_popups_y_ventanas_pequenas(self):
        popup_descargas = accesibilidad.TablaElementos(
            ventana_titulo="Recent download history",
            proceso="brave.exe",
            rect_ventana=(100, 100, 360, 280),
        )
        self.assertFalse(accesibilidad.es_ventana_navegador(popup_descargas))

        popup_descargas_grande = accesibilidad.TablaElementos(
            ventana_titulo="Recent download history",
            proceso="brave.exe",
            rect_ventana=(100, 100, 900, 700),
        )
        self.assertFalse(accesibilidad.es_ventana_navegador(popup_descargas_grande))

        popup_pequeno = accesibilidad.TablaElementos(
            ventana_titulo="Brave",
            proceso="brave.exe",
            rect_ventana=(100, 100, 449, 400),
        )
        self.assertFalse(accesibilidad.es_ventana_navegador(popup_pequeno))

        popup_bajo = accesibilidad.TablaElementos(
            ventana_titulo="Google Chrome",
            proceso="chrome.exe",
            rect_ventana=(100, 100, 800, 319),
        )
        self.assertFalse(accesibilidad.es_ventana_navegador(popup_bajo))

        principal = accesibilidad.TablaElementos(
            ventana_titulo="YouTube - Brave",
            proceso="brave.exe",
            rect_ventana=(0, 0, 1280, 720),
        )
        self.assertTrue(accesibilidad.es_ventana_navegador(principal))

    def test_buscar_primer_video_sin_fallbacks_peligrosos(self):
        # Escenario Paint / popup: botones, Acceder y ListItemControl "Lightning" -> debe devolver None
        tabla_sin_videos = accesibilidad.TablaElementos(
            ventana_titulo="Sin título - Paint",
            proceso="mspaint.exe",
            rect_ventana=(0, 0, 1280, 720),
            elementos={
                1: accesibilidad.ElementoUI(1, "Botón", "Minimize", "", (1100, 0, 40, 30)),
                55: accesibilidad.ElementoUI(55, "Enlace", "Acceder", "", (1150, 80, 100, 36)),
                70: accesibilidad.ElementoUI(70, "Elemento", "Lightning", "", (320, 260, 80, 80)),
            },
        )
        self.assertIsNone(tabla_sin_videos.buscar("primer video"))

        # Solo enlaces de encabezado/navegación (< 135 px o ignorados) -> debe devolver None
        tabla_solo_header = accesibilidad.TablaElementos(
            ventana_titulo="YouTube - Brave",
            proceso="brave.exe",
            rect_ventana=(0, 0, 1280, 720),
            elementos={
                1: accesibilidad.ElementoUI(1, "Botón", "Minimize", "", (1150, 0, 40, 30)),
                2: accesibilidad.ElementoUI(2, "Enlace", "Página principal de YouTube", "", (50, 80, 120, 36)),
                3: accesibilidad.ElementoUI(3, "Enlace", "Acceder", "", (1140, 80, 100, 36)),
                4: accesibilidad.ElementoUI(4, "Enlace", "Ir al contenido principal", "", (20, 10, 180, 30)),
                5: accesibilidad.ElementoUI(5, "Enlace", "Condiciones de uso", "", (300, 120, 150, 20)),
            },
        )
        self.assertIsNone(tabla_solo_header.buscar("primer video"))

        # Ventana angosta de 850px con primer video en x=16 debajo del encabezado (y >= 135)
        tabla_angosta = accesibilidad.TablaElementos(
            ventana_titulo="YouTube - Brave",
            proceso="brave.exe",
            rect_ventana=(0, 0, 850, 720),
            elementos={
                1: accesibilidad.ElementoUI(1, "Botón", "Minimize", "", (760, 0, 40, 30)),
                2: accesibilidad.ElementoUI(2, "Enlace", "Página principal de YouTube", "", (16, 76, 120, 36)),
                3: accesibilidad.ElementoUI(3, "Enlace", "Acceder", "", (730, 76, 95, 36)),
                4: accesibilidad.ElementoUI(4, "Elemento", "Lightning", "", (16, 160, 80, 60)),
                5: accesibilidad.ElementoUI(5, "Enlace", "Curso de Python desde cero en 2026", "", (16, 200, 360, 48)),
                6: accesibilidad.ElementoUI(6, "Enlace", "Tutorial completo de Rust práctico", "", (16, 460, 360, 48)),
            },
        )
        elegido = tabla_angosta.buscar("primer video")
        self.assertIsNotNone(elegido)
        self.assertEqual(elegido.id, 5)


if __name__ == "__main__":
    unittest.main()
