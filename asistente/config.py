"""Configuración central de Apolo Educativo para entorno Cloud Serverless (Vercel + local).

Mantiene compatibilidad con las variables heredadas de AsistenteApolo (.env)
y evita escribir fuera de /tmp cuando se ejecuta en funciones serverless.
"""
import os
import re
import sys
import tempfile
from pathlib import Path

from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent
_ARCHIVO_ENV = RAIZ / ".env"
if _ARCHIVO_ENV.is_file():
    load_dotenv(_ARCHIVO_ENV)

NOMBRE = os.getenv("ASISTENTE_NOMBRE", "Apolo Educativo")
HOME = Path.home()
ES_WINDOWS = sys.platform == "win32"
ES_VERCEL = bool(os.getenv("VERCEL") or os.getenv("VERCEL_ENV"))
ES_SERVERLESS = ES_VERCEL or bool(os.getenv("AWS_LAMBDA_FUNCTION_NAME"))

# En Vercel Serverless el sistema de archivos es de solo lectura excepto /tmp.
_DIR_TEMP_BASE = Path(tempfile.gettempdir()) / "apolo_educativo"
DIR_DATOS = Path(os.getenv("APOLO_DIR_DATOS") or _DIR_TEMP_BASE)
ARCHIVO_REGISTRO = DIR_DATOS / "registro.jsonl"
ARCHIVO_PERSONALIDAD = RAIZ / "personalidad.md"
ARCHIVO_HISTORIAL = DIR_DATOS / "historial.db"

# Variables heredadas mantenidas para compatibilidad con seguridad.py y voz/texto.py
ADMIN = os.getenv("ADMIN", "0") != "0"
SEGURIDAD_MODO = os.getenv("SEGURIDAD_MODO", "estricto").strip().lower()
VOZ_VOCABULARIO = os.getenv(
    "VOZ_VOCABULARIO",
    f"{NOMBRE}, matemáticas, lectura, ciencias, historia, pasos, pista, ayuda.",
)
APOLO_EDU_VOZ = os.getenv("APOLO_EDU_VOZ", "es-PE-CamilaNeural").strip() or "es-PE-CamilaNeural"
VOZ_NOMBRE = APOLO_EDU_VOZ
VOZ_VELOCIDAD = os.getenv("APOLO_EDU_VOZ_VELOCIDAD", "+22%").strip() or "+22%"
VOZ_STT_MODELO = os.getenv("VOZ_STT_MODELO", "whisper-large-v3-turbo").strip() or "whisper-large-v3-turbo"

# Límites del tutor en entorno serverless
MAX_PASOS = int(os.getenv("MAX_PASOS", "6"))
MAX_MENSAJES = int(os.getenv("MAX_MENSAJES", "30"))
TIEMPO_LLM = int(os.getenv("TIEMPO_LLM", "30"))
RATE_LIMIT_POR_MINUTO = int(os.getenv("RATE_LIMIT_POR_MINUTO", "20"))
MODO_TUTOR = os.getenv("MODO_TUTOR", "paso_a_paso").strip().lower()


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


def obtener_claves_gemini(entorno: dict | None = None) -> list[str]:
    """Reúne claves Gemini desde GEMINI_API_KEYS, GEMINI_API_KEY y GEMINI_API_KEY_<N>.

    Preserva el orden de prioridad y elimina duplicados para rotación multiclave.
    """
    fuente = entorno if entorno is not None else os.environ
    candidatos: list[str] = []
    vistas: set[str] = set()

    def _agregar(lista: list[str]) -> None:
        for clave in lista:
            if clave and clave not in vistas:
                vistas.add(clave)
                candidatos.append(clave)

    _agregar(obtener_claves("GEMINI_API_KEYS", fuente))
    _agregar(obtener_claves("GEMINI_API_KEY", fuente))

    numeradas: list[tuple[int, str]] = []
    for nombre in fuente:
        coincidencia = re.fullmatch(r"GEMINI_API_KEY_(\d+)", str(nombre))
        if coincidencia:
            numeradas.append((int(coincidencia.group(1)), nombre))
    for _, nombre in sorted(numeradas):
        _agregar(obtener_claves(nombre, fuente))

    return candidatos


# --- Proveedores de LLM (protocolo compatible con OpenAI) --------------------
GEMINI_API_KEYS = obtener_claves_gemini()
_GEMINI_MODEL_RAW = (os.getenv("GEMINI_MODEL") or os.getenv("GEMINI_MODELO") or "").strip()
GEMINI_MODEL = (
    "gemini-3.1-flash-lite"
    if (not _GEMINI_MODEL_RAW or _GEMINI_MODEL_RAW in ("gemini-3.5-flash", "gemini-2.5-flash"))
    else _GEMINI_MODEL_RAW
)

PROVEEDORES = [
    {
        "nombre": "gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "clave": "GEMINI_API_KEY",
        "modelo": GEMINI_MODEL,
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

# --- Autenticación y JWT -----------------------------------------------------
JWT_SECRET = os.getenv("JWT_SECRET", "")
JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")
JWT_EXP_HORAS = int(os.getenv("JWT_EXP_HORAS", "24"))

# --- Firebase / Firestore ----------------------------------------------------
FIREBASE_PROJECT_ID = os.getenv("FIREBASE_PROJECT_ID", "")
FIREBASE_WEB_API_KEY = os.getenv("FIREBASE_WEB_API_KEY", "")
FIREBASE_AUTH_DOMAIN = os.getenv("FIREBASE_AUTH_DOMAIN", "")
FIREBASE_DATABASE_URL = os.getenv("FIREBASE_DATABASE_URL", "")
FIRESTORE_COLLECTION_PREFIX = os.getenv("FIRESTORE_COLLECTION_PREFIX", "apolo_educativo").strip()
FIREBASE_SERVICE_ACCOUNT_JSON = os.getenv("FIREBASE_SERVICE_ACCOUNT_JSON", "")

# --- Telegram Bot (Webhook serverless) ---------------------------------------
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_WEBHOOK_SECRET = os.getenv("TELEGRAM_WEBHOOK_SECRET", "")
TELEGRAM_ADMIN_CHAT_ID = (os.getenv("TELEGRAM_ADMIN_CHAT_ID") or "").strip()

# --- Aprobación docente y correo al creador ----------------------------------
ADMIN_DOCENTE_EMAIL = (
    (os.getenv("ADMIN_DOCENTE_EMAIL") or "medina.enma1234@gmail.com").strip().lower()
    or "medina.enma1234@gmail.com"
)
RESEND_API_KEY = (os.getenv("RESEND_API_KEY") or "").strip()
RESEND_FROM_EMAIL = (
    os.getenv("RESEND_FROM_EMAIL") or "Apolo Educativo <onboarding@resend.dev>"
).strip()
SMTP_HOST = (os.getenv("SMTP_HOST") or "smtp.gmail.com").strip()
SMTP_PORT = int(os.getenv("SMTP_PORT") or "465")
SMTP_USER = (os.getenv("SMTP_USER") or "").strip()
SMTP_PASS = (os.getenv("SMTP_PASS") or "").strip()
APOLO_MAIL_WEBHOOK_URL = (os.getenv("APOLO_MAIL_WEBHOOK_URL") or "").strip()
APOLO_MAIL_WEBHOOK_SECRET = (os.getenv("APOLO_MAIL_WEBHOOK_SECRET") or "").strip()

# --- URL pública de la PWA ---------------------------------------------------
PUBLIC_APP_URL = os.getenv("PUBLIC_APP_URL", "https://apolo-educativo.vercel.app").rstrip("/")

# Nombres de variables secretas (nunca deben exponerse en logs ni respuestas)
VARIABLES_SECRETAS = (
    "GEMINI_API_KEYS",
    "GEMINI_API_KEY",
    "GROQ_API_KEY",
    "OPENROUTER_API_KEY",
    "JWT_SECRET",
    "FIREBASE_WEB_API_KEY",
    "FIREBASE_SERVICE_ACCOUNT_JSON",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_WEBHOOK_SECRET",
    "RESEND_API_KEY",
    "SMTP_PASS",
    "APOLO_MAIL_WEBHOOK_SECRET",
)


def entorno_limpio() -> dict:
    """Devuelve una copia del entorno actual sin claves ni tokens sensibles."""
    return {
        k: v
        for k, v in os.environ.items()
        if k not in VARIABLES_SECRETAS and "API_KEY" not in k and "TOKEN" not in k and "SECRET" not in k
    }
