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
import unicodedata
from pathlib import Path
from typing import Callable

from . import herramientas
from .config import ARCHIVO_PERSONALIDAD, ES_WINDOWS, HOME, MAX_MENSAJES, MAX_PASOS, MAX_SALIDA, NOMBRE
from .escritorio import accion as _accion_gui
from .herramientas import REGISTRO, Contexto, sistema
from .instantaneo import AccionInstantanea, MotorInstantaneo
from .llm import mensaje_imagen_usuario
from .registro import registrar

_HERRAMIENTAS_GUI = frozenset({
    "hacer_clic",
    "escribir_en_pantalla",
    "presionar_tecla",
    "desplazar_pantalla",
    "arrastrar_en_pantalla",
    "mover_raton",
    "buscar_en_navegador",
    "enfocar_ventana",
    "crear_mapa_mental_paint",
    "dibujar_figura_paint",
    "ver_pantalla",
})

_CARPETAS_COMUNES: dict[str, tuple[str, ...]] = {
    "descargas": ("Downloads", "Descargas"),
    "downloads": ("Downloads", "Descargas"),
    "documentos": ("Documents", "Documentos"),
    "documents": ("Documents", "Documentos"),
    "escritorio": ("Desktop", "Escritorio"),
    "desktop": ("Desktop", "Escritorio"),
    "musica": ("Music", "Música", "Musica"),
    "music": ("Music", "Música", "Musica"),
    "imagenes": ("Pictures", "Imágenes", "Imagenes"),
    "pictures": ("Pictures", "Imágenes", "Imagenes"),
    "videos": ("Videos", "Vídeos"),
}


def _normalizar_clave(texto: str) -> str:
    sin_acentos = "".join(
        c for c in unicodedata.normalize("NFD", texto)
        if unicodedata.category(c) != "Mn"
    )
    return " ".join(sin_acentos.lower().split())


def _carpeta_comun(destino: str) -> Path | None:
    candidatos = _CARPETAS_COMUNES.get(_normalizar_clave(destino))
    if not candidatos:
        return None
    for nombre in candidatos:
        ruta_od = HOME / "OneDrive" / nombre
        if ruta_od.is_dir():
            return ruta_od
        ruta = HOME / nombre
        if ruta.is_dir():
            return ruta
    return None


def _recortar(texto: str) -> str:
    if len(texto) <= MAX_SALIDA:
        return texto
    mitad = MAX_SALIDA // 2
    return f"{texto[:mitad]}\n[... {len(texto) - MAX_SALIDA} caracteres omitidos ...]\n{texto[-mitad:]}"


def _sanitizar_args_log(nombre: str, args: dict) -> dict:
    """Redacta texto escrito o consultas web para evitar volcar claves o mensajes en logs."""
    if not isinstance(args, dict):
        return args
    if nombre in ("escribir_en_pantalla", "instantaneo:escribir", "escribir") and "texto" in args:
        copia = dict(args)
        val = copia.get("texto")
        copia["texto"] = f"[{len(str(val))} caracteres]"
        return copia
    if nombre == "buscar_en_navegador" and "consulta" in args:
        copia = dict(args)
        val = copia.get("consulta")
        copia["consulta"] = f"[{len(str(val))} caracteres]"
        return copia
    return args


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
    def __init__(
        self,
        llm,
        confirmar: Callable[[str], bool],
        avisar: Callable[[str, str], None] = lambda *_: None,
        usar_instantaneo: bool = True,
    ):
        herramientas.cargar()
        self.llm = llm
        self.ctx = Contexto(confirmar=confirmar)
        self.avisar = avisar            # avisar(nombre_herramienta, resumen) -> para mostrar en pantalla
        self.historial: list[dict] = []
        self.modo_voz = False           # lo activa la sesión de voz
        self.usar_instantaneo = usar_instantaneo
        self.instantaneo = MotorInstantaneo()
        self.ultimo_origen: str | None = None

    def reiniciar(self) -> None:
        self.historial = []
        self.instantaneo = MotorInstantaneo()
        self.ultimo_origen = None

    def _ventana(self) -> list[dict]:
        """Últimos mensajes, cortando siempre en un mensaje del usuario para no
        dejar resultados de herramientas huérfanos (los proveedores los rechazan)."""
        h = self.historial[-MAX_MENSAJES:]
        for i, m in enumerate(h):
            if m["role"] == "user":
                return h[i:]
        return h

    def ejecutar_instantaneo(self, accion: AccionInstantanea) -> str | None:
        """Ejecuta una acción local de ~1 ms sin llamar al LLM.

        Devuelve la respuesta breve si se ejecutó (o un error breve), o ``None``
        cuando conviene delegar el turno al LLM (por ejemplo, app ambigua o no encontrada).
        """
        tipo = accion.tipo
        datos = accion.datos
        try:
            if tipo == "scroll":
                _accion_gui.desplazar(dy_lineas=datos["dy"], dx_lineas=datos.get("dx", 0))
            elif tipo == "tecla":
                _accion_gui.presionar_combinacion(datos["teclas"])
            elif tipo == "clic":
                _accion_gui.clic_punto(None, None, boton=datos["boton"], doble=datos["doble"])
            elif tipo == "escribir":
                _accion_gui.escribir_texto(datos["texto"])
            elif tipo == "abrir":
                destino = datos["destino"]
                if datos.get("es_url"):
                    res = sistema.abrir(self.ctx, destino)
                    if res.startswith(("BLOQUEADO", "URL inválida", "Falta ")):
                        return res
                else:
                    carpeta = _carpeta_comun(destino)
                    if carpeta is not None:
                        res = sistema.abrir(self.ctx, str(carpeta))
                        if res.startswith(("BLOQUEADO", "No existe", "Falta ")):
                            return res
                    else:
                        res = sistema.abrir_aplicacion(self.ctx, destino)
                        if res.startswith(("No encontré ninguna aplicación", "Hay varias coincidencias")):
                            return None
                        if res.startswith("No se pudo abrir"):
                            return res
            else:
                return None
        except _accion_gui.AccionAbortada as e:
            return str(e)
        except (OSError, RuntimeError, ValueError) as e:
            return f"No pude ejecutar esa acción: {e}"

        datos_log = _sanitizar_args_log(f"instantaneo:{tipo}", datos)
        self.avisar(f"instantaneo:{tipo}", str(datos_log))
        registrar("instantaneo", accion=tipo, datos=datos_log)
        return accion.respuesta

    def _usar(self, llamada: dict) -> tuple[str, bytes | None]:
        nombre = llamada["function"]["name"]
        h = REGISTRO.get(nombre)
        if not h:
            return f"La herramienta «{nombre}» no existe. Disponibles: {', '.join(REGISTRO)}", None
        try:
            args = json.loads(llamada["function"].get("arguments") or "{}")
            if not isinstance(args, dict):
                raise ValueError("los argumentos deben ser un objeto")
        except ValueError as e:
            return f"Argumentos inválidos (JSON): {e}", None
        args_log = _sanitizar_args_log(nombre, args)
        self.avisar(nombre, ", ".join(f"{k}={str(v)[:70]!r}" for k, v in args_log.items()))
        try:
            resultado = h.funcion(self.ctx, **args)
        except TypeError as e:
            resultado = f"Argumentos incorrectos para {nombre}: {e}"
        except Exception as e:  # una herramienta rota no debe tumbar la conversación
            resultado = f"Error interno en {nombre}: {type(e).__name__}: {e}"
        if isinstance(resultado, dict) and "_imagen_jpeg" in resultado:
            bruto_img = resultado.get("_imagen_jpeg")
            img = bytes(bruto_img) if isinstance(bruto_img, (bytes, bytearray)) and bruto_img else None
            texto_res = str(resultado.get("texto", ""))
        else:
            texto_res, img = str(resultado), None
        registrar("herramienta", nombre=nombre, args=args_log, resultado=texto_res[:300])
        return _recortar(texto_res), img

    def turno(self, texto: str, al_delta: Callable[[str], None] | None = None) -> str:
        # Armar el freno Esc x2 UNA sola vez al inicio del turno de usuario,
        # nunca antes de cada herramienta dentro de un lote multi-herramienta.
        _accion_gui.FRENO.armar()

        if self.usar_instantaneo:
            accion = self.instantaneo.interpretar(texto)
            if accion is not None:
                resp_inst = self.ejecutar_instantaneo(accion)
                if resp_inst is not None:
                    self.ultimo_origen = "instantaneo"
                    registrar("usuario", texto=texto)
                    self.historial.append({"role": "user", "content": texto})
                    self.historial.append({
                        "role": "assistant",
                        "content": resp_inst,
                        "_proveedor": "instantaneo",
                    })
                    if al_delta is not None:
                        al_delta(resp_inst)
                    registrar("asistente", texto=resp_inst, proveedor="instantaneo")
                    return resp_inst

        registrar("usuario", texto=texto)
        self.historial.append({"role": "user", "content": texto})
        imagenes_pendientes: list[bytes] = []
        emitio_algun_delta = False
        for _ in range(MAX_PASOS):
            mensajes = [{"role": "system", "content": instrucciones(self.modo_voz)}] + self._ventana()
            if imagenes_pendientes:
                mensajes.extend(mensaje_imagen_usuario(img) for img in imagenes_pendientes)
                imagenes_pendientes = []
            emitio_este_paso = False

            def _on_delta(delta: str) -> None:
                nonlocal emitio_algun_delta, emitio_este_paso
                if delta:
                    emitio_algun_delta = True
                    emitio_este_paso = True
                    assert al_delta is not None
                    al_delta(delta)

            if al_delta is not None and hasattr(self.llm, "completar_stream"):
                respuesta = self.llm.completar_stream(mensajes, herramientas.esquemas(), al_texto=_on_delta)
            else:
                respuesta = self.llm.completar(mensajes, herramientas.esquemas())
            self.historial.append(respuesta)
            self.ultimo_origen = respuesta.get("_proveedor") or getattr(self.llm, "ultimo", None)
            llamadas = respuesta.get("tool_calls") or []
            if not llamadas:
                final = (respuesta.get("content") or "").strip() or "(sin respuesta)"
                registrar("asistente", texto=final, proveedor=respuesta.get("_proveedor"))
                return final
            if al_delta is not None and emitio_este_paso:
                al_delta("\n")
            for llamada in llamadas:
                contenido_tool, img = self._usar(llamada)
                self.historial.append({
                    "role": "tool",
                    "tool_call_id": llamada["id"],
                    "content": contenido_tool,
                })
                if img:
                    imagenes_pendientes.append(img)
        aviso = f"Me detuve: llegué al máximo de {MAX_PASOS} pasos seguidos sin terminar. Dime cómo seguir."
        self.historial.append({"role": "assistant", "content": aviso})
        self.ultimo_origen = getattr(self.llm, "ultimo", None)
        if al_delta is not None:
            al_delta(("\n" if emitio_algun_delta else "") + aviso)
        registrar("limite_pasos")
        return aviso
