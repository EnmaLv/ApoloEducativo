"""El agente: el bucle que conecta al usuario, al modelo y a las herramientas.

  usuario escribe -> modelo decide -> (¿pide una herramienta?) -> Python la
  valida y ejecuta -> el resultado vuelve al modelo -> ... -> respuesta final.

El modelo nunca ejecuta nada: solo devuelve un nombre de herramienta y sus
argumentos en JSON. Quien ejecuta es este archivo, después de pasar por
seguridad.py.
"""
import getpass
import json
import os
import platform
import time
from typing import Callable

from . import herramientas
from .config import ARCHIVO_PERSONALIDAD, ES_WINDOWS, HOME, MAX_MENSAJES, MAX_PASOS, MAX_SALIDA, NOMBRE
from .herramientas import REGISTRO, Contexto
from .registro import registrar


def _recortar(texto: str) -> str:
    if len(texto) <= MAX_SALIDA:
        return texto
    mitad = MAX_SALIDA // 2
    return f"{texto[:mitad]}\n[... {len(texto) - MAX_SALIDA} caracteres omitidos ...]\n{texto[-mitad:]}"


MODO_VOZ = """

## Modo voz activo
- Tu respuesta se lee en voz alta: una o dos frases cortas y naturales, como
  hablando. Sin listas, sin símbolos, sin rutas ni nombres de comandos.
- Si hay que mostrar algo largo o técnico (una lista, una ruta, un comando),
  escribe primero la frase hablada y después, en una línea aparte, la palabra
  [pantalla] seguida del detalle. Lo que va tras [pantalla] se muestra pero no
  se lee.
- Lo que dice la persona llega por reconocimiento de voz y puede traer errores
  (por ejemplo "jaiperlan" por Hyprland). Interprétalo con sentido común; si no
  se entiende, pide que lo repita en una frase corta."""


def instrucciones(modo_voz: bool = False) -> str:
    """Personalidad (archivo editable por el equipo) + datos reales de la sesión."""
    base = ARCHIVO_PERSONALIDAD.read_text(encoding="utf-8").replace("{NOMBRE}", NOMBRE)
    if ES_WINDOWS:
        entorno_so = (
            f"Sistema operativo: Windows {platform.release()} ({platform.version()})\n"
            "- Nota de entorno: Estás ejecutándose en Windows (no en GNU/Linux). "
            "Adapta tus respuestas, rutas y comandos a Windows/PowerShell/winget."
        )
    else:
        entorno_so = f"Escritorio: {os.getenv('XDG_CURRENT_DESKTOP', 'desconocido')} ({os.getenv('XDG_SESSION_TYPE', '?')})"
    datos = [
        f"Fecha y hora: {time.strftime('%A %d/%m/%Y %H:%M')}",
        f"Usuario: {getpass.getuser()}  |  Carpeta personal: {HOME}",
        entorno_so,
    ]
    from .herramientas import hyprland
    if hyprland.en_hyprland():
        datos.append(f"Hyprland en modo «{hyprland.modo()}». Archivo de configuración: {hyprland.archivo_config()}")
    return (base + (MODO_VOZ if modo_voz else "")
            + "\n\n## Datos de esta sesión\n" + "\n".join(f"- {d}" for d in datos))


class Agente:
    def __init__(self, llm, confirmar: Callable[[str], bool], avisar: Callable[[str, str], None] = lambda *_: None):
        herramientas.cargar()
        self.llm = llm
        self.ctx = Contexto(confirmar=confirmar)
        self.avisar = avisar            # avisar(nombre_herramienta, resumen) -> para mostrar en pantalla
        self.historial: list[dict] = []
        self.modo_voz = False           # lo activa la sesión de voz

    def reiniciar(self) -> None:
        self.historial = []

    def _ventana(self) -> list[dict]:
        """Últimos mensajes, cortando siempre en un mensaje del usuario para no
        dejar resultados de herramientas huérfanos (los proveedores los rechazan)."""
        h = self.historial[-MAX_MENSAJES:]
        for i, m in enumerate(h):
            if m["role"] == "user":
                return h[i:]
        return h

    def _usar(self, llamada: dict) -> str:
        nombre = llamada["function"]["name"]
        h = REGISTRO.get(nombre)
        if not h:
            return f"La herramienta «{nombre}» no existe. Disponibles: {', '.join(REGISTRO)}"
        try:
            args = json.loads(llamada["function"].get("arguments") or "{}")
            if not isinstance(args, dict):
                raise ValueError("los argumentos deben ser un objeto")
        except ValueError as e:
            return f"Argumentos inválidos (JSON): {e}"
        self.avisar(nombre, ", ".join(f"{k}={str(v)[:70]!r}" for k, v in args.items()))
        try:
            resultado = h.funcion(self.ctx, **args)
        except TypeError as e:
            resultado = f"Argumentos incorrectos para {nombre}: {e}"
        except Exception as e:  # una herramienta rota no debe tumbar la conversación
            resultado = f"Error interno en {nombre}: {type(e).__name__}: {e}"
        registrar("herramienta", nombre=nombre, args=args, resultado=str(resultado)[:300])
        return _recortar(str(resultado))

    def turno(self, texto: str) -> str:
        registrar("usuario", texto=texto)
        self.historial.append({"role": "user", "content": texto})
        for _ in range(MAX_PASOS):
            mensajes = [{"role": "system", "content": instrucciones(self.modo_voz)}] + self._ventana()
            respuesta = self.llm.completar(mensajes, herramientas.esquemas())
            self.historial.append(respuesta)
            llamadas = respuesta.get("tool_calls") or []
            if not llamadas:
                final = (respuesta.get("content") or "").strip() or "(sin respuesta)"
                registrar("asistente", texto=final, proveedor=respuesta.get("_proveedor"))
                return final
            for llamada in llamadas:
                self.historial.append({"role": "tool", "tool_call_id": llamada["id"],
                                       "content": self._usar(llamada)})
        aviso = f"Me detuve: llegué al máximo de {MAX_PASOS} pasos seguidos sin terminar. Dime cómo seguir."
        self.historial.append({"role": "assistant", "content": aviso})
        registrar("limite_pasos")
        return aviso
