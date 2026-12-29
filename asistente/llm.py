"""Cliente del modelo de lenguaje con cadena de respaldo.

Si un proveedor falla (cuota agotada, modelo retirado, clave mala, sin red),
se pasa al siguiente. Un proveedor que falla queda "en reposo" unos minutos
para no perder tiempo reintentándolo en cada mensaje.
"""
import base64
import os
import time
from typing import Callable

from openai import APIError, OpenAI

from .config import PROVEEDORES, TIEMPO_LLM
from .registro import registrar

REPOSO = 120  # segundos que se salta un proveedor tras fallar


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
        if m.get("role") == "assistant" and origen != proveedor:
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
        for p in PROVEEDORES:
            clave = os.getenv(p["clave"], "").strip()
            if clave:
                cliente = OpenAI(api_key=clave, base_url=p["base_url"],
                                 timeout=TIEMPO_LLM, max_retries=0)
                self.clientes.append((p["nombre"], p["modelo"], cliente))
        self.en_reposo: dict[str, float] = {}
        self.ultimo = None

    @property
    def disponibles(self) -> list[str]:
        return [f"{n} ({m})" for n, m, _ in self.clientes]

    def _candidatos(self):
        ahora = time.time()
        return [c for c in self.clientes if self.en_reposo.get(c[0], 0) < ahora] or self.clientes

    def completar(self, mensajes: list[dict], herramientas: list[dict]) -> dict:
        """Devuelve el mensaje del asistente como dict, con '_proveedor' añadido."""
        if not self.clientes:
            raise ErrorLLM("No hay ninguna clave de API configurada. Copia .env.example a .env y complétalo.")

        fallos = []
        for nombre, modelo, cliente in self._candidatos():
            mensajes_intento = mensajes
            reintento_sin_imagen = False
            while True:
                try:
                    r = cliente.chat.completions.create(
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
                except (APIError, ValueError) as e:
                    codigo = getattr(e, "status_code", None)
                    if (not reintento_sin_imagen and codigo in (400, 422)
                            and _tiene_imagenes(mensajes_intento)):
                        reintento_sin_imagen = True
                        mensajes_intento = _quitar_imagenes(mensajes_intento)
                        continue
                    motivo = f"{nombre}: {codigo or type(e).__name__} {str(e)[:160]}"
                    fallos.append(motivo)
                    registrar("fallo_proveedor", detalle=motivo)
                    self.en_reposo[nombre] = time.time() + REPOSO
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
                    motivo = f"{nombre}: {codigo or type(e).__name__} {str(e)[:160]}"
                    if emitio_texto:
                        motivo += " (interrumpido a mitad de stream)"
                    fallos.append(motivo)
                    registrar("fallo_proveedor", detalle=motivo, parcial=emitio_texto)
                    self.en_reposo[nombre] = time.time() + REPOSO
                    break
        raise ErrorLLM("Ningún proveedor respondió:\n  - " + "\n  - ".join(fallos))
