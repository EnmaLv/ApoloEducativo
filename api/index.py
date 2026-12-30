"""API FastAPI Serverless para Apolo Educativo (Vercel + ejecución local).

Expone `app` con todos los endpoints requeridos por la PWA neuro-amigable y el
webhook del bot/Mini-App de Telegram:
- `GET /api/salud` (solo configuración pública no sensible)
- `POST /api/auth/invitado` (acceso 1-toque modo niño con JWT + cookie HttpOnly)
- `POST /api/auth/oauth` (verificación Firebase OAuth 2.0 o Telegram initData)
- `GET /api/guias`, `GET /api/guias/{guia_id}`, `POST /api/guias`
- `GET /api/progreso`, `POST /api/progreso/reiniciar`
- `POST /api/chat` (flujo paso a paso con escudo, estrellas y persistencia)
- `POST /api/voz` (audio multipart o base64 -> Gemini STT -> tutor paso a paso)
- `POST /api/telegram/webhook` (webhook verificado con secreto en tiempo constante)
"""
from __future__ import annotations

import base64
from collections import OrderedDict
import html
import json
import os
import re
import threading
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

from fastapi import Body, Depends, FastAPI, Form, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import edge_tts

from asistente import config, seguridad
from asistente.canales.telegram import (
    MAPA_BOTON_A_GUIA,
    TEXTO_AMIGABLE_POR_ACCION,
    procesar_update_telegram,
)
from asistente.guias import (
    crear_guia_compartible,
    estructurar_guia_con_ia,
    guia_ya_estructurada,
    listar_guias,
    obtener_guia,
)
from asistente.llm import CadenaLLM, ErrorLLM
from asistente.memoria import ErrorFirestore, MEDALLAS_POR_ESTRELLAS, MemoriaEducativa, obtener_memoria
from asistente.notificaciones import enviar_solicitud_aprobacion_docente
from asistente.registro import registrar
from asistente.seguridad import (
    ErrorAutenticacion,
    ErrorLimiteTasa,
    IdentidadUsuario,
    autenticar_credencial,
    emitir_codigo_mochila,
    emitir_jwt_sesion,
    es_correo_admin_docente,
    normalizar_codigo_mochila,
    obtener_correo_admin_docente,
    verificar_pase_mochila,
    verificar_secreto_webhook_telegram,
    verificar_telegram_init_data,
    verificar_token_decision_docente,
    verificar_token_firebase,
)
from asistente.tutor import (
    BOTONES_CHAT_LIBRE,
    BOTONES_PASO_ESTANDAR,
    BOTONES_TEMAS_SEGUROS,
    RespuestaTutor,
    TutorPedagogico,
)
from asistente.voz.texto import para_hablar

NOMBRE_COOKIE_SESION = "apolo_sesion"
MAX_AUDIO_BYTES = 6 * 1024 * 1024  # 6 MB límite razonable para notas de voz

# --- Modelos Pydantic de entrada ---------------------------------------------


class SolicitudInvitado(BaseModel):
    """Petición opcional para acceso 1-toque en Modo Niño."""

    nombre: str = Field(default="Explorador", max_length=80)
    uid_previo: str | None = Field(default=None, max_length=80)


class SolicitudOAuth(BaseModel):
    """Intercambio de credenciales Firebase OAuth 2.0 o Telegram Mini App initData."""

    id_token: str | None = None
    telegram_init_data: str | None = None
    nombre: str | None = Field(default=None, max_length=80)
    rol_solicitado: str | None = Field(default=None, max_length=24)


class SolicitudReiniciarProgreso(BaseModel):
    """Petición opcional para reiniciar progreso conservando estrellas."""

    guia_id: str | None = None


class SolicitudRestaurarMochila(BaseModel):
    """Código corto (`AP-XXXX`), pase JWT firmado o URL `?pase=...` para restaurar progreso."""

    codigo_o_pase: str = Field(min_length=4, max_length=2048)


class SolicitudChat(BaseModel):
    """Mensaje o toque de botón enviado desde la PWA o cliente web."""

    mensaje: str = Field(default="", max_length=2000)
    accion_boton: str | None = Field(default=None, max_length=64)
    guia_id: str | None = Field(default=None, max_length=80)
    via: str = Field(default="pwa", max_length=32)
    modo: str = Field(default="guia", max_length=24)


class SolicitudTTS(BaseModel):
    """Solicitud de síntesis de voz neuronal humana (es-PE-CamilaNeural)."""

    texto: str = Field(min_length=1, max_length=500)
    ritmo: str = Field(default="normal", max_length=16)
    voz: str | None = Field(default=None, max_length=64)


class SolicitudEstructurarGuia(BaseModel):
    """Entrada flexible del docente (idea libre o borrador de pasos) para pulir con IA."""

    idea_docente: str | None = Field(default=None, max_length=1500)
    titulo: str | None = Field(default=None, max_length=120)
    ambito: str | None = Field(default=None, max_length=40)
    descripcion_corta: str | None = Field(default=None, max_length=220)
    icono: str | None = Field(default=None, max_length=16)
    nivel_neuro: str | None = Field(default=None, max_length=120)
    pasos: list[Any] | None = Field(default=None, max_length=10)


class SolicitudCrearGuia(SolicitudEstructurarGuia):
    """Datos para crear y publicar una guía educativa compartible en redes."""

    usar_ia: bool | None = Field(default=None)
    firebase_id_token: str | None = Field(default=None, max_length=4096)


class SolicitudAccesoDocente(BaseModel):
    """Solicitud opcional con nota para pedir o reenviar aprobación docente al creador."""

    nota: str = Field(default="", max_length=300)


class SolicitudDecisionAdminDocente(BaseModel):
    """Decisión emitida por el creador desde el panel de administración docente."""

    uid: str = Field(min_length=1, max_length=120)
    email: str = Field(default="", max_length=160)
    nombre: str = Field(default="Docente", max_length=80)
    decision: str = Field(min_length=4, max_length=24)
    nota: str = Field(default="", max_length=300)


# --- Inicialización de aplicación y servicios compartidos --------------------


def _crear_app() -> FastAPI:
    aplicacion = FastAPI(
        title="Apolo Educativo API",
        description="API serverless neuro-amigable para acompañamiento educativo paso a paso.",
        version="1.0.0",
    )

    origenes_cors = [
        "http://localhost:8000",
        "http://127.0.0.1:8000",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ]
    if config.PUBLIC_APP_URL and config.PUBLIC_APP_URL not in origenes_cors:
        origenes_cors.append(config.PUBLIC_APP_URL)

    aplicacion.add_middleware(
        CORSMiddleware,
        allow_origins=origenes_cors,
        allow_origin_regex=r"https://.*\.vercel\.app",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Conectar almacén de rate-limit al iniciar la app
    memoria_inicial = obtener_memoria()
    seguridad.limitador_tasa.configurar_almacen(memoria_inicial)

    aplicacion.state.memoria = memoria_inicial
    aplicacion.state.llm = None
    aplicacion.state.tutor = None
    aplicacion.state.telegram_http_client = None
    aplicacion.state.telegram_transport = None
    aplicacion.state.cooldown_solicitud_docente = {}
    aplicacion.state.cooldown_solicitud_lock = threading.Lock()
    return aplicacion


app = _crear_app()


_ETIQUETAS_CAMPOS_VALIDACION: dict[str, str] = {
    "idea_docente": "la idea de la actividad",
    "titulo": "el título",
    "descripcion_corta": "la descripción corta",
    "ambito": "el ámbito",
    "pasos": "los pasos",
    "texto": "el texto",
    "mensaje": "el mensaje",
    "nombre": "el nombre",
    "guia_id": "el identificador de la guía",
    "consigna": "la consigna del paso",
    "codigo_o_pase": "el código o pase de mochila",
    "rol_solicitado": "el rol solicitado",
    "nota": "la nota de solicitud",
    "decision": "la decisión",
    "uid": "el identificador de usuario",
    "email": "el correo electrónico",
}


def _formatear_error_validacion_espanol(errores: list[dict[str, Any]]) -> str:
    """Convierte errores Pydantic/FastAPI en un mensaje claro en español."""
    if not errores:
        return "Algunos datos enviados no son válidos. Revisa el formulario e intenta de nuevo."
    mensajes: list[str] = []
    for err in errores[:3]:
        loc = err.get("loc") or ()
        partes_loc = [str(p) for p in loc if str(p) not in ("body", "query", "path")]
        campo_clave = partes_loc[-1] if partes_loc else ""
        etiqueta = _ETIQUETAS_CAMPOS_VALIDACION.get(campo_clave, campo_clave or "los datos enviados")
        tipo = str(err.get("type") or "")
        ctx = err.get("ctx") or {}
        if tipo == "missing":
            mensajes.append(f"Falta completar {etiqueta}.")
        elif tipo == "string_too_short":
            minimo = ctx.get("min_length", 2)
            mensajes.append(f"{etiqueta.capitalize()} debe tener al menos {minimo} caracteres.")
        elif tipo == "string_too_long":
            maximo = ctx.get("max_length", 120)
            mensajes.append(f"{etiqueta.capitalize()} supera el máximo de {maximo} caracteres.")
        elif tipo == "too_short":
            minimo = ctx.get("min_length", 1)
            if campo_clave == "pasos":
                mensajes.append("La guía debe incluir entre 3 y 5 micro-pasos cortos.")
            else:
                mensajes.append(f"{etiqueta.capitalize()} necesita al menos {minimo} elemento(s).")
        elif tipo == "too_long":
            maximo = ctx.get("max_length", 5)
            mensajes.append(f"{etiqueta.capitalize()} admite como máximo {maximo} elemento(s).")
        elif tipo == "json_invalid":
            mensajes.append("El formato de los datos enviados no es un JSON válido.")
        else:
            mensajes.append(f"Revisa {etiqueta}: el valor ingresado no es válido.")
    return " ".join(mensajes)


@app.exception_handler(RequestValidationError)
async def _manejar_error_validacion(_request: Request, exc: RequestValidationError) -> JSONResponse:
    """Devuelve siempre un `detail` string limpio en español en errores HTTP 422."""
    errores = [dict(e) for e in exc.errors()]
    return JSONResponse(
        status_code=422,
        content={"detail": _formatear_error_validacion_espanol(errores)},
    )


@app.exception_handler(ErrorLimiteTasa)
async def _manejar_error_limite_tasa(_request: Request, exc: ErrorLimiteTasa) -> JSONResponse:
    """Convierte cualquier ErrorLimiteTasa en HTTP 429 con Retry-After estándar."""
    return JSONResponse(
        status_code=429,
        headers={"Retry-After": str(exc.retry_after_seg)},
        content={
            "detail": exc.mensaje,
            "retry_after_seg": exc.retry_after_seg,
        },
    )


def _obtener_memoria_activa() -> MemoriaEducativa:
    mem = getattr(app.state, "memoria", None)
    if mem is None:
        mem = obtener_memoria()
        app.state.memoria = mem
        seguridad.limitador_tasa.configurar_almacen(mem)
    return mem


def _obtener_llm_activo() -> CadenaLLM:
    llm = getattr(app.state, "llm", None)
    if llm is None:
        llm = CadenaLLM()
        app.state.llm = llm
    return llm


def _obtener_tutor_activo() -> TutorPedagogico:
    tutor = getattr(app.state, "tutor", None)
    if tutor is None:
        tutor = TutorPedagogico(
            llm=_obtener_llm_activo(),
            limitador=seguridad.limitador_tasa,
        )
        app.state.tutor = tutor
    return tutor


# --- Utilidades de HTTP, cookies e identidad ---------------------------------


def _extraer_ip(request: Request) -> str:
    reenviada = request.headers.get("x-forwarded-for", "")
    if reenviada:
        primera = reenviada.split(",", 1)[0].strip()
        if primera:
            return primera
    real_ip = request.headers.get("x-real-ip", "").strip()
    if real_ip:
        return real_ip
    if request.client and request.client.host:
        return str(request.client.host)
    return "0.0.0.0"


def _es_peticion_https(request: Request) -> bool:
    if config.ES_VERCEL:
        return True
    proto = (request.headers.get("x-forwarded-proto") or "").strip().lower()
    if proto == "https":
        return True
    return str(request.url.scheme).lower() == "https"


def _establecer_cookie_sesion(response: Response, request: Request, token: str) -> None:
    response.set_cookie(
        key=NOMBRE_COOKIE_SESION,
        value=token,
        httponly=True,
        samesite="lax",
        secure=_es_peticion_https(request),
        max_age=max(3600, int(config.JWT_EXP_HORAS * 3600)),
        path="/",
    )


def _sanitizar_uid_invitado_previo(uid_previo: str | None) -> str | None:
    """Permite reusar únicamente UIDs de invitado (`nino_<alfanum>`) para evitar suplantación."""
    if not uid_previo:
        return None
    candidato = str(uid_previo).strip()
    if re.fullmatch(r"nino_[a-zA-Z0-9_-]{6,40}", candidato):
        return candidato
    return None


def obtener_usuario_actual(request: Request) -> IdentidadUsuario:
    """Dependencia unificada de autenticación (Bearer JWT, cookie HttpOnly o Telegram initData)."""
    auth_header = request.headers.get("authorization")
    cookie_token = request.cookies.get(NOMBRE_COOKIE_SESION)
    telegram_init_data = request.headers.get("x-telegram-init-data")
    try:
        return autenticar_credencial(
            bearer_token=auth_header,
            cookie_token=cookie_token,
            telegram_init_data=telegram_init_data,
        )
    except ErrorAutenticacion as exc:
        raise HTTPException(status_code=exc.codigo_http, detail=exc.mensaje) from exc


def _verificar_limite_tasa_endpoint(
    clave_uid: str,
    *,
    ip: str,
    mensaje: str = "Demasiadas peticiones seguidas. Espera unos segundos antes de volver a intentarlo.",
) -> None:
    """Aplica control de tasa deslizante por UID/IP y lanza ErrorLimiteTasa (HTTP 429)."""
    permitido, retry_after, motivo_tasa = _obtener_tutor_activo().limitador.verificar(
        clave_uid,
        ip=ip,
    )
    if not permitido:
        registrar("tasa_excedida", uid=clave_uid, motivo=motivo_tasa, retry_after=retry_after)
        raise ErrorLimiteTasa(mensaje, retry_after_seg=retry_after)


def obtener_docente_autenticado(
    request: Request,
    usuario: IdentidadUsuario = Depends(obtener_usuario_actual),
) -> IdentidadUsuario:
    """Restringe la creación y estructuración de guías a docentes aprobados con Google OAuth 2.0."""
    if usuario.rol != "docente":
        if usuario.estado_docente == "pendiente":
            raise HTTPException(
                status_code=403,
                detail="Tu solicitud de acceso docente está pendiente de aprobación por el administrador.",
            )
        if usuario.estado_docente == "rechazado":
            raise HTTPException(
                status_code=403,
                detail="Tu solicitud de acceso docente no fue aprobada.",
            )
        raise HTTPException(
            status_code=403,
            detail="Solo los docentes autenticados con Google (OAuth 2.0) pueden crear guías educativas.",
        )

    if usuario.estado_docente == "sin_verificar_registro":
        raw_bearer = (
            seguridad._limpiar_bearer(request.headers.get("authorization"))
            or seguridad._limpiar_bearer(request.cookies.get(NOMBRE_COOKIE_SESION))
            or None
        )
        if not (
            es_correo_admin_docente(usuario.email)
            or _obtener_memoria_activa().docente_esta_aprobado(
                usuario.uid,
                usuario.email,
                id_token=raw_bearer,
            )
        ):
            raise HTTPException(
                status_code=403,
                detail="Tu cuenta docente aún no ha sido aprobada por el administrador.",
            )
    return usuario


def obtener_admin_docente(
    usuario: IdentidadUsuario = Depends(obtener_usuario_actual),
) -> IdentidadUsuario:
    """Restringe el panel de aprobación docente exclusivamente al creador autorizado."""
    if usuario.metodo_auth != "firebase_oauth2" or not (
        usuario.es_admin or es_correo_admin_docente(usuario.email)
    ):
        raise HTTPException(
            status_code=403,
            detail="Solo el administrador autorizado puede gestionar solicitudes de acceso docente.",
        )
    return usuario


# --- Flujo pedagógico compartido (/api/chat y /api/voz) ----------------------


def _respuesta_estrellas_api(
    estado: dict[str, Any],
    guia_id: str | None,
) -> RespuestaTutor:
    estrellas = max(0, int(estado.get("estrellas") or 0))
    medallas = list(estado.get("medallas") or [])
    paso = max(1, int(estado.get("paso_actual") or 1))
    total = max(3, min(5, int(estado.get("total_pasos") or 3)))

    if estrellas == 0:
        mensaje = (
            "Todavía tienes 0 estrellas, ¡pero estás a un solo paso de ganar la primera! "
            "Cuando termines un paso, toca «Ya hice este paso»."
        )
        visual = "✨ 0 estrellas • Tu primera chispa te espera 🌟"
    elif estrellas == 1:
        mensaje = "¡Llevas 1 estrella brillante! Lo estás haciendo con mucha calma y valentía. ¿Seguimos?"
        visual = f"⭐ x1 | Medallas: {', '.join(medallas) if medallas else '¡Muy pronto!'}"
    else:
        mensaje = f"¡Increíble esfuerzo! Ya reuniste {estrellas} estrellas avanzando paso a paso."
        visual = f"🌟 x{estrellas} | Medallas: {', '.join(medallas) if medallas else 'En camino'}"

    return RespuestaTutor(
        mensaje_corto=mensaje,
        texto_voz=para_hablar(mensaje),
        reto_visual=visual,
        botones_sugeridos=BOTONES_PASO_ESTANDAR if guia_id else BOTONES_TEMAS_SEGUROS,
        paso_actual=paso,
        total_pasos=total,
        esperando_confirmacion=bool(estado.get("esperando_confirmacion", True)),
        gana_estrella=False,
        estrellas_totales=estrellas,
        mensaje_logro="",
        guia_id=guia_id,
        bloqueado_seguridad=False,
        categoria_evento="estrellas",
    )


def _procesar_turno_chat(
    *,
    usuario: IdentidadUsuario,
    mensaje: str,
    accion_boton: str | None,
    guia_id: str | None,
    via: str,
    ip: str,
    transcripcion: str | None = None,
    modo: str = "guia",
) -> dict[str, Any]:
    """Ejecuta el ciclo completo de conversación pedagógica y persistencia."""
    memoria = _obtener_memoria_activa()
    tutor = _obtener_tutor_activo()

    estado, historial = memoria.obtener_sesion_completa(usuario.uid, limite_historial=12)
    cambios_previos: dict[str, Any] = {}
    if usuario.nombre and not estado.get("nombre"):
        estado["nombre"] = usuario.nombre
        estado["rol"] = usuario.rol
        cambios_previos["nombre"] = usuario.nombre
        cambios_previos["rol"] = usuario.rol

    accion_norm = (accion_boton or "").strip().lower() or None
    guia_id_solicitada = (guia_id or "").strip() or None
    modo_norm = (modo or "guia").strip().lower() or "guia"
    es_modo_libre = modo_norm == "chat" or (via or "").strip().lower() == "chat_libre"

    # Si el usuario tocó un botón de tema seguro (ej. "guia_lenguaje"), abrir esa guía
    if accion_norm in MAPA_BOTON_A_GUIA and not guia_id_solicitada:
        guia_id_solicitada = MAPA_BOTON_A_GUIA[accion_norm]
        accion_norm = None
        es_modo_libre = False

    guia: dict[str, Any] | None = None
    if es_modo_libre:
        guia_id_efectiva: str | None = None
    else:
        guia_id_efectiva = guia_id_solicitada or estado.get("guia_activa")

        if guia_id_solicitada and guia_id_solicitada != estado.get("guia_activa"):
            guia = obtener_guia(guia_id_solicitada, memoria=memoria)
            if guia is not None:
                total_guia = max(3, min(5, len(guia.get("pasos") or []) or 3))
                cambios_guia = {
                    "guia_activa": guia["id"],
                    "paso_actual": 1,
                    "total_pasos": total_guia,
                    "esperando_confirmacion": False,
                    "tema_actual": guia.get("titulo", ""),
                }
                estado.update(cambios_guia)
                cambios_previos.update(cambios_guia)
                guia_id_efectiva = guia["id"]
        elif guia_id_efectiva:
            guia = obtener_guia(str(guia_id_efectiva), memoria=memoria)

    # Botón rápido de celebración de estrellas sin alterar el paso actual
    if accion_norm in ("mis_estrellas", "ver_estrellas"):
        permitido, retry_after, motivo_tasa = tutor.limitador.verificar(usuario.uid, ip=ip)
        if not permitido:
            registrar("tasa_excedida", uid=usuario.uid, motivo=motivo_tasa, retry_after=retry_after)
            raise ErrorLimiteTasa(
                "Has enviado muchos mensajes seguidos. Espera un momento y seguimos paso a paso.",
                retry_after_seg=retry_after,
            )
        if cambios_previos:
            estado = memoria.guardar_estado_usuario(usuario.uid, cambios_previos)
        respuesta_estrellas = _respuesta_estrellas_api(estado, guia_id_efectiva)
        progreso = dict(estado)
        progreso["nueva_medalla"] = None
        return {
            "respuesta": respuesta_estrellas.a_dict(),
            "progreso": progreso,
            "transcripcion": transcripcion,
        }

    # Botón de reinicio de guía conservando estrellas
    if accion_norm == "reiniciar_guia":
        estado = memoria.limpiar_conversacion(usuario.uid, conservar_estrellas=True)
        historial = []
        cambios_previos = {}
        if guia is not None:
            total_guia = max(3, min(5, len(guia.get("pasos") or []) or 3))
            cambios_guia = {
                "guia_activa": guia["id"],
                "paso_actual": 1,
                "total_pasos": total_guia,
                "esperando_confirmacion": False,
                "tema_actual": guia.get("titulo", ""),
            }
            estado.update(cambios_guia)
            cambios_previos.update(cambios_guia)

    texto_mensaje = (mensaje or "").strip()
    if not texto_mensaje and accion_norm:
        texto_mensaje = TEXTO_AMIGABLE_POR_ACCION.get(accion_norm, "Quiero continuar paso a paso.")
    elif not texto_mensaje and guia is not None:
        texto_mensaje = f"Quiero empezar la guía {guia.get('titulo', '')} paso a paso."
    elif not texto_mensaje:
        texto_mensaje = "Hola Apolo, quiero practicar paso a paso."

    estado_para_tutor = dict(estado)
    if es_modo_libre:
        estado_para_tutor["guia_id"] = None
    elif guia_id_efectiva and not estado_para_tutor.get("guia_id"):
        estado_para_tutor["guia_id"] = guia_id_efectiva

    respuesta = tutor.responder(
        uid=usuario.uid,
        mensaje=texto_mensaje,
        accion_boton=accion_norm,
        historial=historial,
        estado_sesion=estado_para_tutor,
        guia=guia,
        ip=ip,
        modo_libre=es_modo_libre,
    )

    if es_modo_libre:
        respuesta.gana_estrella = False
        respuesta.mensaje_logro = ""
        respuesta.estrellas_totales = max(0, int(estado.get("estrellas") or 0))

    nueva_medalla: str | None = None
    # Persistir estado, estrellas e historial en una sola operación (jamás guardar payloads bloqueados)
    if not respuesta.bloqueado_seguridad:
        gana_estrella_efectiva = bool(respuesta.gana_estrella and not es_modo_libre)
        progreso_actualizado, medalla = memoria.registrar_turno_completo(
            usuario.uid,
            cambios_estado={
                "nombre": usuario.nombre or estado.get("nombre") or "Explorador",
                "rol": usuario.rol,
                "guia_activa": estado.get("guia_activa") if es_modo_libre else respuesta.guia_id,
                "paso_actual": estado.get("paso_actual", 0) if es_modo_libre else respuesta.paso_actual,
                "total_pasos": estado.get("total_pasos", 0) if es_modo_libre else respuesta.total_pasos,
                "esperando_confirmacion": (
                    bool(estado.get("esperando_confirmacion", False))
                    if es_modo_libre
                    else respuesta.esperando_confirmacion
                ),
                "tema_actual": (
                    estado.get("tema_actual") or "Chat libre educativo"
                    if es_modo_libre
                    else ((guia or {}).get("titulo") or estado.get("tema_actual") or "")
                ),
            },
            sumar_estrellas=1 if gana_estrella_efectiva else 0,
            mensajes_nuevos=[
                {
                    "rol": "usuario",
                    "texto": texto_mensaje,
                    "via": via,
                    "meta": {"paso": respuesta.paso_actual},
                },
                {
                    "rol": "asistente",
                    "texto": respuesta.mensaje_corto,
                    "via": via,
                    "meta": {"paso": respuesta.paso_actual},
                },
            ],
        )
        if gana_estrella_efectiva:
            respuesta.estrellas_totales = int(
                progreso_actualizado.get("estrellas", respuesta.estrellas_totales)
            )
            if isinstance(medalla, str) and medalla.strip():
                nueva_medalla = medalla.strip()
    else:
        if cambios_previos:
            progreso_actualizado = memoria.guardar_estado_usuario(usuario.uid, cambios_previos)
        else:
            progreso_actualizado = dict(estado)

    progreso_actualizado["nueva_medalla"] = nueva_medalla

    return {
        "respuesta": respuesta.a_dict(),
        "progreso": progreso_actualizado,
        "transcripcion": transcripcion,
    }


# --- Endpoints públicos y de autenticación -----------------------------------


@app.get("/api/salud")
def salud() -> dict[str, Any]:
    """Devuelve estado del servicio y únicamente configuración pública no sensible."""
    project_id = (config.FIREBASE_PROJECT_ID or os.getenv("FIREBASE_PROJECT_ID", "")).strip()
    api_key = (config.FIREBASE_WEB_API_KEY or os.getenv("FIREBASE_WEB_API_KEY", "")).strip()
    auth_domain = (config.FIREBASE_AUTH_DOMAIN or os.getenv("FIREBASE_AUTH_DOMAIN", "")).strip()
    if project_id and not auth_domain:
        auth_domain = f"{project_id}.firebaseapp.com"

    firebase_habilitado = bool(project_id and api_key)
    telegram_habilitado = bool(
        (config.TELEGRAM_BOT_TOKEN or os.getenv("TELEGRAM_BOT_TOKEN", "")).strip()
    )
    public_app_url = (config.PUBLIC_APP_URL or os.getenv("PUBLIC_APP_URL", "")).strip().rstrip("/")

    return {
        "estado": "ok",
        "servicio": "Apolo Educativo",
        "modo_tutor": config.MODO_TUTOR or "paso_a_paso",
        "firebase_publico": {
            "habilitado": firebase_habilitado,
            "projectId": project_id if firebase_habilitado else "",
            "apiKey": api_key if firebase_habilitado else "",
            "authDomain": auth_domain if firebase_habilitado else "",
        },
        "telegram_habilitado": telegram_habilitado,
        "public_app_url": public_app_url,
        "requiere_aprobacion_docente": True,
    }


@app.post("/api/auth/invitado")
def auth_invitado(
    request: Request,
    response: Response,
    datos: SolicitudInvitado | None = Body(default=None),
) -> dict[str, Any]:
    """Acceso 1-toque para Modo Niño: emite JWT HS256 y cookie HttpOnly."""
    nombre = ((datos.nombre if datos else "") or "Explorador").strip()[:80] or "Explorador"
    uid_seguro = _sanitizar_uid_invitado_previo(datos.uid_previo if datos else None)

    token = emitir_jwt_sesion(
        uid=uid_seguro,
        rol="nino",
        nombre=nombre,
        metodo_origen="invitado_1toque",
    )
    identidad = seguridad.verificar_jwt_propio(token)

    memoria = _obtener_memoria_activa()
    progreso = memoria.guardar_estado_usuario(
        identidad.uid,
        {"nombre": identidad.nombre, "rol": identidad.rol},
    )

    _establecer_cookie_sesion(response, request, token)
    return {
        "token": token,
        "usuario": identidad.a_dict(),
        "progreso": progreso,
    }


@app.post("/api/auth/oauth")
def auth_oauth(
    request: Request,
    response: Response,
    datos: SolicitudOAuth,
) -> dict[str, Any]:
    """Verifica Firebase OAuth 2.0 o Telegram Mini App initData y emite sesión JWT."""
    ip = _extraer_ip(request)
    _verificar_limite_tasa_endpoint(
        f"oauth_{ip}",
        ip=ip,
        mensaje="Demasiados intentos de inicio de sesión. Espera unos segundos antes de volver a intentarlo.",
    )
    try:
        if datos.telegram_init_data and datos.telegram_init_data.strip():
            identidad = verificar_telegram_init_data(datos.telegram_init_data)
        elif datos.id_token and datos.id_token.strip():
            identidad = verificar_token_firebase(datos.id_token)
        else:
            raise HTTPException(
                status_code=400,
                detail="Debes proporcionar id_token de Firebase o telegram_init_data de Telegram.",
            )
    except ErrorAutenticacion as exc:
        raise HTTPException(status_code=exc.codigo_http, detail=exc.mensaje) from exc

    rol_solicitado = (datos.rol_solicitado or "").strip().lower() or None
    nombre_final = identidad.nombre
    if datos.nombre and datos.nombre.strip() and identidad.nombre == "Explorador":
        nombre_final = datos.nombre.strip()[:80]

    memoria = _obtener_memoria_activa()
    notificacion_enviada = False

    if rol_solicitado == "nino" or identidad.rol != "docente":
        rol_final = (
            "telegram"
            if (identidad.rol == "telegram" and rol_solicitado != "nino")
            else "nino"
        )
        estado_docente = "no_solicitado"
        es_admin = False
    elif es_correo_admin_docente(identidad.email):
        rol_final = "docente"
        estado_docente = "aprobado"
        es_admin = True
        memoria.guardar_solicitud_docente(
            uid=identidad.uid,
            email=identidad.email or obtener_correo_admin_docente(),
            nombre=nombre_final,
            estado="aprobado",
            decidido_por=identidad.email or obtener_correo_admin_docente(),
            id_token=datos.id_token,
        )
    else:
        registro = memoria.obtener_solicitud_docente(
            identidad.uid,
            id_token=datos.id_token,
        )
        if registro and registro.get("estado") == "aprobado":
            rol_final = "docente"
            estado_docente = "aprobado"
            es_admin = False
        elif registro and registro.get("estado") == "rechazado":
            rol_final = "nino"
            estado_docente = "rechazado"
            es_admin = False
        else:
            era_nueva = registro is None
            if era_nueva:
                memoria.guardar_solicitud_docente(
                    uid=identidad.uid,
                    email=identidad.email or "sin-correo@google",
                    nombre=nombre_final,
                    estado="pendiente",
                    id_token=datos.id_token,
                )
                info_envio = enviar_solicitud_aprobacion_docente(
                    uid=identidad.uid,
                    email=identidad.email or "",
                    nombre=nombre_final,
                )
                notificacion_enviada = bool(info_envio.get("enviado"))
            rol_final = "nino"
            estado_docente = "pendiente"
            es_admin = False

    identidad = IdentidadUsuario(
        uid=identidad.uid,
        rol=rol_final,
        metodo_auth=identidad.metodo_auth,
        nombre=nombre_final,
        email=identidad.email,
        estado_docente=estado_docente,
        es_admin=es_admin,
    )

    token = emitir_jwt_sesion(
        uid=identidad.uid,
        rol=identidad.rol,
        nombre=identidad.nombre,
        metodo_origen=identidad.metodo_auth,
        email=identidad.email,
        estado_docente=estado_docente,
        es_admin=es_admin,
    )

    progreso = memoria.guardar_estado_usuario(
        identidad.uid,
        {"nombre": identidad.nombre, "rol": identidad.rol},
    )

    _establecer_cookie_sesion(response, request, token)
    return {
        "token": token,
        "usuario": identidad.a_dict(),
        "progreso": progreso,
        "estado_docente": estado_docente,
        "es_admin": es_admin,
        "notificacion_enviada": notificacion_enviada,
    }


# --- Endpoints de aprobación y gestión docente -------------------------------


_HEADERS_HTML_DECISION_DOCENTE: dict[str, str] = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
}


def _config_firebase_publico() -> dict[str, Any]:
    """Lee la configuración pública de Firebase Auth (sin secretos) para vistas HTML."""
    project_id = (config.FIREBASE_PROJECT_ID or os.getenv("FIREBASE_PROJECT_ID", "")).strip()
    api_key = (config.FIREBASE_WEB_API_KEY or os.getenv("FIREBASE_WEB_API_KEY", "")).strip()
    auth_domain = (config.FIREBASE_AUTH_DOMAIN or os.getenv("FIREBASE_AUTH_DOMAIN", "")).strip()
    if project_id and not auth_domain:
        auth_domain = f"{project_id}.firebaseapp.com"
    habilitado = bool(project_id and api_key)
    return {
        "habilitado": habilitado,
        "projectId": project_id if habilitado else "",
        "apiKey": api_key if habilitado else "",
        "authDomain": auth_domain if habilitado else "",
    }


def _url_app_publica() -> str:
    return (
        config.PUBLIC_APP_URL
        or os.getenv("PUBLIC_APP_URL", "")
        or "https://apolo-educativo.vercel.app"
    ).strip().rstrip("/")


def _renderizar_html_docente(
    *,
    titulo: str,
    badge: str,
    color_badge: str,
    cuerpo_interno: str,
) -> str:
    titulo_esc = html.escape(titulo)
    badge_esc = html.escape(badge)
    return f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{titulo_esc} · Apolo Educativo</title>
</head>
<body style="margin:0;padding:24px 16px;min-height:100vh;box-sizing:border-box;background:#F7F6F2;color:#1C1917;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;display:flex;align-items:center;justify-content:center;">
  <main style="width:100%;max-width:520px;background:#FFFFFF;border:1px solid #E7E5DF;border-radius:18px;padding:30px 26px;box-shadow:0 10px 30px rgba(28,25,23,0.07);">
    <div style="display:inline-block;font-size:12px;font-weight:700;letter-spacing:0.06em;text-transform:uppercase;color:{color_badge};background:#FAF9F5;border:1px solid #ECEAE3;padding:5px 10px;border-radius:999px;margin-bottom:14px;">
      {badge_esc}
    </div>
    {cuerpo_interno}
  </main>
</body>
</html>"""


@app.post("/api/docentes/solicitar")
def solicitar_acceso_docente(
    request: Request,
    response: Response,
    datos: SolicitudAccesoDocente | None = Body(default=None),
    usuario: IdentidadUsuario = Depends(obtener_usuario_actual),
) -> dict[str, Any]:
    """Permite a un usuario autenticado con Google solicitar o reenviar su aprobación docente."""
    if usuario.metodo_auth != "firebase_oauth2" or not (usuario.email or "").strip():
        raise HTTPException(
            status_code=403,
            detail="Debes iniciar sesión con tu cuenta de Google para solicitar acceso como docente.",
        )

    memoria = _obtener_memoria_activa()
    fb_token = (request.headers.get("X-Firebase-Id-Token") or "").strip() or None
    nota_raw = datos.nota if datos else ""
    nota = "".join(
        ch
        for ch in str(nota_raw or "")
        if (ch >= " " and ch != "\x7f") or ch == "\t"
    )
    nota = " ".join(nota.split()).strip()[:300]
    if re.search(r"https?://", nota, re.IGNORECASE):
        raise HTTPException(
            status_code=422,
            detail="La nota breve no debe incluir enlaces web; escribe únicamente tu escuela, grado o materia.",
        )

    if es_correo_admin_docente(usuario.email) or memoria.docente_esta_aprobado(
        usuario.uid,
        usuario.email,
        id_token=fb_token,
    ):
        es_admin = es_correo_admin_docente(usuario.email)
        nuevo_token = emitir_jwt_sesion(
            uid=usuario.uid,
            rol="docente",
            nombre=usuario.nombre,
            metodo_origen=usuario.metodo_auth,
            email=usuario.email,
            estado_docente="aprobado",
            es_admin=es_admin,
        )
        nueva_identidad = seguridad.verificar_jwt_propio(nuevo_token)
        memoria.guardar_estado_usuario(usuario.uid, {"rol": "docente"})
        _establecer_cookie_sesion(response, request, nuevo_token)
        return {
            "token": nuevo_token,
            "usuario": nueva_identidad.a_dict(),
            "estado_docente": "aprobado",
            "es_admin": es_admin,
            "notificacion": {
                "enviado": False,
                "canal": "ya_aprobado",
                "destinatario": obtener_correo_admin_docente(),
            },
        }

    # Cooldown anti-spam de 60 segundos por UID
    lock_cd = getattr(app.state, "cooldown_solicitud_lock", None)
    cooldowns = getattr(app.state, "cooldown_solicitud_docente", None)
    if cooldowns is None:
        cooldowns = {}
        app.state.cooldown_solicitud_docente = cooldowns
    if lock_cd is None:
        lock_cd = threading.Lock()
        app.state.cooldown_solicitud_lock = lock_cd

    ahora_mono = time.monotonic()
    with lock_cd:
        ultimo = cooldowns.get(usuario.uid)
        if ultimo is not None and (ahora_mono - ultimo) < 60.0:
            espera = max(1, int(60.0 - (ahora_mono - ultimo)))
            raise ErrorLimiteTasa(
                f"Ya enviamos tu solicitud recientemente. Espera {espera} segundos antes de volver a intentarlo.",
                retry_after_seg=espera,
            )
        cooldowns[usuario.uid] = ahora_mono

    memoria.guardar_solicitud_docente(
        uid=usuario.uid,
        email=usuario.email or "",
        nombre=usuario.nombre,
        estado="pendiente",
        nota=nota,
        id_token=fb_token,
    )
    info_envio = enviar_solicitud_aprobacion_docente(
        uid=usuario.uid,
        email=usuario.email or "",
        nombre=usuario.nombre,
        nota=nota,
    )

    nuevo_token = emitir_jwt_sesion(
        uid=usuario.uid,
        rol="nino",
        nombre=usuario.nombre,
        metodo_origen=usuario.metodo_auth,
        email=usuario.email,
        estado_docente="pendiente",
        es_admin=False,
    )
    nueva_identidad = seguridad.verificar_jwt_propio(nuevo_token)
    _establecer_cookie_sesion(response, request, nuevo_token)
    return {
        "token": nuevo_token,
        "usuario": nueva_identidad.a_dict(),
        "estado_docente": "pendiente",
        "es_admin": False,
        "notificacion": {
            "enviado": bool(info_envio.get("enviado")),
            "canal": str(info_envio.get("canal") or "ninguno"),
            "destinatario": str(info_envio.get("destinatario") or obtener_correo_admin_docente()),
        },
    }


@app.post("/api/docentes/estado")
def consultar_estado_docente(
    request: Request,
    response: Response,
    usuario: IdentidadUsuario = Depends(obtener_usuario_actual),
) -> dict[str, Any]:
    """Re-consulta en vivo si el administrador ya aprobó al usuario y sincroniza su sesión JWT."""
    memoria = _obtener_memoria_activa()
    fb_token = (request.headers.get("X-Firebase-Id-Token") or "").strip() or None

    if es_correo_admin_docente(usuario.email):
        estado_actual = "aprobado"
        rol_actual = "docente"
        es_admin = True
    else:
        registro = memoria.obtener_solicitud_docente(usuario.uid, id_token=fb_token)
        estado_actual = (
            str(registro.get("estado") or "no_solicitado").strip().lower()
            if registro
            else "no_solicitado"
        )
        es_admin = False
        if estado_actual == "aprobado":
            rol_actual = "docente"
        elif usuario.rol == "telegram":
            rol_actual = "telegram"
        else:
            rol_actual = "nino"

    nuevo_token = emitir_jwt_sesion(
        uid=usuario.uid,
        rol=rol_actual,
        nombre=usuario.nombre,
        metodo_origen=usuario.metodo_auth,
        email=usuario.email,
        estado_docente=estado_actual,
        es_admin=es_admin,
    )
    nueva_identidad = seguridad.verificar_jwt_propio(nuevo_token)
    if rol_actual != usuario.rol:
        memoria.guardar_estado_usuario(usuario.uid, {"rol": rol_actual})
    _establecer_cookie_sesion(response, request, nuevo_token)
    return {
        "token": nuevo_token,
        "usuario": nueva_identidad.a_dict(),
        "estado_docente": estado_actual,
        "es_admin": es_admin,
    }


@app.get("/api/docentes/decidir", response_class=HTMLResponse)
def confirmar_decision_docente_vista(
    token: str = Query(..., min_length=10, max_length=4096),
) -> HTMLResponse:
    """Muestra pantalla segura de confirmación antes de aplicar la aprobación o rechazo docente."""
    url_app = html.escape(_url_app_publica(), quote=True)
    try:
        claims = verificar_token_decision_docente(token)
    except ErrorAutenticacion as exc:
        pagina_err = _renderizar_html_docente(
            titulo="Enlace inválido o expirado",
            badge="Apolo Educativo · Enlace vencido",
            color_badge="#DC2626",
            cuerpo_interno=(
                '<h1 style="margin:0 0 12px 0;font-size:22px;line-height:1.3;">Enlace inválido o expirado</h1>'
                f'<p style="margin:0 0 22px 0;font-size:15px;line-height:1.6;color:#44403C;">{html.escape(exc.mensaje)}</p>'
                f'<a href="{url_app}" style="display:inline-block;background:#1C1917;color:#FFFFFF;text-decoration:none;font-weight:700;padding:12px 20px;border-radius:10px;">Volver a Apolo Educativo</a>'
            ),
        )
        return HTMLResponse(
            content=pagina_err,
            status_code=401,
            headers=_HEADERS_HTML_DECISION_DOCENTE,
        )

    nombre_esc = html.escape(str(claims.get("nombre") or "Docente"))
    email_esc = html.escape(str(claims.get("email") or "Sin correo registrado"))
    nota_raw = str(claims.get("nota") or "").strip()
    nota_esc = html.escape(nota_raw)
    decision = str(claims.get("decision") or "aprobado")
    token_esc = html.escape(token, quote=True)

    bloque_nota = ""
    if nota_esc:
        bloque_nota = (
            '<p style="margin:8px 0 0 0;padding-top:8px;border-top:1px solid #ECEAE3;font-size:14px;color:#57534E;">'
            f'<strong style="color:#1C1917;">Nota:</strong> {nota_esc}</p>'
        )

    if decision == "aprobado":
        titulo = "Confirmar aprobación docente"
        color_primario = "#15803D"
        texto_boton = "✅ Confirmar aprobación como Docente"
        texto_secundario = "❌ Prefiero rechazar esta solicitud"
        valor_secundario = "rechazado"
    else:
        titulo = "Confirmar rechazo de solicitud"
        color_primario = "#DC2626"
        texto_boton = "❌ Confirmar rechazo de solicitud"
        texto_secundario = "✅ Prefiero aprobar como Docente"
        valor_secundario = "aprobado"

    fb_cfg = _config_firebase_publico()
    campo_fb_token = ""
    bloque_script_fb = ""
    if fb_cfg["habilitado"]:
        campo_fb_token = (
            '\n      <input type="hidden" name="firebase_id_token" id="fb-id-token" value="">'
            '\n      <input type="hidden" id="accion-override-js" value="">'
        )
        fb_config_json = json.dumps(
            {
                "apiKey": fb_cfg["apiKey"],
                "authDomain": fb_cfg["authDomain"],
                "projectId": fb_cfg["projectId"],
            }
        ).replace("</", "<\\/")
        admin_email_json = json.dumps(obtener_correo_admin_docente()).replace("</", "<\\/")
        decision_json = json.dumps(decision).replace("</", "<\\/")
        bloque_script_fb = f"""
    <p id="fb-auth-estado" style="display:none;margin:14px 0 0 0;font-size:13px;line-height:1.5;color:#44403C;"></p>
    <script src="https://www.gstatic.com/firebasejs/10.12.5/firebase-app-compat.js"></script>
    <script src="https://www.gstatic.com/firebasejs/10.12.5/firebase-auth-compat.js"></script>
    <script>
      (function () {{
        var fbConfig = {fb_config_json};
        var adminEmail = {admin_email_json};
        var defaultDecision = {decision_json};
        var form = document.getElementById("form-decidir-docente");
        var tokenInput = document.getElementById("fb-id-token");
        var accionHidden = document.getElementById("accion-override-js");
        var estadoEl = document.getElementById("fb-auth-estado");
        if (!form || !tokenInput) return;

        function inicializarFirebase() {{
          if (typeof firebase === "undefined") {{
            throw new Error("No se pudo cargar Firebase Auth. Recarga la página e intenta de nuevo.");
          }}
          if (!firebase.apps || !firebase.apps.length) {{
            firebase.initializeApp(fbConfig);
          }}
          return firebase.auth();
        }}

        function cargarScript(src) {{
          return new Promise(function (resolve, reject) {{
            var s = document.createElement("script");
            s.src = src;
            s.onload = resolve;
            s.onerror = function () {{ reject(new Error("No se pudo cargar la librería de Google Auth.")); }};
            document.head.appendChild(s);
          }});
        }}

        async function asegurarFirebase() {{
          if (typeof firebase === "undefined") {{
            await cargarScript("https://www.gstatic.com/firebasejs/10.12.5/firebase-app-compat.js");
            await cargarScript("https://www.gstatic.com/firebasejs/10.12.5/firebase-auth-compat.js");
          }}
          return inicializarFirebase();
        }}

        try {{
          if (typeof firebase !== "undefined") {{
            inicializarFirebase();
          }}
        }} catch (_e) {{}}

        form.addEventListener("submit", async function (ev) {{
          if (tokenInput.value) return;
          ev.preventDefault();
          var accionElegida = (ev.submitter && ev.submitter.value) ? ev.submitter.value : defaultDecision;
          var botones = form.querySelectorAll("button[type='submit']");
          botones.forEach(function (b) {{ b.disabled = true; }});
          if (estadoEl) {{
            estadoEl.style.display = "block";
            estadoEl.style.color = "#44403C";
            estadoEl.textContent = "Verificando tu cuenta de administrador con Google...";
          }}
          try {{
            var auth = await asegurarFirebase();
            var user = auth.currentUser;
            if (!user || !user.email || user.email.toLowerCase() !== adminEmail) {{
              var provider = new firebase.auth.GoogleAuthProvider();
              provider.setCustomParameters({{ prompt: "select_account", login_hint: adminEmail }});
              var cred = await auth.signInWithPopup(provider);
              user = cred && cred.user ? cred.user : auth.currentUser;
            }}
            if (!user || !user.email || user.email.toLowerCase() !== adminEmail) {{
              throw new Error("Debes confirmar usando la cuenta de administrador autorizada (" + adminEmail + ").");
            }}
            var idToken = await user.getIdToken(true);
            tokenInput.value = idToken;
            if (accionHidden) {{
              accionHidden.name = "accion_override";
              accionHidden.value = accionElegida;
            }}
            form.submit();
          }} catch (err) {{
            botones.forEach(function (b) {{ b.disabled = false; }});
            if (estadoEl) {{
              estadoEl.style.display = "block";
              estadoEl.style.color = "#DC2626";
              estadoEl.textContent = (err && err.message) ? err.message : "No se pudo verificar la cuenta de administrador.";
            }}
          }}
        }});
      }})();
    </script>"""

    cuerpo = f"""
    <h1 style="margin:0 0 10px 0;font-size:22px;line-height:1.3;">{html.escape(titulo)}</h1>
    <p style="margin:0 0 18px 0;font-size:15px;line-height:1.6;color:#44403C;">
      Revisa los datos de la cuenta y confirma tu decisión para actualizar sus permisos en Apolo Educativo.
    </p>
    <section style="background:#FAF9F5;border:1px solid #ECEAE3;border-radius:12px;padding:16px;margin-bottom:22px;">
      <p style="margin:0;font-size:14px;color:#57534E;"><strong style="color:#1C1917;">Nombre:</strong> {nombre_esc}</p>
      <p style="margin:8px 0 0 0;padding-top:8px;border-top:1px solid #ECEAE3;font-size:14px;color:#57534E;"><strong style="color:#1C1917;">Correo:</strong> {email_esc}</p>
      {bloque_nota}
    </section>
    <form id="form-decidir-docente" method="post" action="/api/docentes/decidir" style="display:flex;flex-direction:column;gap:12px;">
      <input type="hidden" name="token" value="{token_esc}">{campo_fb_token}
      <button type="submit" name="accion_override" value="{decision}" style="width:100%;cursor:pointer;border:none;background:{color_primario};color:#FFFFFF;font-weight:700;font-size:16px;padding:14px 20px;border-radius:12px;">
        {texto_boton}
      </button>
      <button type="submit" name="accion_override" value="{valor_secundario}" style="width:100%;cursor:pointer;border:1px solid #D6D3CB;background:#FFFFFF;color:#44403C;font-weight:600;font-size:14px;padding:11px 16px;border-radius:10px;">
        {texto_secundario}
      </button>
    </form>{bloque_script_fb}
    """
    pagina = _renderizar_html_docente(
        titulo=titulo,
        badge="Apolo Educativo · Verificación Docente",
        color_badge=color_primario,
        cuerpo_interno=cuerpo,
    )
    return HTMLResponse(
        content=pagina,
        status_code=200,
        headers=_HEADERS_HTML_DECISION_DOCENTE,
    )


@app.post("/api/docentes/decidir", response_class=HTMLResponse)
def aplicar_decision_docente_vista(
    request: Request,
    token: str = Form(...),
    accion_override: str | None = Form(default=None),
    firebase_id_token: str | None = Form(default=None),
) -> HTMLResponse:
    """Aplica la decisión firmada (aprobado o rechazado) y muestra página HTML de confirmación."""
    url_app = html.escape(_url_app_publica(), quote=True)
    try:
        claims = verificar_token_decision_docente(token)
    except ErrorAutenticacion as exc:
        pagina_err = _renderizar_html_docente(
            titulo="Enlace inválido o expirado",
            badge="Apolo Educativo · Enlace vencido",
            color_badge="#DC2626",
            cuerpo_interno=(
                '<h1 style="margin:0 0 12px 0;font-size:22px;line-height:1.3;">Enlace inválido o expirado</h1>'
                f'<p style="margin:0 0 22px 0;font-size:15px;line-height:1.6;color:#44403C;">{html.escape(exc.mensaje)}</p>'
                f'<a href="{url_app}" style="display:inline-block;background:#1C1917;color:#FFFFFF;text-decoration:none;font-weight:700;padding:12px 20px;border-radius:10px;">Volver a Apolo Educativo</a>'
            ),
        )
        return HTMLResponse(
            content=pagina_err,
            status_code=401,
            headers=_HEADERS_HTML_DECISION_DOCENTE,
        )

    override_limpio = (accion_override or "").strip().lower()
    nuevo_estado = (
        override_limpio
        if override_limpio in ("aprobado", "rechazado")
        else str(claims["decision"])
    )

    memoria = _obtener_memoria_activa()
    admin_email = obtener_correo_admin_docente()
    fb_token = (
        firebase_id_token
        or request.headers.get("X-Firebase-Id-Token")
        or ""
    ).strip() or None

    project_id_activo = (config.FIREBASE_PROJECT_ID or os.getenv("FIREBASE_PROJECT_ID", "")).strip()
    cliente_fs = getattr(memoria, "firestore", None)
    tiene_sa = bool(getattr(cliente_fs, "tiene_cuenta_servicio", False))
    requiere_admin_firebase = bool(
        project_id_activo
        and getattr(memoria, "usar_firestore_publico", False)
        and not tiene_sa
    )

    id_token_guardar: str | None = None
    if requiere_admin_firebase or fb_token:
        if not fb_token:
            pagina_403 = _renderizar_html_docente(
                titulo="Confirmación de administrador requerida",
                badge="Apolo Educativo · Acceso restringido",
                color_badge="#DC2626",
                cuerpo_interno=(
                    '<h1 style="margin:0 0 12px 0;font-size:22px;line-height:1.3;">Se requiere verificación de administrador</h1>'
                    f'<p style="margin:0 0 22px 0;font-size:15px;line-height:1.6;color:#44403C;">Para guardar esta decisión en la nube, abre el enlace desde tu navegador e inicia sesión con la cuenta de Google administradora (<strong>{html.escape(admin_email)}</strong>).</p>'
                    f'<a href="{url_app}" style="display:inline-block;background:#1C1917;color:#FFFFFF;text-decoration:none;font-weight:700;padding:12px 20px;border-radius:10px;">Volver a Apolo Educativo</a>'
                ),
            )
            return HTMLResponse(
                content=pagina_403,
                status_code=403,
                headers=_HEADERS_HTML_DECISION_DOCENTE,
            )
        try:
            id_admin = verificar_token_firebase(fb_token)
        except ErrorAutenticacion:
            pagina_403 = _renderizar_html_docente(
                titulo="Sesión de administrador inválida",
                badge="Apolo Educativo · Acceso restringido",
                color_badge="#DC2626",
                cuerpo_interno=(
                    '<h1 style="margin:0 0 12px 0;font-size:22px;line-height:1.3;">No pudimos verificar tu cuenta Google</h1>'
                    f'<p style="margin:0 0 22px 0;font-size:15px;line-height:1.6;color:#44403C;">Tu sesión de Google expiró o es inválida. Vuelve a abrir el enlace e inicia sesión con <strong>{html.escape(admin_email)}</strong>.</p>'
                    f'<a href="{url_app}" style="display:inline-block;background:#1C1917;color:#FFFFFF;text-decoration:none;font-weight:700;padding:12px 20px;border-radius:10px;">Volver a Apolo Educativo</a>'
                ),
            )
            return HTMLResponse(
                content=pagina_403,
                status_code=403,
                headers=_HEADERS_HTML_DECISION_DOCENTE,
            )
        if not es_correo_admin_docente(id_admin.email):
            pagina_403 = _renderizar_html_docente(
                titulo="Cuenta no autorizada",
                badge="Apolo Educativo · Acceso denegado",
                color_badge="#DC2626",
                cuerpo_interno=(
                    '<h1 style="margin:0 0 12px 0;font-size:22px;line-height:1.3;">Cuenta Google no autorizada</h1>'
                    f'<p style="margin:0 0 22px 0;font-size:15px;line-height:1.6;color:#44403C;">Solo la cuenta administradora autorizada (<strong>{html.escape(admin_email)}</strong>) puede aprobar o rechazar solicitudes docentes.</p>'
                    f'<a href="{url_app}" style="display:inline-block;background:#1C1917;color:#FFFFFF;text-decoration:none;font-weight:700;padding:12px 20px;border-radius:10px;">Volver a Apolo Educativo</a>'
                ),
            )
            return HTMLResponse(
                content=pagina_403,
                status_code=403,
                headers=_HEADERS_HTML_DECISION_DOCENTE,
            )
        id_token_guardar = fb_token
        admin_email = id_admin.email or admin_email

    memoria.guardar_solicitud_docente(
        uid=str(claims["sub"]),
        email=str(claims.get("email") or ""),
        nombre=str(claims.get("nombre") or "Docente"),
        estado=nuevo_estado,
        nota=str(claims.get("nota") or ""),
        decidido_por=admin_email,
        id_token=id_token_guardar,
    )
    registrar("docente_decision_aplicada", uid=str(claims["sub"]), estado=nuevo_estado, via="correo")

    nombre_esc = html.escape(str(claims.get("nombre") or "Docente"))
    email_esc = html.escape(str(claims.get("email") or ""))

    if nuevo_estado == "aprobado":
        titulo = "✅ Docente aprobado"
        color = "#15803D"
        detalle = (
            f"La cuenta de <strong>{nombre_esc}</strong> ({email_esc}) fue aprobada como docente. "
            "Ya puede crear y publicar guías educativas en Apolo Educativo."
        )
    else:
        titulo = "❌ Solicitud rechazada"
        color = "#DC2626"
        detalle = (
            f"La solicitud de <strong>{nombre_esc}</strong> ({email_esc}) fue rechazada. "
            "La cuenta permanecerá únicamente con acceso de estudiante."
        )

    cuerpo = f"""
    <h1 style="margin:0 0 12px 0;font-size:24px;line-height:1.3;color:{color};">{titulo}</h1>
    <p style="margin:0 0 22px 0;font-size:15px;line-height:1.6;color:#44403C;">{detalle}</p>
    <a href="{url_app}" style="display:inline-block;background:#1C1917;color:#FFFFFF;text-decoration:none;font-weight:700;font-size:15px;padding:12px 22px;border-radius:10px;">
      Volver a Apolo Educativo
    </a>
    """
    pagina = _renderizar_html_docente(
        titulo=titulo,
        badge="Apolo Educativo · Decisión guardada",
        color_badge=color,
        cuerpo_interno=cuerpo,
    )
    return HTMLResponse(
        content=pagina,
        status_code=200,
        headers=_HEADERS_HTML_DECISION_DOCENTE,
    )


@app.get("/api/docentes/solicitudes")
def listar_solicitudes_docentes_admin(
    request: Request,
    limite: int = Query(default=50, ge=1, le=100),
    usuario: IdentidadUsuario = Depends(obtener_admin_docente),
) -> dict[str, Any]:
    """Lista todas las solicitudes docentes verificadas (exclusivo para el creador)."""
    _ = usuario
    fb_token = (request.headers.get("X-Firebase-Id-Token") or "").strip() or None
    memoria = _obtener_memoria_activa()
    solicitudes = memoria.listar_solicitudes_docentes(limite=limite, id_token_admin=fb_token)
    return {"solicitudes": solicitudes}


@app.post("/api/docentes/admin/decidir")
def decidir_solicitud_docente_admin(
    request: Request,
    datos: SolicitudDecisionAdminDocente,
    usuario: IdentidadUsuario = Depends(obtener_admin_docente),
) -> dict[str, Any]:
    """Aprueba o rechaza una solicitud docente directamente desde el panel del creador."""
    decision_limpia = (datos.decision or "").strip().lower()
    if decision_limpia not in ("aprobado", "rechazado"):
        raise HTTPException(
            status_code=422,
            detail="La decisión debe ser 'aprobado' o 'rechazado'.",
        )

    fb_token = (request.headers.get("X-Firebase-Id-Token") or "").strip() or None
    memoria = _obtener_memoria_activa()
    previo = memoria.obtener_solicitud_docente(datos.uid, id_token=fb_token) or {}

    email_final = (datos.email or str(previo.get("email") or "")).strip().lower()
    nombre_final = (datos.nombre or str(previo.get("nombre") or "Docente")).strip()[:80] or "Docente"
    nota_final = (datos.nota or str(previo.get("nota") or "")).strip()[:300]

    solicitud = memoria.guardar_solicitud_docente(
        uid=datos.uid,
        email=email_final,
        nombre=nombre_final,
        estado=decision_limpia,
        nota=nota_final,
        decidido_por=usuario.email or obtener_correo_admin_docente(),
        id_token=fb_token,
    )
    registrar(
        "docente_decision_aplicada",
        uid=solicitud["uid"],
        estado=decision_limpia,
        via="panel_admin",
    )
    return {"ok": True, "solicitud": solicitud}


# --- Endpoints de guías educativas compartibles ------------------------------


@app.get("/api/guias")
def obtener_catalogo_guias(
    ambito: str | None = Query(default=None, max_length=40),
) -> dict[str, Any]:
    """Lista las guías integradas y compartibles (público para enlaces `?guia=...`)."""
    memoria = _obtener_memoria_activa()
    return {"guias": listar_guias(memoria=memoria, ambito=ambito)}


@app.get("/api/guias/{guia_id}")
def obtener_detalle_guia(guia_id: str) -> dict[str, Any]:
    """Devuelve el detalle de una guía por ID o HTTP 404 si no existe."""
    memoria = _obtener_memoria_activa()
    guia = obtener_guia(guia_id, memoria=memoria)
    if guia is None:
        raise HTTPException(status_code=404, detail="No encontramos la guía educativa solicitada.")
    return {"guia": guia}


@app.post("/api/guias/estructurar")
def estructurar_borrador_guia(
    request: Request,
    datos: SolicitudEstructurarGuia,
    usuario: IdentidadUsuario = Depends(obtener_docente_autenticado),
) -> dict[str, Any]:
    """Genera una vista previa estructurada y pulida por IA sin guardarla todavía."""
    _verificar_limite_tasa_endpoint(
        usuario.uid,
        ip=_extraer_ip(request),
        mensaje="Has estructurado muchas guías seguidas. Espera unos segundos antes de volver a intentarlo.",
    )
    llm = _obtener_llm_activo()
    carga = datos.model_dump(exclude_none=True)
    try:
        borrador = estructurar_guia_con_ia(carga, llm=llm)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"borrador": borrador}


@app.post("/api/guias", status_code=201)
def crear_nueva_guia(
    request: Request,
    datos: SolicitudCrearGuia,
    usuario: IdentidadUsuario = Depends(obtener_docente_autenticado),
) -> dict[str, Any]:
    """Crea y valida una nueva guía educativa compartible (con pulido automático IA si aplica)."""
    _verificar_limite_tasa_endpoint(
        usuario.uid,
        ip=_extraer_ip(request),
        mensaje="Has publicado muchas guías seguidas. Espera unos segundos antes de volver a intentarlo.",
    )
    memoria = _obtener_memoria_activa()
    carga = datos.model_dump(exclude_none=True)
    carga.pop("firebase_id_token", None)
    fb_token = (
        request.headers.get("X-Firebase-Id-Token")
        or datos.firebase_id_token
        or ""
    ).strip() or None

    if fb_token:
        try:
            identidad_fb = verificar_token_firebase(fb_token)
        except ErrorAutenticacion as exc:
            raise HTTPException(
                status_code=401,
                detail="Tu sesión de Google expiró. Vuelve a confirmar con Google (OAuth 2.0) para publicar la guía.",
            ) from exc
        if identidad_fb.rol != "docente":
            raise HTTPException(
                status_code=403,
                detail="Solo los docentes autenticados con Google (OAuth 2.0) pueden publicar guías educativas.",
            )
        if not memoria.docente_esta_aprobado(
            identidad_fb.uid,
            identidad_fb.email,
            id_token=fb_token,
        ):
            raise HTTPException(
                status_code=403,
                detail="Tu cuenta docente aún no ha sido aprobada por el administrador para publicar guías educativas.",
            )
        creador_uid_final = identidad_fb.uid
    else:
        cliente_fs = getattr(memoria, "firestore", None)
        tiene_sa = bool(getattr(cliente_fs, "tiene_cuenta_servicio", False))
        if (
            bool(os.getenv("VERCEL"))
            and getattr(memoria, "usar_firestore_publico", False)
            and not tiene_sa
        ):
            raise HTTPException(
                status_code=401,
                detail="Para guardar tu guía en la nube y compartirla, confirma tu sesión docente con Google (OAuth 2.0).",
            )
        creador_uid_final = usuario.uid

    usar_ia_opt = carga.pop("usar_ia", None)
    debe_usar_ia = (
        usar_ia_opt
        if isinstance(usar_ia_opt, bool)
        else not guia_ya_estructurada(carga)
    )
    exigir_nube = bool(fb_token and getattr(memoria, "usar_firestore_publico", False))
    try:
        datos_finales = (
            estructurar_guia_con_ia(carga, llm=_obtener_llm_activo())
            if debe_usar_ia
            else carga
        )
        guia_creada = crear_guia_compartible(
            datos_finales,
            creador_uid=creador_uid_final,
            memoria=memoria,
            id_token=fb_token,
            exigir_nube=exigir_nube,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ErrorFirestore as exc:
        detalle_fs = str(exc)
        registrar("guia_error_firestore", uid=creador_uid_final, detalle=detalle_fs[:240])
        if "HTTP 401" in detalle_fs or "HTTP 403" in detalle_fs:
            raise HTTPException(
                status_code=403,
                detail=(
                    "Firestore rechazó los permisos para publicar esta guía. "
                    "Verifica que tu cuenta docente esté aprobada y vuelve a confirmar con Google."
                ),
            ) from exc
        raise HTTPException(
            status_code=502,
            detail="No pudimos guardar la guía en la nube en este momento. Reintenta en unos segundos.",
        ) from exc
    return {"guia": guia_creada}


# --- Endpoints de progreso del estudiante ------------------------------------


@app.get("/api/progreso")
def obtener_progreso(
    usuario: IdentidadUsuario = Depends(obtener_usuario_actual),
) -> dict[str, Any]:
    """Devuelve el perfil autenticado, sus estrellas/medallas e historial reciente."""
    memoria = _obtener_memoria_activa()
    progreso, historial = memoria.obtener_sesion_completa(usuario.uid, limite_historial=20)
    return {
        "usuario": usuario.a_dict(),
        "progreso": progreso,
        "historial": historial,
    }


@app.post("/api/progreso/reiniciar")
def reiniciar_progreso(
    datos: SolicitudReiniciarProgreso | None = Body(default=None),
    usuario: IdentidadUsuario = Depends(obtener_usuario_actual),
) -> dict[str, Any]:
    """Limpia la conversación conservando estrellas y opcionalmente activa una guía en Paso 1."""
    memoria = _obtener_memoria_activa()
    progreso = memoria.limpiar_conversacion(usuario.uid, conservar_estrellas=True)

    guia_id = (datos.guia_id or "").strip() if datos and datos.guia_id else ""
    if guia_id:
        guia = obtener_guia(guia_id, memoria=memoria)
        if guia is None:
            raise HTTPException(status_code=404, detail="La guía indicada para reiniciar no existe.")
        total_guia = max(3, min(5, len(guia.get("pasos") or []) or 3))
        progreso = memoria.guardar_estado_usuario(
            usuario.uid,
            {
                "guia_activa": guia["id"],
                "paso_actual": 1,
                "total_pasos": total_guia,
                "esperando_confirmacion": False,
                "tema_actual": guia.get("titulo", ""),
            },
        )

    return {"usuario": usuario.a_dict(), "progreso": progreso}


def _extraer_codigo_o_pase(entrada: str) -> tuple[str | None, str | None]:
    """Interpreta una URL `?pase=...`, un código corto `AP-XXXX` o un pase JWT directo."""
    bruto = (entrada or "").strip()
    if not bruto:
        return None, None

    if "pase=" in bruto:
        if "://" in bruto or bruto.startswith("/"):
            parsed = urlparse(bruto)
            qs = parse_qs(parsed.query)
            valores_pase = qs.get("pase")
            if valores_pase and valores_pase[0].strip():
                return None, valores_pase[0].strip()
        coincidencia = re.search(r"(?:^|[?&])pase=([^&#\s]+)", bruto)
        if coincidencia and coincidencia.group(1).strip():
            return None, coincidencia.group(1).strip()

    codigo_norm = normalizar_codigo_mochila(bruto)
    if codigo_norm:
        return codigo_norm, None

    return None, bruto


@app.post("/api/progreso/mochila")
def emitir_mochila_progreso(
    usuario: IdentidadUsuario = Depends(obtener_usuario_actual),
) -> dict[str, Any]:
    """Genera un código corto `AP-XXXX` y un pase firmado portátil para llevar el progreso a otro dispositivo."""
    memoria = _obtener_memoria_activa()
    estado = memoria.obtener_estado_usuario(usuario.uid)
    nombre_actual = (usuario.nombre or estado.get("nombre") or "Explorador").strip()[:80] or "Explorador"

    mochila = emitir_codigo_mochila(estado, uid=usuario.uid, nombre=nombre_actual)
    codigo = mochila["codigo"]
    pase = mochila["pase_token"]

    if hasattr(memoria, "guardar_codigo_mochila"):
        memoria.guardar_codigo_mochila(codigo, pase)
    else:
        memoria.guardar_estado_usuario(
            f"mochila_{codigo}",
            {
                "nombre": nombre_actual,
                "rol": "mochila",
                "tema_actual": pase,
            },
        )

    public_app_url = (
        config.PUBLIC_APP_URL
        or os.getenv("PUBLIC_APP_URL", "")
        or "https://apolo-educativo.vercel.app"
    ).strip().rstrip("/")
    url_mochila = f"{public_app_url}/?pase={pase}"

    return {
        "codigo": codigo,
        "pase": pase,
        "url_mochila": url_mochila,
        "resumen": {
            "nombre": nombre_actual,
            "estrellas": max(0, int(estado.get("estrellas") or 0)),
            "medallas": list(estado.get("medallas") or []),
            "guia_activa": estado.get("guia_activa"),
            "paso_actual": max(0, int(estado.get("paso_actual") or 0)),
        },
    }


@app.post("/api/progreso/restaurar")
def restaurar_mochila_progreso(
    request: Request,
    response: Response,
    datos: SolicitudRestaurarMochila,
) -> dict[str, Any]:
    """Restaura el progreso de un estudiante en otro dispositivo usando código corto, pase JWT o URL `?pase=...`."""
    memoria = _obtener_memoria_activa()
    codigo_norm, pase_token = _extraer_codigo_o_pase(datos.codigo_o_pase)

    if codigo_norm:
        if hasattr(memoria, "obtener_pase_mochila"):
            pase_guardado = str(memoria.obtener_pase_mochila(codigo_norm) or "").strip()
        else:
            registro_codigo = memoria.obtener_estado_usuario(f"mochila_{codigo_norm}")
            pase_guardado = str(registro_codigo.get("tema_actual") or "").strip()
        if not pase_guardado:
            raise HTTPException(
                status_code=404,
                detail="No encontramos ese código de mochila. Verifica las letras o genera un pase nuevo en tu otro dispositivo.",
            )
        pase_token = pase_guardado

    if not pase_token:
        raise HTTPException(
            status_code=400,
            detail="Ingresa un código corto (ej. AP-7K4M), tu pase o el enlace de tu mochila.",
        )

    try:
        datos_pase = verificar_pase_mochila(pase_token)
    except ErrorAutenticacion as exc:
        raise HTTPException(status_code=exc.codigo_http, detail=exc.mensaje) from exc

    uid_restaurado = datos_pase["uid"]
    estado_guardado = memoria.obtener_estado_usuario(uid_restaurado)

    estrellas_finales = max(
        max(0, int(estado_guardado.get("estrellas") or 0)),
        max(0, int(datos_pase.get("estrellas") or 0)),
    )

    medallas_combinadas: list[str] = []
    vistas_med: set[str] = set()
    for med in list(estado_guardado.get("medallas") or []) + list(datos_pase.get("medallas") or []):
        med_str = str(med).strip()
        if med_str and med_str not in vistas_med:
            vistas_med.add(med_str)
            medallas_combinadas.append(med_str)
    for umbral, nombre_med in MEDALLAS_POR_ESTRELLAS:
        if estrellas_finales >= umbral and nombre_med not in vistas_med:
            vistas_med.add(nombre_med)
            medallas_combinadas.append(nombre_med)

    nombre_final = (
        datos_pase.get("nombre")
        or estado_guardado.get("nombre")
        or "Explorador"
    ).strip()[:80] or "Explorador"

    guia_final = datos_pase.get("guia_activa") or estado_guardado.get("guia_activa")
    if datos_pase.get("guia_activa"):
        paso_final = max(0, int(datos_pase.get("paso_actual") or 0))
        total_final = max(0, int(datos_pase.get("total_pasos") or 0))
    else:
        paso_final = max(
            int(estado_guardado.get("paso_actual") or 0),
            int(datos_pase.get("paso_actual") or 0),
        )
        total_final = max(
            int(estado_guardado.get("total_pasos") or 0),
            int(datos_pase.get("total_pasos") or 0),
        )

    tema_final = str(estado_guardado.get("tema_actual") or "")
    if guia_final:
        guia_obj = obtener_guia(str(guia_final), memoria=memoria)
        if guia_obj is not None:
            tema_final = str(guia_obj.get("titulo") or tema_final)
            if total_final <= 0:
                total_final = max(3, min(5, len(guia_obj.get("pasos") or []) or 3))

    esperando_final = bool(guia_final and paso_final >= 1)

    progreso = memoria.guardar_estado_usuario(
        uid_restaurado,
        {
            "nombre": nombre_final,
            "rol": "nino",
            "estrellas": estrellas_finales,
            "medallas": medallas_combinadas,
            "guia_activa": guia_final,
            "paso_actual": paso_final,
            "total_pasos": total_final,
            "esperando_confirmacion": esperando_final,
            "tema_actual": tema_final,
        },
    )

    token = emitir_jwt_sesion(
        uid=uid_restaurado,
        rol="nino",
        nombre=nombre_final,
        metodo_origen="mochila_codigo",
    )
    identidad = seguridad.verificar_jwt_propio(token)
    _establecer_cookie_sesion(response, request, token)
    return {
        "token": token,
        "usuario": identidad.a_dict(),
        "progreso": progreso,
    }


# --- Endpoints del tutor paso a paso (Texto, Botones y Voz) ------------------


@app.post("/api/chat")
def chat_tutor(
    request: Request,
    datos: SolicitudChat,
    usuario: IdentidadUsuario = Depends(obtener_usuario_actual),
) -> dict[str, Any]:
    """Procesa un turno educativo de texto o botón y devuelve respuesta estructurada."""
    return _procesar_turno_chat(
        usuario=usuario,
        mensaje=datos.mensaje,
        accion_boton=datos.accion_boton,
        guia_id=datos.guia_id,
        via=(datos.via or "pwa").strip() or "pwa",
        ip=_extraer_ip(request),
        transcripcion=None,
        modo=(datos.modo or "guia").strip() or "guia",
    )


_TTS_CACHE_MAX = 64
_tts_cache: OrderedDict[tuple[str, str, str], bytes] = OrderedDict()


async def _sintetizar_tts_mp3(
    texto: str,
    ritmo: str = "normal",
    voz: str | None = None,
) -> bytes:
    """Sintetiza audio MP3 en memoria con la voz neuronal humana de Apolo (es-PE-CamilaNeural)."""
    texto_limpio = para_hablar((texto or "")[:500]).strip()
    if not texto_limpio:
        raise HTTPException(status_code=400, detail="No hay texto válido para sintetizar en voz.")

    ritmo_norm = (ritmo or "normal").strip().lower()
    rate_elegido = "+4%" if ritmo_norm == "lento" else config.VOZ_VELOCIDAD

    voces_candidatas: list[str] = []
    for candidata in (
        voz,
        config.VOZ_NOMBRE,
        "es-PE-CamilaNeural",
        "es-VE-PaolaNeural",
        "es-MX-DaliaNeural",
    ):
        limpia = str(candidata or "").strip()
        if limpia and re.fullmatch(r"[A-Za-z0-9-]{4,64}", limpia) and limpia not in voces_candidatas:
            voces_candidatas.append(limpia)

    clave_cache = (texto_limpio, rate_elegido, voces_candidatas[0] if voces_candidatas else "")
    cacheado = _tts_cache.get(clave_cache)
    if cacheado is not None:
        _tts_cache.move_to_end(clave_cache)
        return cacheado

    ultimo_error = ""
    for voz_actual in voces_candidatas:
        try:
            comunicador = edge_tts.Communicate(texto_limpio, voz_actual, rate=rate_elegido)
            buffer = bytearray()
            async for chunk in comunicador.stream():
                if chunk.get("type") == "audio" and chunk.get("data"):
                    buffer.extend(chunk["data"])
            if len(buffer) > 0:
                audio_final = bytes(buffer)
                _tts_cache[clave_cache] = audio_final
                if len(_tts_cache) > _TTS_CACHE_MAX:
                    _tts_cache.popitem(last=False)
                return audio_final
        except Exception as exc:
            ultimo_error = str(exc)[:140]
            registrar("tts_reintento_voz", voz=voz_actual, detalle=ultimo_error)

    registrar("tts_error", detalle=ultimo_error or "sin_audio")
    raise HTTPException(
        status_code=503,
        detail="No pude generar la voz en este momento. Intenta de nuevo.",
    )


@app.post("/api/tts")
async def tts_voz_post(
    datos: SolicitudTTS,
    usuario: IdentidadUsuario = Depends(obtener_usuario_actual),
) -> Response:
    """Sintetiza texto en MP3 con voz neuronal humana (POST JSON)."""
    _ = usuario
    mp3_bytes = await _sintetizar_tts_mp3(datos.texto, ritmo=datos.ritmo, voz=datos.voz)
    return Response(
        content=mp3_bytes,
        media_type="audio/mpeg",
        headers={"Cache-Control": "private, max-age=3600"},
    )


@app.get("/api/tts")
async def tts_voz_get(
    texto: str = Query(..., min_length=1, max_length=500),
    ritmo: str = Query(default="normal", max_length=16),
    voz: str | None = Query(default=None, max_length=64),
    usuario: IdentidadUsuario = Depends(obtener_usuario_actual),
) -> Response:
    """Sintetiza texto en MP3 con voz neuronal humana (GET con query params)."""
    _ = usuario
    mp3_bytes = await _sintetizar_tts_mp3(texto, ritmo=ritmo, voz=voz)
    return Response(
        content=mp3_bytes,
        media_type="audio/mpeg",
        headers={"Cache-Control": "private, max-age=3600"},
    )


def _decodificar_audio_base64(valor: str, mime_defecto: str) -> tuple[bytes, str]:
    bruto = str(valor or "").strip()
    mime = (mime_defecto or "audio/webm").strip() or "audio/webm"
    if bruto.startswith("data:"):
        cabecera, _, resto = bruto.partition(",")
        match_mime = re.match(r"data:([^;]+)", cabecera, re.I)
        if match_mime:
            mime = match_mime.group(1).strip()
        bruto = resto.strip()
    if not bruto:
        return b"", mime
    try:
        return base64.b64decode(bruto, validate=False), mime
    except Exception as exc:
        raise HTTPException(status_code=400, detail="El audio en base64 está malformado.") from exc


@app.post("/api/voz")
async def chat_voz(
    request: Request,
    usuario: IdentidadUsuario = Depends(obtener_usuario_actual),
) -> dict[str, Any]:
    """Recibe audio (multipart/form-data o JSON base64), lo transcribe y responde paso a paso."""
    content_type = (request.headers.get("content-type") or "").lower()
    audio_bytes = b""
    mime_type = "audio/webm"
    guia_id: str | None = None
    modo = "guia"

    if "multipart/form-data" in content_type:
        formulario = await request.form()
        archivo = formulario.get("audio")
        if archivo is None or not hasattr(archivo, "read"):
            raise HTTPException(status_code=400, detail="Debes adjuntar el archivo de audio en el campo 'audio'.")
        audio_bytes = await archivo.read()
        mime_form = str(formulario.get("mime_type") or "").strip()
        mime_archivo = str(getattr(archivo, "content_type", "") or "").strip()
        mime_type = mime_form or mime_archivo or "audio/webm"
        guia_raw = formulario.get("guia_id")
        guia_id = str(guia_raw).strip() if guia_raw else None
        modo_raw = formulario.get("modo")
        if modo_raw:
            modo = str(modo_raw).strip().lower() or "guia"
    else:
        try:
            cuerpo = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Envía audio por multipart/form-data o JSON base64.") from exc
        if not isinstance(cuerpo, dict) or "audio_base64" not in cuerpo:
            raise HTTPException(status_code=400, detail="Falta el campo 'audio_base64' en la petición.")
        audio_bytes, mime_type = _decodificar_audio_base64(
            str(cuerpo.get("audio_base64") or ""),
            str(cuerpo.get("mime_type") or "audio/webm"),
        )
        guia_raw = cuerpo.get("guia_id")
        guia_id = str(guia_raw).strip() if guia_raw else None
        modo_raw = cuerpo.get("modo")
        if modo_raw:
            modo = str(modo_raw).strip().lower() or "guia"

    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise HTTPException(
            status_code=413,
            detail="El audio es demasiado grande. Intenta una grabación más corta (máximo 6 MB).",
        )

    memoria = _obtener_memoria_activa()
    llm = _obtener_llm_activo()

    transcripcion = ""
    if audio_bytes:
        try:
            transcripcion = llm.transcribir_audio(audio_bytes, mime_type=mime_type)
        except ErrorLLM as exc:
            registrar("voz_error_llm", uid=usuario.uid, detalle=str(exc)[:120])
            raise HTTPException(
                status_code=503,
                detail="No pude procesar tu audio en este momento. Intenta hablar de nuevo o usa los botones.",
            ) from exc

    transcripcion_limpia = (transcripcion or "").strip()
    if not transcripcion_limpia:
        estado = memoria.obtener_estado_usuario(usuario.uid)
        paso = max(1, int(estado.get("paso_actual") or 1))
        total = max(3, min(5, int(estado.get("total_pasos") or 3)))
        es_modo_libre = modo == "chat"
        guia_activa = None if es_modo_libre else (guia_id or estado.get("guia_activa"))
        mensaje_suave = (
            "No alcancé a escucharte bien. Puedes tocar el micrófono otra vez "
            "o elegir uno de los botones grandes de abajo."
        )
        botones_vacio = (
            BOTONES_CHAT_LIBRE
            if es_modo_libre
            else (BOTONES_PASO_ESTANDAR if guia_activa else BOTONES_TEMAS_SEGUROS)
        )
        respuesta_vacia = RespuestaTutor(
            mensaje_corto=mensaje_suave,
            texto_voz=para_hablar(mensaje_suave),
            reto_visual="🎙️ Toca el micrófono y habla despacio, o elige un botón grande 👇",
            botones_sugeridos=botones_vacio,
            paso_actual=paso,
            total_pasos=total,
            esperando_confirmacion=bool(estado.get("esperando_confirmacion", True)),
            gana_estrella=False,
            estrellas_totales=max(0, int(estado.get("estrellas") or 0)),
            mensaje_logro="",
            guia_id=guia_activa,
            bloqueado_seguridad=False,
            categoria_evento="voz_no_entendida",
        )
        return {
            "respuesta": respuesta_vacia.a_dict(),
            "progreso": estado,
            "transcripcion": "",
        }

    return _procesar_turno_chat(
        usuario=usuario,
        mensaje=transcripcion_limpia,
        accion_boton=None,
        guia_id=guia_id,
        via="voz",
        ip=_extraer_ip(request),
        transcripcion=transcripcion_limpia,
        modo=modo,
    )


# --- Webhook del Bot de Telegram ---------------------------------------------


@app.post("/api/telegram/webhook")
async def webhook_telegram(request: Request) -> dict[str, Any]:
    """Recibe updates del Bot de Telegram verificando el secreto en tiempo constante."""
    cabecera_secreto = request.headers.get("x-telegram-bot-api-secret-token")
    if not verificar_secreto_webhook_telegram(cabecera_secreto):
        raise HTTPException(status_code=403, detail="Secreto de webhook de Telegram inválido.")

    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Payload JSON de Telegram inválido.") from exc

    procesar_update_telegram(
        payload,
        tutor=_obtener_tutor_activo(),
        memoria=_obtener_memoria_activa(),
        llm=_obtener_llm_activo(),
        cliente_http=getattr(app.state, "telegram_http_client", None),
        transport=getattr(app.state, "telegram_transport", None),
    )
    return {"ok": True}


# --- Montaje de PWA estática para desarrollo local / pruebas -----------------

_DIR_PUBLIC = config.RAIZ / "public"
if _DIR_PUBLIC.is_dir() and (_DIR_PUBLIC / "index.html").is_file():
    app.mount("/", StaticFiles(directory=str(_DIR_PUBLIC), html=True), name="pwa")
