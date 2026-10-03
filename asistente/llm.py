"""Cliente del modelo de lenguaje con cadena de respaldo.

Si un proveedor falla (cuota agotada, modelo retirado, clave mala, sin red),
se pasa al siguiente. Un proveedor que falla queda "en reposo" unos minutos
para no perder tiempo reintentándolo en cada mensaje.
"""
import os
import time

from openai import APIError, OpenAI

from .config import PROVEEDORES, TIEMPO_LLM
from .registro import registrar

REPOSO = 120  # segundos que se salta un proveedor tras fallar


class ErrorLLM(Exception):
    pass


def _limpiar(mensajes: list[dict], proveedor: str) -> list[dict]:
    """Prepara el historial para un proveedor concreto.

    Cada respuesta del modelo se guarda tal cual llegó, con campos propios del
    proveedor (Gemini adjunta firmas de razonamiento a sus llamadas a
    herramientas). Esos extras solo se reenvían a quien los generó; a los demás
    se les manda el mensaje en formato estándar para que no lo rechacen.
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

    def completar(self, mensajes: list[dict], herramientas: list[dict]) -> dict:
        """Devuelve el mensaje del asistente como dict, con '_proveedor' añadido."""
        if not self.clientes:
            raise ErrorLLM("No hay ninguna clave de API configurada. Copia .env.example a .env y complétalo.")

        ahora, fallos = time.time(), []
        candidatos = [c for c in self.clientes if self.en_reposo.get(c[0], 0) < ahora] or self.clientes
        for nombre, modelo, cliente in candidatos:
            try:
                r = cliente.chat.completions.create(
                    model=modelo,
                    messages=_limpiar(mensajes, nombre),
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
                motivo = f"{nombre}: {codigo or type(e).__name__} {str(e)[:160]}"
                fallos.append(motivo)
                registrar("fallo_proveedor", detalle=motivo)
                self.en_reposo[nombre] = time.time() + REPOSO
        raise ErrorLLM("Ningún proveedor respondió:\n  - " + "\n  - ".join(fallos))
