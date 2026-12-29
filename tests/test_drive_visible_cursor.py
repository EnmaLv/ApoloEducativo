"""Pruebas unitarias del cursor visible (deslizamiento suave) y acciones GUI visibles por defecto."""
from __future__ import annotations

import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from asistente import config
from asistente.escritorio import (
    AccionAbortada,
    ElementoUI,
    FRENO,
    FocoCambiado,
    accion,
    acotar_a_pantalla,
    clic_elemento,
    clic_punto,
    deslizar_cursor,
    desplazar,
    dibujar_trazos,
    escribir_texto,
    posicion_cursor,
    sincronizar_texto_incremental,
    titulo_ventana_id,
    ventana_activa_id,
)


class TestDriveVisibleCursor(unittest.TestCase):
    def setUp(self):
        with patch.object(FRENO, "iniciar"):
            FRENO.armar()

    def test_deslizar_cursor_curva_suave_y_destino_exacto(self):
        movimientos: list[tuple[int, int]] = []
        pausas: list[float] = []

        with (
            patch.object(config, "GUI_CURSOR_DURACION_MS", 140),
            patch.object(accion, "posicion_cursor", return_value=(100, 100)),
            patch.object(accion, "mover_cursor", side_effect=lambda x, y: movimientos.append((x, y))),
            patch.object(accion.time, "sleep", side_effect=lambda s: pausas.append(s)),
        ):
            deslizar_cursor(900, 500)

        self.assertGreaterEqual(len(movimientos), 3)
        self.assertEqual(movimientos[-1], (900, 500))
        self.assertEqual(len(pausas), len(movimientos) - 1)

        xs = [p[0] for p in movimientos]
        ys = [p[1] for p in movimientos]
        self.assertTrue(all(100 < x <= 900 for x in xs))
        self.assertTrue(all(100 < y <= 500 for y in ys))
        self.assertEqual(xs, sorted(xs))
        self.assertEqual(ys, sorted(ys))

        # Curva ease-out cuadrática: el salto inicial es mayor que el aterrizaje final.
        salto_inicial = movimientos[0][0] - 100
        salto_final = movimientos[-1][0] - movimientos[-2][0]
        self.assertGreater(salto_inicial, salto_final)

    def test_deslizar_cursor_distancia_corta_o_duracion_cero_salto_directo(self):
        with (
            patch.object(config, "GUI_CURSOR_DURACION_MS", 140),
            patch.object(accion, "posicion_cursor", return_value=(100, 100)),
            patch.object(accion, "mover_cursor") as mock_mover,
            patch.object(accion.time, "sleep") as mock_sleep,
        ):
            deslizar_cursor(105, 104)
            mock_mover.assert_called_once_with(105, 104)
            mock_sleep.assert_not_called()

        with (
            patch.object(accion, "posicion_cursor", return_value=(100, 100)),
            patch.object(accion, "mover_cursor") as mock_mover,
            patch.object(accion.time, "sleep") as mock_sleep,
        ):
            deslizar_cursor(900, 500, duracion=0)
            mock_mover.assert_called_once_with(900, 500)
            mock_sleep.assert_not_called()

        with (
            patch.object(accion, "posicion_cursor", return_value=None),
            patch.object(accion, "mover_cursor") as mock_mover,
            patch.object(accion.time, "sleep") as mock_sleep,
        ):
            deslizar_cursor(900, 500, duracion=0.14)
            mock_mover.assert_called_once_with(900, 500)
            mock_sleep.assert_not_called()

    def test_deslizar_cursor_respeta_freno_emergencia(self):
        llamadas: list[tuple[int, int]] = []

        def _mover_y_disparar(x: int, y: int) -> None:
            llamadas.append((x, y))
            if len(llamadas) == 2:
                FRENO.disparar()

        with (
            patch.object(config, "GUI_CURSOR_DURACION_MS", 140),
            patch.object(accion, "posicion_cursor", return_value=(100, 100)),
            patch.object(accion, "mover_cursor", side_effect=_mover_y_disparar),
            patch.object(accion.time, "sleep"),
        ):
            with self.assertRaises(AccionAbortada):
                deslizar_cursor(900, 500)

        self.assertEqual(len(llamadas), 2)

    def test_clic_elemento_visible_por_defecto_evita_uia_oculto(self):
        nativo = MagicMock()
        nativo.GetPattern.side_effect = AssertionError("No debe invocar UIA oculto en modo visible")
        el = ElementoUI(1, "Botón", "Aceptar", "", (100, 200, 80, 40), _nativo=nativo)

        with (
            patch.object(config, "GUI_MODO", "visible"),
            patch.object(accion, "ES_WINDOWS", True),
            patch.object(accion, "clic_punto", return_value="Clic izquierdo en (140, 220).") as mock_cp,
        ):
            res = clic_elemento(el)

        nativo.GetPattern.assert_not_called()
        mock_cp.assert_called_once_with(140, 220, boton="izquierdo", doble=False)
        self.assertIn('#1 "Aceptar"', res)

        # En modo background explícito sí usa InvokePattern.
        inv = MagicMock()
        nativo_bg = MagicMock()
        nativo_bg.GetPattern.return_value = inv
        el_bg = ElementoUI(2, "Botón", "Enviar", "", (100, 200, 80, 40), _nativo=nativo_bg)

        class _InitCtx:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        auto_falso = SimpleNamespace(
            UIAutomationInitializerInThread=_InitCtx,
            PatternId=SimpleNamespace(
                InvokePattern=10000,
                SelectionItemPattern=10010,
                TogglePattern=10015,
                LegacyIAccessiblePattern=10018,
            ),
        )
        with (
            patch.object(config, "GUI_MODO", "visible"),
            patch.object(accion, "ES_WINDOWS", True),
            patch.dict(sys.modules, {"uiautomation": auto_falso}),
            patch.object(accion, "clic_punto") as mock_cp_bg,
        ):
            res_bg = clic_elemento(el_bg, modo="background")

        inv.Invoke.assert_called_once()
        mock_cp_bg.assert_not_called()
        self.assertIn("segundo plano", res_bg)

    def test_escribir_texto_visible_por_defecto_hace_clic_y_teclea(self):
        nativo = MagicMock()
        nativo.GetPattern.side_effect = AssertionError("No debe usar ValuePattern.SetValue en modo visible")
        campo = ElementoUI(3, "Campo de texto", "Buscar", "", (50, 60, 200, 40), _nativo=nativo)
        codigos: list[int] = []
        pausas: list[float] = []

        def _fake_send(eventos):
            for ev in eventos:
                if (ev.u.ki.dwFlags & accion._KEYEVENTF_UNICODE) and not (ev.u.ki.dwFlags & accion._KEYEVENTF_KEYUP):
                    codigos.append(ev.u.ki.wScan)
            return len(eventos)

        with (
            patch.object(config, "GUI_MODO", "visible"),
            patch.object(accion, "ES_WINDOWS", True),
            patch.object(FRENO, "iniciar"),
            patch.object(accion, "clic_punto", return_value="ok") as mock_cp,
            patch.object(accion, "presionar_combinacion", return_value="ok") as mock_pk,
            patch.object(accion, "_enviar_inputs", side_effect=_fake_send),
            patch.object(accion.time, "sleep", side_effect=lambda s: pausas.append(s)),
        ):
            res = escribir_texto("hola", el=campo, limpiar=True, enter=True)

        nativo.GetPattern.assert_not_called()
        mock_cp.assert_called_once_with(150, 80)
        self.assertEqual([c.args[0] for c in mock_pk.call_args_list], ["ctrl+a", "backspace", "enter"])
        self.assertEqual(codigos, [ord(c) for c in "hola"])
        self.assertIn(0.007, pausas)
        self.assertIn('#3 "Buscar"', res)

    def test_clic_punto_usa_deslizar_en_modo_visible_y_mover_en_auto(self):
        with (
            patch.object(config, "GUI_MODO", "visible"),
            patch.object(accion, "ES_WINDOWS", True),
            patch.object(FRENO, "iniciar"),
            patch.object(accion, "_enviar_inputs", return_value=2),
            patch.object(accion, "deslizar_cursor") as mock_deslizar,
            patch.object(accion, "mover_cursor") as mock_mover,
            patch.object(accion.time, "sleep"),
        ):
            clic_punto(300, 400)
            mock_deslizar.assert_called_once_with(300, 400)
            mock_mover.assert_not_called()

        with (
            patch.object(config, "GUI_MODO", "auto"),
            patch.object(accion, "ES_WINDOWS", True),
            patch.object(FRENO, "iniciar"),
            patch.object(accion, "_enviar_inputs", return_value=2),
            patch.object(accion, "deslizar_cursor") as mock_deslizar,
            patch.object(accion, "mover_cursor") as mock_mover,
            patch.object(accion.time, "sleep"),
        ):
            clic_punto(300, 400)
            mock_mover.assert_called_once_with(300, 400)
            mock_deslizar.assert_not_called()

        with (
            patch.object(config, "GUI_MODO", "visible"),
            patch.object(accion, "ES_WINDOWS", True),
            patch.object(FRENO, "iniciar"),
            patch.object(accion, "_enviar_inputs", return_value=2),
            patch.object(accion, "deslizar_cursor") as mock_deslizar,
            patch.object(accion, "mover_cursor") as mock_mover,
            patch.object(accion.time, "sleep"),
        ):
            clic_punto(300, 400, deslizar=False)
            mock_mover.assert_called_once_with(300, 400)
            mock_deslizar.assert_not_called()

        with (
            patch.object(config, "GUI_MODO", "visible"),
            patch.object(accion, "ES_WINDOWS", True),
            patch.object(FRENO, "iniciar"),
            patch.object(accion, "_enviar_inputs", return_value=1),
            patch.object(accion, "deslizar_cursor") as mock_deslizar,
            patch.object(accion, "mover_cursor") as mock_mover,
            patch.object(accion.time, "sleep"),
        ):
            desplazar(dy_lineas=-3, x=250, y=350)
            mock_deslizar.assert_called_once_with(250, 350)
            mock_mover.assert_not_called()

    def test_posicion_cursor_linux_hyprctl_y_xdotool(self):
        fake_hypr = SimpleNamespace(returncode=0, stdout="640, 360\n")
        with (
            patch.object(accion, "ES_WINDOWS", False),
            patch.object(accion.shutil, "which", side_effect=lambda cmd: "/usr/bin/hyprctl" if cmd == "hyprctl" else None),
            patch.object(accion.subprocess, "run", return_value=fake_hypr),
        ):
            self.assertEqual(posicion_cursor(), (640, 360))

        fake_xdo = SimpleNamespace(returncode=0, stdout="X=120\nY=240\nSCREEN=0\n")
        with (
            patch.object(accion, "ES_WINDOWS", False),
            patch.object(accion.shutil, "which", side_effect=lambda cmd: "/usr/bin/xdotool" if cmd == "xdotool" else None),
            patch.object(accion.subprocess, "run", return_value=fake_xdo),
        ):
            self.assertEqual(posicion_cursor(), (120, 240))

    def test_acotar_a_pantalla_impide_salir_del_monitor(self):
        movimientos: list[tuple[int, int]] = []
        with (
            patch.object(config, "GUI_CURSOR_DURACION_MS", 240),
            patch.object(accion, "limites_pantalla", return_value=(0, 0, 1919, 1079)),
            patch.object(accion, "posicion_cursor", return_value=(500, 400)),
            patch.object(accion, "mover_cursor", side_effect=lambda x, y: movimientos.append((x, y))),
            patch.object(accion.time, "sleep"),
        ):
            self.assertEqual(acotar_a_pantalla(2886, 1355), (1919, 1079))
            self.assertEqual(acotar_a_pantalla(-120, -40), (0, 0))
            deslizar_cursor(2886, 1355)

        self.assertGreaterEqual(len(movimientos), 4)
        self.assertTrue(all(0 <= x <= 1919 and 0 <= y <= 1079 for x, y in movimientos))
        self.assertEqual(movimientos[-1], (1919, 1079))

    def test_clic_punto_acota_coordenadas_fuera_de_pantalla(self):
        with (
            patch.object(config, "GUI_MODO", "visible"),
            patch.object(accion, "ES_WINDOWS", True),
            patch.object(accion, "limites_pantalla", return_value=(0, 0, 1919, 1079)),
            patch.object(FRENO, "iniciar"),
            patch.object(accion, "_enviar_inputs", return_value=2),
            patch.object(accion, "deslizar_cursor") as mock_deslizar,
            patch.object(accion.time, "sleep"),
        ):
            res = clic_punto(2886, 1355)

        mock_deslizar.assert_called_once_with(1919, 1079)
        self.assertIn("(1919, 1079)", res)

    def test_ventana_activa_id_y_foco_linux_hyprctl_y_xdotool(self):
        fake_hypr = SimpleNamespace(returncode=0, stdout='{"address": "0x55a1b2c0", "title": "Bloc"}')
        with (
            patch.object(accion, "ES_WINDOWS", False),
            patch.object(accion.shutil, "which", side_effect=lambda cmd: "/usr/bin/hyprctl" if cmd == "hyprctl" else None),
            patch.object(accion.subprocess, "run", return_value=fake_hypr),
        ):
            self.assertEqual(ventana_activa_id(), 0x55A1B2C0)
            self.assertEqual(titulo_ventana_id(0x55A1B2C0), "Bloc")

        # Respaldo hyprctl clients -j cuando el hwnd consultado no está activo.
        fake_hypr_otro = SimpleNamespace(returncode=0, stdout='{"address": "0x99999999", "title": "Otro"}')
        fake_hypr_clients = SimpleNamespace(
            returncode=0,
            stdout='[{"address": "0x99999999", "title": "Otro"}, {"address": "0x55a1b2c0", "title": "Bloc"}]',
        )
        with (
            patch.object(accion, "ES_WINDOWS", False),
            patch.object(accion.shutil, "which", side_effect=lambda cmd: "/usr/bin/hyprctl" if cmd == "hyprctl" else None),
            patch.object(accion.subprocess, "run", side_effect=[fake_hypr_otro, fake_hypr_clients]),
        ):
            self.assertEqual(titulo_ventana_id(0x55A1B2C0), "Bloc")

        # Protección de foco al sincronizar texto incremental si cambió la ventana activa en Hyprland.
        with (
            patch.object(accion, "ES_WINDOWS", False),
            patch.object(accion.shutil, "which", side_effect=lambda cmd: "/usr/bin/hyprctl" if cmd == "hyprctl" else None),
            patch.object(accion.subprocess, "run", return_value=fake_hypr_otro),
        ):
            with self.assertRaises(FocoCambiado):
                sincronizar_texto_incremental("hola", "hola mundo", hwnd_objetivo=0x55A1B2C0)

        fake_xdo_id = SimpleNamespace(returncode=0, stdout="41943045\n")
        fake_xdo_name = SimpleNamespace(returncode=0, stdout="Terminal\n")
        with (
            patch.object(accion, "ES_WINDOWS", False),
            patch.object(accion.shutil, "which", side_effect=lambda cmd: "/usr/bin/xdotool" if cmd == "xdotool" else None),
            patch.object(accion.subprocess, "run", side_effect=[fake_xdo_id, fake_xdo_name]),
        ):
            self.assertEqual(ventana_activa_id(), 41943045)
            self.assertEqual(titulo_ventana_id(41943045), "Terminal")

    def test_dibujar_trazos_multiples_levanta_boton_entre_figuras(self):
        flags_raton: list[int] = []
        pausas: list[float] = []

        def _fake_send(evs):
            for ev in evs:
                if ev.type == 0:
                    flags_raton.append(ev.u.mi.dwFlags)
            return len(evs)

        with (
            patch.object(accion, "ES_WINDOWS", True),
            patch.object(accion, "asegurar_dpi"),
            patch.object(FRENO, "iniciar"),
            patch.object(accion, "_enviar_inputs", side_effect=_fake_send),
            patch.object(accion, "mover_cursor"),
            patch.object(accion.time, "sleep", side_effect=lambda s: pausas.append(s)),
        ):
            res = dibujar_trazos(
                [
                    [(100, 100), (150, 50), (200, 100)],   # nariz del cohete
                    [(100, 100), (100, 220), (200, 220)],  # cuerpo
                    [(100, 220)],                          # inválido -> ignorado
                ],
                boton="izquierdo",
                duracion_segmento=0.02,
            )

        self.assertEqual(res, "Dibujo izquierdo completado (2 trazos).")
        # Cada trazo ejecuta LEFTDOWN seguido de LEFTUP antes de iniciar el siguiente
        self.assertEqual(
            flags_raton,
            [
                accion._MOUSEEVENTF_LEFTDOWN,
                accion._MOUSEEVENTF_LEFTUP,
                accion._MOUSEEVENTF_LEFTDOWN,
                accion._MOUSEEVENTF_LEFTUP,
            ],
        )
        # Verifica las pausas de asentamiento (0.02) y separación entre trazos (0.03)
        self.assertIn(0.02, pausas)
        self.assertIn(0.03, pausas)

        with self.assertRaises(ValueError):
            dibujar_trazos([[(10, 10)], []])


if __name__ == "__main__":
    unittest.main()
