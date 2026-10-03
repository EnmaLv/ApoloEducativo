"""Bitácora en JSONL: una línea por evento. Sirve de evidencia para el informe
y para revisar qué pasó en una sesión (quién propuso qué y qué se bloqueó)."""
import json
import time

from .config import ARCHIVO_REGISTRO, DIR_DATOS


def registrar(tipo: str, **datos) -> None:
    try:
        DIR_DATOS.mkdir(parents=True, exist_ok=True)
        linea = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "tipo": tipo, **datos}
        with ARCHIVO_REGISTRO.open("a", encoding="utf-8") as f:
            f.write(json.dumps(linea, ensure_ascii=False, default=str) + "\n")
    except OSError:
        pass  # el registro nunca debe tumbar al asistente
