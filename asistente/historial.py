"""Historial de la conversación, guardado en SQLite.

Todo lo que se dice (por voz o por escrito) queda en una sola tabla. El chat
la lee por páginas: primero lo más reciente y, al subir, bloques anteriores;
así una conversación de meses no carga de golpe ni satura la memoria.

Este archivo solo usa la biblioteca estándar a propósito: lo comparten el
asistente (dentro de su entorno virtual) y la ventana de chat (que corre con
el Python del sistema).
"""
import sqlite3
import time
from contextlib import closing

PAGINA = 30


class Historial:
    def __init__(self, ruta):
        self.ruta = str(ruta)
        with closing(self._abrir()) as con, con:
            con.execute("PRAGMA journal_mode=WAL")       # el chat puede leer mientras el asistente escribe
            con.execute("""CREATE TABLE IF NOT EXISTS mensajes (
                id     INTEGER PRIMARY KEY AUTOINCREMENT,
                cuando TEXT NOT NULL,
                rol    TEXT NOT NULL,      -- usuario | asistente | aviso
                via    TEXT NOT NULL,      -- voz | chat | terminal
                texto  TEXT NOT NULL)""")

    def _abrir(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.ruta, timeout=5)
        con.row_factory = sqlite3.Row
        return con

    def agregar(self, rol: str, texto: str, via: str = "chat") -> int:
        with closing(self._abrir()) as con, con:
            cursor = con.execute("INSERT INTO mensajes (cuando, rol, via, texto) VALUES (?, ?, ?, ?)",
                                 (time.strftime("%Y-%m-%d %H:%M:%S"), rol, via, texto))
            return cursor.lastrowid

    def pagina(self, antes_de: int | None = None, cuantos: int = PAGINA) -> list[dict]:
        """Los `cuantos` mensajes anteriores a `antes_de` (o los últimos), del más viejo al más nuevo."""
        with closing(self._abrir()) as con:
            filas = con.execute(
                "SELECT * FROM mensajes WHERE id < ? ORDER BY id DESC LIMIT ?",
                (antes_de if antes_de is not None else 2 ** 62, cuantos)).fetchall()
        return [dict(f) for f in reversed(filas)]

    def desde(self, despues_de: int) -> list[dict]:
        """Los mensajes nuevos, posteriores a `despues_de`."""
        with closing(self._abrir()) as con:
            filas = con.execute("SELECT * FROM mensajes WHERE id > ? ORDER BY id", (despues_de,)).fetchall()
        return [dict(f) for f in filas]

    def total(self) -> int:
        with closing(self._abrir()) as con:
            return con.execute("SELECT COUNT(*) FROM mensajes").fetchone()[0]
