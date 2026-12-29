"""Puente entre el asistente y su burbuja.

La burbuja (burbuja.py) es un programa aparte que corre con el Python del
sistema, porque GTK vive ahí y no en el entorno virtual. Este archivo la
arranca, le envía los cambios de estado y recibe sus clics.

Si la burbuja no puede arrancar (faltan paquetes, no hay sesión gráfica), el
asistente funciona igual, solo con voz. Si se cae, se vuelve a levantar sola.
Y si se cae porque la sesión gráfica terminó (cerraste sesión o cambiaste de
escritorio), avisa para que el asistente también se cierre: así nunca queda
un asistente "huérfano" de una sesión anterior, sin pantalla donde dibujar.
"""
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

from ..config import ES_WINDOWS, NOMBRE, entorno_limpio

PROGRAMA = Path(__file__).with_name("burbuja_win.py" if ES_WINDOWS else "burbuja.py")
PROGRAMA_CHAT = Path(__file__).with_name("chat_win.py" if ES_WINDOWS else "chat.py")
PAQUETES = {
    "pacman": "sudo pacman -S --needed python-gobject python-cairo gtk3 gtk-layer-shell",
    "apt": "sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-gtklayershell-0.1",
}
GRIS, FIN = "\033[90m", "\033[0m"


def sesion_grafica_viva() -> bool:
    """¿Sigue existiendo el escritorio en el que arrancó el asistente?"""
    if ES_WINDOWS:
        return True
    wayland = os.getenv("WAYLAND_DISPLAY")
    if wayland:
        ruta = Path(wayland) if wayland.startswith("/") else Path(os.getenv("XDG_RUNTIME_DIR", "/tmp")) / wayland
        return ruta.exists()
    x11 = os.getenv("DISPLAY", "")
    if x11.startswith(":"):
        return Path(f"/tmp/.X11-unix/X{x11[1:].split('.')[0]}").exists()
    return bool(x11)


class SinInterfaz:
    """No hace nada. Se usa cuando no hay burbuja, para no llenar el código de condiciones."""
    activa = False

    def mostrar(self, estado: str, **datos) -> None: ...
    def ocultar(self, espera: float = 0) -> None: ...
    def cerrar(self) -> None: ...


class Burbuja(SinInterfaz):
    def __init__(self, al_clic=None, al_fin_sesion=None, al_chat=None):
        self.al_clic, self.al_fin_sesion, self.al_chat = al_clic, al_fin_sesion, al_chat
        self.proceso: subprocess.Popen | None = None
        self.activa = self.cerrada = False
        self.modo, self.ultimo_intento = "", 0.0
        self._arrancar()

    def _arrancar(self) -> None:
        self.ultimo_intento = time.monotonic()
        if ES_WINDOWS:
            candidatos = [os.getenv("INTERFAZ_PYTHON"), sys.executable]
        else:
            candidatos = [os.getenv("INTERFAZ_PYTHON"), "/usr/bin/python3", "/usr/bin/python", sys.executable]
        for python in dict.fromkeys(c for c in candidatos if c and Path(c).exists()):
            try:
                # Los errores de la burbuja van al mismo sitio que los del asistente
                # (la terminal o servicio.log), para poder leerlos.
                proceso = subprocess.Popen([python, str(PROGRAMA), "--nombre", NOMBRE], text=True, bufsize=1,
                                           stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=entorno_limpio())
            except OSError:
                continue
            primera = queue.Queue()
            threading.Thread(target=lambda p=proceso: primera.put(p.stdout.readline()), daemon=True).start()
            try:
                saludo = primera.get(timeout=8).split()
            except queue.Empty:
                saludo = []
            if saludo[:1] == ["listo"]:
                self.proceso, self.activa = proceso, True
                self.modo = saludo[1] if len(saludo) > 1 else "?"
                threading.Thread(target=self._oir, args=(proceso,), daemon=True).start()
                return
            proceso.kill()
        self.activa = False

    def _oir(self, proceso: subprocess.Popen) -> None:
        for linea in proceso.stdout:
            if linea.strip() == "clic" and self.al_clic:
                self.al_clic()
            elif linea.strip() == "chat" and self.al_chat:
                self.al_chat()
        if proceso is not self.proceso or self.cerrada:
            return
        self.activa = False                 # la burbuja se cerró sin que se lo pidiéramos
        if not sesion_grafica_viva():
            print(f"{GRIS}(la sesión gráfica terminó: cierro el asistente){FIN}")
            if self.al_fin_sesion:
                self.al_fin_sesion()
        else:
            print(f"{GRIS}(la burbuja se cerró; la vuelvo a abrir cuando haga falta){FIN}")

    def _enviar(self, mensaje: dict) -> None:
        if self.cerrada:
            return
        if not self.activa and time.monotonic() - self.ultimo_intento > 10:
            self._arrancar()                # se cayó: un intento de revivirla, como mucho cada 10 s
        if not self.activa:
            return
        try:
            self.proceso.stdin.write(json.dumps(mensaje, ensure_ascii=False) + "\n")
            self.proceso.stdin.flush()
        except (BrokenPipeError, OSError, ValueError):
            self.activa = False

    def mostrar(self, estado: str, **datos) -> None:
        self._enviar({"estado": estado, **{k: v for k, v in datos.items() if v}})

    def ocultar(self, espera: float = 0) -> None:
        self._enviar({"estado": "oculto", "espera": espera})

    def cerrar(self) -> None:
        self.cerrada, self.activa = True, False
        try:
            self.proceso.stdin.close()      # al cerrarle la entrada, la burbuja termina sola
        except (OSError, AttributeError):
            pass


def crear(al_clic=None, al_fin_sesion=None, al_chat=None) -> SinInterfaz:
    """Arranca la burbuja. Devuelve SinInterfaz (y explica por qué) si no se puede."""
    if os.getenv("INTERFAZ", "1") == "0":
        return SinInterfaz()
    if not ES_WINDOWS and not (os.getenv("WAYLAND_DISPLAY") or os.getenv("DISPLAY")):
        print(f"{GRIS}(sin sesión gráfica: no hay burbuja){FIN}")
        return SinInterfaz()
    burbuja = Burbuja(al_clic, al_fin_sesion, al_chat)
    gestor = "pacman" if Path("/usr/bin/pacman").exists() else "apt"
    if not burbuja.activa:
        extra = "pip install customtkinter" if ES_WINDOWS else PAQUETES[gestor]
        print(f"{GRIS}(no pude abrir la burbuja; el motivo está en las líneas de arriba. "
              f"Si faltan paquetes: {extra}){FIN}")
        burbuja.cerrada = True
        return SinInterfaz()
    if burbuja.modo == "ventana":
        print(f"{GRIS}(la burbuja saldrá como una ventana normal porque falta gtk-layer-shell: "
              f"{PAQUETES[gestor]}){FIN}")
    return burbuja


class Chat:
    """La ventana de chat. Se abre cuando hace falta y se cierra cuando la persona
    la cierra; el historial vive en el archivo, así que no se pierde nada.

    `al_recibir(tipo, dato)` se llama con lo que llega de la ventana:
    ("chat", texto), ("permiso", True/False) o ("voz", None).
    """

    def __init__(self, ruta_historial, al_recibir):
        self.ruta, self.al_recibir = str(ruta_historial), al_recibir
        self.proceso: subprocess.Popen | None = None

    @property
    def abierta(self) -> bool:
        return self.proceso is not None and self.proceso.poll() is None

    def abrir(self) -> bool:
        """Abre la ventana, o la trae al frente si ya estaba. False si no se pudo."""
        if self.abierta:
            self.enviar(evento="mostrar")
            return True
        if not ES_WINDOWS and not (os.getenv("WAYLAND_DISPLAY") or os.getenv("DISPLAY")):
            return False
        if ES_WINDOWS:
            candidatos = [os.getenv("INTERFAZ_PYTHON"), sys.executable]
        else:
            candidatos = [os.getenv("INTERFAZ_PYTHON"), "/usr/bin/python3", "/usr/bin/python", sys.executable]
        for python in dict.fromkeys(c for c in candidatos if c and Path(c).exists()):
            try:
                proceso = subprocess.Popen(
                    [python, str(PROGRAMA_CHAT), "--nombre", NOMBRE, "--db", self.ruta], text=True, bufsize=1,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=entorno_limpio())
            except OSError:
                continue
            primera = queue.Queue()
            threading.Thread(target=lambda p=proceso: primera.put(p.stdout.readline()), daemon=True).start()
            try:
                if primera.get(timeout=8).strip() == "listo":
                    self.proceso = proceso
                    threading.Thread(target=self._oir, args=(proceso,), daemon=True).start()
                    return True
            except queue.Empty:
                pass
            proceso.kill()
        print(f"{GRIS}(no pude abrir el chat; el motivo está en las líneas de arriba){FIN}")
        return False

    def _oir(self, proceso: subprocess.Popen) -> None:
        for linea in proceso.stdout:
            try:
                m = json.loads(linea)
            except ValueError:
                continue
            if m.get("tipo") == "mensaje" and str(m.get("texto", "")).strip():
                self.al_recibir("chat", str(m["texto"]).strip())
            elif m.get("tipo") == "permiso":
                self.al_recibir("permiso", bool(m.get("valor")))
            elif m.get("tipo") == "voz":
                self.al_recibir("voz", None)
        self.al_recibir("chat_cerrado", None)       # si había un permiso pendiente, cuenta como "no"

    def enviar(self, **mensaje) -> None:
        if not self.abierta:
            return
        try:
            self.proceso.stdin.write(json.dumps(mensaje, ensure_ascii=False) + "\n")
            self.proceso.stdin.flush()
        except (BrokenPipeError, OSError, ValueError):
            pass

    def cerrar(self) -> None:
        try:
            self.proceso.stdin.close()
        except (OSError, AttributeError):
            pass
