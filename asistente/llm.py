"""Cliente del modelo de lenguaje con cadena de respaldo.

Si un proveedor falla (cuota agotada, modelo retirado, clave mala, sin red),
se pasa al siguiente. Un proveedor que falla queda "en reposo" unos minutos
para no perder tiempo reintentándolo en cada mensaje.
"""
import base64
import os
import time
from typing import Callable

from openai import APIError, APITimeoutError, OpenAI

from .config import PROVEEDORES, TIEMPO_LLM, obtener_claves
from .registro import registrar

REPOSO = 120        # segundos que se salta un proveedor tras fallo transitorio
REPOSO_CUOTA = 900  # segundos (15 min) tras 401/403/429 o cuota agotada
REPOSO_RAPIDO = 15  # segundos de reposo breve cuando vence un timeout rápido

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


def _ocultar_claves(texto: str, claves: list[str]) -> str:
    """Enmascara cualquier clave configurada para impedir fugas en logs o excepciones."""
    if not texto or not claves:
        return texto
    resultado = texto
    for clave in sorted(claves, key=len, reverse=True):
        if clave and clave in resultado:
            resultado = resultado.replace(clave, "[clave-oculta]")
    return resultado


def _extraer_texto_contenido(contenido) -> str:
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


def resumir_contexto_reciente(
    mensajes: list[dict],
    max_mensajes: int = 12,
    max_chars: int = 2400,
) -> str:
    """Formatea los últimos turnos de usuario/asistente como bloque de contexto en texto plano.

    Acepta tanto el formato OpenAI (`{"role": "user"|"assistant", "content": ...}`)
    como el de `Historial.pagina` (`{"rol": "usuario"|"asistente", "texto": ...}`).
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
    pass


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
            texto = "\n".join(str(item.get("text", "")).strip() for item in restantes if str(item.get("text", "")).strip())
            copia = dict(m)
            copia["content"] = texto
            salida.append(copia)
        else:
            copia = dict(m)
            copia["content"] = restantes
            salida.append(copia)
    return salida


def _limpiar(mensajes: list[dict], proveedor: str) -> list[dict]:
    """Prepara el historial para un proveedor concreto.

    Cada respuesta del modelo se guarda tal cual llegó, con campos propios del
    proveedor (Gemini adjunta firmas de razonamiento a sus llamadas a
    herramientas). Esos extras solo se reenvían a quien los generó; a los demás
    se les manda el mensaje en formato estándar para que no lo rechacen.
    Los bloques multimodales (`content` como lista en mensajes de usuario) se
    preservan intactos.
    """
    salida = []
    for m in mensajes:
        origen = m.get("_proveedor")
        m = {k: v for k, v in m.items() if not k.startswith("_")}
        if m.get("role") == "assistant" and _familia_proveedor(str(origen or "")) != _familia_proveedor(proveedor):
            limpio = {"role": "assistant", "content": m.get("content") or ""}
            if m.get("tool_calls"):
                limpio["tool_calls"] = [
                    {"id": tc["id"], "type": "function",
                     "function": {"name": tc["function"]["name"],
                                  "arguments": tc["function"]["arguments"]}}
                    for tc in m["tool_calls"]
                ]
            m = limpio
        salida.append(m)
    return salida


def _acumular_tool_call(acumulador: dict[int, dict], tc) -> None:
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
    def __init__(self):
        self.clientes = []
        self._claves_activas: list[str] = []
        for p in PROVEEDORES:
            claves = obtener_claves(p["clave"])
            if not claves:
                continue
            self._claves_activas.extend(claves)
            if len(claves) == 1:
                cliente = OpenAI(api_key=claves[0], base_url=p["base_url"],
                                 timeout=TIEMPO_LLM, max_retries=0)
                self.clientes.append((p["nombre"], p["modelo"], cliente))
            else:
                for idx, clave in enumerate(claves):
                    slot_nombre = f"{p['nombre']}#{idx + 1}"
                    cliente = OpenAI(api_key=clave, base_url=p["base_url"],
                                     timeout=TIEMPO_LLM, max_retries=0)
                    self.clientes.append((slot_nombre, p["modelo"], cliente))
        self.en_reposo: dict[str, float] = {}
        self.ultimo = None

    @property
    def disponibles(self) -> list[str]:
        return [f"{n} ({m})" for n, m, _ in self.clientes]

    def _candidatos(self):
        ahora = time.time()
        return [c for c in self.clientes if self.en_reposo.get(c[0], 0) < ahora] or self.clientes

    def completar(
        self,
        mensajes: list[dict],
        herramientas: list[dict],
        timeout_max: float | None = None,
    ) -> dict:
        """Devuelve el mensaje del asistente como dict, con '_proveedor' añadido."""
        if not self.clientes:
            raise ErrorLLM("No hay ninguna clave de API configurada. Copia .env.example a .env y complétalo.")

        fecha_limite = (time.monotonic() + float(timeout_max)) if timeout_max is not None else None
        es_ruta_rapida = timeout_max is not None and float(timeout_max) <= 5.0
        fallos = []
        for nombre, modelo, cliente in self._candidatos():
            mensajes_intento = mensajes
            reintento_sin_imagen = False
            while True:
                cliente_llamada = cliente
                if fecha_limite is not None:
                    restante = fecha_limite - time.monotonic()
                    if restante <= 0.15:
                        raise ErrorLLM("Tiempo límite rápido agotado")
                    timeout_llamada = min(TIEMPO_LLM, max(0.5, restante))
                    if hasattr(cliente, "with_options"):
                        cliente_llamada = cliente.with_options(timeout=timeout_llamada)
                try:
                    r = cliente_llamada.chat.completions.create(
                        model=modelo,
                        messages=_limpiar(mensajes_intento, nombre),
                        tools=herramientas or None,
                        temperature=0.2,
                    )
                    if not r.choices:
                        raise ValueError("respuesta vacía")
                    msg = r.choices[0].message.model_dump(exclude_none=True)
                    msg["_proveedor"] = nombre
                    if self.ultimo != nombre:
                        registrar("proveedor", nombre=nombre, modelo=modelo)
                    self.ultimo = nombre
                    return msg
                except (APIError, ValueError, TimeoutError) as e:
                    codigo = getattr(e, "status_code", None)
                    if (not reintento_sin_imagen and codigo in (400, 422)
                            and _tiene_imagenes(mensajes_intento)):
                        reintento_sin_imagen = True
                        mensajes_intento = _quitar_imagenes(mensajes_intento)
                        continue
                    detalle_err = _ocultar_claves(str(e), self._claves_activas)[:160]
                    motivo = _ocultar_claves(
                        f"{nombre}: {codigo or type(e).__name__} {detalle_err}",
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

    def completar_stream(
        self,
        mensajes: list[dict],
        herramientas: list[dict],
        al_texto: Callable[[str], None] | None = None,
    ) -> dict:
        """Ejecuta la consulta en streaming emitiendo deltas de texto al vuelo.

        Devuelve el mismo formato de dict que `completar()`, incluyendo
        `content`, `tool_calls` (si hubo) y `_proveedor`.
        """
        if not self.clientes:
            raise ErrorLLM("No hay ninguna clave de API configurada. Copia .env.example a .env y complétalo.")

        fallos = []
        for nombre, modelo, cliente in self._candidatos():
            mensajes_intento = mensajes
            reintento_sin_imagen = False
            while True:
                contenido_partes: list[str] = []
                herramientas_acc: dict[int, dict] = {}
                vio_choice = False
                emitio_texto = False
                try:
                    flujo = cliente.chat.completions.create(
                        model=modelo,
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
                    msg: dict = {
                        "role": "assistant",
                        "content": "".join(contenido_partes),
                        "_proveedor": nombre,
                    }
                    if herramientas_acc:
                        msg["tool_calls"] = [herramientas_acc[i] for i in sorted(herramientas_acc)]
                    if self.ultimo != nombre:
                        registrar("proveedor", nombre=nombre, modelo=modelo)
                    self.ultimo = nombre
                    return msg
                except (APIError, ValueError) as e:
                    codigo = getattr(e, "status_code", None)
                    if (not emitio_texto and not herramientas_acc and not reintento_sin_imagen
                            and codigo in (400, 422) and _tiene_imagenes(mensajes_intento)):
                        reintento_sin_imagen = True
                        mensajes_intento = _quitar_imagenes(mensajes_intento)
                        continue
                    detalle_err = _ocultar_claves(str(e), self._claves_activas)[:160]
                    motivo = _ocultar_claves(
                        f"{nombre}: {codigo or type(e).__name__} {detalle_err}",
                        self._claves_activas,
                    )
                    if emitio_texto:
                        motivo += " (interrumpido a mitad de stream)"
                    fallos.append(motivo)
                    registrar("fallo_proveedor", detalle=motivo, parcial=emitio_texto)
                    self.en_reposo[nombre] = time.time() + _calcular_reposo(e)
                    break
        raise ErrorLLM("Ningún proveedor respondió:\n  - " + "\n  - ".join(fallos))
