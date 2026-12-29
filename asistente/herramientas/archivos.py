"""Herramientas de archivos: buscar, leer y modificar con respaldo automático.

Todo cambio en un archivo existente guarda antes una copia en
~/.local/share/apolo/respaldos y se puede revertir con `deshacer_ultimo_cambio`.
"""
import difflib
import fnmatch
import json
import os
import shutil
import time
from pathlib import Path

from .. import seguridad
from ..config import DIR_RESPALDOS, HOME
from ..registro import registrar
from ..seguridad import evaluar_ruta
from . import herramienta

MAX_LECTURA = 6000
PILA = DIR_RESPALDOS / "pila.json"


def _pila() -> list:
    try:
        return json.loads(PILA.read_text())
    except (OSError, ValueError):
        return []


def _respaldar(ruta: Path) -> None:
    DIR_RESPALDOS.mkdir(parents=True, exist_ok=True)
    copia = DIR_RESPALDOS / f"{time.strftime('%Y%m%d-%H%M%S')}__{ruta.name}"
    if ruta.exists():
        shutil.copy2(ruta, copia)
        entrada = {"original": str(ruta), "copia": str(copia)}
    else:
        entrada = {"original": str(ruta), "copia": None}  # deshacer = borrar el archivo nuevo
    pila = _pila() + [entrada]
    PILA.write_text(json.dumps(pila[-50:], ensure_ascii=False, indent=1))


@herramienta(
    "buscar_archivos",
    "Busca archivos o carpetas por nombre dentro de la carpeta personal. Devuelve rutas.",
    {"patron": {"type": "string", "description": "Parte del nombre, p. ej. 'tesis' o '*.pdf'."},
     "carpeta": {"type": "string", "description": "Dónde buscar. Por defecto, todo el home."}},
    ["patron"],
)
def buscar_archivos(ctx, patron: str, carpeta: str = "~") -> str:
    ok, motivo, base = evaluar_ruta(carpeta)
    if not ok:
        return f"BLOQUEADO: {motivo}"
    if not base.is_dir():
        return f"No existe la carpeta {base}"
    comodin = patron if any(c in patron for c in "*?[") else f"*{patron}*"
    encontrados, limite, fin = [], 25, time.time() + 8
    for raiz, dirs, archivos in os.walk(base):
        dirs[:] = [d for d in dirs if not d.startswith(".")
                   and d not in ("node_modules", "__pycache__", "venv", "target", "vendor")]
        for nombre in dirs + archivos:
            if fnmatch.fnmatch(nombre.lower(), comodin.lower()):
                encontrados.append(str(Path(raiz) / nombre).replace(str(HOME), "~", 1))
                if len(encontrados) >= limite:
                    break
        if len(encontrados) >= limite or time.time() > fin:
            break
    if not encontrados:
        return f"Sin resultados para «{patron}» en {base} (no busco en carpetas ocultas)."
    aviso = f"\n(primeros {limite}; afina la búsqueda)" if len(encontrados) >= limite else ""
    return "\n".join(encontrados) + aviso


@herramienta(
    "leer_archivo",
    "Lee un archivo de texto (configuraciones, notas, código). Devuelve su contenido.",
    {"ruta": {"type": "string"}},
    ["ruta"],
)
def leer_archivo(ctx, ruta: str) -> str:
    ok, motivo, p = evaluar_ruta(ruta)
    if not ok:
        return f"BLOQUEADO: {motivo}"
    if not p.is_file():
        return f"No existe el archivo {p}"
    try:
        datos = p.read_bytes()[:MAX_LECTURA * 4]
        if b"\x00" in datos:
            return "Es un archivo binario; no puedo leerlo como texto."
        texto = datos.decode("utf-8", errors="replace")
    except OSError as e:
        return f"No se pudo leer: {e}"
    if len(texto) > MAX_LECTURA:
        texto = texto[:MAX_LECTURA] + f"\n[... recortado; el archivo pesa {p.stat().st_size} bytes]"
    return texto


@herramienta(
    "reemplazar_en_archivo",
    "Modifica un archivo de texto cambiando un fragmento exacto por otro. Antes hay que "
    "leerlo. Muestra la diferencia al usuario, pide confirmación y guarda un respaldo.",
    {"ruta": {"type": "string"},
     "buscar": {"type": "string", "description": "Texto exacto actual (debe aparecer una sola vez)."},
     "reemplazo": {"type": "string", "description": "Texto nuevo."}},
    ["ruta", "buscar", "reemplazo"],
)
def reemplazar_en_archivo(ctx, ruta: str, buscar: str, reemplazo: str) -> str:
    ok, motivo, p = evaluar_ruta(ruta, escritura=True)
    if not ok:
        return f"BLOQUEADO: {motivo}"
    if not p.is_file():
        return f"No existe el archivo {p}"
    try:
        original = p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        return f"No se pudo leer: {e}"
    veces = original.count(buscar)
    if not buscar or veces != 1:
        return f"El texto a buscar aparece {veces} veces; debe aparecer exactamente una. Lee el archivo y sé más específico."
    nuevo = original.replace(buscar, reemplazo, 1)
    dif = "".join(difflib.unified_diff(original.splitlines(True), nuevo.splitlines(True),
                                       "antes", "después", n=1))
    if not seguridad._modo_fluido():
        if not ctx.confirmar(f"Modificar {p} (se guarda un respaldo):\n\n{dif}"):
            return "El usuario NO autorizó el cambio."
    _respaldar(p)
    p.write_text(nuevo, encoding="utf-8")
    registrar("archivo_modificado", ruta=str(p))
    return f"Hecho. Archivo modificado: {p}. Se puede revertir con deshacer_ultimo_cambio."


@herramienta(
    "crear_archivo",
    "Crea un archivo de texto nuevo dentro del home. No sobrescribe archivos existentes.",
    {"ruta": {"type": "string"}, "contenido": {"type": "string"}},
    ["ruta", "contenido"],
)
def crear_archivo(ctx, ruta: str, contenido: str) -> str:
    ok, motivo, p = evaluar_ruta(ruta, escritura=True)
    if not ok:
        return f"BLOQUEADO: {motivo}"
    if p.exists():
        return f"Ya existe {p}. Para cambiarlo usa reemplazar_en_archivo."
    vista = contenido if len(contenido) < 800 else contenido[:800] + "\n[...]"
    if not seguridad._modo_fluido():
        if not ctx.confirmar(f"Crear el archivo {p} con este contenido:\n\n{vista}\n"):
            return "El usuario NO autorizó crear el archivo."
    _respaldar(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(contenido, encoding="utf-8")
    registrar("archivo_creado", ruta=str(p))
    return f"Creado: {p}"


@herramienta(
    "deshacer_ultimo_cambio",
    "Revierte el último archivo que el asistente creó o modificó, usando el respaldo.",
)
def deshacer_ultimo_cambio(ctx) -> str:
    pila = _pila()
    if not pila:
        return "No hay cambios que deshacer."
    ultimo = pila[-1]
    original = Path(ultimo["original"])
    accion = "restaurar la versión anterior de" if ultimo["copia"] else "eliminar el archivo recién creado"
    if not seguridad._modo_fluido():
        if not ctx.confirmar(f"Deshacer: {accion} {original}"):
            return "El usuario NO autorizó deshacer."
    try:
        if ultimo["copia"]:
            shutil.copy2(ultimo["copia"], original)
        elif original.exists():
            original.unlink()
    except OSError as e:
        return f"No se pudo deshacer: {e}"
    PILA.write_text(json.dumps(pila[:-1], ensure_ascii=False, indent=1))
    registrar("deshacer", ruta=str(original))
    return f"Revertido: {original}"
