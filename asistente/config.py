"""Configuración central. Todo lo que se pueda querer cambiar vive aquí o en .env."""
import os
import re
import sys
from pathlib import Path

from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent
load_dotenv(RAIZ / ".env")

NOMBRE = os.getenv("ASISTENTE_NOMBRE", "Apolo")
HOME = Path.home()
ES_WINDOWS = sys.platform == "win32"

# Datos del asistente (registro, respaldos). Fuera del repositorio a propósito.
if ES_WINDOWS:
    _BASE_DATOS = Path(os.getenv("LOCALAPPDATA") or (HOME / "AppData/Local"))
else:
    _BASE_DATOS = Path(os.getenv("XDG_DATA_HOME", HOME / ".local/share"))
DIR_DATOS = _BASE_DATOS / "apolo"
DIR_RESPALDOS = DIR_DATOS / "respaldos"
ARCHIVO_REGISTRO = DIR_DATOS / "registro.jsonl"
ARCHIVO_PERSONALIDAD = RAIZ / "personalidad.md"
ARCHIVO_HISTORIAL = DIR_DATOS / "historial.db"          # la conversación, para la ventana de chat
ARCHIVO_TERMINAL = DIR_DATOS / "terminal.log"           # salida del último comando lanzado en una terminal

# Permisos de administrador. Con ADMIN=1 el asistente puede PROPONER comandos con
# sudo, que se ejecutan en una terminal visible donde la persona escribe su
# contraseña. Con ADMIN=0 nunca los lanza: solo dice cuál es el comando.
ADMIN = os.getenv("ADMIN", "1") != "0"
# Política de ejecución: "fluido" ejecuta acciones normales sin pedir confirmación
# (mantiene bloqueos catastróficos y confirmación para sudo/elevación);
# "estricto" pide confirmación para todo lo que no sea de solo lectura.
SEGURIDAD_MODO = os.getenv("SEGURIDAD_MODO", "fluido").strip().lower()
# Con HISTORIAL_TERMINAL=1 puede leer los últimos comandos que escribiste en la
# terminal (para explicártelos). Con 0, no.
HISTORIAL_TERMINAL = os.getenv("HISTORIAL_TERMINAL", "1") != "0"

# Límites del agente
MAX_PASOS = 8              # llamadas a herramientas encadenadas por turno
MAX_MENSAJES = 30          # mensajes de historial que se envían al modelo
MAX_SALIDA = 3000          # caracteres de salida de una herramienta que ve el modelo
TIEMPO_COMANDO = 30        # segundos antes de matar un comando
TIEMPO_LLM = 40            # segundos de espera por proveedor

# Cadena de respaldo: se intenta en este orden. Los tres hablan el protocolo
# de OpenAI, por eso basta una sola librería. Los modelos se cambian en .env
# sin tocar código (los gratuitos rotan cada pocos meses).
PROVEEDORES = [
    {
        "nombre": "gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "clave": "GEMINI_API_KEY",
        "modelo": os.getenv("GEMINI_MODELO") or "gemini-3.5-flash",
    },
    {
        "nombre": "groq",
        "base_url": "https://api.groq.com/openai/v1",
        "clave": "GROQ_API_KEY",
        "modelo": os.getenv("GROQ_MODELO", "openai/gpt-oss-120b"),
    },
    {
        "nombre": "openrouter",
        "base_url": "https://openrouter.ai/api/v1",
        "clave": "OPENROUTER_API_KEY",
        "modelo": os.getenv("OPENROUTER_MODELO", "openrouter/free"),
    },
]

# --- Voz ---------------------------------------------------------------------
# Reconocimiento (voz -> texto): Whisper en Groq. Usa una cuota aparte de la del
# chat, así que hablar no gasta los tokens de Gemini.
VOZ_STT = os.getenv("VOZ_STT", "groq")                       # groq | local
VOZ_STT_MODELO = os.getenv("VOZ_STT_MODELO", "whisper-large-v3-turbo")
VOZ_STT_LOCAL = os.getenv("VOZ_STT_LOCAL", "base")           # modelo de faster-whisper
VOZ_VOCABULARIO = os.getenv(
    "VOZ_VOCABULARIO",
    f"{NOMBRE}, Hyprland, CachyOS, KDE Plasma, Firefox, Dolphin, Minecraft, terminal, carpeta, archivo.")
# Síntesis (texto -> voz): edge-tts, gratis y sin clave.
VOZ_TTS = os.getenv("VOZ_TTS", "edge")                       # edge | piper | ninguno
VOZ_NOMBRE = os.getenv("VOZ_NOMBRE", "es-VE-PaolaNeural")
VOZ_VELOCIDAD = os.getenv("VOZ_VELOCIDAD", "+8%")
VOZ_PIPER_MODELO = os.getenv("VOZ_PIPER_MODELO", "")         # ruta a un .onnx de Piper
# Micrófono
VOZ_UMBRAL = float(os.getenv("VOZ_UMBRAL", "350"))           # volumen mínimo para contar como voz
VOZ_SILENCIO = float(os.getenv("VOZ_SILENCIO", "0.65"))      # segundos callado = terminaste de hablar
VOZ_ESPERA = float(os.getenv("VOZ_ESPERA", "7"))             # segundos esperando a que empieces
VOZ_MAXIMO = float(os.getenv("VOZ_MAXIMO", "30"))            # duración máxima de una frase
VOZ_DISPOSITIVO = os.getenv("VOZ_DISPOSITIVO") or None       # nombre o número; vacío = el predeterminado
VOZ_TONOS = os.getenv("VOZ_TONOS", "1") != "0"               # pitido al empezar y terminar de escuchar
VOZ_CONFIRMAR = os.getenv("VOZ_CONFIRMAR", "voz")            # voz | teclado
# Modo de voz y visión en tiempo real (Skydive / Gemini Live)
VOZ_MODO = os.getenv("VOZ_MODO", "turnos").strip().lower()   # turnos | live
VOZ_LIVE_MODELO = os.getenv("VOZ_LIVE_MODELO", "gemini-live-1").strip()
VOZ_LIVE_PENSAMIENTO = (os.getenv("VOZ_LIVE_PENSAMIENTO") or "minimal").strip().lower()
LIVE_VISION = os.getenv("LIVE_VISION", "1") != "0"
LIVE_FPS = float(os.getenv("LIVE_FPS") or "1.0")
PANTALLA_MAX_LADO = int(os.getenv("PANTALLA_MAX_LADO") or "1280")
GUI_MODO = (os.getenv("GUI_MODO") or "visible").strip().lower()          # visible | auto | background
GUI_CURSOR_DURACION_MS = int(os.getenv("GUI_CURSOR_DURACION_MS") or "240")
ABRIR_MODO = (os.getenv("ABRIR_MODO") or "buscador").strip().lower()     # buscador | directo
ARCHIVO_PID = DIR_DATOS / "pid"                              # para el atajo de teclado global

# Variables que nunca se heredan a los comandos que ejecuta el asistente,
# para que un `env` o `printenv` no le entregue las claves al modelo.
VARIABLES_SECRETAS = tuple(p["clave"] for p in PROVEEDORES)


def obtener_claves(nombre_var: str, entorno: dict | None = None) -> list[str]:
    """Devuelve claves de API deduplicadas (separadas por coma, `;` o salto de línea) preservando el orden."""
    fuente = entorno if entorno is not None else os.environ
    bruto = str(fuente.get(nombre_var, "") or "")
    claves: list[str] = []
    vistas: set[str] = set()
    for parte in re.split(r"[,;\r\n]+", bruto):
        limpia = parte.strip().strip("\"'").strip()
        if limpia and limpia not in vistas:
            vistas.add(limpia)
            claves.append(limpia)
    return claves


def entorno_limpio() -> dict:
    """Entorno para los programas que lanza el asistente: sin las claves de API
    y sin el entorno virtual de Python, para que una terminal o un programa
    abierto por él arranque igual que si lo abrieras tú."""
    env = {k: v for k, v in os.environ.items()
           if k not in VARIABLES_SECRETAS and "API_KEY" not in k and "TOKEN" not in k}
    venv = env.pop("VIRTUAL_ENV", None) or (sys.prefix if sys.prefix != sys.base_prefix else None)
    env.pop("VIRTUAL_ENV_PROMPT", None)
    if venv:
        env["PATH"] = os.pathsep.join(d for d in env.get("PATH", "").split(os.pathsep)
                                      if not d.startswith(venv))
    return env
