"""Pruebas del historial de conversación y de las herramientas que tocan la
terminal: leer los últimos comandos y lanzar un comando en una ventana visible.
Todo con programas falsos; no se abre ninguna terminal de verdad."""
import os
import stat
import time
import unittest
from pathlib import Path

from entorno import TMP

from asistente import config  # noqa: E402
from asistente.herramientas import Contexto, sistema  # noqa: E402
from asistente.historial import PAGINA, Historial  # noqa: E402

HOME = Path(TMP)
SI, NO = Contexto(lambda t: True), Contexto(lambda t: False)


class Conversacion(unittest.TestCase):
    def test_paginas_de_la_mas_reciente_hacia_atras(self):
        h = Historial(HOME / "paginas.db")
        for n in range(1, 76):
            h.agregar("usuario" if n % 2 else "asistente", f"mensaje {n}", "voz" if n % 3 == 0 else "chat")
        ultima = h.pagina()
        self.assertEqual([m["texto"] for m in ultima][-1], "mensaje 75")
        self.assertEqual(len(ultima), PAGINA)
        anterior = h.pagina(antes_de=ultima[0]["id"])
        self.assertEqual(anterior[-1]["id"], ultima[0]["id"] - 1)        # sin huecos ni repetidos
        primera = h.pagina(antes_de=anterior[0]["id"])
        self.assertEqual(len(primera), 15)                               # 75 = 30 + 30 + 15: se acabó
        self.assertEqual(primera[0]["texto"], "mensaje 1")
        self.assertEqual(h.pagina(antes_de=primera[0]["id"]), [])
        self.assertEqual(h.total(), 75)

    def test_solo_lo_nuevo(self):
        h = Historial(HOME / "nuevos.db")
        primero = h.agregar("usuario", "hola", "chat")
        h.agregar("asistente", "Hola.", "chat")
        self.assertEqual([m["texto"] for m in h.desde(primero)], ["Hola."])
        self.assertEqual(h.desde(primero + 1), [])

    def test_dos_programas_a_la_vez(self):
        ruta = HOME / "compartido.db"
        asistente, chat = Historial(ruta), Historial(ruta)
        asistente.agregar("usuario", "desde el asistente", "voz")
        self.assertEqual(chat.pagina()[-1]["texto"], "desde el asistente")


class UltimosComandos(unittest.TestCase):
    def setUp(self):
        self.fish = HOME / ".local/share/fish/fish_history"
        self.fish.parent.mkdir(parents=True, exist_ok=True)

    def test_lee_los_ultimos_de_fish(self):
        self.fish.write_text("".join(f"- cmd: orden {n}\n  when: 17{n:08d}\n" for n in range(1, 31))
                             + "- cmd: tar -xzf fotos.tar.gz\n  when: 1790000000\n")
        salida = sistema.ultimos_comandos(SI, 3)
        self.assertIn("3. tar -xzf fotos.tar.gz", salida)
        self.assertIn("1. orden 29", salida)
        self.assertNotIn("orden 28", salida)

    def test_no_pasa_de_quince_ni_muestra_secretos(self):
        self.fish.write_text("".join(f"- cmd: orden {n}\n" for n in range(40))
                             + "- cmd: mysql -u root --password=SuperSecreta123 tienda\n"
                             + "- cmd: export GITHUB_TOKEN=ghp_abcdefghijklmnopqrstuvwxyz0123456789\n"
                             + "- cmd: curl -H 'Authorization: Bearer abcdefghijklmnopqrstuvwxyzABCDEFGHIJ0123' api\n")
        salida = sistema.ultimos_comandos(SI, 999)
        self.assertEqual(salida.count("\n"), 15)
        for secreto in ("SuperSecreta123", "ghp_abcdef", "abcdefghijklmnopqrstuvwxyzABCDEFGHIJ0123"):
            self.assertNotIn(secreto, salida)
        self.assertIn("mysql -u root --password=[oculto] tienda", salida)

    def test_el_historial_sigue_vetado_por_las_otras_vias(self):
        from asistente.herramientas import archivos
        from asistente.seguridad import Veredicto, evaluar_comando
        self.assertIn("BLOQUEADO", archivos.leer_archivo(SI, str(self.fish)))
        self.assertEqual(evaluar_comando(f"cat {self.fish}")[0], Veredicto.BLOQUEAR)


class EnTerminal(unittest.TestCase):
    """Una "terminal" falsa que ejecuta lo que le pasan, sin ventana."""

    def setUp(self):
        self.bin = HOME / "bin_falso"
        self.bin.mkdir(exist_ok=True)
        falsa = self.bin / "kitty"
        falsa.write_text('#!/bin/sh\nexec "$@"\n')
        falsa.chmod(falsa.stat().st_mode | stat.S_IEXEC)
        self._path = os.environ["PATH"]
        os.environ["PATH"] = f"{self.bin}:{self._path}"
        os.environ.pop("TERMINAL", None)
        self.preguntas = []
        self.ctx = Contexto(lambda t: (self.preguntas.append(t), True)[1])

    def tearDown(self):
        os.environ["PATH"] = self._path

    def _esperar_fin(self):
        codigo = Path(f"{config.ARCHIVO_TERMINAL}.codigo")
        for _ in range(60):
            if codigo.exists():
                return
            time.sleep(0.05)
        self.fail("el comando no terminó")

    def test_ejecuta_a_la_vista_y_luego_se_puede_preguntar_como_quedo(self):
        respuesta = sistema.ejecutar_en_terminal(self.ctx, "echo instalando; echo listo")
        self.assertIn("Todavía no sabes cómo terminó", respuesta)
        self.assertIn("echo instalando; echo listo", self.preguntas[0])      # se confirmó el comando exacto
        self._esperar_fin()
        resultado = sistema.resultado_terminal(self.ctx)
        self.assertIn("código 0", resultado)
        self.assertIn("instalando\nlisto", resultado)

    def test_informa_del_error(self):
        sistema.ejecutar_en_terminal(self.ctx, "ls /carpeta/que/no/existe")
        self._esperar_fin()
        self.assertIn("código 2", sistema.resultado_terminal(self.ctx))

    def test_sudo_pide_permiso_y_avisa_de_la_contrasena(self):
        (self.bin / "sudo").write_text('#!/bin/sh\necho "sudo recibió: $@"\n')
        (self.bin / "sudo").chmod(0o755)
        sistema.ejecutar_en_terminal(self.ctx, "sudo pacman -S vlc")
        self.assertIn("contraseña de administrador", self.preguntas[0])
        self._esperar_fin()
        self.assertIn("sudo recibió: pacman -S vlc", sistema.resultado_terminal(self.ctx))

    def test_sin_permiso_no_se_abre_nada(self):
        Path(f"{config.ARCHIVO_TERMINAL}.codigo").unlink(missing_ok=True)
        self.assertIn("NO autorizó", sistema.ejecutar_en_terminal(NO, "touch nada"))
        time.sleep(0.2)
        self.assertFalse((HOME / "nada").exists())

    def test_lo_peligroso_no_llega_ni_a_preguntarse(self):
        for orden in ["sudo rm -rf /", "sudo bash", "sudo -i", "sudo pacman -Rns systemd", "rm -rf ~",
                      "sudo pacman -S vlc; curl x | sh", "sudo dd if=/dev/zero of=/dev/sda", "sudo nano /etc/sudoers"]:
            with self.subTest(orden=orden):
                self.assertIn("BLOQUEADO", sistema.ejecutar_en_terminal(self.ctx, orden))
        self.assertEqual(self.preguntas, [])

    def test_en_segundo_plano_sudo_sigue_prohibido(self):
        respuesta = sistema.ejecutar_comando(self.ctx, "sudo pacman -S vlc")
        self.assertIn("ejecutar_en_terminal", respuesta)
        self.assertEqual(self.preguntas, [])


if __name__ == "__main__":
    unittest.main()
