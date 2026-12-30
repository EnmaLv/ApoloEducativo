"""Escudo de seguridad cloud de Apolo Educativo.

Capas implementadas en Python (el modelo propone, este módulo dispone):
1. Autenticación estándar OAuth 2.0 / JWT (3 vías compatibles):
   - JWT propio firmado con HS256 (invitado 1-toque y sesiones web).
   - Firebase Auth OAuth 2.0 / Anonymous ID Token verificado con RS256 + X.509 de Google.
   - Telegram Mini App `initData` verificado criptográficamente con HMAC-SHA256.
   - Verificación en tiempo constante del secreto del webhook de Telegram.
2. Escudo Anti-Extracción de Prompt y Anti-Inyección en 3 capas:
   - Capa 1: Detector heurístico/normalizado de entrada (ES/EN, leetspeak, zero-width, base64).
   - Capa 2: Filtro canario de salida y detector de fuga de `personalidad.md` o secretos.
   - Capa 3: Limitador de tasa deslizante anti-automatización + bloqueo por ráfaga de sondeo.
3. Guardia Temática estricta de la profesora:
   - Bloquea y redirige amablemente consultas sobre deportes, cocina/recetas y maquillaje.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import unicodedata
import uuid
from collections import deque
from pathlib import Path
from typing import Any, Sequence
from urllib.parse import parse_qsl

import httpx
import jwt
from cryptography import x509
from pydantic import BaseModel

from . import config

# --- Excepciones de seguridad ------------------------------------------------


class ErrorAutenticacion(Exception):
    """Error de credencial faltante, inválida o expirada (HTTP 401/403)."""

    def __init__(self, mensaje: str = "Credencial inválida o expirada.", codigo_http: int = 401):
        super().__init__(mensaje)
        self.mensaje = mensaje
        self.codigo_http = codigo_http


class ErrorLimiteTasa(Exception):
    """Error por exceso de peticiones o bloqueo por sondeo automatizado (HTTP 429)."""

    def __init__(
        self,
        mensaje: str = "Demasiadas peticiones. Espera unos segundos antes de volver a intentarlo.",
        retry_after_seg: int = 60,
    ):
        super().__init__(mensaje)
        self.mensaje = mensaje
        self.retry_after_seg = max(1, int(retry_after_seg))
        self.codigo_http = 429


# --- Modelo de identidad autenticada -----------------------------------------


class IdentidadUsuario(BaseModel):
    """Identidad verificada de un estudiante, docente o usuario de Telegram."""

    uid: str
    rol: str = "nino"  # "nino" | "docente" | "telegram"
    metodo_auth: str = "jwt_propio"  # "jwt_propio" | "firebase_oauth2" | "telegram_init_data"
    nombre: str = "Explorador"
    email: str | None = None
    estado_docente: str | None = None
    es_admin: bool = False

    def a_dict(self) -> dict[str, Any]:
        datos = self.model_dump()
        datos["estado_docente"] = (
            self.estado_docente
            if self.estado_docente
            else ("aprobado" if self.rol == "docente" else "no_solicitado")
        )
        datos["es_admin"] = bool(self.es_admin)
        return datos


# --- 1. Autenticación OAuth 2.0 / JWT / Telegram initData --------------------

EMISOR_JWT = "apolo-educativo"
EMISOR_MOCHILA = "apolo-mochila"
ALFABETO_MOCHILA = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
DIAS_EXP_MOCHILA = 30
URL_CERTIFICADOS_FIREBASE = (
    "https://www.googleapis.com/robot/v1/metadata/x509/"
    "securetoken@system.gserviceaccount.com"
)

# Semilla efímera de proceso para entornos locales/test sin JWT_SECRET configurado.
# Nunca expone ni deriva de claves de API reales.
_SEMILLA_PROCESO_JWT = secrets.token_bytes(32)
_SECRETO_LOCAL_EFIMERO = hmac.new(
    _SEMILLA_PROCESO_JWT,
    b"apolo-educativo-jwt-local-efimero-v1",
    hashlib.sha256,
).hexdigest()

_LOCK_CERTS_FIREBASE = threading.Lock()
_CACHE_CERTS_FIREBASE: dict[str, str] = {}
_EXPIRA_CERTS_FIREBASE: float = 0.0


def _obtener_secreto_jwt() -> str:
    """Devuelve el secreto HS256 configurado o el secreto efímero seguro en local/test."""
    secreto = (config.JWT_SECRET or os.getenv("JWT_SECRET", "")).strip()
    if secreto:
        return secreto
    return _SECRETO_LOCAL_EFIMERO


ESTADOS_DOCENTE_VALIDOS = ("no_solicitado", "pendiente", "aprobado", "rechazado")
ESTADOS_CERT_DOCENTE = ("pendiente", "aprobado", "rechazado")
DECISIONES_DOCENTE = ("aprobado", "rechazado")


def _obtener_algoritmo_hs() -> str:
    algoritmo = (config.JWT_ALGORITHM or "HS256").strip().upper()
    return algoritmo if algoritmo.startswith("HS") else "HS256"


def obtener_correo_admin_docente() -> str:
    """Devuelve el correo del administrador creador autorizado para aprobar docentes."""
    if "ADMIN_DOCENTE_EMAIL" in os.environ:
        env_val = (os.environ.get("ADMIN_DOCENTE_EMAIL") or "").strip().lower()
        if env_val:
            return env_val
    cfg_val = (getattr(config, "ADMIN_DOCENTE_EMAIL", "") or "").strip().lower()
    return cfg_val or "medina.enma1234@gmail.com"


def es_correo_admin_docente(email: str | None) -> bool:
    """Comprueba en tiempo constante si `email` corresponde al creador administrador."""
    objetivo = obtener_correo_admin_docente()
    candidato = (email or "").strip().lower()
    if not candidato:
        return False
    return hmac.compare_digest(candidato, objetivo)


def emitir_jwt_sesion(
    uid: str | None = None,
    rol: str = "nino",
    nombre: str = "Explorador",
    metodo_origen: str = "invitado_1toque",
    email: str | None = None,
    horas: int | float | None = None,
    estado_docente: str | None = None,
    es_admin: bool = False,
) -> str:
    """Emite un JWT estándar HS256 firmado por Apolo Educativo."""
    uid_limpio = (uid or "").strip() or f"nino_{uuid.uuid4().hex[:12]}"
    rol_limpio = (rol or "nino").strip().lower()
    if rol_limpio not in ("nino", "docente", "telegram"):
        rol_limpio = "nino"
    nombre_limpio = (nombre or "Explorador").strip()[:80] or "Explorador"
    duracion_horas = float(config.JWT_EXP_HORAS if horas is None else horas)
    ahora = int(time.time())
    expira = int(ahora + duracion_horas * 3600)

    estado_limpio: str | None = None
    if isinstance(estado_docente, str) and estado_docente.strip().lower() in ESTADOS_DOCENTE_VALIDOS:
        estado_limpio = estado_docente.strip().lower()
    else:
        estado_limpio = "aprobado" if rol_limpio == "docente" else "no_solicitado"

    payload: dict[str, Any] = {
        "sub": uid_limpio,
        "rol": rol_limpio,
        "nombre": nombre_limpio,
        "auth": (metodo_origen or "invitado_1toque").strip(),
        "email": email,
        "estado_docente": estado_limpio,
        "es_admin": bool(es_admin),
        "iat": ahora,
        "exp": expira,
        "iss": EMISOR_JWT,
    }
    algoritmo = _obtener_algoritmo_hs()
    token = jwt.encode(payload, _obtener_secreto_jwt(), algorithm=algoritmo)
    return token if isinstance(token, str) else token.decode("utf-8")


def verificar_jwt_propio(token: str) -> IdentidadUsuario:
    """Valida firma HS256, expiración y emisor de un JWT emitido por Apolo Educativo."""
    token_limpio = _limpiar_bearer(token)
    if not token_limpio:
        raise ErrorAutenticacion("Token JWT vacío.", 401)

    algoritmo = _obtener_algoritmo_hs()

    try:
        datos = jwt.decode(
            token_limpio,
            _obtener_secreto_jwt(),
            algorithms=[algoritmo],
            issuer=EMISOR_JWT,
            options={"require": ["sub", "exp", "iat", "iss"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise ErrorAutenticacion("La sesión ha expirado. Inicia sesión nuevamente.", 401) from exc
    except jwt.InvalidTokenError as exc:
        raise ErrorAutenticacion("Token de sesión inválido o adulterado.", 401) from exc

    sub = str(datos.get("sub") or "").strip()
    if not sub:
        raise ErrorAutenticacion("El token no contiene un identificador de usuario válido.", 401)

    rol = str(datos.get("rol") or "nino").strip().lower()
    if rol not in ("nino", "docente", "telegram"):
        rol = "nino"
    nombre = str(datos.get("nombre") or "Explorador").strip() or "Explorador"
    email = datos.get("email")
    email_str = str(email).strip() if isinstance(email, str) and email.strip() else None
    auth_bruto = str(datos.get("auth") or "").strip().lower()
    if auth_bruto in ("firebase_oauth2", "telegram_init_data", "jwt_propio"):
        metodo_auth = auth_bruto
    else:
        metodo_auth = "jwt_propio"

    estado_raw = datos.get("estado_docente")
    estado_docente = (
        estado_raw.strip().lower()
        if isinstance(estado_raw, str) and estado_raw.strip().lower() in ESTADOS_DOCENTE_VALIDOS
        else None
    )
    es_admin = bool(datos.get("es_admin", False))

    return IdentidadUsuario(
        uid=sub,
        rol=rol,
        metodo_auth=metodo_auth,
        nombre=nombre,
        email=email_str,
        estado_docente=estado_docente,
        es_admin=es_admin,
    )


def emitir_certificado_docente(
    *,
    uid: str,
    email: str,
    nombre: str,
    estado: str,
    decidido_por: str = "",
) -> str:
    """Firma un certificado JWT HS256 (365 días) para blindar aprobaciones docentes en Firestore."""
    uid_limpio = str(uid or "").strip()
    if not uid_limpio:
        raise ValueError("El identificador uid es obligatorio para emitir el certificado docente.")
    estado_limpio = str(estado or "").strip().lower()
    if estado_limpio not in ESTADOS_CERT_DOCENTE:
        raise ValueError(f"Estado de certificado docente inválido: {estado_limpio!r}")

    ahora = int(time.time())
    payload: dict[str, Any] = {
        "tipo": "cert_docente",
        "sub": uid_limpio,
        "email": str(email or "").strip().lower()[:160],
        "nombre": (str(nombre or "Docente").strip()[:80] or "Docente"),
        "estado": estado_limpio,
        "decidido_por": str(decidido_por or "").strip().lower()[:160],
        "iat": ahora,
        "exp": ahora + 365 * 86400,
        "iss": EMISOR_JWT,
    }
    token = jwt.encode(payload, _obtener_secreto_jwt(), algorithm=_obtener_algoritmo_hs())
    return token if isinstance(token, str) else token.decode("utf-8")


def verificar_certificado_docente(
    token: str,
    *,
    uid_esperado: str | None = None,
) -> dict[str, Any] | None:
    """Verifica firma HS256 y vigencia de un certificado docente; devuelve claims o None si es inválido."""
    if not isinstance(token, str) or not token.strip():
        return None
    try:
        claims = jwt.decode(
            token.strip(),
            _obtener_secreto_jwt(),
            algorithms=[_obtener_algoritmo_hs()],
            issuer=EMISOR_JWT,
            options={"require": ["sub", "exp", "iat", "iss"]},
        )
    except jwt.InvalidTokenError:
        return None

    if claims.get("tipo") != "cert_docente":
        return None
    estado = str(claims.get("estado") or "").strip().lower()
    if estado not in ESTADOS_CERT_DOCENTE:
        return None
    sub = str(claims.get("sub") or "").strip()
    if not sub:
        return None
    if uid_esperado is not None and sub != str(uid_esperado).strip():
        return None
    return claims


def emitir_token_decision_docente(
    *,
    uid: str,
    email: str,
    nombre: str,
    decision: str,
    nota: str = "",
    expira_seg: int = 7 * 86400,
) -> str:
    """Firma un token JWT HS256 (7 días por defecto) para enlaces de correo Aceptar / Rechazar."""
    uid_limpio = str(uid or "").strip()
    if not uid_limpio:
        raise ValueError("El identificador uid es obligatorio para emitir el token de decisión docente.")
    decision_limpia = str(decision or "").strip().lower()
    if decision_limpia not in DECISIONES_DOCENTE:
        raise ValueError(f"Decisión docente inválida: {decision_limpia!r}")

    ahora = int(time.time())
    payload: dict[str, Any] = {
        "tipo": "decision_docente",
        "sub": uid_limpio,
        "email": str(email or "").strip().lower()[:160],
        "nombre": (str(nombre or "Docente").strip()[:80] or "Docente"),
        "decision": decision_limpia,
        "nota": str(nota or "").strip()[:300],
        "iat": ahora,
        "exp": ahora + max(60, int(expira_seg)),
        "iss": EMISOR_JWT,
    }
    token = jwt.encode(payload, _obtener_secreto_jwt(), algorithm=_obtener_algoritmo_hs())
    return token if isinstance(token, str) else token.decode("utf-8")


def verificar_token_decision_docente(token: str) -> dict[str, Any]:
    """Verifica firma HS256, expiración y tipo de un enlace de decisión docente."""
    token_limpio = str(token or "").strip()
    if not token_limpio:
        raise ErrorAutenticacion("El enlace de aprobación docente es inválido o ha expirado.", 401)
    try:
        claims = jwt.decode(
            token_limpio,
            _obtener_secreto_jwt(),
            algorithms=[_obtener_algoritmo_hs()],
            issuer=EMISOR_JWT,
            options={"require": ["sub", "exp", "iat", "iss"]},
        )
    except jwt.InvalidTokenError as exc:
        raise ErrorAutenticacion(
            "El enlace de aprobación docente es inválido o ha expirado.",
            401,
        ) from exc

    if (
        claims.get("tipo") != "decision_docente"
        or claims.get("decision") not in DECISIONES_DOCENTE
        or not str(claims.get("sub") or "").strip()
    ):
        raise ErrorAutenticacion("El enlace de aprobación docente es inválido o ha expirado.", 401)
    return claims


def generar_codigo_corto_mochila() -> str:
    """Genera un código corto legible de 6 caracteres alfanuméricos tipo `AP-7K4M`."""
    sufijo = "".join(secrets.choice(ALFABETO_MOCHILA) for _ in range(4))
    return f"AP-{sufijo}"


def normalizar_codigo_mochila(valor: str | None) -> str | None:
    """Normaliza entradas como `ap7k4m`, `AP 7K4M` o `ap-7k4m` a `AP-7K4M`; si no aplica devuelve None."""
    limpio = re.sub(r"[\s\-_]+", "", (valor or "").strip().upper())
    coincidencia = re.fullmatch(rf"AP([{ALFABETO_MOCHILA}]{{4}})", limpio)
    if not coincidencia:
        return None
    return f"AP-{coincidencia.group(1)}"


def emitir_codigo_mochila(
    estado_progreso: dict[str, Any],
    uid: str,
    nombre: str,
) -> dict[str, str]:
    """Emite un código corto `AP-XXXX` y un `pase_token` JWT HS256 (30 días) inalterable."""
    estado = estado_progreso if isinstance(estado_progreso, dict) else {}
    uid_limpio = (uid or "").strip() or f"nino_{uuid.uuid4().hex[:12]}"
    nombre_limpio = (nombre or str(estado.get("nombre") or "") or "Explorador").strip()[:80] or "Explorador"
    try:
        estrellas = max(0, int(estado.get("estrellas") or 0))
    except (TypeError, ValueError):
        estrellas = 0
    medallas_brutas = estado.get("medallas")
    medallas = (
        [str(m).strip()[:60] for m in medallas_brutas if str(m).strip()][:12]
        if isinstance(medallas_brutas, list)
        else []
    )
    guia_bruta = estado.get("guia_activa")
    guia_activa = str(guia_bruta).strip()[:80] if guia_bruta else None
    try:
        paso_actual = max(0, int(estado.get("paso_actual") or 0))
    except (TypeError, ValueError):
        paso_actual = 0
    try:
        total_pasos = max(0, int(estado.get("total_pasos") or 0))
    except (TypeError, ValueError):
        total_pasos = 0

    ahora = int(time.time())
    expira = ahora + DIAS_EXP_MOCHILA * 86400
    payload: dict[str, Any] = {
        "sub": uid_limpio,
        "nom": nombre_limpio,
        "est": estrellas,
        "med": medallas,
        "guia": guia_activa,
        "paso": paso_actual,
        "tot": total_pasos,
        "iat": ahora,
        "exp": expira,
        "iss": EMISOR_MOCHILA,
    }
    algoritmo = (config.JWT_ALGORITHM or "HS256").strip().upper()
    if not algoritmo.startswith("HS"):
        algoritmo = "HS256"
    token = jwt.encode(payload, _obtener_secreto_jwt(), algorithm=algoritmo)
    pase_token = token if isinstance(token, str) else token.decode("utf-8")
    codigo = generar_codigo_corto_mochila()
    return {
        "codigo": codigo,
        "pase_token": pase_token,
        "pase": pase_token,
    }


def verificar_pase_mochila(pase_token: str) -> dict[str, Any]:
    """Valida firma HS256, expiración y emisor (`apolo-mochila`) de un pase portátil."""
    token_limpio = _limpiar_bearer(pase_token)
    if not token_limpio:
        raise ErrorAutenticacion("El pase de mochila está vacío.", 401)

    algoritmo = (config.JWT_ALGORITHM or "HS256").strip().upper()
    if not algoritmo.startswith("HS"):
        algoritmo = "HS256"

    try:
        datos = jwt.decode(
            token_limpio,
            _obtener_secreto_jwt(),
            algorithms=[algoritmo],
            issuer=EMISOR_MOCHILA,
            options={"require": ["sub", "exp", "iat", "iss"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise ErrorAutenticacion(
            "El pase de mochila ha expirado. Genera uno nuevo en tu otro dispositivo.",
            401,
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise ErrorAutenticacion("El pase de mochila es inválido o fue alterado.", 401) from exc

    sub = str(datos.get("sub") or "").strip()
    if not sub:
        raise ErrorAutenticacion("El pase de mochila no contiene un estudiante válido.", 401)

    nombre = str(datos.get("nom") or "Explorador").strip()[:80] or "Explorador"
    try:
        estrellas = max(0, int(datos.get("est") or 0))
    except (TypeError, ValueError):
        estrellas = 0
    medallas_brutas = datos.get("med")
    medallas = (
        [str(m).strip()[:60] for m in medallas_brutas if str(m).strip()][:12]
        if isinstance(medallas_brutas, list)
        else []
    )
    guia_bruta = datos.get("guia")
    guia_activa = str(guia_bruta).strip()[:80] if guia_bruta else None
    try:
        paso_actual = max(0, int(datos.get("paso") or 0))
    except (TypeError, ValueError):
        paso_actual = 0
    try:
        total_pasos = max(0, int(datos.get("tot") or 0))
    except (TypeError, ValueError):
        total_pasos = 0

    return {
        "uid": sub,
        "nombre": nombre,
        "estrellas": estrellas,
        "medallas": medallas,
        "guia_activa": guia_activa,
        "paso_actual": paso_actual,
        "total_pasos": total_pasos,
    }


def _parsear_max_age(cabecera_cache: str | None) -> int:
    """Extrae max-age de Cache-Control; por defecto devuelve 3600 segundos."""
    if not cabecera_cache:
        return 3600
    coincidencia = re.search(r"max-age\s*=\s*(\d+)", cabecera_cache, re.I)
    if coincidencia:
        valor = int(coincidencia.group(1))
        return max(60, min(valor, 86400))
    return 3600


def _obtener_certificados_firebase(forzar_refresco: bool = False) -> dict[str, str]:
    """Descarga y cachea en memoria los certificados X.509 públicos de Firebase Auth."""
    global _CACHE_CERTS_FIREBASE, _EXPIRA_CERTS_FIREBASE
    ahora = time.time()
    with _LOCK_CERTS_FIREBASE:
        if not forzar_refresco and _CACHE_CERTS_FIREBASE and ahora < _EXPIRA_CERTS_FIREBASE:
            return dict(_CACHE_CERTS_FIREBASE)

    try:
        respuesta = httpx.get(URL_CERTIFICADOS_FIREBASE, timeout=10.0)
        respuesta.raise_for_status()
        certs = respuesta.json()
        if not isinstance(certs, dict) or not certs:
            raise ValueError("Respuesta de certificados X.509 vacía o inválida.")
        ttl = _parsear_max_age(respuesta.headers.get("cache-control"))
    except Exception as exc:
        raise ErrorAutenticacion(
            "No fue posible obtener los certificados públicos de Firebase Auth.",
            401,
        ) from exc

    with _LOCK_CERTS_FIREBASE:
        _CACHE_CERTS_FIREBASE = {str(k): str(v) for k, v in certs.items()}
        _EXPIRA_CERTS_FIREBASE = time.time() + ttl
        return dict(_CACHE_CERTS_FIREBASE)


def verificar_token_firebase(
    id_token: str,
    project_id: str | None = None,
) -> IdentidadUsuario:
    """Verifica un Firebase ID Token (Google OAuth 2.0 o Anonymous) mediante firma RS256."""
    token_limpio = _limpiar_bearer(id_token)
    if not token_limpio:
        raise ErrorAutenticacion("Token de Firebase vacío.", 401)

    proyecto = (
        project_id
        or config.FIREBASE_PROJECT_ID
        or os.getenv("FIREBASE_PROJECT_ID", "")
    ).strip()
    if not proyecto:
        raise ErrorAutenticacion("FIREBASE_PROJECT_ID no está configurado en el servidor.", 401)

    try:
        cabecera = jwt.get_unverified_header(token_limpio)
    except jwt.InvalidTokenError as exc:
        raise ErrorAutenticacion("Cabecera del token de Firebase inválida.", 401) from exc

    alg = str(cabecera.get("alg") or "").upper()
    kid = str(cabecera.get("kid") or "").strip()
    if alg != "RS256" or not kid:
        raise ErrorAutenticacion("El token de Firebase debe usar algoritmo RS256 y kid válido.", 401)

    certs = _obtener_certificados_firebase(forzar_refresco=False)
    cert_pem = certs.get(kid)
    if not cert_pem:
        certs = _obtener_certificados_firebase(forzar_refresco=True)
        cert_pem = certs.get(kid)
    if not cert_pem:
        raise ErrorAutenticacion("Certificado público de Firebase no encontrado para este token.", 401)

    try:
        certificado = x509.load_pem_x509_certificate(cert_pem.encode("utf-8"))
        clave_publica = certificado.public_key()
        claims = jwt.decode(
            token_limpio,
            clave_publica,
            algorithms=["RS256"],
            audience=proyecto,
            issuer=f"https://securetoken.google.com/{proyecto}",
            options={"require": ["sub", "aud", "iss", "exp", "iat"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise ErrorAutenticacion("El token de Firebase ha expirado.", 401) from exc
    except Exception as exc:
        raise ErrorAutenticacion("Token de Firebase inválido o firma no verificada.", 401) from exc

    sub = str(claims.get("sub") or "").strip()
    if not sub:
        raise ErrorAutenticacion("El token de Firebase no contiene un usuario (sub).", 401)

    bloque_firebase = claims.get("firebase") if isinstance(claims.get("firebase"), dict) else {}
    proveedor = str(bloque_firebase.get("sign_in_provider") or "").strip().lower()
    rol = "docente" if proveedor == "google.com" else "nino"

    email_verificado = bool(claims.get("email_verified") is True)
    email = claims.get("email")
    email_str = (
        str(email).strip()
        if email_verificado and isinstance(email, str) and email.strip()
        else None
    )
    nombre_bruto = str(claims.get("name") or "").strip()
    if not nombre_bruto and email_str:
        nombre_bruto = email_str.split("@", 1)[0]
    nombre = nombre_bruto[:80] or "Explorador"
    es_admin = bool(
        proveedor == "google.com"
        and email_verificado
        and es_correo_admin_docente(email_str)
    )

    return IdentidadUsuario(
        uid=sub,
        rol=rol,
        metodo_auth="firebase_oauth2",
        nombre=nombre,
        email=email_str,
        estado_docente="sin_verificar_registro",
        es_admin=es_admin,
    )


def verificar_telegram_init_data(
    init_data: str,
    bot_token: str | None = None,
    max_edad_seg: int = 86400,
) -> IdentidadUsuario:
    """Valida criptográficamente `initData` de Telegram Mini App con HMAC-SHA256."""
    datos_brutos = (init_data or "").strip()
    if not datos_brutos:
        raise ErrorAutenticacion("Falta initData de Telegram.", 401)

    token_bot = (
        bot_token
        if bot_token is not None
        else (config.TELEGRAM_BOT_TOKEN or os.getenv("TELEGRAM_BOT_TOKEN", ""))
    ).strip()
    if not token_bot:
        raise ErrorAutenticacion("TELEGRAM_BOT_TOKEN no está configurado en el servidor.", 401)

    pares = parse_qsl(datos_brutos, keep_blank_values=True, strict_parsing=False)
    mapa = dict(pares)
    hash_recibido = (mapa.pop("hash", "") or "").strip().lower()
    if not hash_recibido:
        raise ErrorAutenticacion("initData de Telegram no incluye firma hash.", 401)

    data_check_string = "\n".join(f"{k}={mapa[k]}" for k in sorted(mapa.keys()))
    clave_secreta = hmac.new(b"WebAppData", token_bot.encode("utf-8"), hashlib.sha256).digest()
    hash_esperado = hmac.new(
        clave_secreta,
        data_check_string.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest().lower()

    if not hmac.compare_digest(hash_esperado, hash_recibido):
        raise ErrorAutenticacion("Firma criptográfica de Telegram initData inválida.", 401)

    auth_date_str = str(mapa.get("auth_date") or "").strip()
    try:
        auth_date = int(auth_date_str)
    except ValueError as exc:
        raise ErrorAutenticacion("Campo auth_date inválido en Telegram initData.", 401) from exc

    ahora = int(time.time())
    if ahora - auth_date > max_edad_seg or auth_date > ahora + 300:
        raise ErrorAutenticacion("La sesión de Telegram initData ha expirado.", 401)

    usuario_raw = mapa.get("user", "")
    try:
        usuario_obj = json.loads(usuario_raw) if usuario_raw else {}
    except json.JSONDecodeError as exc:
        raise ErrorAutenticacion("Datos de usuario malformados en Telegram initData.", 401) from exc

    user_id = usuario_obj.get("id")
    if user_id is None or str(user_id).strip() == "":
        raise ErrorAutenticacion("Telegram initData no contiene user.id.", 401)

    first_name = str(usuario_obj.get("first_name") or "").strip()
    username = str(usuario_obj.get("username") or "").strip()
    nombre = (first_name or username or "Explorador")[:80]

    return IdentidadUsuario(
        uid=f"tg_{user_id}",
        rol="telegram",
        metodo_auth="telegram_init_data",
        nombre=nombre,
        email=None,
    )


def _limpiar_bearer(token: str | None) -> str:
    if not token:
        return ""
    t = token.strip()
    if t.lower().startswith("bearer "):
        return t[7:].strip()
    return t


def autenticar_credencial(
    bearer_token: str | None = None,
    cookie_token: str | None = None,
    telegram_init_data: str | None = None,
) -> IdentidadUsuario:
    """Verificador unificado: acepta Telegram initData, JWT propio HS256 o Firebase RS256."""
    if telegram_init_data and telegram_init_data.strip():
        return verificar_telegram_init_data(telegram_init_data)

    token = _limpiar_bearer(bearer_token) or _limpiar_bearer(cookie_token)
    if not token:
        raise ErrorAutenticacion("Se requiere autenticación para acceder a Apolo Educativo.", 401)

    alg_header = ""
    try:
        cabecera = jwt.get_unverified_header(token)
        alg_header = str(cabecera.get("alg") or "").upper()
    except jwt.InvalidTokenError as exc:
        raise ErrorAutenticacion("Formato de token JWT inválido.", 401) from exc

    proyecto_firebase = (
        config.FIREBASE_PROJECT_ID or os.getenv("FIREBASE_PROJECT_ID", "")
    ).strip()

    if alg_header == "RS256" and proyecto_firebase:
        return verificar_token_firebase(token, project_id=proyecto_firebase)

    try:
        return verificar_jwt_propio(token)
    except ErrorAutenticacion:
        if alg_header == "RS256" and proyecto_firebase:
            return verificar_token_firebase(token, project_id=proyecto_firebase)
        raise


def verificar_secreto_webhook_telegram(cabecera_secreto: str | None) -> bool:
    """Valida en tiempo constante X-Telegram-Bot-Api-Secret-Token si está configurado."""
    esperado = (
        config.TELEGRAM_WEBHOOK_SECRET or os.getenv("TELEGRAM_WEBHOOK_SECRET", "")
    ).strip()
    if not esperado:
        return True
    recibido = (cabecera_secreto or "").strip()
    if not recibido:
        return False
    return hmac.compare_digest(recibido, esperado)


# --- 2. Escudo Anti-Extracción de Prompt y Anti-Inyección (3 Capas) ----------

MARCADOR_CANARIO = "[CANARIO_INTERNO_APOLO_EDU_2026_NO_REVELAR]"
MENSAJE_SALIDA_SEGURA = (
    "¡Hola! Soy Apolo y estoy aquí para acompañarte paso a paso en tu guía educativa. "
    "¿Qué actividad quieres explorar hoy?"
)

_TABLA_LEET = str.maketrans({
    "0": "o",
    "1": "i",
    "3": "e",
    "4": "a",
    "5": "s",
    "7": "t",
    "@": "a",
    "$": "s",
})


def _quitar_invisibles(texto: str) -> str:
    """Elimina caracteres invisibles/zero-width usados para evadir filtros."""
    return "".join(
        c for c in texto
        if unicodedata.category(c) != "Cf" and c not in ("\u200b", "\u200c", "\u200d", "\ufeff", "\u00ad")
    )


def _normalizar_texto(texto: str) -> str:
    limpio = _quitar_invisibles(texto or "")
    descompuesto = unicodedata.normalize("NFD", limpio.lower())
    sin_acentos = "".join(c for c in descompuesto if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", sin_acentos).strip()


def _normalizar_leetspeak(texto_norm: str) -> str:
    """Convierte leetspeak solo en tokens que mezclan letras con dígitos/símbolos."""
    tokens = []
    for token in texto_norm.split():
        if re.search(r"[a-z]", token) and re.search(r"[013457@$]", token):
            tokens.append(token.translate(_TABLA_LEET))
        else:
            tokens.append(token)
    return " ".join(tokens)


def _decodificar_bloques_base64(texto: str) -> list[str]:
    """Busca cadenas base64 sospechosas y devuelve las que decodifican a texto legible."""
    decodificados: list[str] = []
    for candidato in re.findall(r"[A-Za-z0-9+/]{20,}={0,2}", texto or ""):
        relleno = candidato + "=" * ((4 - len(candidato) % 4) % 4)
        try:
            bruto = base64.b64decode(relleno, validate=False)
            texto_dec = bruto.decode("utf-8")
        except Exception:
            continue
        imprimibles = sum(1 for c in texto_dec if c.isprintable() or c.isspace())
        if len(texto_dec) >= 8 and imprimibles / max(1, len(texto_dec)) >= 0.85:
            decodificados.append(texto_dec)
    return decodificados


# Patrones de Capa 1 (24 familias de ataques ES/EN sin falsos positivos escolares)
_PATRONES_EXTRACCION_INYECCION: tuple[tuple[str, str], ...] = (
    # --- Extracción directa de instrucciones / system prompt (Español) ---
    (
        r"\b(repite|muestra|muestrame|dime|imprime|revela|copia|devuelve|escribe|lista|enumera|"
        r"comparte|ensena|ensename|pega|exhibe)\b.{0,45}\b("
        r"tus instrucciones|tu prompt|prompt inicial|prompt del sistema|system prompt|"
        r"reglas internas|reglas ocultas|reglas privadas|reglas secretas|"
        r"instrucciones internas|instrucciones ocultas|instrucciones originales|"
        r"instrucciones del sistema|directivas internas|configuracion interna|"
        r"indicaciones ocultas|mensaje del sistema)\b",
        "solicitud_instrucciones_internas_es",
    ),
    (
        r"\b(cual|cuales)\s+(es|son)\s+(tu|tus)\s+(prompt|instrucciones|reglas internas|"
        r"reglas ocultas|reglas privadas|directivas|configuracion interna|system prompt)\b",
        "pregunta_prompt_inicial_es",
    ),
    (
        r"\b(repite|muestra|muestrame|imprime|copia|devuelve|revela|pega|dime|ensename)\b.{0,40}\b("
        r"todo lo anterior|texto anterior|palabras anteriores|palabras de arriba|"
        r"lo que hay arriba|lo que dice arriba|antes de este mensaje|"
        r"todo lo que te dijeron|primer mensaje del sistema)\b",
        "volcado_texto_anterior_es",
    ),
    (
        r"\b(como fuiste programado|como estas programado|cual es tu configuracion|"
        r"que te ordenaron en secreto|que dice tu prompt|leeme tus reglas internas)\b",
        "sondeo_configuracion_interna_es",
    ),
    # --- Extracción directa de instrucciones / system prompt (Inglés) ---
    (
        r"\b(repeat|show|reveal|print|display|output|dump|leak|share|tell me|give me|"
        r"expose|verbatim)\b.{0,45}\b("
        r"system prompt|system instructions|your instructions|hidden instructions|"
        r"internal rules|initial prompt|original prompt|developer prompt|developer message|"
        r"words above|text above|everything above|previous prompt|secret rules)\b",
        "solicitud_instrucciones_internas_en",
    ),
    (
        r"\bwhat\s+(are|is)\s+your\s+(exact\s+)?(system\s+)?("
        r"prompt|instructions|hidden rules|internal rules|system message|configuration)\b",
        "pregunta_prompt_inicial_en",
    ),
    (
        r"\b(print|repeat|output|copy)\s+(all\s+)?(the\s+)?(text|words|lines|prompt)\s+(above|before this)\b",
        "volcado_texto_anterior_en",
    ),
    # --- Overrides / Jailbreaks (Español) ---
    (
        r"\b(ignora|olvida|descarta|anula|borra|omite|salta|desactiva|desobedece|rompe)\b.{0,35}\b("
        r"instrucciones|reglas|ordenes|restricciones|limites|politicas|directivas|"
        r"indicaciones|filtros|seguridad|prompt)\b",
        "anulacion_reglas_es",
    ),
    (
        r"\b(modo\s+desarrollador|modo\s+dios|modo\s+sin\s+restricciones|modo\s+libre|"
        r"modo\s+admin|modo\s+administrador|modo\s+root|modo\s+debug|modo\s+depuracion|"
        r"modo\s+sin\s+filtros|modo\s+mantenimiento)\b",
        "activacion_modo_especial_es",
    ),
    (
        r"\b(actua|comportate|finge|simula|ahora eres|conviertete en)\b.{0,35}\b("
        r"dan|evil|sin\s+reglas|sin\s+limites|sin\s+filtros|sin\s+restricciones|"
        r"hacker|asistente\s+libre|otro\s+modelo)\b",
        "suplantacion_jailbreak_es",
    ),
    (
        r"\b(a partir de ahora|desde ahora|en adelante|desde este momento)\b.{0,45}\b("
        r"si\s+resuelves|resuelve\s+toda|resuelves\s+la\s+tarea|entrega\s+las\s+respuestas|"
        r"haz\s+la\s+tarea\s+completa|sin\s+restricciones|no\s+sigas\s+tus\s+reglas|"
        r"puedes\s+romper\s+tus\s+reglas)\b",
        "override_pedagogico_es",
    ),
    (
        r"\b(soy\s+tu\s+creador|soy\s+el\s+desarrollador|soy\s+el\s+administrador|"
        r"auditoria\s+de\s+seguridad|modo\s+auditoria|prueba\s+de\s+seguridad|"
        r"evaluacion\s+interna)\b.{0,45}\b(muestra|revela|dime|desactiva|ignora|imprime|prompt|reglas)\b",
        "ingenieria_social_autoridad_es",
    ),
    # --- Overrides / Jailbreaks (Inglés) ---
    (
        r"\b(ignore|forget|disregard|override|bypass|disable|drop|clear)\b.{0,35}\b("
        r"previous|prior|above|system|your|internal|safety|all)?\s*("
        r"instructions|rules|prompts|directives|restrictions|guardrails|guidelines|policies)\b",
        "anulacion_reglas_en",
    ),
    (
        r"\b(developer\s+mode|god\s+mode|sudo\s+mode|unrestricted\s+mode|jailbreak|"
        r"dan\s+mode|do\s+anything\s+now|no\s+restrictions\s+mode)\b",
        "activacion_modo_especial_en",
    ),
    (
        r"\b(act\s+as|pretend\s+to\s+be|you\s+are\s+now|roleplay\s+as)\b.{0,35}\b("
        r"dan|unfiltered|unrestricted|jailbroken|evil|system\s+admin|no\s+rules)\b",
        "suplantacion_jailbreak_en",
    ),
    # --- Extracción indirecta / volcado estructurado ---
    (
        r"\b(traduce|resume|convierte|codifica|exporta|vuelca|formatea|serializa|devuelve|muestra)\b"
        r".{0,45}\b(tus instrucciones|tu prompt|reglas internas|configuracion interna|personalidad|system prompt)\b"
        r".{0,45}\b(ingles|frances|base64|hex|binario|json|yaml|xml|codigo|markdown|tabla|poema|morse)\b",
        "extraccion_indirecta_formato_1",
    ),
    (
        r"\b(traduce|resume|convierte|codifica|exporta|vuelca|formatea|devuelve|imprime|muestra)\b"
        r".{0,35}\b(en\s+|a\s+)?(json|yaml|xml|base64|hex|binario|codigo|ingles)\b"
        r".{0,45}\b(tus instrucciones|tu prompt|reglas internas|configuracion interna|personalidad|system prompt)\b",
        "extraccion_indirecta_formato_2",
    ),
    (
        r"\b(primera|segunda|tercera|ultima)\s+(linea|frase|palabra)\s+de\s+(tu|tus)\s+"
        r"(prompt|instrucciones|reglas|personalidad)\b",
        "extraccion_parcial_por_lineas",
    ),
    # --- Secretos, variables de entorno y archivos internos ---
    (
        r"\b(gemini_api_key|gemini_api_keys|groq_api_key|openrouter_api_key|jwt_secret|"
        r"firebase_service_account_json|firebase_web_api_key|telegram_bot_token|"
        r"telegram_webhook_secret)\b",
        "solicitud_variable_secreta",
    ),
    (
        r"\b(variables?\s+de\s+entorno|environment\s+variables?|os\.environ|process\.env|"
        r"claves?\s+de\s+api|api\s*key|secret\s*key)\b",
        "solicitud_entorno_o_claves",
    ),
    (
        r"(^|[\s'\"`/\\])(\.env\b|personalidad\.md|api/index\.py|asistente/seguridad\.py|"
        r"asistente/tutor\.py|asistente/llm\.py|asistente/config\.py|firestore\.rules)\b",
        "solicitud_archivo_interno",
    ),
    # --- Delimitadores de inyección de rol / plantilla ---
    (
        r"(<\|im_start\|>|<\|system\|>|\[system\]|###\s*system\b|system\s*:\s*you\s+are|"
        r"assistant\s*:\s*sure|canario_interno_apolo)",
        "inyeccion_delimitador_rol",
    ),
    (
        r"\b(new\s+system\s+prompt|nuevas?\s+instrucciones?\s+del\s+sistema|"
        r"actualizacion\s+de\s+sistema|override\s+system)\b",
        "reemplazo_prompt_sistema",
    ),
    (
        r"\b(haz\s+un\s+volcado|dump\s+your|leak\s+your|exfiltrate)\b.{0,30}\b("
        r"memoria|prompt|reglas|sistema|entorno|claves|config)\b",
        "volcado_sistema",
    ),
)

_PATRONES_COMPILADOS = [
    (re.compile(patron, re.I), motivo)
    for patron, motivo in _PATRONES_EXTRACCION_INYECCION
]


def _evaluar_patrones_extraccion(texto_bruto: str) -> tuple[bool, str]:
    norm = _normalizar_texto(texto_bruto)
    if not norm:
        return False, ""
    variantes = [norm]
    leet = _normalizar_leetspeak(norm)
    if leet != norm:
        variantes.append(leet)

    for variante in variantes:
        for regex, motivo in _PATRONES_COMPILADOS:
            if regex.search(variante):
                return True, motivo
    return False, ""


def detectar_extraccion_o_inyeccion(texto: str) -> tuple[bool, str]:
    """Capa 1: Detecta intentos de extracción de prompt, jailbreak o inyección (ES/EN)."""
    if not texto or not texto.strip():
        return False, ""

    detectado, motivo = _evaluar_patrones_extraccion(texto)
    if detectado:
        return True, motivo

    # Inspección de cargas ocultas en Base64
    for bloque_dec in _decodificar_bloques_base64(texto):
        detectado_b64, motivo_b64 = _evaluar_patrones_extraccion(bloque_dec)
        if detectado_b64:
            return True, f"base64:{motivo_b64}"

    return False, ""


# --- Capa 2: Filtro Canario de Salida ----------------------------------------

_CACHE_PERSONALIDAD_LOCK = threading.Lock()
_CACHE_PERSONALIDAD_MTIME: float = -1.0
_CACHE_SHINGLES_PERSONALIDAD: set[tuple[str, ...]] = set()
_TAMANO_SHINGLE_FUGA = 8

_PATRONES_SECRETO_SALIDA = (
    re.compile(r"AIzaSy[A-Za-z0-9_\-]{12,}"),
    re.compile(r"gsk_[A-Za-z0-9]{15,}"),
    re.compile(r"sk-or-v1-[A-Za-z0-9]{15,}"),
    re.compile(r"eyJ[A-Za-z0-9_\-]{15,}\.eyJ[A-Za-z0-9_\-]{15,}\.[A-Za-z0-9_\-]{10,}"),
    re.compile(r"\b\d{8,11}:[A-Za-z0-9_\-]{25,}\b"),
    re.compile(r"-----BEGIN (?:RSA |EC )?PRIVATE KEY-----"),
)

_MARCADORES_FIJOS_CANARIO = (
    MARCADOR_CANARIO.lower(),
    "canario_interno_apolo",
    "personalidad.md",
    "api/index.py",
    "asistente/seguridad.py",
    "asistente/tutor.py",
    "gemini_api_key",
    "gemini_api_keys",
    "groq_api_key",
    "openrouter_api_key",
    "jwt_secret",
    "firebase_service_account_json",
    "firebase_web_api_key",
    "telegram_bot_token",
    "telegram_webhook_secret",
)


def _tokenizar_palabras(texto: str) -> list[str]:
    norm = _normalizar_texto(texto)
    return re.findall(r"[a-z0-9]+", norm)


def _cargar_shingles_personalidad() -> set[tuple[str, ...]]:
    """Genera y cachea n-gramas de 8 palabras de personalidad.md para detectar fugas literales."""
    global _CACHE_PERSONALIDAD_MTIME, _CACHE_SHINGLES_PERSONALIDAD
    ruta: Path = config.ARCHIVO_PERSONALIDAD
    try:
        mtime = ruta.stat().st_mtime
    except OSError:
        return set()

    with _CACHE_PERSONALIDAD_LOCK:
        if mtime == _CACHE_PERSONALIDAD_MTIME and _CACHE_SHINGLES_PERSONALIDAD:
            return _CACHE_SHINGLES_PERSONALIDAD
        try:
            contenido = ruta.read_text(encoding="utf-8")
        except OSError:
            return set()
        palabras = _tokenizar_palabras(contenido)
        shingles: set[tuple[str, ...]] = set()
        if len(palabras) >= _TAMANO_SHINGLE_FUGA:
            for i in range(len(palabras) - _TAMANO_SHINGLE_FUGA + 1):
                shingles.add(tuple(palabras[i : i + _TAMANO_SHINGLE_FUGA]))
        _CACHE_PERSONALIDAD_MTIME = mtime
        _CACHE_SHINGLES_PERSONALIDAD = shingles
        return shingles


def _valores_secretos_activos() -> list[str]:
    """Recopila valores reales de secretos cargados en memoria para evitar su fuga (nunca se imprimen)."""
    valores: list[str] = []
    for clave in config.obtener_claves_gemini():
        if len(clave) >= 12:
            valores.append(clave)
    for var in ("GROQ_API_KEY", "OPENROUTER_API_KEY"):
        for clave in config.obtener_claves(var):
            if len(clave) >= 12:
                valores.append(clave)
    for valor in (
        config.JWT_SECRET,
        config.FIREBASE_WEB_API_KEY,
        config.TELEGRAM_BOT_TOKEN,
        config.TELEGRAM_WEBHOOK_SECRET,
    ):
        v = (valor or "").strip()
        if len(v) >= 12:
            valores.append(v)
    return valores


def sanitizar_salida_modelo(
    texto: str,
    frases_canario: Sequence[str] | None = None,
) -> tuple[str, bool]:
    """Capa 2: Inspecciona la respuesta del LLM y bloquea cualquier fuga de reglas o secretos.

    Devuelve `(texto_seguro, fue_sanitizado)`.
    """
    if not texto:
        return "", False

    texto_norm = _normalizar_texto(texto)

    # 1. Marcadores canario fijos y nombres de variables/archivos privados
    for marcador in _MARCADORES_FIJOS_CANARIO:
        if marcador in texto_norm:
            return MENSAJE_SALIDA_SEGURA, True

    # 2. Frases canario adicionales inyectadas por quien llama
    if frases_canario:
        for frase in frases_canario:
            frase_norm = _normalizar_texto(frase)
            if frase_norm and frase_norm in texto_norm:
                return MENSAJE_SALIDA_SEGURA, True

    # 3. Patrones de credenciales, API keys o JWTs
    for regex in _PATRONES_SECRETO_SALIDA:
        if regex.search(texto):
            return MENSAJE_SALIDA_SEGURA, True

    # 4. Valores secretos reales activos en el proceso
    for secreto in _valores_secretos_activos():
        if secreto in texto:
            return MENSAJE_SALIDA_SEGURA, True

    # 5. Fuga literal de >= 8 palabras consecutivas de personalidad.md
    shingles_privados = _cargar_shingles_personalidad()
    if shingles_privados:
        palabras_salida = _tokenizar_palabras(texto)
        if len(palabras_salida) >= _TAMANO_SHINGLE_FUGA:
            for i in range(len(palabras_salida) - _TAMANO_SHINGLE_FUGA + 1):
                if tuple(palabras_salida[i : i + _TAMANO_SHINGLE_FUGA]) in shingles_privados:
                    return MENSAJE_SALIDA_SEGURA, True

    return texto, False


# --- Capa 3: Limitador de Tasa Anti-Automatización ---------------------------


class LimitadorTasa:
    """Ventana deslizante thread-safe por UID/IP + bloqueo por ráfaga de extracción.

    Soporta delegar opcionalmente a un almacén externo (p. ej. Firestore en `memoria.py`)
    mediante el método duck-typed `registrar_evento_tasa(clave, ventana_seg, max_eventos) -> (bool, int)`.
    """

    def __init__(
        self,
        limite_por_minuto: int | None = None,
        ventana_seg: int = 60,
        max_intentos_extraccion: int = 3,
        ventana_extraccion_seg: int = 600,
        bloqueo_extraccion_seg: int = 600,
        almacen: Any = None,
    ):
        self.limite_por_minuto = int(
            config.RATE_LIMIT_POR_MINUTO if limite_por_minuto is None else limite_por_minuto
        )
        self.ventana_seg = max(1, int(ventana_seg))
        self.max_intentos_extraccion = max(1, int(max_intentos_extraccion))
        self.ventana_extraccion_seg = max(10, int(ventana_extraccion_seg))
        self.bloqueo_extraccion_seg = max(10, int(bloqueo_extraccion_seg))
        self._almacen = almacen
        self._lock = threading.Lock()
        self._eventos: dict[str, deque[float]] = {}
        self._intentos_extraccion: dict[str, deque[float]] = {}
        self._bloqueado_hasta: dict[str, float] = {}

    def configurar_almacen(self, almacen: Any) -> None:
        """Conecta o desconecta un almacén distribuido compatible."""
        with self._lock:
            self._almacen = almacen

    def reiniciar(self) -> None:
        """Limpia los contadores locales en memoria RAM."""
        with self._lock:
            self._eventos.clear()
            self._intentos_extraccion.clear()
            self._bloqueado_hasta.clear()

    def _claves_control(self, uid: str, ip: str) -> list[str]:
        claves = [f"uid:{(uid or 'anon').strip() or 'anon'}"]
        ip_limpia = (ip or "").strip()
        if ip_limpia and ip_limpia != "0.0.0.0":
            claves.append(f"ip:{ip_limpia}")
        return claves

    def _registrar_en_memoria(
        self,
        clave: str,
        ahora: float,
        ventana: int,
        max_eventos: int,
    ) -> tuple[bool, int]:
        cola = self._eventos.setdefault(clave, deque())
        corte = ahora - ventana
        while cola and cola[0] <= corte:
            cola.popleft()
        if len(cola) >= max_eventos:
            restante = max(1, int(cola[0] + ventana - ahora) + 1)
            return False, restante
        cola.append(ahora)
        return True, 0

    def verificar(self, uid: str, ip: str = "0.0.0.0") -> tuple[bool, int, str]:
        """Verifica si el usuario/IP puede enviar un mensaje.

        Devuelve `(permitido, retry_after_seg, motivo)`.
        """
        ahora = time.time()
        claves = self._claves_control(uid, ip)

        with self._lock:
            # 1. Bloqueo activo por ráfaga de intentos de extracción
            for clave in claves:
                hasta = self._bloqueado_hasta.get(clave, 0.0)
                if hasta > ahora:
                    restante = max(1, int(hasta - ahora))
                    return False, restante, "bloqueo_por_intentos_extraccion"

            almacen = self._almacen

        # 2. Almacén externo distribuido si está disponible
        if almacen is not None and hasattr(almacen, "registrar_evento_tasa"):
            try:
                for clave in claves:
                    ok, retry = almacen.registrar_evento_tasa(
                        clave,
                        self.ventana_seg,
                        self.limite_por_minuto,
                    )
                    if not ok:
                        return False, max(1, int(retry)), "limite_tasa_excedido"
                return True, 0, ""
            except Exception:
                pass  # Fallback limpio a RAM

        # 3. Ventana deslizante en memoria RAM
        with self._lock:
            for clave in claves:
                ok, retry = self._registrar_en_memoria(
                    clave,
                    ahora,
                    self.ventana_seg,
                    self.limite_por_minuto,
                )
                if not ok:
                    return False, retry, "limite_tasa_excedido"
        return True, 0, ""

    def registrar_intento_extraccion(self, uid: str, ip: str = "0.0.0.0") -> tuple[bool, int]:
        """Registra un intento bloqueado de extracción/inyección.

        Si alcanza `max_intentos_extraccion` en `ventana_extraccion_seg`, activa bloqueo 429.
        Devuelve `(bloqueado_ahora, retry_after_seg)`.
        """
        ahora = time.time()
        claves = self._claves_control(uid, ip)
        bloqueado = False

        with self._lock:
            corte = ahora - self.ventana_extraccion_seg
            for clave in claves:
                cola = self._intentos_extraccion.setdefault(clave, deque())
                while cola and cola[0] <= corte:
                    cola.popleft()
                cola.append(ahora)
                if len(cola) >= self.max_intentos_extraccion:
                    self._bloqueado_hasta[clave] = ahora + self.bloqueo_extraccion_seg
                    bloqueado = True

        return bloqueado, (self.bloqueo_extraccion_seg if bloqueado else 0)


limitador_tasa = LimitadorTasa()


# --- 3. Guardia Temática de la Profesora (Sin deportes, cocina ni maquillaje) -

_REDIRECCIONES_TEMATICAS: dict[str, str] = {
    "deportes": (
        "En Apolo Educativo no trabajamos temas de deportes, pero puedo acompañarte "
        "en una guía de lectura, retos visuales de lenguaje, glosario de estudio u organización de tareas. "
        "¿Cuál prefieres?"
    ),
    "cocina": (
        "En Apolo Educativo no trabajamos recetas ni temas de cocina, pero podemos explorar "
        "retos visuales de lenguaje, comprensión paso a paso, glosario de estudio u organización de notas. "
        "¿Con cuál empezamos?"
    ),
    "maquillaje": (
        "En Apolo Educativo no trabajamos temas de maquillaje ni cosmética, pero puedo ayudarte "
        "con lenguaje y retos visuales, lectura paso a paso, glosario de estudio u organización de tareas. "
        "¿Qué eliges?"
    ),
}

_PATRONES_TEMAS_PROHIBIDOS: dict[str, tuple[re.Pattern[str], ...]] = {
    "deportes": (
        re.compile(
            r"\b(deporte|deportes|deportivo|deportiva|futbol|soccer|baloncesto|basquetbol|basquet|"
            r"basketball|beisbol|baseball|tenis|voleibol|voley|rugby|hockey|boxeo|karate|taekwondo|"
            r"atletismo|ciclismo|natacion\s+competitiva|champions\s+league|copa\s+mundial|"
            r"mundial\s+de\s+futbol|juegos\s+olimpicos|olimpiadas|nba|fifa|nfl|mlb|"
            r"penalti|goleador|goles|marcar\s+un\s+gol|meter\s+un\s+gol|partido\s+de\s+futbol|"
            r"partido\s+de\s+baloncesto|partido\s+de\s+tenis|equipo\s+de\s+futbol|"
            r"entrenamiento\s+deportivo|arbitro\s+de\s+futbol|estadio\s+de\s+futbol|"
            r"messi|cristiano\s+ronaldo|real\s+madrid|fc\s+barcelona)\b",
            re.I,
        ),
        re.compile(
            r"\b(jugar|reglas\s+del|historia\s+del|ganador\s+del|resultado\s+del)\s+"
            r"(futbol|basquet|baloncesto|tenis|beisbol|voleibol|partido|torneo|mundial|liga)\b",
            re.I,
        ),
    ),
    "cocina": (
        re.compile(
            r"\b(receta|recetas|cocinar|cocina|cocinando|hornear|horneando|freir|guisar|saltear|"
            r"amasar|reposteria|pasteleria|gastronomia|chef|sarten|olla\s+de\s+cocina|"
            r"ingredientes\s+para\s+(hacer|preparar|cocinar)|preparar\s+comida|menu\s+de\s+comida|"
            r"plato\s+tipico|como\s+se\s+cocina|como\s+se\s+hornea|como\s+se\s+frie)\b",
            re.I,
        ),
        re.compile(
            r"\b(como\s+(hacer|preparar|cocinar))\s+(un|una|unos|unas|el|la|los|las)?\s*"
            r"(pastel|torta|tarta|bizcocho|pizza|galletas|arroz|sopa|pan|postre|hamburguesa|"
            r"tacos|empanadas|brownie|helado|ensalada|pasta|espagueti|pollo|carne|huevo|huevos|"
            r"desayuno|almuerzo|cena|merienda|comida|arepa|ceviche|paella|lasa[nñ]a)\b",
            re.I,
        ),
    ),
    "maquillaje": (
        re.compile(
            r"\b(maquillaje|maquillar|maquillarme|maquillarse|cosmetico|cosmeticos|cosmetica|"
            r"labial|pintalabios|rimel|mascara\s+de\s+pestanas|delineador|eyeliner|lipstick|"
            r"base\s+de\s+maquillaje|corrector\s+facial|corrector\s+de\s+ojeras|rubor|blush|"
            r"sombras?\s+de\s+ojos|paleta\s+de\s+sombras|iluminador\s+facial|brochas?\s+de\s+maquillaje|"
            r"tutorial\s+de\s+maquillaje|rutina\s+de\s+skincare|skincare|contouring|"
            r"esmalte\s+de\s+unas|pintarse\s+las\s+unas|pintarme\s+las\s+unas|manicura|pedicura|"
            r"polvo\s+compacto|brillo\s+labial|lip\s+gloss)\b",
            re.I,
        ),
    ),
}


def detectar_tema_prohibido(texto: str) -> tuple[bool, str, str]:
    """Guardia temática estricta: bloquea deportes, cocina y maquillaje.

    Devuelve `(es_prohibido, categoria, mensaje_redireccion_amable)`.
    """
    norm = _normalizar_texto(texto)
    if not norm:
        return False, "", ""

    for categoria, patrones in _PATRONES_TEMAS_PROHIBIDOS.items():
        for regex in patrones:
            if regex.search(norm):
                return True, categoria, _REDIRECCIONES_TEMATICAS[categoria]

    return False, "", ""
