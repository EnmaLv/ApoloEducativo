"""Cliente del modelo de lenguaje con rotación multiclave Gemini, JSON estructurado y voz.

Características principales:
- Rotación automática multiclave para Gemini usando `config.obtener_claves_gemini()`
  (`GEMINI_API_KEYS`, `GEMINI_API_KEY`, `GEMINI_API_KEY_1..N`) y respaldo secundario
  con Groq / OpenRouter si están configurados.
- Fallback automático de modelo en Gemini ante errores 404/model_not_found
  (`gemini-2.5-flash`, `gemini-2.0-flash`) antes de poner la clave en reposo.
- Salida JSON estructurada (`completar_json`) con extracción tolerante de bloques JSON.
- Transcripción de notas de voz (`transcribir_audio`) vía API REST v1beta de Gemini
  pasando la clave únicamente en cabecera HTTP (`x-goog-api-key`) y filtrando ruido.
"""
from __future__ import annotations

import base64
import json
import re
import time
from typing import Any, Callable

import httpx
from openai import APIError, APITimeoutError, OpenAI

from . import config
from .config import PROVEEDORES, TIEMPO_LLM, obtener_claves, obtener_claves_gemini
from .registro import registrar
from .voz.texto import es_alucinacion

REPOSO = 120        # segundos que se salta un proveedor tras fallo transitorio
REPOSO_CUOTA = 900  # segundos (15 min) tras 401/403/429 o cuota agotada
REPOSO_RAPIDO = 15  # segundos de reposo breve cuando vence un timeout rápido
TIMEOUT_INTENTO_LLM = min(float(TIEMPO_LLM), 12.0)  # timeout ágil por intento para evitar cuelgues en 503
TIMEOUT_STT_GROQ = 10.0

MODELOS_RESPALDO_GEMINI: tuple[str, ...] = (
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-flash-lite-latest",
    "gemini-2.5-flash",
    "gemini-2.0-flash",
)
CODIGOS_MODELO_REINTENTABLE: tuple[int, ...] = (404, 500, 502, 503, 504)

INSTRUCCION_TRANSCRIPCION_VOZ = (
    "Transcribe exactamente lo que dice la voz en español, corrigiendo solo ruidos evidentes "
    "y siendo comprensivo con pronunciación infantil o pausada. Devuelve únicamente el texto dicho, "
    "sin comillas ni explicaciones. Si solo hay silencio o ruido ininteligible, devuelve cadena vacía."
)

_MARCADORES_CUOTA = (
    "quota",
    "rate_limit",
    "rate limit",
    "resource_exhausted",
    "too many requests",
    "exhausted",
)


def _familia_proveedor(nombre_slot: str) -> str:
    """Devuelve la familia base del slot (p. ej. 'gemini#2' -> 'gemini')."""
    return nombre_slot.split("#", 1)[0]


def _calcular_reposo(error: Exception) -> int:
    """Elige cooldown largo ante límites de cuota/clave inválida y corto ante fallos transitorios."""
    codigo = getattr(error, "status_code", None)
    if codigo in (401, 403, 429):
        return REPOSO_CUOTA
    texto = str(error).lower()
    if any(m in texto for m in _MARCADORES_CUOTA):
        return REPOSO_CUOTA
    return REPOSO


def _es_error_modelo_no_encontrado(error: Exception) -> bool:
    """True si el error indica que el nombre de modelo no existe (404 / model_not_found)."""
    codigo = getattr(error, "status_code", None)
    if codigo == 404:
        return True
    texto = str(error).lower()
    return (
        "model_not_found" in texto
        or "is not found" in texto
        or "not found for api version" in texto
        or "does not exist" in texto
    )


def _es_error_modelo_reintentable(error: Exception) -> bool:
    """True si el fallo corresponde al modelo específico (404/500/502/503/504 o sobrecarga)."""
    codigo = getattr(error, "status_code", None)
    if codigo in (401, 403):
        return False
    if codigo in CODIGOS_MODELO_REINTENTABLE:
        return True
    if _es_error_modelo_no_encontrado(error):
        return True
    if isinstance(error, (APITimeoutError, TimeoutError)):
        return True
    texto = str(error).lower()
    return (
        "high demand" in texto
        or "overloaded" in texto
        or "service unavailable" in texto
        or "temporarily unavailable" in texto
    )


def _es_error_response_format(error: Exception) -> bool:
    """True si el proveedor rechazó el parámetro `response_format`."""
    codigo = getattr(error, "status_code", None)
    if codigo not in (400, 422):
        return False
    texto = str(error).lower()
    return "response_format" in texto or "json_object" in texto or "unsupported" in texto


def _modelos_candidatos_slot(nombre_slot: str, modelo_base: str) -> list[str]:
    """Devuelve la lista ordenada de modelos a probar en un slot (con respaldo para Gemini)."""
    if _familia_proveedor(nombre_slot) == "gemini":
        if modelo_base in ("gemini-3.5-flash", "gemini-2.5-flash"):
            candidatos = list(MODELOS_RESPALDO_GEMINI)
            if modelo_base not in candidatos:
                candidatos.append(modelo_base)
            return candidatos
        candidatos = [modelo_base]
        for respaldo in MODELOS_RESPALDO_GEMINI:
            if respaldo not in candidatos:
                candidatos.append(respaldo)
        return candidatos
    return [modelo_base]


def _resolver_mime_y_extension(mime_type: str) -> tuple[str, str]:
    """Normaliza el MIME de audio y devuelve `(extension, mime_limpio)` para STT."""
    mime_limpio = (mime_type or "audio/webm").split(";", 1)[0].strip().lower() or "audio/webm"
    if "webm" in mime_limpio:
        return "webm", mime_limpio
    if "ogg" in mime_limpio or "opus" in mime_limpio:
        return "ogg", mime_limpio
    if "mp4" in mime_limpio or "m4a" in mime_limpio:
        return "m4a", mime_limpio
    if "mpeg" in mime_limpio or "mp3" in mime_limpio:
        return "mp3", mime_limpio
    if "wav" in mime_limpio:
        return "wav", mime_limpio
    return "webm", mime_limpio


def _ocultar_claves(texto: str, claves: list[str]) -> str:
    """Enmascara cualquier clave configurada para impedir fugas en logs o excepciones."""
    if not texto or not claves:
        return texto
    resultado = texto
    for clave in sorted(claves, key=len, reverse=True):
        if clave and clave in resultado:
            resultado = resultado.replace(clave, "[clave-oculta]")
    return resultado


def _extraer_texto_contenido(contenido: Any) -> str:
    """Extrae texto plano de `content` (str o lista multimodal estilo OpenAI)."""
    if isinstance(contenido, str):
        return contenido
    if isinstance(contenido, list):
        partes: list[str] = []
        for item in contenido:
            if isinstance(item, dict) and item.get("type") == "text":
                t = str(item.get("text", "")).strip()
                if t:
                    partes.append(t)
        return " ".join(partes)
    return ""


def _extraer_objeto_json(texto: str) -> dict[str, Any]:
    """Extrae y parsea el primer objeto JSON `{...}` válido desde la salida del modelo."""
    bruto = (texto or "").strip()
    if not bruto:
        raise ValueError("Respuesta JSON vacía del modelo.")

    # Quitar cercas de bloque markdown ```json ... ```
    bloque = re.search(r"```(?:json)?\s*(\{.*\})\s*```", bruto, flags=re.S | re.I)
    if bloque:
        bruto = bloque.group(1).strip()

    try:
        datos = json.loads(bruto)
        if isinstance(datos, dict):
            return datos
    except json.JSONDecodeError:
        pass

    # Búsqueda tolerante del primer objeto JSON balanceado `{...}`
    inicio = bruto.find("{")
    while inicio != -1:
        profundidad = 0
        en_cadena = False
        escapado = False
        for idx in range(inicio, len(bruto)):
            c = bruto[idx]
            if en_cadena:
                if escapado:
                    escapado = False
                elif c == "\\":
                    escapado = True
                elif c == '"':
                    en_cadena = False
                continue
            if c == '"':
                en_cadena = True
            elif c == "{":
                profundidad += 1
            elif c == "}":
                profundidad -= 1
                if profundidad == 0:
                    fragmento = bruto[inicio : idx + 1]
                    try:
                        datos = json.loads(fragmento)
                        if isinstance(datos, dict):
                            return datos
                    except json.JSONDecodeError:
                        break
        inicio = bruto.find("{", inicio + 1)

    raise ValueError("No se encontró un objeto JSON válido en la respuesta del modelo.")


def resumir_contexto_reciente(
    mensajes: list[dict],
    max_mensajes: int = 12,
    max_chars: int = 2400,
) -> str:
    """Formatea los últimos turnos de usuario/asistente como bloque de contexto en texto plano.

    Acepta tanto el formato OpenAI (`{"role": "user"|"assistant", "content": ...}`)
    como el de historial (`{"rol": "usuario"|"asistente", "texto": ...}`).
    """
    if not mensajes or max_mensajes <= 0 or max_chars <= 0:
        return ""

    encabezado = "## Contexto reciente de esta conversación (continúa con naturalidad desde aquí)"
    turnos: list[tuple[str, str]] = []
    for m in mensajes:
        if not isinstance(m, dict) or m.get("_efimero_imagen"):
            continue
        rol_bruto = str(m.get("role") or m.get("rol") or "").strip().lower()
        if rol_bruto in ("user", "usuario"):
            etiqueta = "Usuario"
        elif rol_bruto in ("assistant", "asistente"):
            etiqueta = "Asistente"
        else:
            continue

        if "content" in m:
            texto = _extraer_texto_contenido(m.get("content"))
        else:
            texto = _extraer_texto_contenido(m.get("texto", ""))
        texto = " ".join(texto.split())
        if texto:
            turnos.append((etiqueta, texto))

    if not turnos:
        return ""

    recientes = turnos[-max_mensajes:]
    if len(encabezado) >= max_chars:
        return encabezado[:max_chars]

    lineas_inversas: list[str] = []
    disponible = max_chars - len(encabezado)
    for etiqueta, texto in reversed(recientes):
        prefijo = f"\n- {etiqueta}: "
        linea = prefijo + texto
        if len(linea) <= disponible:
            lineas_inversas.append(linea)
            disponible -= len(linea)
        elif not lineas_inversas and disponible > len(prefijo) + 3:
            corte = disponible - len(prefijo) - 3
            lineas_inversas.append(f"{prefijo}{texto[:corte].rstrip()}...")
            break
        else:
            break

    if not lineas_inversas:
        return ""
    return encabezado + "".join(reversed(lineas_inversas))


class ErrorLLM(Exception):
    """Error cuando ningún proveedor/clave de LLM logra responder."""


def mensaje_imagen_usuario(jpeg_bytes: bytes, nota: str = "Captura actual de la pantalla.") -> dict:
    """Crea un mensaje de usuario multimodal compatible con OpenAI (JPEG en base64)."""
    b64 = base64.b64encode(jpeg_bytes).decode("ascii")
    return {
        "role": "user",
        "content": [
            {"type": "text", "text": nota},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
        ],
        "_efimero_imagen": True,
    }


def _tiene_imagenes(mensajes: list[dict]) -> bool:
    """True si algún mensaje contiene bloques de imagen (`image_url`)."""
    for m in mensajes:
        contenido = m.get("content")
        if isinstance(contenido, list) and any(
            isinstance(item, dict) and item.get("type") == "image_url" for item in contenido
        ):
            return True
    return False


def _quitar_imagenes(mensajes: list[dict]) -> list[dict]:
    """Elimina bloques `image_url` para respaldar proveedores solo-texto."""
    salida: list[dict] = []
    for m in mensajes:
        if m.get("_efimero_imagen"):
            continue
        contenido = m.get("content")
        if not isinstance(contenido, list) or not any(
            isinstance(item, dict) and item.get("type") == "image_url" for item in contenido
        ):
            salida.append(m)
            continue

        restantes = [
            item for item in contenido
            if not (isinstance(item, dict) and item.get("type") == "image_url")
        ]
        if not restantes:
            copia = dict(m)
            copia["content"] = ""
            salida.append(copia)
            continue

        if all(isinstance(item, dict) and item.get("type") == "text" for item in restantes):
            texto = "\n".join(
                str(item.get("text", "")).strip()
                for item in restantes
                if str(item.get("text", "")).strip()
            )
            copia = dict(m)
            copia["content"] = texto
            salida.append(copia)
        else:
            copia = dict(m)
            copia["content"] = restantes
            salida.append(copia)
    return salida


def _limpiar(mensajes: list[dict], proveedor: str) -> list[dict]:
    """Prepara el historial eliminando metadatos internos antes de enviarlo al proveedor."""
    salida = []
    for m in mensajes:
        origen = m.get("_proveedor")
        m = {k: v for k, v in m.items() if not k.startswith("_")}
        if m.get("role") == "assistant" and _familia_proveedor(str(origen or "")) != _familia_proveedor(proveedor):
            limpio: dict[str, Any] = {"role": "assistant", "content": m.get("content") or ""}
            if m.get("tool_calls"):
                limpio["tool_calls"] = [
                    {
                        "id": tc["id"],
                        "type": "function",
                        "function": {
                            "name": tc["function"]["name"],
                            "arguments": tc["function"]["arguments"],
                        },
                    }
                    for tc in m["tool_calls"]
                ]
            m = limpio
        salida.append(m)
    return salida


def _acumular_tool_call(acumulador: dict[int, dict], tc: Any) -> None:
    """Reensambla un fragmento de `tool_call` en streaming dentro de `acumulador`."""
    idx = getattr(tc, "index", None)
    if idx is None:
        idx = 0
    entrada = acumulador.get(idx)
    if entrada is None:
        entrada = {
            "id": "",
            "type": "function",
            "function": {"name": "", "arguments": ""},
        }
        acumulador[idx] = entrada

    tc_id = getattr(tc, "id", None)
    if tc_id:
        entrada["id"] = tc_id
    tc_type = getattr(tc, "type", None)
    if tc_type:
        entrada["type"] = tc_type

    fn = getattr(tc, "function", None)
    if fn is not None:
        fn_name = getattr(fn, "name", None)
        if fn_name:
            entrada["function"]["name"] += fn_name
        fn_args = getattr(fn, "arguments", None)
        if fn_args:
            entrada["function"]["arguments"] += fn_args

    extra_content = getattr(tc, "extra_content", None)
    if extra_content is not None and "extra_content" not in entrada:
        if hasattr(extra_content, "model_dump"):
            extra_content = extra_content.model_dump(exclude_none=True)
        entrada["extra_content"] = extra_content
    else:
        model_extra = getattr(tc, "model_extra", None)
        if isinstance(model_extra, dict):
            for k, v in model_extra.items():
                if v is not None and k not in entrada:
                    if hasattr(v, "model_dump"):
                        v = v.model_dump(exclude_none=True)
                    entrada[k] = v


class CadenaLLM:
    """Cadena de proveedores LLM con rotación multiclave Gemini y fallback automático."""

    def __init__(self):
        self.clientes: list[tuple[str, str, OpenAI]] = []
        self._claves_activas: list[str] = []
        self._claves_gemini: list[str] = []
        self._modelo_gemini: str = config.GEMINI_MODEL
        self._modelos_resueltos: dict[str, str] = {}

        for p in PROVEEDORES:
            if p["nombre"] == "gemini":
                claves = obtener_claves_gemini()
                self._claves_gemini = list(claves)
                self._modelo_gemini = p["modelo"]
            else:
                claves = obtener_claves(p["clave"])
            if not claves:
                continue
            self._claves_activas.extend(claves)
            if len(claves) == 1:
                cliente = OpenAI(
                    api_key=claves[0],
                    base_url=p["base_url"],
                    timeout=TIMEOUT_INTENTO_LLM,
                    max_retries=0,
                )
                self.clientes.append((p["nombre"], p["modelo"], cliente))
            else:
                for idx, clave in enumerate(claves):
                    slot_nombre = f"{p['nombre']}#{idx + 1}"
                    cliente = OpenAI(
                        api_key=clave,
                        base_url=p["base_url"],
                        timeout=TIMEOUT_INTENTO_LLM,
                        max_retries=0,
                    )
                    self.clientes.append((slot_nombre, p["modelo"], cliente))

        self.en_reposo: dict[str, float] = {}
        self.ultimo: str | None = None

    @property
    def disponibles(self) -> list[str]:
        return [
            f"{n} ({self._modelos_resueltos.get(n, m)})"
            for n, m, _ in self.clientes
        ]

    def _candidatos(self) -> list[tuple[str, str, OpenAI]]:
        ahora = time.time()
        return [c for c in self.clientes if self.en_reposo.get(c[0], 0) < ahora] or self.clientes

    def _modelos_para_slot(self, nombre: str, modelo_inicial: str) -> list[str]:
        preferido = self._modelos_resueltos.get(nombre, modelo_inicial)
        return _modelos_candidatos_slot(nombre, preferido)

    def _registrar_exito(self, nombre: str, modelo_usado: str) -> None:
        self._modelos_resueltos[nombre] = modelo_usado
        if _familia_proveedor(nombre) == "gemini":
            self._modelo_gemini = modelo_usado
        if self.ultimo != nombre:
            registrar("proveedor", nombre=nombre, modelo=modelo_usado)
        self.ultimo = nombre

    def completar(
        self,
        mensajes: list[dict],
        herramientas: list[dict] | None = None,
        timeout_max: float | None = None,
        temperatura: float = 0.2,
    ) -> dict:
        """Devuelve el mensaje del asistente como dict, con '_proveedor' añadido."""
        if not self.clientes:
            raise ErrorLLM("No hay ninguna clave de API configurada en el servidor.")

        fecha_limite = (time.monotonic() + float(timeout_max)) if timeout_max is not None else None
        es_ruta_rapida = timeout_max is not None and float(timeout_max) <= 5.0
        fallos: list[str] = []

        for nombre, modelo_base, cliente in self._candidatos():
            modelos_a_probar = self._modelos_para_slot(nombre, modelo_base)
            idx_modelo = 0
            mensajes_intento = mensajes
            reintento_sin_imagen = False

            while idx_modelo < len(modelos_a_probar):
                modelo_actual = modelos_a_probar[idx_modelo]
                cliente_llamada = cliente
                if fecha_limite is not None:
                    restante = fecha_limite - time.monotonic()
                    if restante <= 0.15:
                        raise ErrorLLM("Tiempo límite rápido agotado")
                    timeout_llamada = min(TIMEOUT_INTENTO_LLM, max(0.5, restante))
                    if hasattr(cliente, "with_options"):
                        cliente_llamada = cliente.with_options(timeout=timeout_llamada)
                try:
                    r = cliente_llamada.chat.completions.create(
                        model=modelo_actual,
                        messages=_limpiar(mensajes_intento, nombre),
                        tools=herramientas or None,
                        temperature=temperatura,
                    )
                    if not r.choices:
                        raise ValueError("respuesta vacía")
                    msg = r.choices[0].message.model_dump(exclude_none=True)
                    msg["_proveedor"] = nombre
                    self._registrar_exito(nombre, modelo_actual)
                    return msg
                except (APIError, ValueError, TimeoutError) as e:
                    codigo = getattr(e, "status_code", None)
                    if (
                        codigo not in (401, 403)
                        and (_es_error_modelo_reintentable(e) or modelo_actual == "gemini-3.5-flash")
                        and idx_modelo + 1 < len(modelos_a_probar)
                    ):
                        detalle_parcial = _ocultar_claves(str(e), self._claves_activas)[:120]
                        fallos.append(
                            f"{nombre} ({modelo_actual}): {codigo or type(e).__name__} {detalle_parcial}"
                        )
                        idx_modelo += 1
                        continue
                    if (
                        not reintento_sin_imagen
                        and codigo in (400, 422)
                        and _tiene_imagenes(mensajes_intento)
                    ):
                        reintento_sin_imagen = True
                        mensajes_intento = _quitar_imagenes(mensajes_intento)
                        continue
                    detalle_err = _ocultar_claves(str(e), self._claves_activas)[:160]
                    motivo = _ocultar_claves(
                        f"{nombre} ({modelo_actual}): {codigo or type(e).__name__} {detalle_err}",
                        self._claves_activas,
                    )
                    fallos.append(motivo)
                    registrar("fallo_proveedor", detalle=motivo)
                    if es_ruta_rapida and isinstance(e, (APITimeoutError, TimeoutError)):
                        reposo = REPOSO_RAPIDO
                    else:
                        reposo = _calcular_reposo(e)
                    self.en_reposo[nombre] = time.time() + reposo
                    break

        raise ErrorLLM("Ningún proveedor respondió:\n  - " + "\n  - ".join(fallos))

    def completar_json(
        self,
        mensajes: list[dict],
        temperatura: float = 0.3,
        timeout_max: float | None = None,
    ) -> dict[str, Any]:
        """Solicita una respuesta JSON estructurada rotando entre claves y proveedores."""
        if not self.clientes:
            raise ErrorLLM("No hay ninguna clave de API configurada en el servidor.")

        fecha_limite = (time.monotonic() + float(timeout_max)) if timeout_max is not None else None
        es_ruta_rapida = timeout_max is not None and float(timeout_max) <= 5.0
        fallos: list[str] = []

        for nombre, modelo_base, cliente in self._candidatos():
            modelos_a_probar = self._modelos_para_slot(nombre, modelo_base)
            idx_modelo = 0
            usar_response_format = True

            while idx_modelo < len(modelos_a_probar):
                modelo_actual = modelos_a_probar[idx_modelo]
                cliente_llamada = cliente
                if fecha_limite is not None:
                    restante = fecha_limite - time.monotonic()
                    if restante <= 0.15:
                        raise ErrorLLM("Tiempo límite rápido agotado")
                    timeout_llamada = min(TIMEOUT_INTENTO_LLM, max(0.5, restante))
                    if hasattr(cliente, "with_options"):
                        cliente_llamada = cliente.with_options(timeout=timeout_llamada)
                try:
                    kwargs: dict[str, Any] = {
                        "model": modelo_actual,
                        "messages": _limpiar(mensajes, nombre),
                        "temperature": temperatura,
                    }
                    if usar_response_format:
                        kwargs["response_format"] = {"type": "json_object"}
                    r = cliente_llamada.chat.completions.create(**kwargs)
                    if not r.choices:
                        raise ValueError("respuesta vacía")
                    contenido = _extraer_texto_contenido(r.choices[0].message.content)
                    objeto = _extraer_objeto_json(contenido)
                    self._registrar_exito(nombre, modelo_actual)
                    return objeto
                except (APIError, ValueError, TimeoutError) as e:
                    codigo = getattr(e, "status_code", None)
                    if (
                        codigo not in (401, 403)
                        and (_es_error_modelo_reintentable(e) or modelo_actual == "gemini-3.5-flash")
                        and idx_modelo + 1 < len(modelos_a_probar)
                    ):
                        detalle_parcial = _ocultar_claves(str(e), self._claves_activas)[:120]
                        fallos.append(
                            f"{nombre} ({modelo_actual}): {codigo or type(e).__name__} {detalle_parcial}"
                        )
                        idx_modelo += 1
                        continue
                    if usar_response_format and _es_error_response_format(e):
                        usar_response_format = False
                        continue
                    detalle_err = _ocultar_claves(str(e), self._claves_activas)[:160]
                    motivo = _ocultar_claves(
                        f"{nombre} ({modelo_actual}): {codigo or type(e).__name__} {detalle_err}",
                        self._claves_activas,
                    )
                    fallos.append(motivo)
                    registrar("fallo_proveedor", detalle=motivo)
                    if es_ruta_rapida and isinstance(e, (APITimeoutError, TimeoutError)):
                        reposo = REPOSO_RAPIDO
                    else:
                        reposo = _calcular_reposo(e)
                    self.en_reposo[nombre] = time.time() + reposo
                    break

        raise ErrorLLM("Ningún proveedor devolvió JSON válido:\n  - " + "\n  - ".join(fallos))

    def transcribir_audio(self, audio_bytes: bytes, mime_type: str = "audio/webm") -> str:
        """Transcribe audio infantil en español: prioridad Groq Whisper (<300 ms) + respaldo Gemini v1beta."""
        if not audio_bytes:
            return ""

        ext, mime_limpio = _resolver_mime_y_extension(mime_type)
        claves_groq = obtener_claves("GROQ_API_KEY")
        claves_gemini = list(self._claves_gemini) or obtener_claves_gemini()
        claves_ocultables = list(set(self._claves_activas + claves_groq + claves_gemini))
        fallos: list[str] = []

        # Prioridad 1: Groq Whisper (whisper-large-v3-turbo), igual que AsistenteApolo local
        if claves_groq:
            for idx_g, clave_groq in enumerate(claves_groq):
                slot_groq = f"groq_stt#{idx_g + 1}" if len(claves_groq) > 1 else "groq_stt"
                try:
                    respuesta_groq = httpx.post(
                        "https://api.groq.com/openai/v1/audio/transcriptions",
                        headers={"Authorization": f"Bearer {clave_groq}"},
                        files={"file": (f"voz.{ext}", audio_bytes, mime_limpio)},
                        data={
                            "model": config.VOZ_STT_MODELO,
                            "language": "es",
                            "temperature": "0",
                            "prompt": config.VOZ_VOCABULARIO,
                        },
                        timeout=TIMEOUT_STT_GROQ,
                    )
                    if respuesta_groq.status_code == 200:
                        datos_groq = respuesta_groq.json()
                        texto_groq = str((datos_groq or {}).get("text") or "").strip().strip("\"'").strip()
                        if not texto_groq or es_alucinacion(texto_groq):
                            return ""
                        return texto_groq
                    detalle_g = _ocultar_claves(respuesta_groq.text[:140], claves_ocultables)
                    fallos.append(
                        f"{slot_groq} ({config.VOZ_STT_MODELO}): HTTP {respuesta_groq.status_code} {detalle_g}"
                    )
                except Exception as exc:
                    detalle_g = _ocultar_claves(str(exc), claves_ocultables)[:140]
                    fallos.append(f"{slot_groq} ({config.VOZ_STT_MODELO}): {type(exc).__name__} {detalle_g}")

        # Prioridad 2: Gemini REST v1beta con rotación de modelos (2.5-flash -> 2.0-flash) y claves
        if not claves_gemini:
            if fallos:
                raise ErrorLLM(
                    "No fue posible transcribir el audio:\n  - "
                    + "\n  - ".join(_ocultar_claves(f, claves_ocultables) for f in fallos)
                )
            raise ErrorLLM("No hay claves de Groq ni Gemini configuradas para transcribir audio.")

        audio_b64 = base64.b64encode(audio_bytes).decode("ascii")
        modelos = _modelos_candidatos_slot("gemini", self._modelo_gemini)

        cuerpo = {
            "contents": [
                {
                    "parts": [
                        {"text": INSTRUCCION_TRANSCRIPCION_VOZ},
                        {
                            "inline_data": {
                                "mime_type": mime_limpio,
                                "data": audio_b64,
                            }
                        },
                    ]
                }
            ],
            "generationConfig": {"temperature": 0.0},
        }

        ahora = time.time()
        slots_gemini = [
            (f"gemini#{idx + 1}" if len(claves_gemini) > 1 else "gemini", clave)
            for idx, clave in enumerate(claves_gemini)
        ]
        candidatos = [s for s in slots_gemini if self.en_reposo.get(s[0], 0) < ahora] or slots_gemini

        for nombre_slot, clave in candidatos:
            for idx_m, modelo_actual in enumerate(modelos):
                url = (
                    f"https://generativelanguage.googleapis.com/v1beta/"
                    f"models/{modelo_actual}:generateContent"
                )
                hay_mas_modelos = idx_m + 1 < len(modelos)
                try:
                    respuesta = httpx.post(
                        url,
                        headers={
                            "x-goog-api-key": clave,
                            "Content-Type": "application/json",
                        },
                        json=cuerpo,
                        timeout=TIMEOUT_INTENTO_LLM,
                    )
                    codigo = respuesta.status_code
                    if codigo >= 400:
                        detalle = _ocultar_claves(respuesta.text[:160], claves_ocultables)
                        fallos.append(f"{nombre_slot} ({modelo_actual}): HTTP {codigo} {detalle}")
                        if codigo in (401, 403):
                            self.en_reposo[nombre_slot] = time.time() + REPOSO_CUOTA
                            break
                        if (codigo in CODIGOS_MODELO_REINTENTABLE or modelo_actual == "gemini-3.5-flash") and hay_mas_modelos:
                            continue
                        if codigo == 429 and hay_mas_modelos:
                            continue
                        reposo = REPOSO_CUOTA if codigo == 429 else REPOSO
                        self.en_reposo[nombre_slot] = time.time() + reposo
                        break

                    datos = respuesta.json()
                    partes_texto: list[str] = []
                    for cand in datos.get("candidates") or []:
                        contenido = cand.get("content") or {}
                        for parte in contenido.get("parts") or []:
                            t = parte.get("text")
                            if isinstance(t, str) and t.strip():
                                partes_texto.append(t.strip())
                    texto = " ".join(partes_texto).strip().strip("\"'").strip()
                    self._modelo_gemini = modelo_actual
                    if not texto or es_alucinacion(texto):
                        return ""
                    return texto
                except Exception as exc:
                    detalle = _ocultar_claves(str(exc), claves_ocultables)[:160]
                    fallos.append(f"{nombre_slot} ({modelo_actual}): {type(exc).__name__} {detalle}")
                    if hay_mas_modelos:
                        continue
                    self.en_reposo[nombre_slot] = time.time() + REPOSO
                    break

        raise ErrorLLM(
            "No fue posible transcribir el audio:\n  - "
            + "\n  - ".join(_ocultar_claves(f, claves_ocultables) for f in fallos)
        )

    def completar_stream(
        self,
        mensajes: list[dict],
        herramientas: list[dict] | None = None,
        al_texto: Callable[[str], None] | None = None,
    ) -> dict:
        """Ejecuta la consulta en streaming emitiendo deltas de texto al vuelo."""
        if not self.clientes:
            raise ErrorLLM("No hay ninguna clave de API configurada en el servidor.")

        fallos: list[str] = []
        for nombre, modelo_base, cliente in self._candidatos():
            modelos_a_probar = self._modelos_para_slot(nombre, modelo_base)
            idx_modelo = 0
            mensajes_intento = mensajes
            reintento_sin_imagen = False

            while idx_modelo < len(modelos_a_probar):
                modelo_actual = modelos_a_probar[idx_modelo]
                contenido_partes: list[str] = []
                herramientas_acc: dict[int, dict] = {}
                vio_choice = False
                emitio_texto = False
                try:
                    flujo = cliente.chat.completions.create(
                        model=modelo_actual,
                        messages=_limpiar(mensajes_intento, nombre),
                        tools=herramientas or None,
                        temperature=0.2,
                        stream=True,
                    )
                    for chunk in flujo:
                        opciones = getattr(chunk, "choices", None)
                        if not opciones:
                            continue
                        vio_choice = True
                        delta = getattr(opciones[0], "delta", None)
                        if delta is None:
                            continue
                        texto_delta = getattr(delta, "content", None)
                        if isinstance(texto_delta, str) and texto_delta:
                            contenido_partes.append(texto_delta)
                            emitio_texto = True
                            if al_texto is not None:
                                al_texto(texto_delta)
                        tc_deltas = getattr(delta, "tool_calls", None) or []
                        for tc in tc_deltas:
                            _acumular_tool_call(herramientas_acc, tc)
                    if not vio_choice:
                        raise ValueError("respuesta vacía")
                    msg: dict[str, Any] = {
                        "role": "assistant",
                        "content": "".join(contenido_partes),
                        "_proveedor": nombre,
                    }
                    if herramientas_acc:
                        msg["tool_calls"] = [herramientas_acc[i] for i in sorted(herramientas_acc)]
                    self._registrar_exito(nombre, modelo_actual)
                    return msg
                except (APIError, ValueError, TimeoutError) as e:
                    codigo = getattr(e, "status_code", None)
                    if (
                        not emitio_texto
                        and not herramientas_acc
                        and codigo not in (401, 403)
                        and (_es_error_modelo_reintentable(e) or modelo_actual == "gemini-3.5-flash")
                        and idx_modelo + 1 < len(modelos_a_probar)
                    ):
                        detalle_parcial = _ocultar_claves(str(e), self._claves_activas)[:120]
                        fallos.append(
                            f"{nombre} ({modelo_actual}): {codigo or type(e).__name__} {detalle_parcial}"
                        )
                        idx_modelo += 1
                        continue
                    if (
                        not emitio_texto
                        and not herramientas_acc
                        and not reintento_sin_imagen
                        and codigo in (400, 422)
                        and _tiene_imagenes(mensajes_intento)
                    ):
                        reintento_sin_imagen = True
                        mensajes_intento = _quitar_imagenes(mensajes_intento)
                        continue
                    detalle_err = _ocultar_claves(str(e), self._claves_activas)[:160]
                    motivo = _ocultar_claves(
                        f"{nombre} ({modelo_actual}): {codigo or type(e).__name__} {detalle_err}",
                        self._claves_activas,
                    )
                    if emitio_texto:
                        motivo += " (interrumpido a mitad de stream)"
                    fallos.append(motivo)
                    registrar("fallo_proveedor", detalle=motivo, parcial=emitio_texto)
                    self.en_reposo[nombre] = time.time() + _calcular_reposo(e)
                    break

        raise ErrorLLM("Ningún proveedor respondió:\n  - " + "\n  - ".join(fallos))
