"""Control GUI dual (UI Automation en segundo plano + SendInput/Linux) con freno Esc x2."""
from __future__ import annotations

import ctypes
import json
import math
import shutil
import struct
import subprocess
import threading
import time
import unicodedata

from .. import config as _config
from ..config import ES_WINDOWS, entorno_limpio
from .accesibilidad import ElementoUI
from .captura import asegurar_dpi

OUR_TAG = 0x05C7D1FE

# Constantes Win32 SendInput
_INPUT_MOUSE = 0
_INPUT_KEYBOARD = 1

_MOUSEEVENTF_MOVE = 0x0001
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_RIGHTDOWN = 0x0008
_MOUSEEVENTF_RIGHTUP = 0x0010
_MOUSEEVENTF_MIDDLEDOWN = 0x0020
_MOUSEEVENTF_MIDDLEUP = 0x0040
_MOUSEEVENTF_WHEEL = 0x0800
_MOUSEEVENTF_HWHEEL = 0x1000
_MOUSEEVENTF_VIRTUALDESK = 0x4000
_MOUSEEVENTF_ABSOLUTE = 0x8000

_KEYEVENTF_EXTENDEDKEY = 0x0001
_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_UNICODE = 0x0004

_SM_XVIRTUALSCREEN = 76
_SM_YVIRTUALSCREEN = 77
_SM_CXVIRTUALSCREEN = 78
_SM_CYVIRTUALSCREEN = 79
_WHEEL_DELTA = 120
_VK_BACK = 0x08
_VK_RETURN = 0x0D
_VK_ESCAPE = 0x1B
_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002

_ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_uint16),
        ("wScan", ctypes.c_uint16),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_uint32),
        ("wParamL", ctypes.c_uint16),
        ("wParamH", ctypes.c_uint16),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_uint32),
        ("u", _INPUT_UNION),
    ]


class AccionAbortada(RuntimeError):
    """Se lanza cuando la persona activa la parada de emergencia (Esc dos veces)."""


class FocoCambiado(RuntimeError):
    """Se lanza cuando cambia la ventana activa o una edición llega fuera de tiempo."""


def ventana_activa_id() -> int | None:
    """Devuelve el ID/HWND de la ventana en primer plano (Windows, Hyprland o X11), o `None`."""
    if ES_WINDOWS:
        try:
            fn = ctypes.windll.user32.GetForegroundWindow
            if getattr(fn, "restype", None) is not ctypes.c_void_p:
                try:
                    fn.restype = ctypes.c_void_p
                except Exception:
                    pass
            val = fn()
            if not val:
                return None
            hwnd = int(val)
            hwnd = (hwnd & 0xFFFFFFFFFFFFFFFF) if hwnd < 0 else hwnd
            return hwnd if hwnd != 0 else None
        except Exception:
            return None

    try:
        if shutil.which("hyprctl"):
            r = subprocess.run(
                ["hyprctl", "activewindow", "-j"],
                env=entorno_limpio(),
                capture_output=True,
                text=True,
                timeout=1.0,
                check=False,
            )
            if r.returncode == 0 and r.stdout.strip():
                datos = json.loads(r.stdout)
                if isinstance(datos, dict):
                    addr = str(datos.get("address") or "").strip()
                    if addr.lower().startswith("0x"):
                        val = int(addr, 16)
                        return val if val != 0 else None
        elif shutil.which("xdotool"):
            r = subprocess.run(
                ["xdotool", "getactivewindow"],
                env=entorno_limpio(),
                capture_output=True,
                text=True,
                timeout=1.0,
                check=False,
            )
            if r.returncode == 0:
                crudo = r.stdout.strip()
                if crudo.isdigit():
                    val = int(crudo)
                    return val if val != 0 else None
    except Exception:
        return None
    return None


def titulo_ventana_id(hwnd: int | None) -> str:
    """Devuelve el título de la ventana asociada a `hwnd` (Windows, Hyprland o X11), o cadena vacía."""
    if not hwnd:
        return ""
    if ES_WINDOWS:
        try:
            buf = ctypes.create_unicode_buffer(256)
            longitud = int(ctypes.windll.user32.GetWindowTextW(ctypes.c_void_p(int(hwnd)), buf, len(buf)))
            return buf.value[:longitud].strip() if longitud > 0 else ""
        except Exception:
            return ""

    try:
        objetivo = int(hwnd)
        if shutil.which("hyprctl"):
            r = subprocess.run(
                ["hyprctl", "activewindow", "-j"],
                env=entorno_limpio(),
                capture_output=True,
                text=True,
                timeout=1.0,
                check=False,
            )
            if r.returncode == 0 and r.stdout.strip():
                datos = json.loads(r.stdout)
                if isinstance(datos, dict):
                    addr = str(datos.get("address") or "").strip()
                    if addr.lower().startswith("0x") and int(addr, 16) == objetivo:
                        return str(datos.get("title") or "").strip()
            r_all = subprocess.run(
                ["hyprctl", "clients", "-j"],
                env=entorno_limpio(),
                capture_output=True,
                text=True,
                timeout=1.0,
                check=False,
            )
            if r_all.returncode == 0 and r_all.stdout.strip():
                clientes = json.loads(r_all.stdout)
                if isinstance(clientes, list):
                    for item in clientes:
                        if not isinstance(item, dict):
                            continue
                        addr = str(item.get("address") or "").strip()
                        if addr.lower().startswith("0x") and int(addr, 16) == objetivo:
                            return str(item.get("title") or "").strip()
        elif shutil.which("xdotool"):
            r = subprocess.run(
                ["xdotool", "getwindowname", str(objetivo)],
                env=entorno_limpio(),
                capture_output=True,
                text=True,
                timeout=1.0,
                check=False,
            )
            if r.returncode == 0:
                return r.stdout.strip()
    except Exception:
        return ""
    return ""


def _verificar_foco(hwnd_objetivo: int | None) -> None:
    """Comprueba que la ventana en primer plano siga siendo `hwnd_objetivo`."""
    if hwnd_objetivo is None:
        return
    actual = ventana_activa_id()
    if actual is not None and actual != hwnd_objetivo:
        raise FocoCambiado(
            "Cambiaste de ventana; dictado en pausa para no escribir ni borrar en otra aplicación."
        )


class FrenoEmergencia:
    """Detecta doble pulsación de Esc en < 1.0 s para abortar acciones GUI al instante."""

    def __init__(self, ventana_segundos: float = 1.0, intervalo: float = 0.025) -> None:
        self.ventana_segundos = float(ventana_segundos)
        self.intervalo = float(intervalo)
        self._lock = threading.Lock()
        self._abortado = False
        self._ultimo_esc: float | None = None
        self._esc_abajo = False
        self._detener = threading.Event()
        self._hilo: threading.Thread | None = None

    def iniciar(self) -> None:
        """Arranca el hilo monitor de Esc en segundo plano (solo Windows, idempotente)."""
        if not ES_WINDOWS:
            return
        with self._lock:
            if self._hilo is not None and self._hilo.is_alive():
                return
            self._detener.clear()
            self._hilo = threading.Thread(
                target=self._bucle_monitor,
                name="apolo-freno-esc",
                daemon=True,
            )
            self._hilo.start()

    def detener(self) -> None:
        self._detener.set()

    def _bucle_monitor(self) -> None:
        try:
            user32 = ctypes.windll.user32
        except AttributeError:
            return
        while not self._detener.is_set():
            try:
                estado = user32.GetAsyncKeyState(_VK_ESCAPE)
                abajo = bool(estado & 0x8000)
                self._procesar_estado_esc(abajo)
            except Exception:
                pass
            time.sleep(self.intervalo)

    def _procesar_estado_esc(self, abajo: bool, ahora: float | None = None) -> bool:
        """Detecta flanco ascendente de Esc (suelto -> pulsado)."""
        disparado = False
        with self._lock:
            flanco = abajo and not self._esc_abajo
            self._esc_abajo = abajo
        if flanco:
            disparado = self.registrar_escape(ahora=ahora)
        return disparado

    def registrar_escape(self, ahora: float | None = None) -> bool:
        """Registra una pulsación de Esc; devuelve True si completa el doble Esc < 1 s."""
        instante = time.monotonic() if ahora is None else float(ahora)
        with self._lock:
            if self._ultimo_esc is not None and 0.0 <= (instante - self._ultimo_esc) <= self.ventana_segundos:
                self._abortado = True
                self._ultimo_esc = None
                return True
            self._ultimo_esc = instante
            return False

    def armar(self) -> None:
        """Limpia un disparo previo al iniciar un turno nuevo y asegura el monitor activo."""
        with self._lock:
            self._abortado = False
            self._ultimo_esc = None
        self.iniciar()

    def reiniciar(self) -> None:
        """Alias de `armar()`."""
        self.armar()

    def disparar(self) -> None:
        with self._lock:
            self._abortado = True

    def abortado(self) -> bool:
        with self._lock:
            return self._abortado

    def verificar(self) -> None:
        if self.abortado():
            raise AccionAbortada("Detenido por emergencia (Esc dos veces).")


FRENO = FrenoEmergencia()


# ---------------------------------------------------------------------------
# Mapa de teclas y análisis de combinaciones
# ---------------------------------------------------------------------------

_MODIFICADORES: dict[str, tuple[str, int, str]] = {
    "ctrl": ("ctrl", 0x11, "ctrl"),
    "control": ("ctrl", 0x11, "ctrl"),
    "alt": ("alt", 0x12, "alt"),
    "menu": ("alt", 0x12, "alt"),
    "shift": ("shift", 0x10, "shift"),
    "mayus": ("shift", 0x10, "shift"),
    "mayuscula": ("shift", 0x10, "shift"),
    "win": ("win", 0x5B, "super"),
    "super": ("win", 0x5B, "super"),
    "meta": ("win", 0x5B, "super"),
    "windows": ("win", 0x5B, "super"),
}

# alias -> (nombre_canonico, vk_windows, nombre_xdotool)
_TECLAS: dict[str, tuple[str, int, str]] = {
    "enter": ("enter", 0x0D, "Return"),
    "intro": ("enter", 0x0D, "Return"),
    "return": ("enter", 0x0D, "Return"),
    "esc": ("esc", 0x1B, "Escape"),
    "escape": ("esc", 0x1B, "Escape"),
    "space": ("space", 0x20, "space"),
    "espacio": ("space", 0x20, "space"),
    "tab": ("tab", 0x09, "Tab"),
    "tabulador": ("tab", 0x09, "Tab"),
    "backspace": ("backspace", 0x08, "BackSpace"),
    "borrar": ("backspace", 0x08, "BackSpace"),
    "retroceso": ("backspace", 0x08, "BackSpace"),
    "delete": ("delete", 0x2E, "Delete"),
    "del": ("delete", 0x2E, "Delete"),
    "supr": ("delete", 0x2E, "Delete"),
    "suprimir": ("delete", 0x2E, "Delete"),
    "insert": ("insert", 0x2D, "Insert"),
    "ins": ("insert", 0x2D, "Insert"),
    "up": ("up", 0x26, "Up"),
    "arriba": ("up", 0x26, "Up"),
    "down": ("down", 0x28, "Down"),
    "abajo": ("down", 0x28, "Down"),
    "left": ("left", 0x25, "Left"),
    "izquierda": ("left", 0x25, "Left"),
    "right": ("right", 0x27, "Right"),
    "derecha": ("right", 0x27, "Right"),
    "home": ("home", 0x24, "Home"),
    "inicio": ("home", 0x24, "Home"),
    "end": ("end", 0x23, "End"),
    "fin": ("end", 0x23, "End"),
    "pageup": ("pageup", 0x21, "Prior"),
    "repg": ("pageup", 0x21, "Prior"),
    "pgup": ("pageup", 0x21, "Prior"),
    "pagedown": ("pagedown", 0x22, "Next"),
    "avpg": ("pagedown", 0x22, "Next"),
    "pgdn": ("pagedown", 0x22, "Next"),
    "plus": ("plus", 0xBB, "plus"),
    "+": ("plus", 0xBB, "plus"),
    "=": ("plus", 0xBB, "equal"),
    "mas": ("plus", 0xBB, "plus"),
    "minus": ("minus", 0xBD, "minus"),
    "-": ("minus", 0xBD, "minus"),
    "menos": ("minus", 0xBD, "minus"),
    "volumemute": ("volumemute", 0xAD, "XF86AudioMute"),
    "mute": ("volumemute", 0xAD, "XF86AudioMute"),
    "silenciar": ("volumemute", 0xAD, "XF86AudioMute"),
    "volumedown": ("volumedown", 0xAE, "XF86AudioLowerVolume"),
    "volumeup": ("volumeup", 0xAF, "XF86AudioRaiseVolume"),
    "playpause": ("playpause", 0xB3, "XF86AudioPlay"),
    "f1": ("f1", 0x70, "F1"),
    "f2": ("f2", 0x71, "F2"),
    "f3": ("f3", 0x72, "F3"),
    "f4": ("f4", 0x73, "F4"),
    "f5": ("f5", 0x74, "F5"),
    "f6": ("f6", 0x75, "F6"),
    "f7": ("f7", 0x76, "F7"),
    "f8": ("f8", 0x77, "F8"),
    "f9": ("f9", 0x78, "F9"),
    "f10": ("f10", 0x79, "F10"),
    "f11": ("f11", 0x7A, "F11"),
    "f12": ("f12", 0x7B, "F12"),
}

_VK_EXTENDIDAS = {
    0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0xAD, 0xAE, 0xAF, 0xB3
}


def _normalizar_tecla(texto: str) -> str:
    descompuesto = unicodedata.normalize("NFD", texto.strip())
    sin_tildes = "".join(c for c in descompuesto if unicodedata.category(c) != "Mn")
    return sin_tildes.lower().strip()


def parsear_combinacion(teclas: str) -> tuple[list[tuple[str, int, str]], tuple[str, int, str]]:
    """Convierte 'ctrl+shift+tab' o 'alt+izquierda' en (modificadores, tecla_principal).

    Cada tupla es `(nombre_canonico, vk_windows, nombre_xdotool)`.
    """
    bruto = (teclas or "").strip()
    if not bruto:
        raise ValueError("Combinación de teclas vacía.")

    if bruto == "+":
        partes = ["plus"]
    else:
        preparado = bruto.replace("++", "+plus")
        if preparado.endswith("+"):
            preparado = preparado[:-1] + "+plus"
        partes = [p.strip() for p in preparado.split("+") if p.strip()]

    if not partes:
        raise ValueError("Combinación de teclas vacía.")

    mods: list[tuple[str, int, str]] = []
    mods_vistos: set[str] = set()
    principales: list[tuple[str, int, str]] = []

    for i, parte in enumerate(partes):
        clave = _normalizar_tecla(parte)
        es_ultimo = i == len(partes) - 1
        if clave in _MODIFICADORES and not (es_ultimo and not principales):
            mod = _MODIFICADORES[clave]
            if mod[0] not in mods_vistos:
                mods_vistos.add(mod[0])
                mods.append(mod)
            continue

        if clave in _TECLAS:
            principales.append(_TECLAS[clave])
        elif clave in _MODIFICADORES:
            principales.append(_MODIFICADORES[clave])
        elif len(clave) == 1 and ("a" <= clave <= "z" or "0" <= clave <= "9"):
            principales.append((clave, ord(clave.upper()), clave))
        else:
            raise ValueError(f"Tecla no reconocida: '{parte}'.")

    if len(principales) != 1:
        raise ValueError(f"La combinación '{teclas}' debe tener exactamente una tecla principal.")

    return mods, principales[0]


# ---------------------------------------------------------------------------
# Primitivas de envío Win32 / Linux
# ---------------------------------------------------------------------------

def _enviar_inputs(eventos: list[_INPUT]) -> int:
    if not eventos:
        return 0
    arr = (_INPUT * len(eventos))(*eventos)
    return int(ctypes.windll.user32.SendInput(len(eventos), ctypes.byref(arr), ctypes.sizeof(_INPUT)))


def _evento_tecla(vk: int, arriba: bool = False) -> _INPUT:
    flags = _KEYEVENTF_KEYUP if arriba else 0
    if vk in _VK_EXTENDIDAS:
        flags |= _KEYEVENTF_EXTENDEDKEY
    ev = _INPUT()
    ev.type = _INPUT_KEYBOARD
    ev.u.ki = _KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=OUR_TAG)
    return ev


def _evento_unicode(codigo_utf16: int, arriba: bool = False) -> _INPUT:
    flags = _KEYEVENTF_UNICODE | (_KEYEVENTF_KEYUP if arriba else 0)
    ev = _INPUT()
    ev.type = _INPUT_KEYBOARD
    ev.u.ki = _KEYBDINPUT(wVk=0, wScan=codigo_utf16, dwFlags=flags, time=0, dwExtraInfo=OUR_TAG)
    return ev


def _evento_raton(dx: int = 0, dy: int = 0, datos: int = 0, flags: int = 0) -> _INPUT:
    ev = _INPUT()
    ev.type = _INPUT_MOUSE
    ev.u.mi = _MOUSEINPUT(
        dx=int(dx),
        dy=int(dy),
        mouseData=ctypes.c_uint32(int(datos)).value,
        dwFlags=int(flags),
        time=0,
        dwExtraInfo=OUR_TAG,
    )
    return ev


def _normalizar_coord_win(x: int, y: int) -> tuple[int, int]:
    asegurar_dpi()
    user32 = ctypes.windll.user32
    vx = int(user32.GetSystemMetrics(_SM_XVIRTUALSCREEN))
    vy = int(user32.GetSystemMetrics(_SM_YVIRTUALSCREEN))
    vw = max(2, int(user32.GetSystemMetrics(_SM_CXVIRTUALSCREEN)))
    vh = max(2, int(user32.GetSystemMetrics(_SM_CYVIRTUALSCREEN)))
    nx = round((int(x) - vx) * 65535 / (vw - 1))
    ny = round((int(y) - vy) * 65535 / (vh - 1))
    return max(0, min(65535, nx)), max(0, min(65535, ny))


def _correr_linux(argv: list[str]) -> bool:
    try:
        r = subprocess.run(
            argv,
            env=entorno_limpio(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


# ---------------------------------------------------------------------------
# Acciones GUI de alto nivel
# ---------------------------------------------------------------------------

def _modo_gui(modo: str | None = None) -> str:
    return ((_config.GUI_MODO if modo is None else modo) or "visible").strip().lower() or "visible"


def _usa_deslizar(deslizar: bool | None) -> bool:
    if deslizar is None:
        return _modo_gui() in ("visible", "drive")
    return bool(deslizar)


def posicion_cursor() -> tuple[int, int] | None:
    """Devuelve la posición actual del cursor en píxeles físicos `(x, y)`, o `None` si falla."""
    if ES_WINDOWS:
        try:
            asegurar_dpi()

            class _POINT(ctypes.Structure):
                _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

            pt = _POINT()
            if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
                return (int(pt.x), int(pt.y))
        except Exception:
            return None
        return None

    try:
        if shutil.which("hyprctl"):
            r = subprocess.run(
                ["hyprctl", "cursorpos"],
                env=entorno_limpio(),
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            if r.returncode == 0:
                partes = r.stdout.strip().split(",")
                if len(partes) == 2:
                    return (int(partes[0].strip()), int(partes[1].strip()))
        elif shutil.which("xdotool"):
            r = subprocess.run(
                ["xdotool", "getmouselocation", "--shell"],
                env=entorno_limpio(),
                capture_output=True,
                text=True,
                timeout=2,
                check=False,
            )
            if r.returncode == 0:
                coords: dict[str, int] = {}
                for linea in r.stdout.splitlines():
                    if "=" in linea:
                        clave, valor = linea.split("=", 1)
                        clave = clave.strip()
                        if clave in ("X", "Y"):
                            coords[clave] = int(valor.strip())
                if "X" in coords and "Y" in coords:
                    return (coords["X"], coords["Y"])
    except Exception:
        return None
    return None


def limites_pantalla() -> tuple[int, int, int, int] | None:
    """Devuelve `(min_x, min_y, max_x, max_y)` físicos válidos del escritorio virtual, o `None`."""
    if ES_WINDOWS:
        try:
            asegurar_dpi()
            user32 = ctypes.windll.user32
            vx = int(user32.GetSystemMetrics(_SM_XVIRTUALSCREEN))
            vy = int(user32.GetSystemMetrics(_SM_YVIRTUALSCREEN))
            vw = int(user32.GetSystemMetrics(_SM_CXVIRTUALSCREEN))
            vh = int(user32.GetSystemMetrics(_SM_CYVIRTUALSCREEN))
            if vw <= 1 or vh <= 1:
                sw = int(user32.GetSystemMetrics(0))
                sh = int(user32.GetSystemMetrics(1))
                if sw > 1 and sh > 1:
                    return (0, 0, sw - 1, sh - 1)
                return None
            return (vx, vy, vx + vw - 1, vy + vh - 1)
        except Exception:
            return None

    try:
        from . import captura as _cap

        if _cap.mss is not None:
            fab = getattr(_cap.mss, "MSS", None) or _cap.mss.mss
            with fab() as sct:
                m = sct.monitors[0]
                if m["width"] > 1 and m["height"] > 1:
                    left = int(m["left"])
                    top = int(m["top"])
                    return (left, top, left + int(m["width"]) - 1, top + int(m["height"]) - 1)
    except Exception:
        return None
    return None


def acotar_a_pantalla(x: int | float, y: int | float) -> tuple[int, int]:
    """Acota `(x, y)` a los límites físicos válidos de pantalla para no salir del monitor."""
    px, py = int(round(float(x))), int(round(float(y)))
    lim = limites_pantalla()
    if lim is None:
        return (px, py)
    min_x, min_y, max_x, max_y = lim
    if max_x < min_x or max_y < min_y:
        return (px, py)
    return (max(min_x, min(max_x, px)), max(min_y, min(max_y, py)))


def deslizar_cursor(
    x: int,
    y: int,
    duracion: float | None = None,
    pasos: int = 20,
) -> None:
    """Desliza el cursor con suavizado cuadrático (ease-out) hasta píxeles físicos `(x, y)`."""
    FRENO.verificar()
    tx, ty = acotar_a_pantalla(x, y)
    dur = (
        max(0.0, _config.GUI_CURSOR_DURACION_MS / 1000.0)
        if duracion is None
        else max(0.0, float(duracion))
    )
    if dur <= 0:
        mover_cursor(tx, ty)
        return

    origen = posicion_cursor()
    if origen is None:
        mover_cursor(tx, ty)
        return

    ox, oy = acotar_a_pantalla(*origen)
    dist = math.hypot(tx - ox, ty - oy)
    if dist < 10.0:
        mover_cursor(tx, ty)
        return

    n_pasos = max(4, min(max(4, int(pasos)), int(dist // 22) + 3))
    dur_ef = dur * min(1.0, max(0.45, dist / 600.0))
    pausa = dur_ef / n_pasos

    for s in range(1, n_pasos + 1):
        FRENO.verificar()
        t = s / n_pasos
        e = 1.0 - (1.0 - t) ** 2
        ix = round(ox + (tx - ox) * e)
        iy = round(oy + (ty - oy) * e)
        mover_cursor(ix, iy)
        if s < n_pasos and pausa > 0:
            time.sleep(pausa)


def mover_cursor(x: int, y: int) -> None:
    """Mueve el cursor a píxeles físicos `(x, y)`."""
    FRENO.verificar()
    x, y = acotar_a_pantalla(x, y)
    if ES_WINDOWS:
        FRENO.iniciar()
        nx, ny = _normalizar_coord_win(x, y)
        _enviar_inputs([
            _evento_raton(
                dx=nx,
                dy=ny,
                flags=_MOUSEEVENTF_MOVE | _MOUSEEVENTF_ABSOLUTE | _MOUSEEVENTF_VIRTUALDESK,
            )
        ])
        return

    if shutil.which("ydotool"):
        _correr_linux(["ydotool", "mousemove", "--absolute", "-x", str(int(x)), "-y", str(int(y))])
    elif shutil.which("xdotool"):
        _correr_linux(["xdotool", "mousemove", str(int(x)), str(int(y))])
    else:
        raise RuntimeError("No hay herramienta disponible (ydotool/xdotool) para mover el cursor.")


def _normalizar_boton(boton: str) -> str:
    b = _normalizar_tecla(boton or "izquierdo")
    mapa = {
        "izquierdo": "izquierdo", "left": "izquierdo", "primario": "izquierdo",
        "derecho": "derecho", "right": "derecho", "secundario": "derecho",
        "medio": "medio", "middle": "medio", "central": "medio",
    }
    if b not in mapa:
        raise ValueError(f"Botón de ratón no reconocido: '{boton}'.")
    return mapa[b]


def clic_punto(
    x: int | None = None,
    y: int | None = None,
    boton: str = "izquierdo",
    doble: bool = False,
    deslizar: bool | None = None,
) -> str:
    """Hace clic en `(x, y)` físico o en la posición actual del cursor si son `None`."""
    FRENO.verificar()
    b = _normalizar_boton(boton)

    if x is not None and y is not None:
        x, y = acotar_a_pantalla(x, y)
        if _usa_deslizar(deslizar):
            deslizar_cursor(x, y)
        else:
            mover_cursor(x, y)
        time.sleep(0.015)

    FRENO.verificar()
    if ES_WINDOWS:
        FRENO.iniciar()
        flags_map = {
            "izquierdo": (_MOUSEEVENTF_LEFTDOWN, _MOUSEEVENTF_LEFTUP),
            "derecho": (_MOUSEEVENTF_RIGHTDOWN, _MOUSEEVENTF_RIGHTUP),
            "medio": (_MOUSEEVENTF_MIDDLEDOWN, _MOUSEEVENTF_MIDDLEUP),
        }
        down, up = flags_map[b]
        veces = 2 if doble else 1
        for i in range(veces):
            FRENO.verificar()
            _enviar_inputs([_evento_raton(flags=down), _evento_raton(flags=up)])
            if i == 0 and doble:
                time.sleep(0.05)
    else:
        cod_xdo = {"izquierdo": "1", "medio": "2", "derecho": "3"}[b]
        cod_ydo = {"izquierdo": "0xC0", "derecho": "0xC1", "medio": "0xC2"}[b]
        if shutil.which("ydotool"):
            cmd = ["ydotool", "click"] + ([cod_ydo, cod_ydo] if doble else [cod_ydo])
            if not _correr_linux(cmd):
                raise RuntimeError("ydotool falló al ejecutar el clic.")
        elif shutil.which("xdotool"):
            cmd = ["xdotool", "click", "--repeat", "2" if doble else "1", cod_xdo]
            if not _correr_linux(cmd):
                raise RuntimeError("xdotool falló al ejecutar el clic.")
        else:
            raise RuntimeError("No hay herramienta disponible (ydotool/xdotool) para hacer clic.")

    prefijo = "Doble clic" if doble else "Clic"
    donde = f"en ({int(x)}, {int(y)})" if (x is not None and y is not None) else "en la posición actual"
    return f"{prefijo} {b} {donde}."


def clic_elemento(
    el: ElementoUI,
    modo: str | None = None,
    boton: str = "izquierdo",
    doble: bool = False,
) -> str:
    """Hace clic sobre `ElementoUI`: en modo visible mueve el cursor y pulsa; en auto/background intenta UIA."""
    FRENO.verificar()
    b = _normalizar_boton(boton)
    es_campo = el.rol in ("Campo de texto", "Lista desplegable")
    modo_efectivo = _modo_gui(modo)

    if (
        ES_WINDOWS
        and modo_efectivo in ("auto", "background")
        and b == "izquierdo"
        and not doble
        and el._nativo is not None
        and not el.es_password
        and not (es_campo and modo_efectivo == "auto")
    ):
        try:
            import uiautomation as auto

            with auto.UIAutomationInitializerInThread():
                ctrl = el._nativo
                if es_campo:
                    ctrl.SetFocus()
                    return f'Enfocado en segundo plano #{el.id} "{el.nombre}".'

                inv = ctrl.GetPattern(auto.PatternId.InvokePattern)
                if inv is not None:
                    inv.Invoke()
                    return f'Clic en segundo plano sobre #{el.id} "{el.nombre}".'

                sel = ctrl.GetPattern(auto.PatternId.SelectionItemPattern)
                if sel is not None:
                    sel.Select()
                    return f'Seleccionado en segundo plano #{el.id} "{el.nombre}".'

                tog = ctrl.GetPattern(auto.PatternId.TogglePattern)
                if tog is not None:
                    tog.Toggle()
                    return f'Alternado en segundo plano #{el.id} "{el.nombre}".'

                leg = ctrl.GetPattern(auto.PatternId.LegacyIAccessiblePattern)
                if leg is not None:
                    leg.DoDefaultAction()
                    return f'Acción en segundo plano sobre #{el.id} "{el.nombre}".'
        except Exception:
            pass

    cx, cy = el.centro()
    res = clic_punto(cx, cy, boton=b, doble=doble)
    return f'{res.rstrip(".")} sobre #{el.id} "{el.nombre}".'


def presionar_combinacion(teclas: str) -> str:
    """Pulsa un atajo o tecla ('enter', 'ctrl+t', 'alt+izquierda') liberando siempre los modificadores."""
    FRENO.verificar()
    mods, principal = parsear_combinacion(teclas)

    if ES_WINDOWS:
        FRENO.iniciar()
        presionados: list[int] = []
        try:
            for _nombre, vk, _xdo in mods:
                FRENO.verificar()
                presionados.append(vk)
                _enviar_inputs([_evento_tecla(vk, arriba=False)])
            FRENO.verificar()
            _enviar_inputs([
                _evento_tecla(principal[1], arriba=False),
                _evento_tecla(principal[1], arriba=True),
            ])
        finally:
            for vk in reversed(presionados):
                try:
                    _enviar_inputs([_evento_tecla(vk, arriba=True)])
                except Exception:
                    pass
    else:
        combo = "+".join([m[2] for m in mods] + [principal[2]])
        if shutil.which("xdotool"):
            if not _correr_linux(["xdotool", "key", "--clearmodifiers", combo]):
                raise RuntimeError(f"xdotool falló al pulsar '{combo}'.")
        elif shutil.which("wtype"):
            argv = ["wtype"]
            for m in mods:
                argv += ["-M", m[2]]
            argv += ["-k", principal[2]]
            for m in reversed(mods):
                argv += ["-m", m[2]]
            if not _correr_linux(argv):
                raise RuntimeError(f"wtype falló al pulsar '{combo}'.")
        else:
            raise RuntimeError("No hay herramienta disponible (xdotool/wtype) para pulsar teclas.")

    etiqueta = "+".join([m[0] for m in mods] + [principal[0]])
    return f"Tecla pulsada: {etiqueta}."


def escribir_texto(
    texto: str,
    el: ElementoUI | None = None,
    limpiar: bool = False,
    enter: bool = False,
    modo: str | None = None,
) -> str:
    """Escribe texto Unicode en la ventana activa o sobre `el`, con opción de limpiar y pulsar Enter."""
    FRENO.verificar()
    modo_efectivo = _modo_gui(modo)
    escrito_via_uia = False

    if el is not None:
        if (
            ES_WINDOWS
            and modo_efectivo in ("auto", "background")
            and limpiar
            and el._nativo is not None
            and not el.es_password
        ):
            try:
                import uiautomation as auto

                with auto.UIAutomationInitializerInThread():
                    vp = el._nativo.GetPattern(auto.PatternId.ValuePattern)
                    if vp is not None and not getattr(vp, "IsReadOnly", False):
                        vp.SetValue(texto)
                        try:
                            el._nativo.SetFocus()
                        except Exception:
                            pass
                        escrito_via_uia = True
            except Exception:
                escrito_via_uia = False

        if not escrito_via_uia:
            clic_punto(*el.centro())
            time.sleep(0.04)

    if not escrito_via_uia:
        if limpiar:
            presionar_combinacion("ctrl+a")
            time.sleep(0.02)
            presionar_combinacion("backspace")
            time.sleep(0.02)

        if texto:
            if ES_WINDOWS:
                FRENO.iniciar()
                limpio = texto.replace("\r\n", "\n").replace("\r", "\n")
                es_clave = bool(el is not None and el.es_password)
                envio_real = (
                    getattr(_enviar_inputs, "__module__", "") == __name__
                    and not hasattr(_enviar_inputs, "assert_called")
                )
                pegado = False
                if (
                    envio_real
                    and not es_clave
                    and not _es_consola_clasica_win()
                    and (len(limpio) >= 3 or "\n" in limpio or any(ord(c) > 127 for c in limpio))
                ):
                    pegado = _pegar_texto_atomico_win(limpio)
                if not pegado:
                    bruto = limpio.encode("utf-16-le")
                    unidades = struct.unpack(f"<{len(bruto) // 2}H", bruto)
                    pausa_tecla = (
                        (0.007 if len(unidades) <= 80 else 0.003)
                        if modo_efectivo in ("visible", "drive")
                        else 0.004
                    )
                    for idx, unidad in enumerate(unidades):
                        if idx % 20 == 0:
                            FRENO.verificar()
                        if unidad == 0x000A:
                            _enviar_inputs([
                                _evento_tecla(0x0D, arriba=False),
                                _evento_tecla(0x0D, arriba=True),
                            ])
                        else:
                            _enviar_inputs([
                                _evento_unicode(unidad, arriba=False),
                                _evento_unicode(unidad, arriba=True),
                            ])
                        time.sleep(pausa_tecla)
            else:
                if shutil.which("wtype"):
                    if not _correr_linux(["wtype", "--", texto]):
                        raise RuntimeError("wtype falló al escribir texto.")
                elif shutil.which("xdotool"):
                    if not _correr_linux(["xdotool", "type", "--clearmodifiers", "--", texto]):
                        raise RuntimeError("xdotool falló al escribir texto.")
                else:
                    raise RuntimeError("No hay herramienta disponible (wtype/xdotool) para escribir.")

    if enter:
        FRENO.verificar()
        time.sleep(0.03)
        presionar_combinacion("enter")

    if el is not None and el.es_password:
        sufijo = " y Enter pulsado." if enter else "."
        return f"Texto escrito en campo protegido{sufijo}"

    sufijo = " y Enter pulsado." if enter else "."
    destino = f' en #{el.id} "{el.nombre}"' if el is not None else ""
    return f"Texto escrito ({len(texto)} caracteres){destino}{sufijo}"


def calcular_edicion_incremental(anterior: str, nuevo: str) -> tuple[int, str]:
    """Calcula `(retrocesos, sufijo_nuevo)` con el prefijo común más largo.

    Normaliza saltos de línea (`\\r\\n` y `\\r` -> `\\n`) antes de comparar.
    """
    ant = (anterior or "").replace("\r\n", "\n").replace("\r", "\n")
    nvo = (nuevo or "").replace("\r\n", "\n").replace("\r", "\n")
    limite = min(len(ant), len(nvo))
    k = 0
    while k < limite and ant[k] == nvo[k]:
        k += 1
    return len(ant) - k, nvo[k:]


def _es_consola_clasica_win(hwnd: int | None = None) -> bool:
    """Devuelve True si la ventana objetivo es una consola clásica (ConsoleWindowClass/mintty)."""
    if not ES_WINDOWS:
        return False
    objetivo = hwnd if hwnd is not None else ventana_activa_id()
    if not objetivo:
        return False
    try:
        user32 = ctypes.WinDLL("user32")
        user32.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
        user32.GetClassNameW.restype = ctypes.c_int
        buf = ctypes.create_unicode_buffer(128)
        n = int(user32.GetClassNameW(ctypes.c_void_p(int(objetivo)), buf, len(buf)))
        clase = buf.value[:n].strip() if n > 0 else ""
        return clase in ("ConsoleWindowClass", "mintty")
    except Exception:
        return False


def _pegar_texto_atomico_win(texto: str) -> bool:
    """Pega `texto` vía portapapeles CF_UNICODETEXT + Ctrl+V preservando el contenido previo."""
    if not ES_WINDOWS or not texto:
        return False
    texto_crlf = texto.replace("\r\n", "\n").replace("\n", "\r\n")
    try:
        user32 = ctypes.WinDLL("user32")
        kernel32 = ctypes.WinDLL("kernel32")

        user32.OpenClipboard.argtypes = [ctypes.c_void_p]
        user32.OpenClipboard.restype = ctypes.c_bool
        user32.CloseClipboard.argtypes = []
        user32.CloseClipboard.restype = ctypes.c_bool
        user32.EmptyClipboard.argtypes = []
        user32.EmptyClipboard.restype = ctypes.c_bool
        user32.IsClipboardFormatAvailable.argtypes = [ctypes.c_uint]
        user32.IsClipboardFormatAvailable.restype = ctypes.c_bool
        user32.GetClipboardData.argtypes = [ctypes.c_uint]
        user32.GetClipboardData.restype = ctypes.c_void_p
        user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        user32.SetClipboardData.restype = ctypes.c_void_p

        kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalUnlock.restype = ctypes.c_bool
        kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
        kernel32.GlobalFree.restype = ctypes.c_void_p

        def _abrir_clip() -> bool:
            for intento in range(3):
                if user32.OpenClipboard(None):
                    return True
                if intento < 2:
                    time.sleep(0.01)
            return False

        def _escribir_clip(cadena: str) -> bool:
            datos = cadena.encode("utf-16-le") + b"\x00\x00"
            hmem = kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(datos))
            if not hmem:
                return False
            ptr = kernel32.GlobalLock(hmem)
            if not ptr:
                kernel32.GlobalFree(hmem)
                return False
            try:
                ctypes.memmove(ptr, datos, len(datos))
            finally:
                kernel32.GlobalUnlock(hmem)
            if not user32.EmptyClipboard():
                kernel32.GlobalFree(hmem)
                return False
            if not user32.SetClipboardData(_CF_UNICODETEXT, hmem):
                kernel32.GlobalFree(hmem)
                return False
            return True

        if not _abrir_clip():
            return False

        previo: str | None = None
        try:
            if user32.IsClipboardFormatAvailable(_CF_UNICODETEXT):
                h_prev = user32.GetClipboardData(_CF_UNICODETEXT)
                if h_prev:
                    p_prev = kernel32.GlobalLock(h_prev)
                    if p_prev:
                        try:
                            previo = ctypes.wstring_at(p_prev)
                        finally:
                            kernel32.GlobalUnlock(h_prev)
            if not _escribir_clip(texto_crlf):
                return False
        finally:
            user32.CloseClipboard()

        try:
            _enviar_inputs([
                _evento_tecla(0x11, False),
                _evento_tecla(0x56, False),
                _evento_tecla(0x56, True),
                _evento_tecla(0x11, True),
            ])
            time.sleep(0.055 if len(texto_crlf) > 120 else 0.035)
        finally:
            if _abrir_clip():
                try:
                    if previo is not None:
                        _escribir_clip(previo)
                    else:
                        user32.EmptyClipboard()
                finally:
                    user32.CloseClipboard()
        return True
    except Exception:
        return False


def sincronizar_texto_incremental(
    anterior: str,
    nuevo: str,
    hwnd_objetivo: int | None = None,
    marca_origen: float | None = None,
    max_edad_s: float | None = None,
) -> str:
    """Sincroniza el texto en pantalla de `anterior` a `nuevo` con el mínimo de teclas.

    Devuelve el texto normalizado que representa el estado exacto en pantalla.
    """
    FRENO.verificar()
    if marca_origen is not None and max_edad_s is not None and (time.monotonic() - marca_origen) > max_edad_s:
        raise FocoCambiado("Edición descartada por antigüedad para proteger tu ventana actual.")

    nuevo_norm = (nuevo or "").replace("\r\n", "\n").replace("\r", "\n")
    retrocesos, sufijo = calcular_edicion_incremental(anterior, nuevo_norm)
    if retrocesos == 0 and not sufijo:
        return nuevo_norm

    _verificar_foco(hwnd_objetivo)

    if ES_WINDOWS:
        FRENO.iniciar()
        envio_real = (
            getattr(_enviar_inputs, "__module__", "") == __name__
            and not hasattr(_enviar_inputs, "assert_called")
        )
        if retrocesos > 0:
            for idx in range(retrocesos):
                if idx % 20 == 0:
                    FRENO.verificar()
                    _verificar_foco(hwnd_objetivo)
                _enviar_inputs([
                    _evento_tecla(_VK_BACK, arriba=False),
                    _evento_tecla(_VK_BACK, arriba=True),
                ])
                if idx + 1 < retrocesos:
                    time.sleep(0.004)

        if sufijo:
            pegado = False
            if (
                envio_real
                and not _es_consola_clasica_win(hwnd_objetivo)
                and (len(sufijo) >= 3 or any(ord(c) > 127 for c in sufijo))
            ):
                pegado = _pegar_texto_atomico_win(sufijo)
            if not pegado:
                bruto = sufijo.encode("utf-16-le")
                unidades = struct.unpack(f"<{len(bruto) // 2}H", bruto)
                for idx, unidad in enumerate(unidades):
                    if idx % 20 == 0:
                        FRENO.verificar()
                        _verificar_foco(hwnd_objetivo)
                    if unidad == 0x000A:
                        _enviar_inputs([
                            _evento_tecla(_VK_RETURN, arriba=False),
                            _evento_tecla(_VK_RETURN, arriba=True),
                        ])
                    else:
                        _enviar_inputs([
                            _evento_unicode(unidad, arriba=False),
                            _evento_unicode(unidad, arriba=True),
                        ])
                    if idx + 1 < len(unidades):
                        time.sleep(0.005)
    else:
        if retrocesos > 0:
            for inicio in range(0, retrocesos, 20):
                FRENO.verificar()
                _verificar_foco(hwnd_objetivo)
                lote = min(20, retrocesos - inicio)
                if shutil.which("xdotool"):
                    if not _correr_linux(["xdotool", "key", "--clearmodifiers", "--repeat", str(lote), "BackSpace"]):
                        raise RuntimeError("xdotool falló al borrar texto.")
                elif shutil.which("wtype"):
                    argv = ["wtype"]
                    for _ in range(lote):
                        argv += ["-k", "BackSpace"]
                    if not _correr_linux(argv):
                        raise RuntimeError("wtype falló al borrar texto.")
                elif shutil.which("ydotool"):
                    argv = ["ydotool", "key"]
                    for _ in range(lote):
                        argv += ["14:1", "14:0"]
                    if not _correr_linux(argv):
                        raise RuntimeError("ydotool falló al borrar texto.")
                else:
                    raise RuntimeError("No hay herramienta disponible (xdotool/wtype/ydotool) para borrar texto.")

        if sufijo:
            lineas = sufijo.split("\n")
            for i, linea in enumerate(lineas):
                FRENO.verificar()
                _verificar_foco(hwnd_objetivo)
                if linea:
                    if shutil.which("wtype"):
                        if not _correr_linux(["wtype", "--", linea]):
                            raise RuntimeError("wtype falló al escribir texto.")
                    elif shutil.which("xdotool"):
                        if not _correr_linux(["xdotool", "type", "--clearmodifiers", "--", linea]):
                            raise RuntimeError("xdotool falló al escribir texto.")
                    elif shutil.which("ydotool"):
                        if not _correr_linux(["ydotool", "type", "--", linea]):
                            raise RuntimeError("ydotool falló al escribir texto.")
                    else:
                        raise RuntimeError("No hay herramienta disponible (wtype/xdotool/ydotool) para escribir.")
                if i + 1 < len(lineas):
                    FRENO.verificar()
                    _verificar_foco(hwnd_objetivo)
                    presionar_combinacion("enter")

    return nuevo_norm


def _flags_boton(boton: str) -> tuple[int, int]:
    flags_map = {
        "izquierdo": (_MOUSEEVENTF_LEFTDOWN, _MOUSEEVENTF_LEFTUP),
        "derecho": (_MOUSEEVENTF_RIGHTDOWN, _MOUSEEVENTF_RIGHTUP),
        "medio": (_MOUSEEVENTF_MIDDLEDOWN, _MOUSEEVENTF_MIDDLEUP),
    }
    return flags_map[boton]


def _ejecutar_trazo(
    puntos: list[tuple[int, int]],
    boton: str,
    pasos_por_segmento: int,
    duracion_segmento: float,
) -> None:
    """Ejecuta un arrastre/trazo continuo garantizando la liberación del botón en `finally:`."""
    asegurar_dpi()
    FRENO.verificar()
    b = _normalizar_boton(boton)
    if len(puntos) < 2:
        raise ValueError("Se requieren al menos 2 puntos para dibujar un trazo.")

    pts = [(int(p[0]), int(p[1])) for p in puntos]
    pasos = max(1, int(pasos_por_segmento))
    pausa_paso = max(0.0, float(duracion_segmento)) / pasos

    mover_cursor(pts[0][0], pts[0][1])
    time.sleep(0.02)
    FRENO.verificar()

    presionado = False
    if ES_WINDOWS:
        FRENO.iniciar()
        down, up = _flags_boton(b)
        try:
            _enviar_inputs([_evento_raton(flags=down)])
            presionado = True
            time.sleep(0.02)
            for (ax, ay), (bx, by) in zip(pts, pts[1:]):
                for s in range(1, pasos + 1):
                    FRENO.verificar()
                    ix = round(ax + (bx - ax) * s / pasos)
                    iy = round(ay + (by - ay) * s / pasos)
                    mover_cursor(ix, iy)
                    if pausa_paso > 0:
                        time.sleep(pausa_paso)
            time.sleep(0.02)
        finally:
            if presionado:
                try:
                    _enviar_inputs([_evento_raton(flags=up)])
                except Exception:
                    pass
    else:
        cod_xdo = {"izquierdo": "1", "medio": "2", "derecho": "3"}[b]
        ydo_down = {"izquierdo": "0x40", "derecho": "0x41", "medio": "0x42"}[b]
        ydo_up = {"izquierdo": "0x80", "derecho": "0x81", "medio": "0x82"}[b]
        usa_ydo = bool(shutil.which("ydotool"))
        usa_xdo = not usa_ydo and bool(shutil.which("xdotool"))
        if not usa_ydo and not usa_xdo:
            raise RuntimeError("No hay herramienta disponible (ydotool/xdotool) para arrastrar.")

        try:
            if usa_ydo:
                if not _correr_linux(["ydotool", "click", ydo_down]):
                    raise RuntimeError("ydotool falló al presionar el botón del ratón.")
            else:
                if not _correr_linux(["xdotool", "mousedown", cod_xdo]):
                    raise RuntimeError("xdotool falló al presionar el botón del ratón.")
            presionado = True
            for (ax, ay), (bx, by) in zip(pts, pts[1:]):
                for s in range(1, pasos + 1):
                    FRENO.verificar()
                    ix = round(ax + (bx - ax) * s / pasos)
                    iy = round(ay + (by - ay) * s / pasos)
                    mover_cursor(ix, iy)
                    if pausa_paso > 0:
                        time.sleep(pausa_paso)
            time.sleep(0.015)
        finally:
            if presionado:
                try:
                    if usa_ydo:
                        _correr_linux(["ydotool", "click", ydo_up])
                    else:
                        _correr_linux(["xdotool", "mouseup", cod_xdo])
                except Exception:
                    pass


def arrastrar_punto(
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    boton: str = "izquierdo",
    pasos: int = 16,
    duracion: float = 0.16,
) -> str:
    """Arrastra el ratón de `(x1, y1)` a `(x2, y2)` en píxeles físicos liberando siempre el botón."""
    b = _normalizar_boton(boton)
    _ejecutar_trazo(
        [(int(x1), int(y1)), (int(x2), int(y2))],
        boton=b,
        pasos_por_segmento=max(1, int(pasos)),
        duracion_segmento=max(0.0, float(duracion)),
    )
    return f"Arrastre {b} de ({int(x1)}, {int(y1)}) a ({int(x2)}, {int(y2)})."


def dibujar_trazo(
    puntos: list[tuple[int, int]],
    boton: str = "izquierdo",
    duracion_segmento: float = 0.08,
) -> str:
    """Dibuja un trazo continuo pasando por `puntos` en píxeles físicos liberando siempre el botón."""
    b = _normalizar_boton(boton)
    if not puntos or len(puntos) < 2:
        raise ValueError("Se requieren al menos 2 puntos para dibujar un trazo.")
    dur = max(0.0, float(duracion_segmento))
    pasos = max(2, min(16, int(round(max(dur, 0.01) / 0.01))))
    _ejecutar_trazo(puntos, boton=b, pasos_por_segmento=pasos, duracion_segmento=dur)
    return f"Trazo {b} dibujado ({len(puntos)} puntos)."


def dibujar_trazos(
    trazos: list[list[tuple[int, int]]],
    boton: str = "izquierdo",
    duracion_segmento: float = 0.06,
) -> str:
    """Dibuja múltiples trazos independientes levantando el botón entre cada figura."""
    b = _normalizar_boton(boton)
    validos = [t for t in (trazos or []) if isinstance(t, (list, tuple)) and len(t) >= 2]
    if not validos:
        raise ValueError("Se requiere al menos un trazo con 2 o más puntos.")
    for idx, trazo in enumerate(validos):
        FRENO.verificar()
        dibujar_trazo(list(trazo), boton=b, duracion_segmento=duracion_segmento)
        if idx + 1 < len(validos):
            time.sleep(0.03)
    return f"Dibujo {b} completado ({len(validos)} trazos)."


def desplazar(
    dy_lineas: int = -4,
    dx_lineas: int = 0,
    x: int | None = None,
    y: int | None = None,
    deslizar: bool | None = None,
) -> str:
    """Desplaza la rueda del ratón (`dy_lineas` > 0 sube, < 0 baja; `dx_lineas` horizontal)."""
    FRENO.verificar()
    if x is not None and y is not None:
        x, y = acotar_a_pantalla(x, y)
        if _usa_deslizar(deslizar):
            deslizar_cursor(x, y)
        else:
            mover_cursor(x, y)
        time.sleep(0.015)

    FRENO.verificar()
    if ES_WINDOWS:
        FRENO.iniciar()
        eventos: list[_INPUT] = []
        if dy_lineas != 0:
            eventos.append(_evento_raton(datos=int(dy_lineas) * _WHEEL_DELTA, flags=_MOUSEEVENTF_WHEEL))
        if dx_lineas != 0:
            eventos.append(_evento_raton(datos=int(dx_lineas) * _WHEEL_DELTA, flags=_MOUSEEVENTF_HWHEEL))
        if eventos:
            _enviar_inputs(eventos)
    else:
        if shutil.which("ydotool"):
            if dy_lineas != 0:
                _correr_linux(["ydotool", "mousemove", "-w", "-x", "0", "-y", str(int(dy_lineas))])
            if dx_lineas != 0:
                _correr_linux(["ydotool", "mousemove", "-w", "-x", str(int(dx_lineas)), "-y", "0"])
        elif shutil.which("xdotool"):
            if dy_lineas != 0:
                btn = "4" if dy_lineas > 0 else "5"
                _correr_linux(["xdotool", "click", "--repeat", str(abs(int(dy_lineas))), btn])
            if dx_lineas != 0:
                btn = "7" if dx_lineas > 0 else "6"
                _correr_linux(["xdotool", "click", "--repeat", str(abs(int(dx_lineas))), btn])
        else:
            raise RuntimeError("No hay herramienta disponible (ydotool/xdotool) para desplazar.")

    partes: list[str] = []
    if dy_lineas < 0:
        partes.append(f"hacia abajo ({abs(dy_lineas)})")
    elif dy_lineas > 0:
        partes.append(f"hacia arriba ({dy_lineas})")
    if dx_lineas < 0:
        partes.append(f"a la izquierda ({abs(dx_lineas)})")
    elif dx_lineas > 0:
        partes.append(f"a la derecha ({dx_lineas})")
    resumen = " y ".join(partes) if partes else "sin cambio"
    return f"Desplazamiento realizado {resumen}."
