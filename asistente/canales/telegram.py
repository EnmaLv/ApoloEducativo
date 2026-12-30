"""Canal de Telegram (Bot Webhook Serverless + Mini App + Voz + Botones).

Diseñado para ejecutarse de forma completamente síncrona dentro de funciones
serverless (Vercel Python Runtime), asegurando que cada petición HTTP saliente
hacia `api.telegram.org` finalice ANTES de devolver la respuesta del webhook.

Características:
- Indicador inmediato de estado (`sendChatAction` con `action="typing"`).
- Soporte para `/start` (incluyendo deep-links `?start=guia_<id>`), `/guias`,
  `/estrellas`, `/reiniciar`, texto libre, notas de voz (`voice`/`audio`) y
  botones interactivos (`callback_query`).
- Botones grandes (`InlineKeyboardMarkup`) debajo de CADA mensaje y acceso
  directo a la Mini App PWA (`web_app`) cuando `PUBLIC_APP_URL` usa HTTPS.
- Inyección limpia de `httpx.Client` o `httpx.BaseTransport` para pruebas
  unitarias sin requerir red ni tokens reales.
"""
from __future__ import annotations

import os
from typing import Any
from urllib.parse import quote

import httpx

from .. import config
from ..guias import listar_guias, obtener_guia
from ..llm import CadenaLLM, ErrorLLM
from ..memoria import MemoriaEducativa, obtener_memoria
from ..registro import registrar
from ..seguridad import ErrorLimiteTasa
from ..tutor import (
    BOTONES_PASO_ESTANDAR,
    BOTONES_TEMAS_SEGUROS,
    RespuestaTutor,
    TutorPedagogico,
)
from ..voz.texto import para_hablar

TIMEOUT_TELEGRAM_SEG = 10.0
MAX_BYTES_CALLBACK = 64

# Mapeo de botones pedagógicos de temas seguros a las guías integradas
MAPA_BOTON_A_GUIA: dict[str, str] = {
    "guia_lenguaje": "lenguaje-visual-1",
    "guia_comprension": "comprension-cuento-1",
    "guia_glosario": "glosario-ciencias-1",
    "guia_organizacion": "organizador-tareas-1",
    "guia_creatividad": "creatividad-historia-1",
}

TEXTO_AMIGABLE_POR_ACCION: dict[str, str] = {
    "confirmar_paso": "Ya hice este paso",
    "pedir_pista": "Dame otra pista, por favor",
    "ejemplo_visual": "Muéstrame un ejemplo visual",
    "repetir_simple": "Explícamelo de forma más sencilla",
    "reiniciar_guia": "Quiero empezar esta guía desde el principio",
    "mis_estrellas": "Quiero ver mis estrellas",
    "ver_estrellas": "Quiero ver mis estrellas",
}


def _url_publica_app(public_app_url: str | None = None) -> str:
    base = (
        public_app_url
        if public_app_url is not None
        else (config.PUBLIC_APP_URL or os.getenv("PUBLIC_APP_URL", ""))
    )
    return str(base or "").strip().rstrip("/")


def _recortar_callback(data: str) -> str:
    """Garantiza que `callback_data` cumpla el límite estricto de 64 bytes de Telegram."""
    bruto = str(data or "").strip()
    codificado = bruto.encode("utf-8")
    if len(codificado) <= MAX_BYTES_CALLBACK:
        return bruto
    return codificado[:MAX_BYTES_CALLBACK].decode("utf-8", errors="ignore")


def _normalizar_callback_accion(boton_id: str) -> str:
    limpio = str(boton_id or "").strip().lower()
    if limpio == "ver_estrellas":
        limpio = "mis_estrellas"
    if limpio in MAPA_BOTON_A_GUIA:
        return _recortar_callback(f"guia:{MAPA_BOTON_A_GUIA[limpio]}")
    return _recortar_callback(f"accion:{limpio or 'pedir_pista'}")


def _boton_mini_app(
    guia_id: str | None = None,
    public_app_url: str | None = None,
) -> dict[str, Any] | None:
    """Crea el botón de Telegram Mini App (`web_app`) si la URL pública es HTTPS."""
    base = _url_publica_app(public_app_url)
    if not base.startswith("https://"):
        return None
    if guia_id:
        url = f"{base}/?guia={quote(str(guia_id).strip(), safe='-_')}"
    else:
        url = f"{base}/"
    return {
        "text": "🚀 Abrir Guía Visual (App)",
        "web_app": {"url": url},
    }


def construir_teclado_telegram(
    botones_sugeridos: list[dict[str, str]] | None = None,
    guia_id: str | None = None,
    public_app_url: str | None = None,
) -> dict[str, Any]:
    """Construye un `InlineKeyboardMarkup` amigable debajo de cada mensaje de Apolo."""
    botones = botones_sugeridos if botones_sugeridos else BOTONES_PASO_ESTANDAR
    filas: list[list[dict[str, Any]]] = []
    fila_actual: list[dict[str, Any]] = []

    for item in botones[:4]:
        if not isinstance(item, dict):
            continue
        btn_id = str(item.get("id") or "").strip()
        texto = str(item.get("texto") or "").strip()
        icono = str(item.get("icono") or "✨").strip()
        if not texto:
            continue
        etiqueta = f"{icono} {texto}".strip()[:40]
        boton = {
            "text": etiqueta,
            "callback_data": _normalizar_callback_accion(btn_id),
        }
        fila_actual.append(boton)
        if len(fila_actual) == 2:
            filas.append(fila_actual)
            fila_actual = []

    if fila_actual:
        filas.append(fila_actual)

    if not filas:
        filas.append(
            [
                {"text": "✅ Ya hice este paso", "callback_data": "accion:confirmar_paso"},
                {"text": "💡 Dame otra pista", "callback_data": "accion:pedir_pista"},
            ]
        )

    # Fila inferior fija: selector de guías + Mini App visual si está en HTTPS
    fila_inferior: list[dict[str, Any]] = [
        {"text": "📚 Elegir otra guía", "callback_data": "menu:guias"}
    ]
    boton_app = _boton_mini_app(guia_id=guia_id, public_app_url=public_app_url)
    if boton_app is not None:
        filas.append(fila_inferior)
        filas.append([boton_app])
    else:
        filas.append(fila_inferior)

    return {"inline_keyboard": filas}


def construir_teclado_guias(
    guias: list[dict[str, Any]],
    public_app_url: str | None = None,
) -> dict[str, Any]:
    """Construye un teclado vertical (1 botón grande por guía) para elegir actividad."""
    filas: list[list[dict[str, Any]]] = []
    for guia in guias[:8]:
        gid = str(guia.get("id") or "").strip()
        titulo = str(guia.get("titulo") or "Guía educativa").strip()
        icono = str(guia.get("icono") or "📚").strip()
        if not gid:
            continue
        etiqueta = f"{icono} {titulo}"
        if len(etiqueta) > 46:
            etiqueta = etiqueta[:43].rstrip() + "..."
        filas.append(
            [
                {
                    "text": etiqueta,
                    "callback_data": _recortar_callback(f"guia:{gid}"),
                }
            ]
        )

    filas.append([{"text": "🌟 Mis estrellas", "callback_data": "accion:mis_estrellas"}])
    boton_app = _boton_mini_app(guia_id=None, public_app_url=public_app_url)
    if boton_app is not None:
        filas.append([boton_app])

    return {"inline_keyboard": filas}


def formatear_respuesta_telegram(
    respuesta: RespuestaTutor,
    guia: dict[str, Any] | None = None,
    nueva_medalla: str | None = None,
) -> str:
    """Formatea la respuesta estructurada del tutor en texto limpio y espaciado."""
    partes: list[str] = []

    if respuesta.categoria_evento not in ("escudo_seguridad", "tema_restringido", "estrellas"):
        titulo_guia = str((guia or {}).get("titulo") or "").strip()
        encabezado = f"🪜 Paso {respuesta.paso_actual} de {respuesta.total_pasos}"
        if titulo_guia:
            encabezado += f" • {titulo_guia}"
        partes.append(encabezado)

    if respuesta.gana_estrella and respuesta.mensaje_logro:
        partes.append(f"⭐ {respuesta.mensaje_logro}")

    if nueva_medalla:
        partes.append(f"🏅 ¡Nueva medalla desbloqueada: {nueva_medalla}!")

    if respuesta.mensaje_corto:
        partes.append(respuesta.mensaje_corto.strip())

    reto = (respuesta.reto_visual or "").strip()
    if reto:
        partes.append(reto)

    return "\n\n".join(p for p in partes if p)


def _construir_respuesta_estrellas(
    estado: dict[str, Any],
    guia_id: str | None,
) -> RespuestaTutor:
    """Crea una respuesta cálida celebrando estrellas y medallas sin alterar el paso."""
    estrellas = max(0, int(estado.get("estrellas") or 0))
    medallas = list(estado.get("medallas") or [])
    paso = max(1, int(estado.get("paso_actual") or 1))
    total = max(3, min(5, int(estado.get("total_pasos") or 3)))

    if estrellas == 0:
        mensaje = (
            "Aún tienes 0 estrellas, ¡pero tu primera chispa está muy cerca! "
            "Completa un paso conmigo para ganar tu primera estrella."
        )
        visual = "✨ 0 estrellas • Completa 1 paso ➜ 🌟 Primera Chispa"
    elif estrellas == 1:
        mensaje = "¡Llevas 1 estrella brillante! Cada paso que intentas cuenta muchísimo. ¿Seguimos?"
        visual = f"⭐ x1 | Medallas: {', '.join(medallas) if medallas else '¡Muy pronto!'}"
    else:
        mensaje = f"¡Fantástico! Llevas {estrellas} estrellas acumuladas con tu esfuerzo paso a paso."
        visual = f"🌟 x{estrellas} | Medallas: {', '.join(medallas) if medallas else 'En camino'}"

    botones = BOTONES_PASO_ESTANDAR if guia_id else BOTONES_TEMAS_SEGUROS
    return RespuestaTutor(
        mensaje_corto=mensaje,
        texto_voz=para_hablar(mensaje),
        reto_visual=visual,
        botones_sugeridos=botones,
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


class ClienteTelegram:
    """Cliente HTTP síncrono ligero para la Bot API de Telegram sobre `httpx`."""

    def __init__(
        self,
        token: str | None = None,
        cliente_http: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout: float = TIMEOUT_TELEGRAM_SEG,
    ) -> None:
        self.token = (
            token
            if token is not None
            else (config.TELEGRAM_BOT_TOKEN or os.getenv("TELEGRAM_BOT_TOKEN", ""))
        ).strip()
        self._cliente_externo = cliente_http
        self._transport = transport
        self._timeout = float(timeout)
        self._cliente_propio: httpx.Client | None = None

    @property
    def esta_configurado(self) -> bool:
        return bool(self.token)

    def _obtener_cliente(self) -> httpx.Client:
        if self._cliente_externo is not None:
            return self._cliente_externo
        if self._cliente_propio is None:
            if self._transport is not None:
                self._cliente_propio = httpx.Client(
                    transport=self._transport,
                    timeout=self._timeout,
                )
            else:
                self._cliente_propio = httpx.Client(timeout=self._timeout)
        return self._cliente_propio

    def cerrar(self) -> None:
        if self._cliente_propio is not None:
            self._cliente_propio.close()
            self._cliente_propio = None

    def _url_api(self, metodo: str) -> str:
        return f"https://api.telegram.org/bot{self.token}/{metodo}"

    def _url_archivo(self, file_path: str) -> str:
        limpio = str(file_path or "").lstrip("/")
        return f"https://api.telegram.org/file/bot{self.token}/{limpio}"

    def _llamar(self, metodo: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.token:
            return {"ok": False, "error": "TELEGRAM_BOT_TOKEN no configurado"}
        cliente = self._obtener_cliente()
        resp = cliente.post(self._url_api(metodo), json=payload)
        resp.raise_for_status()
        datos = resp.json()
        return datos if isinstance(datos, dict) else {"ok": True, "result": datos}

    def enviar_accion_chat(self, chat_id: int | str, action: str = "typing") -> dict[str, Any]:
        """Envía indicador visual inmediato (`escribiendo...`) al chat."""
        try:
            return self._llamar("sendChatAction", {"chat_id": chat_id, "action": action})
        except Exception as exc:
            registrar("telegram_error_accion", detalle=str(exc)[:120])
            return {"ok": False}

    def enviar_mensaje(
        self,
        chat_id: int | str,
        texto: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Envía un mensaje de texto con botones interactivos opcionales."""
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": str(texto or "").strip()[:4000] or "¡Hola! Sigamos paso a paso.",
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        try:
            return self._llamar("sendMessage", payload)
        except Exception as exc:
            registrar("telegram_error_envio", detalle=str(exc)[:120])
            return {"ok": False}

    def responder_callback(self, callback_query_id: str, texto: str = "") -> dict[str, Any]:
        """Confirma el toque de un botón inline para detener el indicador de carga."""
        payload: dict[str, Any] = {"callback_query_id": callback_query_id}
        if texto:
            payload["text"] = texto[:180]
        try:
            return self._llamar("answerCallbackQuery", payload)
        except Exception as exc:
            registrar("telegram_error_callback", detalle=str(exc)[:120])
            return {"ok": False}

    def obtener_archivo(self, file_id: str) -> str | None:
        """Consulta `getFile` para resolver la ruta descargable de una nota de voz."""
        if not file_id:
            return None
        try:
            datos = self._llamar("getFile", {"file_id": file_id})
            resultado = datos.get("result") if isinstance(datos.get("result"), dict) else {}
            ruta = str(resultado.get("file_path") or "").strip()
            return ruta or None
        except Exception as exc:
            registrar("telegram_error_getfile", detalle=str(exc)[:120])
            return None

    def descargar_archivo(self, file_path: str) -> bytes:
        """Descarga los bytes de un archivo de audio desde los servidores de Telegram."""
        if not self.token or not file_path:
            return b""
        cliente = self._obtener_cliente()
        resp = cliente.get(self._url_archivo(file_path))
        resp.raise_for_status()
        return resp.content


def _ejecutar_turno_tutor_telegram(
    *,
    uid: str,
    nombre: str,
    mensaje: str,
    accion_boton: str | None,
    guia_id_solicitada: str | None,
    via: str,
    tutor: TutorPedagogico,
    memoria: MemoriaEducativa,
) -> tuple[RespuestaTutor, dict[str, Any] | None, str | None]:
    """Ejecuta un turno completo con estado, guías, estrellas y persistencia."""
    estado = memoria.obtener_estado_usuario(uid)
    if nombre and estado.get("nombre") != nombre:
        estado = memoria.guardar_estado_usuario(uid, {"nombre": nombre, "rol": "telegram"})

    guia_id_efectiva = guia_id_solicitada or estado.get("guia_activa")
    guia: dict[str, Any] | None = None

    if guia_id_solicitada and guia_id_solicitada != estado.get("guia_activa"):
        guia = obtener_guia(guia_id_solicitada, memoria=memoria)
        if guia is not None:
            total_guia = max(3, min(5, len(guia.get("pasos") or []) or 3))
            estado = memoria.guardar_estado_usuario(
                uid,
                {
                    "guia_activa": guia["id"],
                    "paso_actual": 1,
                    "total_pasos": total_guia,
                    "esperando_confirmacion": False,
                    "tema_actual": guia.get("titulo", ""),
                },
            )
            guia_id_efectiva = guia["id"]
    elif guia_id_efectiva:
        guia = obtener_guia(str(guia_id_efectiva), memoria=memoria)

    if accion_boton in ("mis_estrellas", "ver_estrellas"):
        permitido, retry_after, _ = tutor.limitador.verificar(uid, ip="telegram")
        if not permitido:
            raise ErrorLimiteTasa(
                "Has enviado muchos mensajes seguidos. Espera un momento y seguimos paso a paso.",
                retry_after_seg=retry_after,
            )
        return _construir_respuesta_estrellas(estado, guia_id_efectiva), guia, None

    if accion_boton == "reiniciar_guia":
        estado = memoria.limpiar_conversacion(uid, conservar_estrellas=True)
        if guia is not None:
            total_guia = max(3, min(5, len(guia.get("pasos") or []) or 3))
            estado = memoria.guardar_estado_usuario(
                uid,
                {
                    "guia_activa": guia["id"],
                    "paso_actual": 1,
                    "total_pasos": total_guia,
                    "esperando_confirmacion": False,
                    "tema_actual": guia.get("titulo", ""),
                },
            )

    estado_para_tutor = dict(estado)
    if guia_id_efectiva and not estado_para_tutor.get("guia_id"):
        estado_para_tutor["guia_id"] = guia_id_efectiva

    historial = memoria.obtener_historial(uid, limite=12)
    texto_entrada = (mensaje or "").strip()
    if not texto_entrada and accion_boton:
        texto_entrada = TEXTO_AMIGABLE_POR_ACCION.get(accion_boton, "Sigamos paso a paso.")

    respuesta = tutor.responder(
        uid=uid,
        mensaje=texto_entrada,
        accion_boton=accion_boton,
        historial=historial,
        estado_sesion=estado_para_tutor,
        guia=guia,
        ip="telegram",
    )

    nueva_medalla: str | None = None
    if respuesta.gana_estrella:
        logro = memoria.sumar_estrella(uid, 1, motivo=respuesta.mensaje_logro)
        respuesta.estrellas_totales = int(logro.get("estrellas", respuesta.estrellas_totales))
        medalla = logro.get("nueva_medalla")
        if isinstance(medalla, str) and medalla.strip():
            nueva_medalla = medalla.strip()

    if not respuesta.bloqueado_seguridad:
        memoria.guardar_estado_usuario(
            uid,
            {
                "nombre": nombre or estado.get("nombre") or "Explorador",
                "rol": "telegram",
                "guia_activa": respuesta.guia_id,
                "paso_actual": respuesta.paso_actual,
                "total_pasos": respuesta.total_pasos,
                "esperando_confirmacion": respuesta.esperando_confirmacion,
                "tema_actual": (guia or {}).get("titulo") or estado.get("tema_actual") or "",
            },
        )
        memoria.agregar_mensaje(
            uid,
            "usuario",
            texto_entrada,
            via=via,
            meta={"paso": respuesta.paso_actual},
        )
        memoria.agregar_mensaje(
            uid,
            "asistente",
            respuesta.mensaje_corto,
            via=via,
            meta={"paso": respuesta.paso_actual},
        )

    return respuesta, guia, nueva_medalla


def _extraer_guia_de_start(parametro: str, memoria: MemoriaEducativa) -> dict[str, Any] | None:
    """Resuelve deep-links `/start guia_<id>` o `/start <id>`."""
    limpio = str(parametro or "").strip()
    if not limpio:
        return None
    candidatos = [limpio]
    if limpio.startswith("guia_"):
        candidatos.insert(0, limpio[5:])
    for cand in candidatos:
        guia = obtener_guia(cand, memoria=memoria)
        if guia is not None:
            return guia
    return None


def procesar_update_telegram(
    update: dict[str, Any],
    *,
    tutor: TutorPedagogico | None = None,
    memoria: MemoriaEducativa | None = None,
    llm: CadenaLLM | None = None,
    cliente_http: httpx.Client | None = None,
    transport: httpx.BaseTransport | None = None,
    bot_token: str | None = None,
    public_app_url: str | None = None,
) -> dict[str, Any]:
    """Procesa un update entrante del webhook de Telegram y responde antes de retornar."""
    if not isinstance(update, dict):
        return {"ok": True, "procesado": False, "motivo": "payload_invalido"}

    mem = memoria if memoria is not None else obtener_memoria()
    tutor_activo = tutor if tutor is not None else TutorPedagogico(llm=llm)
    llm_activo = llm if llm is not None else tutor_activo.llm

    tg = ClienteTelegram(
        token=bot_token,
        cliente_http=cliente_http,
        transport=transport,
    )

    try:
        # 1. Toques en botones interactivos (`callback_query`)
        callback = update.get("callback_query")
        if isinstance(callback, dict):
            return _manejar_callback_query(
                callback=callback,
                tg=tg,
                tutor=tutor_activo,
                memoria=mem,
                public_app_url=public_app_url,
            )

        # 2. Mensajes de texto, comandos o notas de voz (`message`)
        mensaje_obj = update.get("message") or update.get("edited_message")
        if isinstance(mensaje_obj, dict):
            return _manejar_mensaje(
                mensaje_obj=mensaje_obj,
                tg=tg,
                tutor=tutor_activo,
                memoria=mem,
                llm=llm_activo,
                public_app_url=public_app_url,
            )

        return {"ok": True, "procesado": False, "motivo": "sin_evento_soportado"}
    finally:
        tg.cerrar()


def _manejar_callback_query(
    *,
    callback: dict[str, Any],
    tg: ClienteTelegram,
    tutor: TutorPedagogico,
    memoria: MemoriaEducativa,
    public_app_url: str | None,
) -> dict[str, Any]:
    callback_id = str(callback.get("id") or "").strip()
    if callback_id:
        tg.responder_callback(callback_id)

    msg_origen = callback.get("message") if isinstance(callback.get("message"), dict) else {}
    chat = msg_origen.get("chat") if isinstance(msg_origen.get("chat"), dict) else {}
    chat_id = chat.get("id")
    if chat_id is None:
        return {"ok": True, "procesado": False, "motivo": "callback_sin_chat"}

    tg.enviar_accion_chat(chat_id, "typing")

    remitente = callback.get("from") if isinstance(callback.get("from"), dict) else {}
    user_id = remitente.get("id") or chat_id
    uid = f"tg_{user_id}"
    nombre = str(remitente.get("first_name") or remitente.get("username") or "Explorador")[:80]
    data = str(callback.get("data") or "").strip()

    if data == "menu:guias":
        guias = listar_guias(memoria=memoria)
        texto = (
            "📚 Elige una guía educativa para avanzar juntos paso a paso.\n\n"
            "Cada paso es corto y puedes pedir pistas cuando quieras."
        )
        tg.enviar_mensaje(
            chat_id,
            texto,
            reply_markup=construir_teclado_guias(guias, public_app_url=public_app_url),
        )
        return {"ok": True, "procesado": True, "tipo": "menu_guias"}

    guia_id_solicitada: str | None = None
    accion_boton: str | None = None
    mensaje_texto = ""

    if data.startswith("guia:"):
        guia_id_solicitada = data.split(":", 1)[1].strip()
        guia_obj = obtener_guia(guia_id_solicitada, memoria=memoria)
        if guia_obj is None:
            guias = listar_guias(memoria=memoria)
            tg.enviar_mensaje(
                chat_id,
                "No encontré esa guía, pero aquí tienes las guías listas para empezar hoy:",
                reply_markup=construir_teclado_guias(guias, public_app_url=public_app_url),
            )
            return {"ok": True, "procesado": True, "tipo": "guia_no_encontrada"}
        mensaje_texto = f"Quiero empezar la guía {guia_obj.get('titulo', '')} paso a paso."
    elif data.startswith("accion:"):
        accion_raw = data.split(":", 1)[1].strip().lower()
        if accion_raw in MAPA_BOTON_A_GUIA:
            guia_id_solicitada = MAPA_BOTON_A_GUIA[accion_raw]
            mensaje_texto = "Quiero empezar esta guía educativa paso a paso."
        else:
            accion_boton = accion_raw
    else:
        accion_boton = "pedir_pista"

    try:
        respuesta, guia, nueva_medalla = _ejecutar_turno_tutor_telegram(
            uid=uid,
            nombre=nombre,
            mensaje=mensaje_texto,
            accion_boton=accion_boton,
            guia_id_solicitada=guia_id_solicitada,
            via="telegram_boton",
            tutor=tutor,
            memoria=memoria,
        )
    except ErrorLimiteTasa as exc:
        tg.enviar_mensaje(
            chat_id,
            f"⏳ {exc.mensaje}",
            reply_markup=construir_teclado_telegram(
                BOTONES_PASO_ESTANDAR,
                guia_id=guia_id_solicitada,
                public_app_url=public_app_url,
            ),
        )
        return {"ok": True, "procesado": True, "tipo": "rate_limit"}

    texto_salida = formatear_respuesta_telegram(respuesta, guia=guia, nueva_medalla=nueva_medalla)
    teclado = construir_teclado_telegram(
        respuesta.botones_sugeridos,
        guia_id=respuesta.guia_id,
        public_app_url=public_app_url,
    )
    tg.enviar_mensaje(chat_id, texto_salida, reply_markup=teclado)
    return {"ok": True, "procesado": True, "tipo": "callback", "uid": uid}


def _manejar_mensaje(
    *,
    mensaje_obj: dict[str, Any],
    tg: ClienteTelegram,
    tutor: TutorPedagogico,
    memoria: MemoriaEducativa,
    llm: CadenaLLM,
    public_app_url: str | None,
) -> dict[str, Any]:
    chat = mensaje_obj.get("chat") if isinstance(mensaje_obj.get("chat"), dict) else {}
    chat_id = chat.get("id")
    if chat_id is None:
        return {"ok": True, "procesado": False, "motivo": "mensaje_sin_chat"}

    # Indicador inmediato de que Apolo está pensando
    tg.enviar_accion_chat(chat_id, "typing")

    remitente = mensaje_obj.get("from") if isinstance(mensaje_obj.get("from"), dict) else {}
    user_id = remitente.get("id") or chat_id
    uid = f"tg_{user_id}"
    nombre = str(remitente.get("first_name") or remitente.get("username") or "Explorador")[:80]

    texto_bruto = str(mensaje_obj.get("text") or "").strip()
    voz_obj = mensaje_obj.get("voice") or mensaje_obj.get("audio")

    # 1. Comandos de Telegram (`/start`, `/guias`, `/estrellas`, `/reiniciar`)
    if texto_bruto.startswith("/"):
        partes = texto_bruto.split(maxsplit=1)
        comando = partes[0].split("@", 1)[0].lower()
        argumento = partes[1].strip() if len(partes) > 1 else ""

        if comando == "/start":
            memoria.guardar_estado_usuario(uid, {"nombre": nombre, "rol": "telegram"})
            guia_deep = _extraer_guia_de_start(argumento, memoria=memoria)
            if guia_deep is not None:
                try:
                    respuesta, guia, nueva_medalla = _ejecutar_turno_tutor_telegram(
                        uid=uid,
                        nombre=nombre,
                        mensaje=f"Quiero empezar la guía {guia_deep.get('titulo', '')} paso a paso.",
                        accion_boton=None,
                        guia_id_solicitada=guia_deep["id"],
                        via="telegram",
                        tutor=tutor,
                        memoria=memoria,
                    )
                    texto_salida = formatear_respuesta_telegram(
                        respuesta,
                        guia=guia,
                        nueva_medalla=nueva_medalla,
                    )
                    teclado = construir_teclado_telegram(
                        respuesta.botones_sugeridos,
                        guia_id=respuesta.guia_id,
                        public_app_url=public_app_url,
                    )
                    tg.enviar_mensaje(chat_id, texto_salida, reply_markup=teclado)
                    return {"ok": True, "procesado": True, "tipo": "start_guia", "guia_id": guia_deep["id"]}
                except ErrorLimiteTasa as exc:
                    tg.enviar_mensaje(
                        chat_id,
                        f"⏳ {exc.mensaje}",
                        reply_markup=construir_teclado_telegram(
                            BOTONES_TEMAS_SEGUROS,
                            public_app_url=public_app_url,
                        ),
                    )
                    return {"ok": True, "procesado": True, "tipo": "rate_limit"}

            guias = listar_guias(memoria=memoria)
            bienvenida = (
                f"¡Hola, {nombre}! 🌟 Soy Apolo Educativo.\n\n"
                "Aquí aprendemos en pasos cortos, sin prisa y puedes responder escribiendo, "
                "mandando una nota de voz 🎙️ o tocando los botones de abajo.\n\n"
                "Elige una guía para empezar:"
            )
            tg.enviar_mensaje(
                chat_id,
                bienvenida,
                reply_markup=construir_teclado_guias(guias, public_app_url=public_app_url),
            )
            return {"ok": True, "procesado": True, "tipo": "start"}

        if comando == "/guias":
            guias = listar_guias(memoria=memoria)
            tg.enviar_mensaje(
                chat_id,
                "📚 Estas son las guías educativas listas para explorar hoy. Toca una para comenzar:",
                reply_markup=construir_teclado_guias(guias, public_app_url=public_app_url),
            )
            return {"ok": True, "procesado": True, "tipo": "guias"}

        if comando == "/estrellas":
            estado = memoria.obtener_estado_usuario(uid)
            resp_estrellas = _construir_respuesta_estrellas(estado, estado.get("guia_activa"))
            tg.enviar_mensaje(
                chat_id,
                formatear_respuesta_telegram(resp_estrellas),
                reply_markup=construir_teclado_telegram(
                    resp_estrellas.botones_sugeridos,
                    guia_id=resp_estrellas.guia_id,
                    public_app_url=public_app_url,
                ),
            )
            return {"ok": True, "procesado": True, "tipo": "estrellas"}

        if comando == "/reiniciar":
            estado_nuevo = memoria.limpiar_conversacion(uid, conservar_estrellas=True)
            estrellas = int(estado_nuevo.get("estrellas") or 0)
            guias = listar_guias(memoria=memoria)
            tg.enviar_mensaje(
                chat_id,
                f"🔄 ¡Listo! Reiniciamos la sesión conservando tus {estrellas} estrellas.\n\n"
                "Elige la guía con la que quieres continuar:",
                reply_markup=construir_teclado_guias(guias, public_app_url=public_app_url),
            )
            return {"ok": True, "procesado": True, "tipo": "reiniciar"}

    # 2. Notas de voz (`voice` o `audio`)
    via = "telegram"
    if isinstance(voz_obj, dict) and voz_obj.get("file_id"):
        via = "telegram_voz"
        file_id = str(voz_obj.get("file_id") or "").strip()
        mime_type = str(voz_obj.get("mime_type") or "audio/ogg").strip()
        file_path = tg.obtener_archivo(file_id)
        audio_bytes = b""
        if file_path:
            try:
                audio_bytes = tg.descargar_archivo(file_path)
            except Exception as exc:
                registrar("telegram_error_descarga_voz", detalle=str(exc)[:120])
                audio_bytes = b""

        transcripcion = ""
        if audio_bytes:
            try:
                transcripcion = llm.transcribir_audio(audio_bytes, mime_type=mime_type)
            except (ErrorLLM, Exception) as exc:
                registrar("telegram_error_transcripcion", detalle=str(exc)[:120])
                transcripcion = ""

        if not transcripcion.strip():
            estado = memoria.obtener_estado_usuario(uid)
            tg.enviar_mensaje(
                chat_id,
                "🎙️ No alcancé a escucharte bien. Puedes enviarme otra nota de voz despacio "
                "o tocar uno de los botones grandes de abajo.",
                reply_markup=construir_teclado_telegram(
                    BOTONES_PASO_ESTANDAR,
                    guia_id=estado.get("guia_activa"),
                    public_app_url=public_app_url,
                ),
            )
            return {"ok": True, "procesado": True, "tipo": "voz_vacia", "uid": uid}

        texto_bruto = transcripcion.strip()

    if not texto_bruto:
        guias = listar_guias(memoria=memoria)
        tg.enviar_mensaje(
            chat_id,
            "¡Hola! Puedes escribirme, enviarme una nota de voz 🎙️ o elegir una guía abajo:",
            reply_markup=construir_teclado_guias(guias, public_app_url=public_app_url),
        )
        return {"ok": True, "procesado": True, "tipo": "mensaje_vacio"}

    # 3. Turno pedagógico normal (texto o voz transcrita)
    try:
        respuesta, guia, nueva_medalla = _ejecutar_turno_tutor_telegram(
            uid=uid,
            nombre=nombre,
            mensaje=texto_bruto,
            accion_boton=None,
            guia_id_solicitada=None,
            via=via,
            tutor=tutor,
            memoria=memoria,
        )
    except ErrorLimiteTasa as exc:
        tg.enviar_mensaje(
            chat_id,
            f"⏳ {exc.mensaje}",
            reply_markup=construir_teclado_telegram(
                BOTONES_PASO_ESTANDAR,
                public_app_url=public_app_url,
            ),
        )
        return {"ok": True, "procesado": True, "tipo": "rate_limit"}

    texto_salida = formatear_respuesta_telegram(respuesta, guia=guia, nueva_medalla=nueva_medalla)
    if via == "telegram_voz":
        texto_salida = f"🎙️ Escuché: «{texto_bruto}»\n\n{texto_salida}"

    teclado = construir_teclado_telegram(
        respuesta.botones_sugeridos,
        guia_id=respuesta.guia_id,
        public_app_url=public_app_url,
    )
    tg.enviar_mensaje(chat_id, texto_salida, reply_markup=teclado)
    return {
        "ok": True,
        "procesado": True,
        "tipo": via,
        "uid": uid,
        "transcripcion": texto_bruto if via == "telegram_voz" else None,
    }
