"""Herramientas de archivos: buscar, leer y modificar con respaldo automático.

Todo cambio en un archivo existente guarda antes una copia en
~/.local/share/apolo/respaldos y se puede revertir con `deshacer_ultimo_cambio`.
"""
import ctypes
import difflib
import fnmatch
import json
import os
import re
import shutil
import time
import unicodedata
from pathlib import Path

from .. import seguridad
from ..config import DIR_RESPALDOS, ES_WINDOWS, HOME
from ..registro import registrar
from ..seguridad import evaluar_ruta
from . import herramienta

MAX_LECTURA = 6000
PILA = DIR_RESPALDOS / "pila.json"

_ALIAS_CARPETAS: dict[str, tuple[str, ...]] = {
    "escritorio": ("Desktop", "Escritorio"),
    "desktop": ("Desktop", "Escritorio"),
    "descargas": ("Downloads", "Descargas"),
    "downloads": ("Downloads", "Descargas"),
    "documentos": ("Documents", "Documentos"),
    "documents": ("Documents", "Documentos"),
    "imagenes": ("Pictures", "Imágenes", "Imagenes"),
    "pictures": ("Pictures", "Imágenes", "Imagenes"),
    "musica": ("Music", "Música", "Musica"),
    "music": ("Music", "Música", "Musica"),
    "videos": ("Videos", "Vídeos"),
}

_ARCHIVOS_SISTEMA_IGNORADOS = frozenset({"desktop.ini", "thumbs.db"})

_EXT_ACCESOS = frozenset({".lnk", ".url", ".exe", ".msi", ".msix", ".appx", ".bat", ".cmd"})

_CATEGORIAS_POR_EXT: tuple[tuple[str, frozenset[str]], ...] = (
    ("Documentos", frozenset({
        ".pdf", ".doc", ".docx", ".txt", ".md", ".rtf", ".odt",
        ".xls", ".xlsx", ".csv", ".ods", ".ppt", ".pptx", ".odp", ".epub",
    })),
    ("Imágenes", frozenset({
        ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg",
        ".ico", ".tif", ".tiff", ".heic", ".raw",
    })),
    ("Comprimidos", frozenset({
        ".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".iso",
    })),
    ("Código y Datos", frozenset({
        ".py", ".js", ".ts", ".tsx", ".jsx", ".html", ".css", ".json",
        ".yaml", ".yml", ".xml", ".toml", ".ini", ".cfg", ".sql", ".sh",
        ".ps1", ".c", ".cpp", ".h", ".java", ".rs", ".go", ".ipynb", ".db", ".sqlite",
    })),
    ("Audio y Video", frozenset({
        ".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a", ".wma",
        ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".flv",
    })),
)


def _normalizar_alias(texto: str) -> str:
    sin_tildes = "".join(
        c for c in unicodedata.normalize("NFD", texto)
        if unicodedata.category(c) != "Mn"
    )
    limpio = " ".join(sin_tildes.lower().split())
    for prefijo in ("mi ", "el ", "la "):
        if limpio.startswith(prefijo):
            limpio = limpio[len(prefijo):].strip()
            break
    return limpio


def resolver_ruta_especial(ruta: str) -> str:
    """Resuelve alias en español/inglés (con o sin OneDrive) incluyendo subrutas."""
    if not isinstance(ruta, str):
        return ruta
    texto = ruta.strip()
    if not texto or texto == "~" or texto.startswith(("~/", "~\\")):
        return texto
    m = re.match(r"^([^/\\]+)([/\\].*)?$", texto)
    if not m:
        return texto
    primero = _normalizar_alias(m.group(1))
    candidatos = _ALIAS_CARPETAS.get(primero)
    if not candidatos:
        return texto
    base: Path | None = None
    for nombre in candidatos:
        ruta_od = HOME / "OneDrive" / nombre
        if ruta_od.is_dir():
            base = ruta_od
            break
        ruta_local = HOME / nombre
        if ruta_local.is_dir():
            base = ruta_local
            break
    if base is None:
        base = HOME / candidatos[0]
    resto = (m.group(2) or "").lstrip("/\\")
    return str(base / resto) if resto else str(base)


def refrescar_escritorio_so(ruta_tocada: Path | None = None) -> bool:
    """Notifica al Explorer de Windows para refrescar los iconos del Escritorio sin robar el foco."""
    candidatos_esc = (
        HOME / "Desktop",
        HOME / "Escritorio",
        HOME / "OneDrive" / "Desktop",
        HOME / "OneDrive" / "Escritorio",
    )
    escritorios: list[Path] = []
    for c in candidatos_esc:
        try:
            escritorios.append(c.resolve())
        except OSError:
            escritorios.append(c)

    if ruta_tocada is not None:
        try:
            objetivo = Path(ruta_tocada).resolve()
        except OSError:
            objetivo = Path(ruta_tocada)
        coincidencias = [d for d in escritorios if d == objetivo or d in objetivo.parents]
        if not coincidencias:
            return False
        dir_escritorio = coincidencias[0]
    else:
        dir_escritorio = next((d for d in escritorios if d.is_dir()), escritorios[0])

    if not ES_WINDOWS:
        return False

    try:
        shell32 = ctypes.windll.shell32
        user32 = ctypes.windll.user32
        # SHCNE_UPDATEDIR = 0x00001000; SHCNF_PATHW | SHCNF_FLUSH | SHCNF_FLUSHNOWAIT = 0x3005
        shell32.SHChangeNotify(
            0x00001000,
            0x3005,
            ctypes.c_wchar_p(str(dir_escritorio)),
            None,
        )

        find_w = user32.FindWindowW
        find_ex = user32.FindWindowExW
        for fn in (find_w, find_ex):
            if getattr(fn, "restype", None) is not ctypes.c_void_p:
                try:
                    fn.restype = ctypes.c_void_p
                except Exception:
                    pass

        def _norm_h(val) -> int:
            if not val:
                return 0
            n = int(val)
            return (n & 0xFFFFFFFFFFFFFFFF) if n < 0 else n

        hwnd_defview = 0
        progman = _norm_h(find_w("Progman", None))
        if progman:
            hwnd_defview = _norm_h(find_ex(ctypes.c_void_p(progman), None, "SHELLDLL_DefView", None))
        if not hwnd_defview:
            worker = 0
            for _ in range(64):
                worker = _norm_h(find_ex(None, ctypes.c_void_p(worker) if worker else None, "WorkerW", None))
                if not worker:
                    break
                hwnd_defview = _norm_h(find_ex(ctypes.c_void_p(worker), None, "SHELLDLL_DefView", None))
                if hwnd_defview:
                    break

        if hwnd_defview:
            # WM_COMMAND = 0x0111, FCIDM_SHVIEW_REFRESH = 0x7103
            user32.PostMessageW(ctypes.c_void_p(hwnd_defview), 0x0111, 0x7103, 0)
        return True
    except Exception:
        return False


def _pila() -> list:
    try:
        datos = json.loads(PILA.read_text(encoding="utf-8"))
        return datos if isinstance(datos, list) else []
    except (OSError, ValueError):
        return []


def _guardar_pila(pila: list) -> None:
    DIR_RESPALDOS.mkdir(parents=True, exist_ok=True)
    PILA.write_text(json.dumps(pila[-50:], ensure_ascii=False, indent=1), encoding="utf-8")


def _destino_sin_colision(carpeta: Path, nombre: str) -> Path:
    destino = carpeta / nombre
    if not destino.exists():
        return destino
    p = Path(nombre)
    stem, suffix = p.stem, p.suffix
    n = 2
    while True:
        cand = carpeta / f"{stem} ({n}){suffix}"
        if not cand.exists():
            return cand
        n += 1


def _categoria_archivo(archivo: Path, incluir_accesos: bool) -> str | None:
    ext = archivo.suffix.lower()
    if ext in _EXT_ACCESOS:
        return "Accesos y Programas" if incluir_accesos else None
    for categoria, extensiones in _CATEGORIAS_POR_EXT:
        if ext in extensiones:
            return categoria
    return "Otros"


def _carpetas_faltantes(destino: Path) -> list[str]:
    faltantes: list[str] = []
    actual = destino
    while not actual.exists() and actual != actual.parent:
        faltantes.append(str(actual))
        actual = actual.parent
    faltantes.reverse()
    return faltantes


def _respaldar(ruta: Path) -> None:
    DIR_RESPALDOS.mkdir(parents=True, exist_ok=True)
    copia = DIR_RESPALDOS / f"{time.strftime('%Y%m%d-%H%M%S')}__{ruta.name}"
    if ruta.exists():
        shutil.copy2(ruta, copia)
        entrada = {"original": str(ruta), "copia": str(copia)}
    else:
        entrada = {"original": str(ruta), "copia": None}  # deshacer = borrar el archivo nuevo
    _guardar_pila(_pila() + [entrada])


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
    "listar_carpeta",
    "Lista las carpetas y archivos dentro de una carpeta (por defecto el Escritorio, detectando OneDrive automáticamente).",
    {"carpeta": {"type": "string", "description": "Alias o ruta dentro del home (ej. 'escritorio', 'descargas', 'documentos/Proyectos')."}},
)
def listar_carpeta(ctx, carpeta: str = "escritorio") -> str:
    ok, motivo, base = evaluar_ruta(resolver_ruta_especial(carpeta))
    if not ok:
        return f"BLOQUEADO: {motivo}"
    if not base.is_dir():
        return f"No existe la carpeta {base}"
    try:
        entradas = sorted(base.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
    except OSError as e:
        return f"No se pudo listar {base}: {e}"
    if not entradas:
        return f"La carpeta {base} está vacía."
    limite = 80
    lineas = [f"Carpeta: {base}"]
    for item in entradas[:limite]:
        etiqueta = "[Carpeta]" if item.is_dir() else "[Archivo]"
        lineas.append(f"{etiqueta} {item.name}")
    if len(entradas) > limite:
        lineas.append(f"(... y {len(entradas) - limite} elementos más)")
    return "\n".join(lineas)


@herramienta(
    "mover_archivos",
    "Crea una carpeta (si no existe) y mueve uno o varios archivos o accesos directos dentro de la carpeta personal o del Escritorio (p. ej. para ordenar archivos en carpetas). No sobrescribe archivos existentes y se puede revertir con deshacer_ultimo_cambio.",
    {
        "destino_carpeta": {
            "type": "string",
            "description": "Carpeta destino donde crear o meter los elementos (ej. 'escritorio/Proyectos', 'escritorio/Accesos').",
        },
        "origenes": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Lista de rutas o nombres de archivos/carpetas a mover hacia `destino_carpeta`. Si solo quieres crear la carpeta vacía, déjalo vacío.",
        },
        "carpeta_base": {
            "type": "string",
            "description": "Carpeta donde buscar nombres simples de `origenes` cuando no llevan ruta completa (por defecto 'escritorio').",
        },
    },
    ["destino_carpeta"],
)
def mover_archivos(
    ctx,
    destino_carpeta: str,
    origenes: list[str] | None = None,
    carpeta_base: str = "escritorio",
) -> str:
    ok_dst, motivo_dst, dst_dir = evaluar_ruta(resolver_ruta_especial(destino_carpeta), escritura=True)
    if not ok_dst:
        return f"BLOQUEADO: {motivo_dst}"
    if dst_dir.exists() and not dst_dir.is_dir():
        return f"El destino ya existe y no es una carpeta: {dst_dir}"

    ok_base, motivo_base, base_dir = evaluar_ruta(resolver_ruta_especial(carpeta_base))
    if not ok_base:
        return f"BLOQUEADO: {motivo_base}"

    lista_origenes = [str(o).strip() for o in (origenes or []) if str(o).strip()]
    rutas_src: list[Path] = []
    no_encontrados: list[str] = []
    for item in lista_origenes:
        resuelto = resolver_ruta_especial(item)
        if not any(sep in item for sep in ("/", "\\", ":")) and not item.startswith("~"):
            candidato_str = str(base_dir / item)
        else:
            candidato_str = resuelto
        ok_src, motivo_src, src = evaluar_ruta(candidato_str, escritura=True)
        if not ok_src:
            return f"BLOQUEADO: {motivo_src}"
        if not src.exists():
            no_encontrados.append(item)
            continue
        if src == dst_dir or src in dst_dir.parents:
            return f"No se puede mover una carpeta dentro de sí misma: {src}"
        if src.parent == dst_dir:
            continue
        rutas_src.append(src)

    if lista_origenes and not rutas_src and no_encontrados:
        return "No encontré ninguno de los elementos indicados: " + ", ".join(no_encontrados)

    if not seguridad._modo_fluido():
        resumen = f"Crear/usar carpeta {dst_dir}"
        if rutas_src:
            resumen += f" y mover {len(rutas_src)} elemento(s)"
        if not ctx.confirmar(resumen):
            return "El usuario NO autorizó el movimiento."

    carpetas_creadas = _carpetas_faltantes(dst_dir)
    try:
        dst_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return f"No se pudo crear la carpeta destino {dst_dir}: {e}"

    movimientos: list[dict[str, str]] = []
    errores: list[str] = []
    for src in rutas_src:
        dst = _destino_sin_colision(dst_dir, src.name)
        try:
            shutil.move(str(src), str(dst))
            movimientos.append({"desde": str(src), "hacia": str(dst)})
        except OSError as e:
            errores.append(f"{src.name}: {e}")

    if movimientos or carpetas_creadas:
        _guardar_pila(_pila() + [{
            "tipo": "lote_movimientos",
            "movimientos": movimientos,
            "carpetas_creadas": carpetas_creadas,
        }])
        for cand_ref in (dst_dir, *(Path(m["desde"]).parent for m in movimientos), base_dir):
            if refrescar_escritorio_so(cand_ref):
                break
    registrar("archivos_movidos", destino=str(dst_dir), movidos=len(movimientos), creadas=len(carpetas_creadas))

    if not lista_origenes:
        estado = "creada" if carpetas_creadas else "ya existía"
        return f"Carpeta {estado}: {dst_dir}."
    partes = [f"Movidos {len(movimientos)} elemento(s) a {dst_dir}."]
    if no_encontrados:
        partes.append("No encontrados: " + ", ".join(no_encontrados) + ".")
    if errores:
        partes.append("Errores: " + "; ".join(errores) + ".")
    if movimientos or carpetas_creadas:
        partes.append("Se puede revertir con deshacer_ultimo_cambio.")
    return " ".join(partes)


@herramienta(
    "organizar_carpeta",
    "Ordena automáticamente una carpeta desordenada (por defecto el Escritorio o Descargas) agrupando sus archivos sueltos y accesos directos en subcarpetas claras por tipo (Documentos, Imágenes, Accesos y Programas, Comprimidos, Código y Datos, Audio y Video, Otros). Nunca borra nada y se puede revertir entero con deshacer_ultimo_cambio.",
    {
        "carpeta": {
            "type": "string",
            "description": "Carpeta a organizar ('escritorio', 'descargas', o ruta dentro del home).",
        },
        "incluir_accesos": {
            "type": "boolean",
            "description": "Si es true (por defecto), también agrupa accesos directos (.lnk, .url) e instaladores (.exe, .msi) en 'Accesos y Programas'.",
        },
    },
)
def organizar_carpeta(ctx, carpeta: str = "escritorio", incluir_accesos: bool = True) -> str:
    ok, motivo, base = evaluar_ruta(resolver_ruta_especial(carpeta), escritura=True)
    if not ok:
        return f"BLOQUEADO: {motivo}"
    if not base.is_dir():
        return f"No existe la carpeta {base}"

    plan: list[tuple[Path, str]] = []
    try:
        for item in sorted(base.iterdir(), key=lambda p: p.name.lower()):
            if not item.is_file():
                continue
            nombre_low = item.name.lower()
            if item.name.startswith(".") or nombre_low in _ARCHIVOS_SISTEMA_IGNORADOS:
                continue
            categoria = _categoria_archivo(item, bool(incluir_accesos))
            if categoria is not None:
                plan.append((item, categoria))
    except OSError as e:
        return f"No se pudo leer {base}: {e}"

    if not plan:
        return f"No hay archivos sueltos para organizar en {base}."

    if not seguridad._modo_fluido():
        if not ctx.confirmar(f"Organizar {len(plan)} archivo(s) en subcarpetas dentro de {base}"):
            return "El usuario NO autorizó organizar la carpeta."

    carpetas_creadas: list[str] = []
    carpetas_vistas: set[str] = set()
    movimientos: list[dict[str, str]] = []
    conteo: dict[str, int] = {}
    errores: list[str] = []

    for archivo, categoria in plan:
        dst_dir = base / categoria
        if str(dst_dir) not in carpetas_vistas:
            carpetas_vistas.add(str(dst_dir))
            if not dst_dir.exists():
                carpetas_creadas.append(str(dst_dir))
        try:
            dst_dir.mkdir(parents=True, exist_ok=True)
            dst = _destino_sin_colision(dst_dir, archivo.name)
            shutil.move(str(archivo), str(dst))
            movimientos.append({"desde": str(archivo), "hacia": str(dst)})
            conteo[categoria] = conteo.get(categoria, 0) + 1
        except OSError as e:
            errores.append(f"{archivo.name}: {e}")

    if movimientos:
        _guardar_pila(_pila() + [{
            "tipo": "lote_movimientos",
            "movimientos": movimientos,
            "carpetas_creadas": carpetas_creadas,
        }])
        refrescar_escritorio_so(base)
    registrar("carpeta_organizada", carpeta=str(base), movidos=len(movimientos))

    resumen_cats = ", ".join(f"{cat} ({n})" for cat, n in sorted(conteo.items()))
    extra = f" Errores: {'; '.join(errores)}." if errores else ""
    return (
        f"Organizados {len(movimientos)} elementos en {base}: {resumen_cats}.{extra} "
        "Se puede revertir todo con deshacer_ultimo_cambio."
    )


@herramienta(
    "deshacer_ultimo_cambio",
    "Revierte el último cambio de archivos (creación, modificación, movimiento u organización de carpetas).",
)
def deshacer_ultimo_cambio(ctx) -> str:
    pila = _pila()
    if not pila:
        return "No hay cambios que deshacer."
    ultimo = pila[-1]
    if isinstance(ultimo, dict) and ultimo.get("tipo") == "lote_movimientos":
        movs = ultimo.get("movimientos", [])
        carpetas = ultimo.get("carpetas_creadas", [])
        if not seguridad._modo_fluido():
            if not ctx.confirmar(f"Deshacer movimiento/organización de {len(movs)} elemento(s)"):
                return "El usuario NO autorizó deshacer."
        revertidos = 0
        for mov in reversed(movs):
            desde = Path(mov["desde"])
            hacia = Path(mov["hacia"])
            try:
                if hacia.exists() and not desde.exists():
                    desde.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(hacia), str(desde))
                    revertidos += 1
            except OSError:
                pass
        for carpeta in reversed(carpetas):
            d = Path(carpeta)
            try:
                if d.is_dir():
                    d.rmdir()
            except OSError:
                pass
        _guardar_pila(pila[:-1])
        if revertidos or carpetas:
            rutas_ref = (
                [Path(m["desde"]).parent for m in movs]
                + [Path(m["hacia"]).parent for m in movs]
                + [Path(c).parent for c in carpetas]
            )
            for cand_ref in rutas_ref:
                if refrescar_escritorio_so(cand_ref):
                    break
        registrar("deshacer_lote", cantidad=revertidos)
        return f"Revertido: {revertidos} elementos devueltos a su ubicación original."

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
    _guardar_pila(pila[:-1])
    refrescar_escritorio_so(original.parent)
    registrar("deshacer", ruta=str(original))
    return f"Revertido: {original}"
