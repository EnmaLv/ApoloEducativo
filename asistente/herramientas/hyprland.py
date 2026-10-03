"""Herramientas de Hyprland. Solo se registran si la sesión actual es Hyprland.

OJO, cambio importante de 2026: desde Hyprland 0.55 la configuración puede
estar en Lua (~/.config/hypr/hyprland.lua). En ese modo:
  - `hyprctl dispatch workspace 3` YA NO funciona; se escribe
    `hyprctl dispatch "hl.dsp.focus({ workspace = 3 })"`.
  - `hyprctl keyword ...` no hace nada; se usa `hyprctl eval 'hl.config({...})'`.
Por eso cada acción tiene aquí sus dos formas y se elige según el modo
detectado. Se puede forzar con HYPR_MODO=lua o HYPR_MODO=clasico en .env.
"""
import json
import os
import re
from functools import lru_cache
from pathlib import Path

from ..config import HOME
from ..registro import registrar
from . import herramienta
from .sistema import correr


def en_hyprland() -> bool:
    return bool(os.getenv("HYPRLAND_INSTANCE_SIGNATURE"))


@lru_cache(maxsize=1)
def modo() -> str:
    forzado = os.getenv("HYPR_MODO", "").lower()
    if forzado in ("lua", "clasico"):
        return forzado
    codigo, salida = correr(["hyprctl", "status"], tiempo=5)
    if codigo == 0 and "lua" in salida.lower():
        return "lua"
    if codigo == 0 and "hyprlang" in salida.lower():
        return "clasico"
    return "lua" if (HOME / ".config/hypr/hyprland.lua").exists() else "clasico"


def _json(*args):
    codigo, salida = correr(["hyprctl", *args, "-j"], tiempo=5)
    try:
        return json.loads(salida) if codigo == 0 else None
    except ValueError:
        return None


def ver_escritorio(ctx) -> str:
    ventanas, activa = _json("clients"), _json("activewindow")
    if ventanas is None:
        return "No pude consultar a Hyprland (¿hyprctl disponible?)."
    lineas = [f"Modo de configuración: {modo()}"]
    if activa:
        lineas.append(f"Ventana activa: {activa.get('class', '?')} — {activa.get('title', '')[:60]}")
    lineas.append(f"Ventanas abiertas ({len(ventanas)}):")
    for v in sorted(ventanas, key=lambda v: (v.get("workspace") or {}).get("id", 0)):
        esc = (v.get("workspace") or {}).get("name", "?")
        lineas.append(f"  escritorio {esc}: {v.get('class', '?')} — {v.get('title', '')[:60]}")
    for m in _json("monitors") or []:
        lineas.append(f"Monitor {m.get('name')}: {m.get('width')}x{m.get('height')} "
                      f"@{round(m.get('refreshRate', 0))}Hz, escala {m.get('scale')}")
    return "\n".join(lineas)


# accion -> (forma clásica como lista de argumentos, forma Lua). {n} = número de escritorio.
ACCIONES = {
    "cerrar":            (["killactive"],            "hl.dsp.window.close()"),
    "pantalla_completa": (["fullscreen", "0"],       'hl.dsp.window.fullscreen({ mode = "fullscreen", action = "toggle" })'),
    "maximizar":         (["fullscreen", "1"],       'hl.dsp.window.fullscreen({ mode = "maximized", action = "toggle" })'),
    "flotante":          (["togglefloating"],        'hl.dsp.window.float({ action = "toggle" })'),
    "ir_a_escritorio":   (["workspace", "{n}"],      "hl.dsp.focus({ workspace = {n} })"),
    "mover_a_escritorio": (["movetoworkspace", "{n}"], "hl.dsp.window.move({ workspace = {n} })"),
}


def controlar_ventana(ctx, accion: str, escritorio: int | None = None) -> str:
    if accion not in ACCIONES:
        return f"Acción desconocida. Opciones: {', '.join(ACCIONES)}"
    clasico, lua = ACCIONES[accion]
    if "escritorio" in accion:
        try:
            escritorio = int(escritorio)
        except (TypeError, ValueError):
            return "Falta el número de escritorio."
        if not 1 <= escritorio <= 20:
            return "El escritorio debe estar entre 1 y 20."
    if modo() == "lua":
        argv = ["hyprctl", "dispatch", lua.replace("{n}", str(escritorio))]
    else:
        argv = ["hyprctl", "dispatch", *[a.replace("{n}", str(escritorio)) for a in clasico]]
    codigo, salida = correr(argv, tiempo=5)
    registrar("hyprland", accion=accion, argv=argv, salida=salida.strip()[:200])
    if codigo != 0 or "error" in salida.lower():
        return f"Hyprland rechazó la acción ({' '.join(argv)}): {salida.strip()[:300]}"
    return f"Hecho: {accion}" + (f" {escritorio}" if "escritorio" in accion else "")


# Solo secciones de apariencia y comportamiento. Quedan fuera a propósito las
# palabras clave que ejecutan programas (exec, bind) o cargan otros archivos.
SECCIONES = {"general", "decoration", "animations", "input", "misc", "dwindle",
             "master", "scrolling", "gestures", "cursor", "group", "binds", "xwayland"}
OPCION = re.compile(r"^[a-z_]+(:[a-z0-9_.\-]+){1,4}$")


def _valor_lua(valor: str) -> str:
    if re.fullmatch(r"-?\d+(\.\d+)?", valor) or valor in ("true", "false"):
        return valor
    return '"' + valor.replace("\\", "\\\\").replace('"', '\\"') + '"'


def ajustar_hyprland(ctx, opcion: str, valor: str) -> str:
    opcion, valor = opcion.strip().lower(), str(valor).strip()
    if not OPCION.match(opcion) or opcion.split(":")[0] not in SECCIONES:
        return ("Opción no permitida. Formato seccion:opcion, p. ej. general:border_size. "
                f"Secciones: {', '.join(sorted(SECCIONES))}")
    if not valor or len(valor) > 120 or any(c in valor for c in "\n\r;`$"):
        return "Valor no permitido."
    if modo() == "lua":
        # general:border_size -> hl.config({ general = { border_size = 3 } })
        # SIN VERIFICAR: se asume que el punto de nombres como col.active_border
        # también es un nivel de tabla en Lua. Comparar con /usr/share/hypr/hyprland.lua.
        claves = [c.replace("-", "_") for c in re.split(r"[:.]", opcion)]
        cuerpo = _valor_lua(valor)
        for clave in reversed(claves):
            cuerpo = f"{{ {clave} = {cuerpo} }}"
        argv = ["hyprctl", "eval", f"hl.config({cuerpo})"]
    else:
        argv = ["hyprctl", "keyword", opcion, valor]
    codigo, salida = correr(argv, tiempo=5)
    registrar("hyprland_ajuste", argv=argv, salida=salida.strip()[:200])
    if codigo != 0 or "error" in salida.lower():
        return f"Hyprland rechazó el ajuste ({' '.join(argv)}): {salida.strip()[:300]}"
    return (f"Aplicado en vivo: {opcion} = {valor}. Es TEMPORAL: se pierde al recargar o reiniciar. "
            "Para dejarlo fijo hay que editar el archivo de configuración.")


def recargar_hyprland(ctx) -> str:
    codigo, salida = correr(["hyprctl", "reload"], tiempo=10)
    return "Configuración recargada desde el archivo; los ajustes temporales se descartaron." \
        if codigo == 0 else f"Error al recargar: {salida.strip()[:300]}"


def registrar_si_aplica() -> None:
    if not en_hyprland():
        return
    herramienta("ver_escritorio",
                "Estado de Hyprland: ventanas abiertas, ventana activa, escritorios y monitores.")(ver_escritorio)
    herramienta("controlar_ventana",
                "Actúa sobre la ventana activa o cambia de escritorio virtual en Hyprland.",
                {"accion": {"type": "string", "enum": list(ACCIONES)},
                 "escritorio": {"type": "integer", "description": "Solo para ir_a_escritorio / mover_a_escritorio."}},
                ["accion"])(controlar_ventana)
    herramienta("ajustar_hyprland",
                "Cambia EN VIVO y de forma temporal una opción visual o de comportamiento de Hyprland "
                "(bordes, espacios, redondeo, desenfoque, animaciones). Ideal para probar diseños.",
                {"opcion": {"type": "string", "description": "seccion:opcion, p. ej. general:gaps_out, decoration:rounding"},
                 "valor": {"type": "string", "description": "Valor nuevo, p. ej. 12, true, rgba(89b4faee)"}},
                ["opcion", "valor"])(ajustar_hyprland)
    herramienta("recargar_hyprland",
                "Recarga la configuración de Hyprland desde su archivo; descarta los ajustes temporales.")(recargar_hyprland)


def archivo_config() -> Path:
    return HOME / ".config/hypr" / ("hyprland.lua" if modo() == "lua" else "hyprland.conf")
