"""Motor Skydive Live en tiempo real sobre Gemini Live Interactions API (v1beta).

Conecta directamente por WebSocket bidireccional a
`wss://generativelanguage.googleapis.com/v1beta/interactions/live`:

  - Audio de entrada PCM 16 kHz mono en tiempo real desde el micrófono.
  - Audio de salida PCM 24 kHz mono en tiempo real con vaciado instantáneo (< 1 ms)
    al detectar interrupción (*barge-in*) del usuario o del atajo global.
  - Visión de pantalla *change-gated* (<= 1 FPS, JPEG compacto <= 180 KB) que solo
    transmite fotogramas cuando la pantalla cambia o tras una acción GUI.
  - Ejecución en vivo de las herramientas registradas en Apolo (`REGISTRO`), con
    integración con `Burbuja`, `Chat`, `Historial`, `registrar` y `FRENO` (`Esc x2`).
"""
from __future__ import annotations

import asyncio
import base64
import inspect
import json
import os
import ssl
import threading
import time
import urllib.parse
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field

from ..agente import _recortar, _sanitizar_args_log, instrucciones
from ..config import (
    LIVE_FPS,
    LIVE_VISION,
    NOMBRE,
    PANTALLA_MAX_LADO,
    VOZ_DISPOSITIVO,
    VOZ_LIVE_MODELO,
    VOZ_LIVE_PENSAMIENTO,
    obtener_claves,
)
from ..escritorio.accion import FRENO, AccionAbortada, sincronizar_texto_incremental
from ..escritorio.captura import Fotograma, ajustar_fotograma_live, capturar_pantalla, diferencia
from ..herramientas import REGISTRO, Contexto, esquemas
from ..herramientas import pantalla as _herr_pantalla
from ..llm import ErrorLLM, resumir_contexto_reciente
from ..registro import registrar
from . import ErrorSinMicrofono, ErrorVoz
from .seguimiento import SEGUIMIENTO, GestorSeguimiento
from .sesion import AMARILLO, FIN, GRIS, NEGRITA, ROJO, VERDE, Eventos, _SinBurbuja, _SinChat
from .texto import interpretar_confirmacion

try:
    import certifi
except ImportError:  # pragma: no cover - dependencia opcional en entornos mínimos
    certifi = None  # type: ignore[assignment]

try:
    from websockets.asyncio.client import connect as _ws_connect
    from websockets.exceptions import ConnectionClosed
except ImportError:  # pragma: no cover - dependencia opcional en entornos mínimos
    _ws_connect = None  # type: ignore[assignment]

    class ConnectionClosed(Exception):  # type: ignore[no-redef]
        """Marcador cuando `websockets` no está instalado."""


URL_LIVE_DEFECTO = "wss://generativelanguage.googleapis.com/v1beta/interactions/live"
FRECUENCIA_ENTRADA = 16_000
FRECUENCIA_SALIDA = 24_000
KEEPALIVE_S = 0.10
MAX_RECONEXIONES_SEGUIDAS = 3
MAX_JPEG_LIVE = 180_000
UMBRAL_CAMBIO_FRAME = 0.012

_NIVELES_PENSAMIENTO = frozenset({"minimal", "low", "medium", "high"})
_HERRAMIENTAS_GUI = frozenset({
    "hacer_clic",
    "escribir_en_pantalla",
    "presionar_tecla",
    "desplazar_pantalla",
    "arrastrar_en_pantalla",
    "mover_raton",
    "buscar_en_navegador",
    "abrir_aplicacion",
    "ver_pantalla",
    "enfocar_ventana",
    "crear_mapa_mental_paint",
    "dibujar_figura_paint",
})
_HERRAMIENTAS_REFRESCO_VISION = frozenset({
    "hacer_clic",
    "escribir_en_pantalla",
    "presionar_tecla",
    "desplazar_pantalla",
    "arrastrar_en_pantalla",
    "mover_raton",
    "buscar_en_navegador",
    "abrir",
    "abrir_aplicacion",
    "enfocar_ventana",
    "crear_mapa_mental_paint",
    "dibujar_figura_paint",
})
_HERRAMIENTAS_SIN_REPETIR_TURNO = frozenset({
    "abrir_aplicacion",
    "hacer_clic",
    "presionar_tecla",
    "escribir_en_pantalla",
    "buscar_en_navegador",
    "enfocar_ventana",
    "crear_mapa_mental_paint",
    "dibujar_figura_paint",
    "organizar_carpeta",
    "mover_archivos",
})
_MARCADORES_CUOTA_O_CLAVE = (
    "429",
    "401",
    "403",
    "quota",
    "rate_limit",
    "rate limit",
    "resource_exhausted",
    "too_many_requests",
    "too many requests",
    "api key",
    "api_key",
    "permission_denied",
)


def _es_error_cuota_o_clave(texto: str) -> bool:
    """True si el error indica cuota agotada, límite de peticiones o clave inválida."""
    bajo = (texto or "").lower()
    return any(m in bajo for m in _MARCADORES_CUOTA_O_CLAVE)

_INSTRUCCION_LIVE = """

## Modo Skydive Live activo
- Estás en una conversación de voz bidireccional en tiempo real y puedes ver
  fotogramas recientes de la pantalla cuando la visión está activa.
- FLUJO EN TIEMPO REAL SIN PAUSAS: PROHIBIDO narrar lo que vas a hacer antes o
  entre herramientas. NUNCA digas 'Entendido, voy a...', 'Claro, abro...',
  'Un momento...', 'Sigo trazando...' ni pidas esperar. Ejecuta las herramientas
  EN SILENCIO de inmediato y, al terminar, confirma con 1 a 4 palabras máximo
  ('Listo.', 'Hecho.', 'Ya está.'), sin formato Markdown, listas ni símbolos.
- Para cambiar a otra ventana o pestaña abierta del navegador (por ejemplo
  'abre la primera pestaña de Brave' o 'pon la pestaña de desarrollo de
  software'), usa SIEMPRE `enfocar_ventana(ventana='Brave', pestana='...')`
  (nunca uses solo `ver_pantalla` creyendo que eso enfoca la ventana, ni hagas
  clic en el botón de menú interno llamado "Brave" o "Chrome" de la esquina
  superior derecha).
- En Paint:
  - Si te piden un mapa mental, mapa conceptual o diagrama en Paint, usa SIEMPRE
    `crear_mapa_mental_paint(tema_central=..., nodos=[...])` que utiliza las
    herramientas nativas de Paint (`Rounded rectangle`, `Line`, paleta de
    Colores y herramienta `Text` 'A').
  - Si te piden una figura geométrica o icono con color o relleno (estrella,
    corazón, círculo, triángulo, flecha, nube, rayo, ej. 'dibuja una estrella y
    píntala de amarillo'), usa SIEMPRE
    `dibujar_figura_paint(figura=..., color=..., color_relleno=...)` en una sola
    llamada atómica; NUNCA digas que en Paint solo puedes dibujar con el lápiz.
  - Para dibujos libres de varias partes en Paint (cohetes, muñecos, escenas):
    verifica primero en la captura dónde está el recuadro BLANCO del lienzo (no
    dibujes sobre el fondo oscuro exterior), selecciona herramienta/color si
    hace falta y usa `arrastrar_en_pantalla` con
    `trazos=[[[x1,y1],[x2,y2],...], [[x3,y3],[x4,y4],...]]` para levantar el
    lápiz entre cada parte separada del dibujo en orden limpio.
- Para organizar el Escritorio o carpetas del usuario en subcarpetas (por tipo o
  categoría), usa directamente `organizar_carpeta`, `mover_archivos` y
  `listar_carpeta`; NUNCA digas que no tienes permiso para organizar el
  Escritorio.
- Para minimizar todas las ventanas, pulsa `win+m` UNA sola vez (NUNCA envíes
  `win+d` en bucle ni repitas la misma acción varias veces seguidas).
- Cuando pases coordenadas visuales `(x, y)` a `hacer_clic`, `mover_raton` o
  `arrastrar_en_pantalla`, usa SIEMPRE la escala normalizada `0..1000` (`0,0`
  esquina superior izquierda; `500,500` centro; `1000,1000` esquina inferior
  derecha).
- Al activar `iniciar_seguimiento_en_vivo` para dictado o resumen, pásale
  `ventana` (ej. `ventana='Notepad'`), di solo 'Adelante.' y guarda SILENCIO
  ABSOLUTO mientras la persona dicta.
- Modo Drive Visible (abrir apps): para abrir programas instalados usa
  abrir_aplicacion (nunca ejecutar_comando con start), que abre el buscador de
  Windows a la vista, escribe el nombre y pulsa la aplicación.
- Modo Drive Visible (navegador): para buscar en YouTube, Google, Wikipedia o en
  el navegador abierto usa buscar_en_navegador(consulta=..., sitio=...) en lugar
  de abrir URLs de búsqueda a ciegas con abrir: mueve el ratón a la barra de
  búsqueda, escribe a la vista y ya te devuelve la tabla #1..#N actualizada sin
  capturas lentas. Si la persona pide buscar Y abrir/reproducir el primer video
  o resultado ('busca X en YouTube y pon/abre el primer video'), pásale en UNA
  sola llamada `buscar_en_navegador(consulta='X', sitio='youtube', abrir_resultado=1)`.
- Para posicionar el cursor (mover_raton) o hacer clic (hacer_clic) sobre iconos
  de la barra de tareas (Windows, Inicio, Brave, Chrome, Explorador, Terminal,
  VS Code), iconos del escritorio, botones, enlaces o campos, pasa SIEMPRE el
  parámetro objetivo con el nombre (por ejemplo objetivo="Brave" u
  objetivo="Windows") y NUNCA calcules coordenadas (x, y) a ojo: objetivo obtiene
  el píxel exacto del sistema operativo. Reserva (x, y) solo para trazos de
  dibujo en Paint o lienzos sin nombre.
- Si la persona pide abrir varias páginas o buscar tendencias en distintos sitios
  (ej. GitHub Trending, Hacker News, Dev.to), usa buscar_en_navegador o abrir con
  cada URL https://... directamente; NUNCA envíes ctrl+t ni escribir_en_pantalla
  al aire sin verificar la ventana activa."""


def ws_url(base_url: str | None = None) -> str:
    """Convierte una URL HTTP/HTTPS/WS de Gemini a `wss://.../v1beta/interactions/live`."""
    bruta = (base_url or "").strip()
    if not bruta:
        return URL_LIVE_DEFECTO
    parsed = urllib.parse.urlparse(bruta)
    esquema = {
        "https": "wss",
        "http": "ws",
        "wss": "wss",
        "ws": "ws",
    }.get(parsed.scheme.lower(), "wss")
    if not parsed.netloc:
        return URL_LIVE_DEFECTO
    ruta = parsed.path.rstrip("/")
    ruta_final = ruta if ruta.endswith("/interactions/live") else "/v1beta/interactions/live"
    return urllib.parse.urlunparse((esquema, parsed.netloc, ruta_final, "", parsed.query, ""))


def _convertir_herramientas(esquemas_herramientas: list[dict]) -> list[dict]:
    """Convierte esquemas OpenAI-style al formato plano de Live Interactions."""
    resultado: list[dict] = []
    for item in esquemas_herramientas or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "function" and isinstance(item.get("function"), dict):
            fn = item["function"]
            nombre = fn.get("name")
            if not nombre:
                continue
            resultado.append({
                "type": "function",
                "name": nombre,
                "description": fn.get("description", ""),
                "parameters": fn.get("parameters", {"type": "object", "properties": {}}),
            })
        elif item.get("type") == "function" and item.get("name"):
            resultado.append({
                "type": "function",
                "name": item["name"],
                "description": item.get("description", ""),
                "parameters": item.get("parameters", {"type": "object", "properties": {}}),
            })
        elif item.get("type"):
            resultado.append(dict(item))
    return resultado


def crear_evento_inicio(
    modelo: str,
    instrucciones_sistema: str,
    esquemas_herramientas: list[dict],
    voz: str | None = None,
    nivel_pensamiento: str = "low",
) -> dict:
    """Construye el evento `interaction.create` compatible con Gemini Live `v1beta`."""
    es_duplex = "duplex" in (modelo or "").lower()
    nivel = (nivel_pensamiento or "low").strip().lower()
    if nivel not in _NIVELES_PENSAMIENTO:
        nivel = "low"
    if es_duplex and nivel == "minimal":
        nivel = "low"

    gen_config: dict = {
        "thinking_level": nivel,
        "audio_config": {"input_stream": f"audio/pcm;rate={FRECUENCIA_ENTRADA}"},
    }
    if voz and str(voz).strip():
        gen_config["speech_config"] = [{"voice": str(voz).strip()}]

    evento: dict = {
        "event_type": "interaction.create",
        "model": modelo,
        "store": False,
        "system_instruction": instrucciones_sistema,
        "generation_config": gen_config,
    }
    herramientas_live = _convertir_herramientas(esquemas_herramientas)
    if herramientas_live:
        evento["tools"] = herramientas_live
    return evento


def _extraer_eventos(mensaje: str | bytes) -> list[dict]:
    """Desempaqueta un mensaje JSON del servidor (evento único o lote `events`)."""
    if isinstance(mensaje, (bytes, bytearray)):
        texto = mensaje.decode("utf-8", errors="replace")
    else:
        texto = str(mensaje)
    try:
        datos = json.loads(texto)
    except ValueError:
        return []
    if isinstance(datos, dict) and isinstance(datos.get("events"), list):
        return [e for e in datos["events"] if isinstance(e, dict)]
    if isinstance(datos, dict):
        return [datos]
    return []


def _texto_error(ev: dict) -> str:
    err = ev.get("error")
    if isinstance(err, dict):
        codigo = err.get("code") or err.get("status") or ""
        detalle = err.get("message") or ""
        if codigo and detalle:
            return f"{codigo}: {detalle}"
        return str(detalle or codigo or json.dumps(err, ensure_ascii=False))
    return str(err or ev.get("message") or "Error desconocido en Gemini Live")


def _extraer_interaction_id(ev: dict) -> str:
    inter = ev.get("interaction")
    if isinstance(inter, dict) and inter.get("id"):
        return str(inter["id"])
    iid = ev.get("id") or ev.get("interaction_id")
    return str(iid) if iid else ""


@dataclass
class EventoLive:
    """Evento normalizado emitido por `ClienteGeminiLive.eventos()`."""

    tipo: str
    audio: bytes = b""
    texto: str = ""
    final: bool = False
    call_id: str = ""
    nombre: str = ""
    args: dict = field(default_factory=dict)
    transcript_id: str = ""


class ClienteGeminiLive:
    """Cliente WebSocket asíncrono para Gemini Live Interactions API (`v1beta`)."""

    def __init__(
        self,
        api_key: str,
        modelo: str = VOZ_LIVE_MODELO,
        base_url: str = URL_LIVE_DEFECTO,
        conector=_ws_connect,
        voz: str | None = None,
        nivel_pensamiento: str = "low",
        intervalo_keepalive: float = KEEPALIVE_S,
        timeout_inicio: float = 30.0,
    ) -> None:
        self._api_key = (api_key or "").strip()
        self.modelo = (modelo or VOZ_LIVE_MODELO).strip()
        self.url = ws_url(base_url)
        self._conector = conector
        self.voz = voz
        self.nivel_pensamiento = nivel_pensamiento
        self.intervalo_keepalive = max(0.01, float(intervalo_keepalive))
        self.timeout_inicio = float(timeout_inicio)

        self.interaction_id: str = ""
        self._ws = None
        self._cerrado = False
        self._reconectando = False
        self._envio_lock = asyncio.Lock()
        self._tarea_keepalive: asyncio.Task | None = None
        self._ultimo_audio_enviado: float = 0.0
        # Silencio PCM16 mono a 16 kHz equivalente a `self.intervalo_keepalive` (100 ms = 3200 B)
        self._silencio_keepalive = bytes(int(FRECUENCIA_ENTRADA * self.intervalo_keepalive) * 2)
        self._reconexiones_seguidas: int = 0

        self._eventos_pendientes: list[dict] = []
        self._llamadas_vistas: set[str] = set()
        self._fuentes_transcripcion: dict[str, str] = {}
        self._texto_transcripcion: dict[str, str] = {}
        self._texto_interim: dict[str, str] = {}
        self._ultimo_tid_usuario: str = ""

    @property
    def es_duplex(self) -> bool:
        return "duplex" in self.modelo.lower()

    def _limpiar_secreto(self, texto: str) -> str:
        if self._api_key and self._api_key in texto:
            return texto.replace(self._api_key, "[clave-oculta]")
        return texto

    async def _abrir_ws(self):
        if self._conector is None:
            raise ErrorVoz("Falta la librería 'websockets' para iniciar el modo Live.")
        kwargs: dict = {
            "additional_headers": {"x-goog-api-key": self._api_key},
            "max_size": 16 << 20,
        }
        if self.url.startswith("wss://"):
            kwargs["ssl"] = (
                ssl.create_default_context(cafile=certifi.where())
                if certifi is not None
                else ssl.create_default_context()
            )
        return await self._conector(self.url, **kwargs)

    async def _enviar_json(self, payload: dict) -> None:
        async with self._envio_lock:
            ws = self._ws
            if ws is None or self._cerrado:
                return
            await ws.send(json.dumps(payload, ensure_ascii=False))

    async def _esperar_handshake(self, timeout: float) -> None:
        limite = time.monotonic() + max(0.05, float(timeout))
        while True:
            restante = limite - time.monotonic()
            if restante <= 0:
                raise ErrorVoz("Tiempo agotado esperando confirmación inicial de Gemini Live.")
            ws = self._ws
            if ws is None:
                raise ErrorVoz("La conexión WebSocket se cerró antes de iniciar la sesión.")
            try:
                crudo = await asyncio.wait_for(ws.recv(), timeout=restante)
            except asyncio.TimeoutError as exc:
                raise ErrorVoz("Tiempo agotado esperando confirmación inicial de Gemini Live.") from exc
            eventos = _extraer_eventos(crudo)
            for idx, ev in enumerate(eventos):
                et = ev.get("event_type", "")
                if et in ("interaction.created", "interaction.connected"):
                    iid = _extraer_interaction_id(ev)
                    if iid:
                        self.interaction_id = iid
                    if idx + 1 < len(eventos):
                        self._eventos_pendientes.extend(eventos[idx + 1:])
                    return
                if et == "error":
                    raise ErrorVoz(self._limpiar_secreto(_texto_error(ev)))
                self._eventos_pendientes.append(ev)

    async def _cerrar_ws_silencioso(self) -> None:
        ws = self._ws
        self._ws = None
        if ws is not None:
            try:
                await asyncio.wait_for(ws.close(), timeout=1.0)
            except Exception:
                pass

    async def conectar(self, instrucciones_sistema: str, esquemas_herramientas: list[dict]) -> None:
        """Abre el WebSocket, envía `interaction.create` y espera confirmación."""
        self._cerrado = False
        self._reconexiones_seguidas = 0
        self._eventos_pendientes.clear()
        self._llamadas_vistas.clear()
        self._fuentes_transcripcion.clear()
        self._texto_transcripcion.clear()
        self._texto_interim.clear()
        self._ultimo_tid_usuario = ""

        try:
            self._ws = await self._abrir_ws()
            inicio = crear_evento_inicio(
                modelo=self.modelo,
                instrucciones_sistema=instrucciones_sistema,
                esquemas_herramientas=esquemas_herramientas,
                voz=self.voz,
                nivel_pensamiento=self.nivel_pensamiento,
            )
            await self._enviar_json(inicio)
            await self._esperar_handshake(self.timeout_inicio)
        except ErrorVoz:
            await self._cerrar_ws_silencioso()
            raise
        except (asyncio.CancelledError, KeyboardInterrupt):
            await self._cerrar_ws_silencioso()
            raise
        except Exception as exc:
            await self._cerrar_ws_silencioso()
            detalle = self._limpiar_secreto(str(exc)) or type(exc).__name__
            raise ErrorVoz(f"No se pudo conectar a Gemini Live: {detalle}") from exc

        self._ultimo_audio_enviado = time.monotonic()

        if self.es_duplex:
            self._tarea_keepalive = asyncio.create_task(self._keepalive_loop())

    async def _keepalive_loop(self) -> None:
        """En `gemini-live-duplex-1`, envía silencio PCM cuando el micro calla."""
        try:
            while not self._cerrado:
                await asyncio.sleep(self.intervalo_keepalive)
                if self._cerrado or self._ws is None or self._reconectando:
                    continue
                if (time.monotonic() - self._ultimo_audio_enviado) >= self.intervalo_keepalive:
                    try:
                        await self.enviar_audio(self._silencio_keepalive)
                    except Exception:
                        if self._cerrado:
                            return
        except asyncio.CancelledError:
            return

    async def _reconectar(self) -> bool:
        """Reabre el WebSocket y retoma la misma `interaction_id` de forma transparente."""
        if self._cerrado or not self.interaction_id:
            return False
        self._reconexiones_seguidas += 1
        if self._reconexiones_seguidas > MAX_RECONEXIONES_SEGUIDAS:
            return False
        self._reconectando = True
        try:
            await self._cerrar_ws_silencioso()
            self._ws = await self._abrir_ws()
            await self._enviar_json({
                "event_type": "interaction.connect",
                "id": self.interaction_id,
            })
            await self._esperar_handshake(self.timeout_inicio)
            self._ultimo_audio_enviado = time.monotonic()
            return True
        except Exception:
            return False
        finally:
            self._reconectando = False

    async def enviar_audio(self, pcm16_16k: bytes) -> None:
        """Envía un bloque de audio PCM16 mono 16 kHz como `input.audio.append`."""
        if not pcm16_16k or self._cerrado or self._ws is None:
            return
        datos_b64 = base64.b64encode(pcm16_16k).decode("ascii")
        await self._enviar_json({"event_type": "input.audio.append", "data": datos_b64})
        self._ultimo_audio_enviado = time.monotonic()

    async def enviar_fotograma(self, jpeg_bytes: bytes) -> None:
        """Envía una captura JPEG de pantalla como `input.video.append`."""
        if not jpeg_bytes or self._cerrado or self._ws is None:
            return
        datos_b64 = base64.b64encode(jpeg_bytes).decode("ascii")
        await self._enviar_json({
            "event_type": "input.video.append",
            "mime_type": "image/jpeg",
            "stream_id": "screen",
            "data": datos_b64,
        })

    async def enviar_texto(self, texto: str, inmediato: bool = True) -> bool:
        """Envía un turno discreto de texto (`gemini-live-1`). Devuelve False en Duplex."""
        if self.es_duplex:
            return False
        limpio = (texto or "").strip()
        if not limpio or self._cerrado or self._ws is None:
            return False
        await self._enviar_json({
            "event_type": "input",
            "content": [{"type": "text", "text": limpio}],
            "mode": "immediate" if inmediato else "queue",
        })
        return True

    async def enviar_texto_inmediato(self, texto: str) -> bool:
        """Alias conveniente de `enviar_texto(texto, inmediato=True)`."""
        return await self.enviar_texto(texto, inmediato=True)

    async def enviar_resultado_herramienta(
        self,
        call_id: str,
        nombre: str,
        resultado: str,
        es_error: bool = False,
    ) -> None:
        """Devuelve el resultado de una herramienta ejecutada localmente como `function_result`."""
        payload: dict = {
            "event_type": "function_result",
            "call_id": call_id,
            "name": nombre,
            "result": {"salida": resultado},
        }
        if es_error:
            payload["is_error"] = True
        await self._enviar_json(payload)

    def _decodificar_evento(self, ev: dict) -> tuple[list[EventoLive], str | None]:
        """Traduce un evento crudo del servidor a `list[EventoLive]` y acción de control."""
        salidas: list[EventoLive] = []
        et = ev.get("event_type", "")

        if et == "output.audio.append":
            b64 = ev.get("data") or ev.get("audio") or ""
            if b64:
                try:
                    pcm = base64.b64decode(b64)
                except ValueError:
                    return salidas, None
                if pcm and not (len(pcm) <= 4 and not any(pcm)):
                    salidas.append(EventoLive(tipo="audio", audio=pcm))
            return salidas, None

        if et == "function_call" or (
            et == "step.start"
            and isinstance(ev.get("step"), dict)
            and ev["step"].get("type") == "function_call"
        ):
            obj = ev["step"] if et == "step.start" else ev
            call_id = str(obj.get("call_id") or obj.get("id") or "")
            nombre = str(obj.get("name") or "")
            if call_id:
                if call_id in self._llamadas_vistas:
                    return salidas, None
                self._llamadas_vistas.add(call_id)
            raw_args = obj.get("arguments")
            if raw_args is None:
                raw_args = obj.get("args", {})
            if isinstance(raw_args, str):
                try:
                    args = json.loads(raw_args) if raw_args.strip() else {}
                except ValueError:
                    args = {}
            elif isinstance(raw_args, dict):
                args = raw_args
            else:
                args = {}
            if not isinstance(args, dict):
                args = {}
            if nombre:
                salidas.append(EventoLive(tipo="herramienta", call_id=call_id, nombre=nombre, args=args))
            return salidas, None

        if et == "output.transcript.start":
            tid = str(ev.get("transcript_id") or ev.get("id") or "_default")
            src = str(ev.get("source") or "model").lower()
            self._fuentes_transcripcion[tid] = src
            self._texto_transcripcion[tid] = ""
            self._texto_interim[tid] = ""
            if src == "user":
                self._ultimo_tid_usuario = tid
            if self.es_duplex and src == "user":
                salidas.append(EventoLive(tipo="interrumpido", transcript_id=tid))
            return salidas, None

        if et == "output.transcript.delta":
            tid = str(ev.get("transcript_id") or ev.get("id") or "_default")
            src = str(ev.get("source") or self._fuentes_transcripcion.get(tid, "model")).lower()
            self._fuentes_transcripcion[tid] = src
            if src == "user":
                self._ultimo_tid_usuario = tid
            delta = str(ev.get("text") or ev.get("delta") or "")
            ttype = str(ev.get("transcription_type") or "final").lower()
            if delta:
                if ttype == "interim":
                    prev = self._texto_interim.get(tid, "")
                    prev_limpio = prev.strip().lower()
                    prefijo = prev_limpio[:min(len(prev_limpio), 5)]
                    if not prev:
                        self._texto_interim[tid] = delta
                    elif prefijo and delta.lstrip().lower().startswith(prefijo):
                        self._texto_interim[tid] = delta
                    elif delta.startswith(" ") or prev.endswith(" "):
                        self._texto_interim[tid] = prev + delta
                    else:
                        self._texto_interim[tid] = delta
                else:
                    self._texto_transcripcion[tid] = self._texto_transcripcion.get(tid, "") + delta
                    self._texto_interim[tid] = ""
                vista = (self._texto_transcripcion.get(tid, "") + self._texto_interim.get(tid, "")).strip()
                if vista:
                    tipo_ev = "transcripcion_usuario" if src == "user" else "transcripcion_modelo"
                    salidas.append(EventoLive(tipo=tipo_ev, texto=vista, final=False, transcript_id=tid))
            return salidas, None

        if et == "output.transcript.stop":
            tid = str(ev.get("transcript_id") or ev.get("id") or "_default")
            src = self._fuentes_transcripcion.pop(tid, str(ev.get("source") or "model").lower())
            acumulado = self._texto_transcripcion.pop(tid, "")
            interino = self._texto_interim.pop(tid, "")
            texto_final = (acumulado + interino).strip()
            if not texto_final and ev.get("text"):
                texto_final = str(ev["text"]).strip()
            tipo_ev = "transcripcion_usuario" if src == "user" else "transcripcion_modelo"
            if texto_final:
                salidas.append(EventoLive(tipo=tipo_ev, texto=texto_final, final=True, transcript_id=tid))
            if src == "model":
                salidas.append(EventoLive(tipo="turno_completo"))
            return salidas, None

        if et == "output.interrupted":
            salidas.append(EventoLive(tipo="interrumpido"))
            return salidas, None

        if et == "interaction.requires_reconnection":
            return salidas, "reconectar"

        if et == "error":
            salidas.append(EventoLive(tipo="error", texto=self._limpiar_secreto(_texto_error(ev))))
            return salidas, None

        if et in ("interaction.completed", "interaction.cancelled", "interaction.canceled"):
            salidas.append(EventoLive(tipo="cerrado"))
            return salidas, "cerrar"

        return salidas, None

    async def eventos(self) -> AsyncIterator[EventoLive]:
        """Itera los eventos del servidor gestionando reconexiones transparentes."""
        while not self._cerrado:
            lote: list[dict] = []
            if self._eventos_pendientes:
                lote = list(self._eventos_pendientes)
                self._eventos_pendientes.clear()
            else:
                ws = self._ws
                if ws is None:
                    yield EventoLive(tipo="cerrado")
                    return
                try:
                    crudo = await ws.recv()
                except ConnectionClosed as exc:
                    if self._cerrado:
                        yield EventoLive(tipo="cerrado")
                        return
                    if self.interaction_id and await self._reconectar():
                        continue
                    yield EventoLive(
                        tipo="error",
                        texto=self._limpiar_secreto(f"Conexión Live cerrada: {exc}"),
                    )
                    yield EventoLive(tipo="cerrado")
                    return
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    if self._cerrado:
                        yield EventoLive(tipo="cerrado")
                        return
                    if self.interaction_id and await self._reconectar():
                        continue
                    yield EventoLive(
                        tipo="error",
                        texto=self._limpiar_secreto(f"Error de red en Live: {exc}"),
                    )
                    yield EventoLive(tipo="cerrado")
                    return
                lote = _extraer_eventos(crudo)

            for ev in lote:
                decodificados, accion = self._decodificar_evento(ev)
                if accion != "reconectar":
                    self._reconexiones_seguidas = 0
                for item in decodificados:
                    yield item
                if accion == "reconectar":
                    ok = await self._reconectar()
                    if not ok:
                        yield EventoLive(tipo="error", texto="No se pudo reconectar la sesión Live.")
                        yield EventoLive(tipo="cerrado")
                        return
                    break
                if accion == "cerrar":
                    return

    async def cerrar(self) -> None:
        """Detiene el keepalive, envía `interaction.complete` y cierra el WebSocket."""
        self._cerrado = True
        tarea = self._tarea_keepalive
        self._tarea_keepalive = None
        if tarea is not None:
            tarea.cancel()
            try:
                await tarea
            except asyncio.CancelledError:
                pass
            except Exception:
                pass

        ws = self._ws
        self._ws = None
        if ws is not None:
            try:
                await asyncio.wait_for(
                    ws.send(json.dumps({"event_type": "interaction.complete"})),
                    timeout=2.0,
                )
            except Exception:
                pass
            try:
                await asyncio.wait_for(ws.close(), timeout=2.0)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Audio de baja latencia (24 kHz salida / 16 kHz entrada)
# ---------------------------------------------------------------------------

class ReproductorPCM24k:
    """Reproductor continuo de PCM16 mono 24 kHz con vaciado instantáneo (< 1 ms)."""

    def __init__(
        self,
        frecuencia: int = FRECUENCIA_SALIDA,
        blocksize: int = 960,
        dispositivo=None,
        imprimir: Callable[[str], None] = print,
    ) -> None:
        self.frecuencia = int(frecuencia)
        self.blocksize = int(blocksize)
        self.dispositivo = dispositivo
        self._imprimir = imprimir
        self._buffer = bytearray()
        self._lock = threading.Lock()
        self._stream = None
        self._fallo_dispositivo = False
        self._cerrado = False

    def _callback(self, outdata, frames: int, time_info, status) -> None:
        necesarios = len(outdata)
        with self._lock:
            disponibles = len(self._buffer)
            if disponibles >= necesarios:
                outdata[:] = self._buffer[:necesarios]
                del self._buffer[:necesarios]
            elif disponibles > 0:
                outdata[:disponibles] = self._buffer
                outdata[disponibles:] = b"\x00" * (necesarios - disponibles)
                self._buffer.clear()
            else:
                outdata[:] = b"\x00" * necesarios

    def _asegurar_stream(self) -> None:
        if self._stream is not None or self._fallo_dispositivo or self._cerrado:
            return
        try:
            import sounddevice as sd

            stream = sd.RawOutputStream(
                samplerate=self.frecuencia,
                channels=1,
                dtype="int16",
                blocksize=self.blocksize,
                device=self.dispositivo,
                callback=self._callback,
            )
            stream.start()
            self._stream = stream
        except Exception as exc:
            self._fallo_dispositivo = True
            self._imprimir(f"{GRIS}(sin salida de audio 24 kHz: {exc}; sigo en silencio){FIN}")

    def encolar(self, pcm_bytes: bytes) -> None:
        """Encola PCM16 24 kHz para reproducción inmediata."""
        if not pcm_bytes or self._cerrado:
            return
        # Mantener alineación de muestras int16 (2 bytes por muestra)
        sobrante = len(pcm_bytes) % 2
        if sobrante:
            pcm_bytes = pcm_bytes[:-sobrante]
        if not pcm_bytes:
            return
        self._asegurar_stream()
        if self._fallo_dispositivo:
            return
        with self._lock:
            self._buffer.extend(pcm_bytes)

    def vaciar(self) -> None:
        """Descarta inmediatamente el audio pendiente en búfer (barge-in < 1 ms)."""
        with self._lock:
            self._buffer.clear()

    def cerrar(self) -> None:
        """Detiene y libera el stream de audio."""
        self._cerrado = True
        self.vaciar()
        stream = self._stream
        self._stream = None
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass


class CapturadorPCM16k:
    """Captura continua de micrófono PCM16 mono 16 kHz (bloques de 100 ms = 3200 B)."""

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        cola: asyncio.Queue,
        dispositivo=VOZ_DISPOSITIVO,
        frecuencia: int = FRECUENCIA_ENTRADA,
        blocksize: int = 1600,
    ) -> None:
        self._loop = loop
        self._cola = cola
        self.dispositivo = dispositivo
        self.frecuencia = int(frecuencia)
        self.blocksize = int(blocksize)
        self._stream = None

    def _encolar_seguro(self, datos: bytes) -> None:
        if self._cola.full():
            try:
                self._cola.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            self._cola.put_nowait(datos)
        except asyncio.QueueFull:
            pass

    def _callback(self, indata, frames: int, time_info, status) -> None:
        datos = bytes(indata)
        try:
            self._loop.call_soon_threadsafe(self._encolar_seguro, datos)
        except RuntimeError:
            pass

    def iniciar(self) -> None:
        """Abre y arranca el `RawInputStream` de 16 kHz."""
        try:
            import sounddevice as sd

            stream = sd.RawInputStream(
                samplerate=self.frecuencia,
                channels=1,
                dtype="int16",
                blocksize=self.blocksize,
                device=self.dispositivo,
                callback=self._callback,
            )
            stream.start()
            self._stream = stream
        except Exception as exc:
            raise ErrorSinMicrofono(f"No pude abrir el micrófono para modo Live: {exc}") from exc

    def cerrar(self) -> None:
        """Detiene y cierra el micrófono."""
        stream = self._stream
        self._stream = None
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Orquestador Skydive Live
# ---------------------------------------------------------------------------

class SesionLive:
    """Orquesta una sesión completa Skydive Live: voz, visión, herramientas y UI."""

    def __init__(
        self,
        agente,
        eventos: Eventos,
        api_key: str | None = None,
        modelo: str = VOZ_LIVE_MODELO,
        vision: bool = LIVE_VISION,
        fps: float = LIVE_FPS,
        ui=None,
        chat=None,
        historial=None,
        imprimir: Callable[[str], None] = print,
        cliente_factory: Callable[..., ClienteGeminiLive] | None = None,
        reproductor_factory: Callable[[], ReproductorPCM24k] | None = None,
        capturador_factory: Callable[[asyncio.AbstractEventLoop, asyncio.Queue], CapturadorPCM16k] | None = None,
        capturar_fn: Callable[..., Fotograma] = capturar_pantalla,
        cerrar_ui: bool = True,
        seguimiento: GestorSeguimiento = SEGUIMIENTO,
        sincronizar_fn: Callable[[str, str], str] = sincronizar_texto_incremental,
    ) -> None:
        self.agente = agente
        self.eventos = eventos
        if api_key is not None:
            self.claves: list[str] = obtener_claves("GEMINI_API_KEY", {"GEMINI_API_KEY": api_key})
        else:
            self.claves = obtener_claves("GEMINI_API_KEY")
        self._indice_clave: int = 0
        self.modelo = (modelo or VOZ_LIVE_MODELO).strip()
        self.vision = bool(vision)
        self.fps = float(fps)
        self.ui = ui or _SinBurbuja()
        self.chat = chat or _SinChat()
        self.historial = historial
        self.imprimir = imprimir

        self._cliente_factory = cliente_factory
        self._reproductor_factory = reproductor_factory
        self._capturador_factory = capturador_factory
        self.capturar_fn = capturar_fn
        self.cerrar_ui = bool(cerrar_ui)
        self.seguimiento: GestorSeguimiento = seguimiento
        self.sincronizar_fn: Callable[[str, str], str] = sincronizar_fn

        self.escuchando: bool = True
        self._retardo_refresco_vision: float = 0.35

        self._loop: asyncio.AbstractEventLoop | None = None
        self._salir: asyncio.Event | None = None
        self._forzar_fotograma: asyncio.Event | None = None
        self._cliente: ClienteGeminiLive | None = None
        self._reproductor: ReproductorPCM24k | None = None
        self._capturador: CapturadorPCM16k | None = None

        self._ultimo_fotograma_enviado: Fotograma | None = None
        self._marca_ultima_herramienta: float = 0.0
        self._marca_ultimo_envio_vision: float = 0.0
        self._ultimo_texto_usuario: str = ""
        self._permiso_futuro: asyncio.Future | None = None
        self._tareas_aux: set[asyncio.Task] = set()
        self._agente_lock: asyncio.Lock = asyncio.Lock()
        self._herramienta_lock: asyncio.Lock = asyncio.Lock()
        self._seguimiento_lock: asyncio.Lock = asyncio.Lock()
        self._gracia_voz_seguimiento: float = 0.0
        self._turnos_recientes: list[dict] = []
        self._tid_usuario_actual: str = ""
        self._utterance_usuario_en_curso: bool = False
        self._ignorar_tids_seguimiento: set[str] = set()
        self._ignorar_proximo_final_sin_tid: bool = False
        self._parcial_en_vuelo: bool = False
        self._conteo_herramientas_turno: dict[str, int] = {}
        self._total_herramientas_turno: int = 0

    def _limpiar_claves(self, texto: str) -> str:
        if not texto or not self.claves:
            return texto
        limpio = str(texto)
        for clave in sorted(self.claves, key=len, reverse=True):
            if clave and clave in limpio:
                limpio = limpio.replace(clave, "[clave-oculta]")
        return limpio

    @property
    def api_key(self) -> str:
        return self.claves[self._indice_clave] if self._indice_clave < len(self.claves) else ""

    def _crear_cliente(self, clave: str) -> ClienteGeminiLive:
        if self._cliente_factory is None:
            return ClienteGeminiLive(
                clave,
                modelo=self.modelo,
                nivel_pensamiento=VOZ_LIVE_PENSAMIENTO,
            )
        try:
            sig = inspect.signature(self._cliente_factory)
            params = [
                p for p in sig.parameters.values()
                if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
            ]
            tiene_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in sig.parameters.values())
            if params or tiene_varargs:
                return self._cliente_factory(clave)
        except (TypeError, ValueError):
            pass
        return self._cliente_factory()

    def _construir_prompt_live(self) -> str:
        prompt = instrucciones(modo_voz=True) + _INSTRUCCION_LIVE
        fotograma_ref = self._ultimo_fotograma_enviado or _herr_pantalla.ULTIMO_FOTOGRAMA
        if fotograma_ref is not None and fotograma_ref.ancho > 0 and fotograma_ref.alto > 0:
            prompt += (
                f"\n- Resolución exacta del fotograma de visión actual: "
                f"{fotograma_ref.ancho}x{fotograma_ref.alto} px."
            )
            if getattr(fotograma_ref, "escala_1000", False):
                prompt += " Usa coordenadas normalizadas 0..1000 (0,0 arriba-izquierda; 1000,1000 abajo-derecha)."
        mensajes: list[dict] = []
        if self.historial is not None:
            try:
                mensajes = self.historial.pagina(cuantos=24) or []
            except Exception:
                mensajes = []
        if not mensajes:
            mensajes = list(getattr(self.agente, "historial", []) or [])
        if not mensajes and self._turnos_recientes:
            mensajes = list(self._turnos_recientes[-12:])
        resumen = resumir_contexto_reciente(mensajes, max_mensajes=12)
        if resumen:
            prompt += "\n\n" + resumen
        est = self.seguimiento.estado()
        if est.get("activo"):
            prompt += (
                "\n\n## Seguimiento continuo activo en este momento\n"
                f"- Modo: {est['modo']}\n"
                f"- Objetivo: {est['objetivo']}\n"
                f"- Texto actual en pantalla: {est['texto_confirmado'][-600:]}"
            )
        return prompt

    async def _rotar_clave_live(self) -> bool:
        """Cierra el cliente actual y reconecta con la siguiente clave preservando contexto y seguimiento."""
        anterior = self._cliente
        if anterior is not None:
            try:
                await anterior.cerrar()
            except Exception:
                pass

        esquemas_herr = esquemas()
        while self._indice_clave + 1 < len(self.claves):
            self._indice_clave += 1
            nuevo = self._crear_cliente(self.api_key)
            prompt_live = self._construir_prompt_live()
            try:
                await nuevo.conectar(prompt_live, esquemas_herr)
            except ErrorVoz as exc:
                try:
                    await nuevo.cerrar()
                except Exception:
                    pass
                registrar(
                    "live_rotacion_fallo",
                    indice=self._indice_clave + 1,
                    motivo=self._limpiar_claves(str(exc))[:160],
                )
                continue
            self._cliente = nuevo
            self._ultimo_fotograma_enviado = None
            if self._forzar_fotograma is not None:
                self._forzar_fotograma.set()
            self.imprimir(
                f"{GRIS}  (rotación en vivo a clave Gemini #{self._indice_clave + 1} con contexto preservado){FIN}"
            )
            registrar("live_rotacion_clave", fase="vivo", hacia=self._indice_clave + 1)
            return True
        return False

    def _guardar(self, rol: str, texto: str, via: str = "voz") -> None:
        limpio = (texto or "").strip()
        if limpio and rol in ("usuario", "asistente"):
            self._turnos_recientes.append({"rol": rol, "texto": limpio})
            if len(self._turnos_recientes) > 24:
                self._turnos_recientes = self._turnos_recientes[-24:]
        if self.historial and limpio:
            try:
                self.historial.agregar(rol, limpio, via)
            except Exception as exc:
                self.imprimir(f"{GRIS}  (no pude guardar en el historial: {exc}){FIN}")
        self.chat.enviar(evento="nuevos")

    def _registrar_tarea(self, tarea: asyncio.Task) -> None:
        self._tareas_aux.add(tarea)
        tarea.add_done_callback(self._tareas_aux.discard)

    async def _solicitar_permiso(self, texto: str) -> bool:
        self.imprimir(f"\n{AMARILLO}{NEGRITA}¿Autorizas esta acción?{FIN}\n{AMARILLO}{texto}{FIN}")
        self.ui.mostrar("permiso", texto=texto, pista="Confirma en el chat o escribe s/n")
        if self.chat.abierta:
            self.chat.enviar(evento="permiso", texto=texto)
        assert self._loop is not None
        self._permiso_futuro = self._loop.create_future()
        try:
            decision = bool(await self._permiso_futuro)
        finally:
            self._permiso_futuro = None
        primera, _, resto = texto.strip().partition("\n")
        detalle = " ".join(resto.split())[:200] or primera
        registrar("confirmacion", autorizado=decision, accion=primera[:120], via="live")
        self._guardar("aviso", f"{'Autorizaste' if decision else 'No autorizaste'}: {detalle}", via="voz")
        if self.escuchando:
            self.ui.mostrar("escuchando", pista="Modo Live activo · Alt+Espacio pausa")
        return decision

    def _confirmar_desde_hilo(self, texto: str) -> bool:
        if self._loop is None or self._loop.is_closed():
            return False
        futuro = asyncio.run_coroutine_threadsafe(self._solicitar_permiso(texto), self._loop)
        try:
            return bool(futuro.result(timeout=120))
        except Exception:
            return False

    async def _programar_refresco_vision(self, retardo: float) -> None:
        try:
            await asyncio.sleep(retardo)
            if self._salir is not None and not self._salir.is_set() and self._forzar_fotograma is not None:
                self._forzar_fotograma.set()
        except asyncio.CancelledError:
            return

    async def _ejecutar_herramienta(self, call_id: str, nombre: str, args: dict) -> None:
        async with self._herramienta_lock:
            cliente_origen = self._cliente
            if cliente_origen is None:
                return
            self._marca_ultima_herramienta = time.monotonic()

            if self.seguimiento.activo and nombre != "iniciar_seguimiento_en_vivo":
                if self._cliente is cliente_origen:
                    try:
                        await cliente_origen.enviar_resultado_herramienta(
                            call_id,
                            nombre,
                            "En modo seguimiento continuo: el copiloto local ya procesa la voz del usuario en silencio; no llames herramientas por tu cuenta.",
                            es_error=False,
                        )
                    except (ConnectionClosed, OSError, ErrorVoz):
                        pass
                return

            h = REGISTRO.get(nombre)
            if not h:
                err = f"La herramienta «{nombre}» no existe. Disponibles: {', '.join(REGISTRO)}"
                if self._cliente is cliente_origen:
                    try:
                        await cliente_origen.enviar_resultado_herramienta(call_id, nombre, err, es_error=True)
                    except (ConnectionClosed, OSError, ErrorVoz):
                        pass
                return

            args_dict = args or {}
            firma = f"{nombre}:{json.dumps(args_dict, sort_keys=True, ensure_ascii=False, default=str)}"
            if nombre in _HERRAMIENTAS_SIN_REPETIR_TURNO and self._conteo_herramientas_turno.get(firma, 0) >= 1:
                if self._cliente is cliente_origen:
                    try:
                        await cliente_origen.enviar_resultado_herramienta(
                            call_id,
                            nombre,
                            "Esta misma acción ya se ejecutó en este turno; no la repitas en bucle. Comprueba con ver_pantalla o responde brevemente al usuario.",
                            es_error=False,
                        )
                    except (ConnectionClosed, OSError, ErrorVoz):
                        pass
                return
            if self._total_herramientas_turno >= 10:
                if self._cliente is cliente_origen:
                    try:
                        await cliente_origen.enviar_resultado_herramienta(
                            call_id,
                            nombre,
                            "Límite de acciones seguidas por turno alcanzado; responde brevemente al usuario.",
                            es_error=False,
                        )
                    except (ConnectionClosed, OSError, ErrorVoz):
                        pass
                return
            self._conteo_herramientas_turno[firma] = self._conteo_herramientas_turno.get(firma, 0) + 1
            self._total_herramientas_turno += 1

            args_log = _sanitizar_args_log(nombre, args_dict)
            resumen_args = ", ".join(f"{k}={str(v)[:70]!r}" for k, v in args_log.items())
            if hasattr(self.agente, "avisar") and callable(self.agente.avisar):
                try:
                    self.agente.avisar(nombre, resumen_args)
                except Exception:
                    pass
            self.ui.mostrar("pensando", texto=f"Ejecutando {nombre}…")

            if nombre == "iniciar_seguimiento_en_vivo":
                if not self.seguimiento.activo:
                    FRENO.armar()
                self._gracia_voz_seguimiento = time.monotonic() + 1.0
                if self._utterance_usuario_en_curso:
                    if self._tid_usuario_actual:
                        self._ignorar_tids_seguimiento.add(self._tid_usuario_actual)
                    else:
                        self._ignorar_proximo_final_sin_tid = True

            ctx_live = Contexto(confirmar=self._confirmar_desde_hilo)
            es_error = False
            if nombre in _HERRAMIENTAS_GUI and FRENO.abortado():
                es_error = True
                res: str | dict = "Detenido por emergencia (Esc dos veces)."
            else:
                try:
                    res = await asyncio.to_thread(h.funcion, ctx_live, **args_dict)
                except AccionAbortada as exc:
                    es_error = True
                    res = str(exc)
                    if self._reproductor is not None:
                        self._reproductor.vaciar()
                except TypeError as exc:
                    es_error = True
                    res = f"Argumentos incorrectos para {nombre}: {exc}"
                except Exception as exc:
                    es_error = True
                    res = f"Error interno en {nombre}: {type(exc).__name__}: {exc}"

            if nombre in _HERRAMIENTAS_GUI and FRENO.abortado():
                if self._reproductor is not None:
                    self._reproductor.vaciar()

            if isinstance(res, dict) and ("_imagen_jpeg" in res or "_fotograma" in res):
                fotograma_res = res.get("_fotograma")
                if not isinstance(fotograma_res, Fotograma):
                    fotograma_res = None
                raw_img = res.get("_imagen_jpeg")
                if isinstance(raw_img, (bytes, bytearray)) and raw_img:
                    img_bytes = bytes(raw_img)
                elif fotograma_res is not None:
                    img_bytes = fotograma_res.jpeg
                else:
                    img_bytes = b""

                salida = str(res.get("texto", ""))
                fotograma_live: Fotograma | None = None

                if fotograma_res is not None:
                    fotograma_live = ajustar_fotograma_live(fotograma_res, max_bytes=MAX_JPEG_LIVE)
                    img_bytes = fotograma_live.jpeg
                    if (fotograma_live.ancho, fotograma_live.alto) != (fotograma_res.ancho, fotograma_res.alto):
                        salida = salida.replace(
                            f"{fotograma_res.ancho}x{fotograma_res.alto} px",
                            f"{fotograma_live.ancho}x{fotograma_live.alto} px",
                        )
                elif img_bytes:
                    base = _herr_pantalla.ULTIMO_FOTOGRAMA
                    if base is not None and base.jpeg == img_bytes:
                        fotograma_live = ajustar_fotograma_live(base, max_bytes=MAX_JPEG_LIVE)
                        img_bytes = fotograma_live.jpeg
                    elif len(img_bytes) > MAX_JPEG_LIVE:
                        tmp_foto = Fotograma(
                            jpeg=img_bytes,
                            ancho=0,
                            alto=0,
                            origen_x=0,
                            origen_y=0,
                            ancho_real=0,
                            alto_real=0,
                            marca=time.monotonic(),
                            miniatura=b"",
                        )
                        fotograma_ajustado = ajustar_fotograma_live(tmp_foto, max_bytes=MAX_JPEG_LIVE)
                        img_bytes = fotograma_ajustado.jpeg

                if img_bytes and self._cliente is cliente_origen:
                    try:
                        await cliente_origen.enviar_fotograma(img_bytes)
                    except (ConnectionClosed, OSError, ErrorVoz):
                        pass
                    else:
                        self._marca_ultimo_envio_vision = time.monotonic()
                        if fotograma_live is not None:
                            _herr_pantalla.ULTIMO_FOTOGRAMA = fotograma_live
                            self._ultimo_fotograma_enviado = fotograma_live
            else:
                salida = str(res)

            registrar("herramienta", nombre=nombre, args=args_log, resultado=salida[:300], via="live")
            if nombre == "iniciar_seguimiento_en_vivo":
                if es_error:
                    self._gracia_voz_seguimiento = 0.0
                else:
                    self._gracia_voz_seguimiento = time.monotonic() + 1.0
            elif nombre == "detener_seguimiento_en_vivo":
                self._gracia_voz_seguimiento = 0.0
            if self._cliente is cliente_origen:
                try:
                    await cliente_origen.enviar_resultado_herramienta(
                        call_id,
                        nombre,
                        _recortar(salida),
                        es_error=es_error,
                    )
                except (ConnectionClosed, OSError, ErrorVoz):
                    pass
            self._marca_ultima_herramienta = time.monotonic()

            if nombre in _HERRAMIENTAS_REFRESCO_VISION and self.vision:
                self._registrar_tarea(asyncio.create_task(self._programar_refresco_vision(self._retardo_refresco_vision)))

    async def _atender_por_agente(self, texto: str, via: str) -> None:
        async with self._agente_lock:
            self.chat.enviar(evento="estado", valor="pensando")
            if via != "chat":
                self.ui.mostrar("pensando", usuario=texto)
            try:
                respuesta = await asyncio.to_thread(self.agente.turno, texto)
            except ErrorLLM as exc:
                respuesta = f"No pude responder por texto: {exc}"
                self.imprimir(f"{ROJO}{exc}{FIN}")
            except Exception as exc:
                respuesta = f"Error atendiendo el mensaje: {exc}"
                self.imprimir(f"{ROJO}{exc}{FIN}")
            self.imprimir(f"\n{NEGRITA}{NOMBRE}{FIN} > {respuesta}")
            self._guardar("asistente", respuesta, via=via)
            self.chat.enviar(evento="estado", valor="escuchando" if self.escuchando else "libre")
            if via != "chat":
                self.ui.mostrar("respuesta", usuario=texto, texto=respuesta)

    async def _manejar_evento_ui(self, tipo: str, dato) -> None:
        assert self._salir is not None
        if tipo == "salir" or (tipo in ("texto", "chat") and str(dato or "").strip() in ("/salir", "/exit", "/q")):
            if self._permiso_futuro is not None and not self._permiso_futuro.done():
                self._permiso_futuro.set_result(False)
            self._salir.set()
            return

        if tipo == "permiso":
            if self._permiso_futuro is not None and not self._permiso_futuro.done():
                self._permiso_futuro.set_result(bool(dato))
            return

        if tipo == "chat_cerrado":
            if self._permiso_futuro is not None and not self._permiso_futuro.done():
                self._permiso_futuro.set_result(False)
            return

        if tipo == "abrir_chat":
            if not self.chat.abrir():
                self.ui.mostrar("aviso", texto="No pude abrir el chat. El motivo está en el registro.")
                self.ui.ocultar(5)
            return

        if tipo == "voz":
            if self.seguimiento.activo:
                self.seguimiento.detener()
                self._gracia_voz_seguimiento = 0.0
            self.escuchando = not self.escuchando
            if not self.escuchando:
                if self._reproductor is not None:
                    self._reproductor.vaciar()
                self.imprimir(f"{GRIS}  Modo Live en pausa (Alt+Espacio para reanudar){FIN}")
                self.ui.mostrar("aviso", texto="Modo Live en pausa")
                self.ui.ocultar(2)
                self.chat.enviar(evento="estado", valor="libre")
            else:
                self.imprimir(f"{GRIS}  Modo Live activo · escuchando…{FIN}")
                self.ui.mostrar("escuchando", pista="Modo Live activo · Alt+Espacio pausa")
                self.chat.enviar(evento="estado", valor="escuchando")
            return

        if tipo in ("chat", "texto"):
            texto = str(dato or "").strip()
            if not texto:
                return
            if self._permiso_futuro is not None and not self._permiso_futuro.done():
                decision = interpretar_confirmacion(texto)
                if decision is not None:
                    self.chat.enviar(evento="permiso_fin")
                    self._permiso_futuro.set_result(bool(decision))
                    return

            via = "chat" if tipo == "chat" else "terminal"
            self._conteo_herramientas_turno.clear()
            self._total_herramientas_turno = 0
            FRENO.armar()
            self._guardar("usuario", texto, via=via)
            if self._reproductor is not None:
                self._reproductor.vaciar()
            assert self._cliente is not None
            try:
                enviado = await self._cliente.enviar_texto(texto, inmediato=True)
            except (ConnectionClosed, OSError, ErrorVoz):
                enviado = False
            if enviado:
                self._ultimo_texto_usuario = texto
                self.chat.enviar(evento="estado", valor="pensando")
                if tipo != "chat":
                    self.ui.mostrar("pensando", usuario=texto)
            else:
                self._registrar_tarea(asyncio.create_task(self._atender_por_agente(texto, via)))

    async def _bucle_eventos_ui(self) -> None:
        assert self._loop is not None and self._salir is not None
        cola_ev: asyncio.Queue = asyncio.Queue()

        def puente() -> None:
            while True:
                tipo, dato = self.eventos.esperar()
                if tipo == "_fin_live":
                    return
                try:
                    self._loop.call_soon_threadsafe(cola_ev.put_nowait, (tipo, dato))
                except RuntimeError:
                    return
                if tipo == "salir":
                    return

        hilo = threading.Thread(target=puente, name="apolo-live-eventos", daemon=True)
        hilo.start()

        try:
            while not self._salir.is_set():
                espera_ev = asyncio.create_task(cola_ev.get())
                espera_fin = asyncio.create_task(self._salir.wait())
                hechas, pendientes = await asyncio.wait(
                    {espera_ev, espera_fin},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for p in pendientes:
                    p.cancel()
                if espera_ev in hechas:
                    tipo, dato = espera_ev.result()
                    await self._manejar_evento_ui(tipo, dato)
        except asyncio.CancelledError:
            return

    async def _bucle_audio_entrada(self, cola_audio: asyncio.Queue) -> None:
        assert self._salir is not None and self._cliente is not None
        try:
            while not self._salir.is_set():
                espera_pcm = asyncio.create_task(cola_audio.get())
                espera_fin = asyncio.create_task(self._salir.wait())
                hechas, pendientes = await asyncio.wait(
                    {espera_pcm, espera_fin},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for p in pendientes:
                    p.cancel()
                if espera_pcm in hechas:
                    pcm = espera_pcm.result()
                    if self.escuchando and pcm:
                        try:
                            await self._cliente.enviar_audio(pcm)
                        except (ConnectionClosed, OSError, ErrorVoz):
                            pass
        except asyncio.CancelledError:
            return

    async def _bucle_vision(self) -> None:
        assert self._salir is not None and self._forzar_fotograma is not None and self._cliente is not None
        intervalo = 1.0 / max(0.2, self.fps)
        try:
            while not self._salir.is_set():
                forzado = self._forzar_fotograma.is_set()
                if forzado:
                    self._forzar_fotograma.clear()
                activo = self.escuchando or ((time.monotonic() - self._marca_ultima_herramienta) <= 4.0)
                if activo or forzado:
                    try:
                        def _capturar_live():
                            try:
                                return self.capturar_fn(
                                    max_lado=PANTALLA_MAX_LADO,
                                    calidad=65,
                                    max_bytes=MAX_JPEG_LIVE,
                                    escala_1000=True,
                                )
                            except TypeError:
                                return self.capturar_fn(
                                    max_lado=PANTALLA_MAX_LADO,
                                    calidad=65,
                                    max_bytes=MAX_JPEG_LIVE,
                                )

                        actual = await asyncio.to_thread(_capturar_live)
                    except Exception:
                        actual = None

                    if actual is not None:
                        ahora = time.monotonic()
                        cambio = diferencia(self._ultimo_fotograma_enviado, actual)
                        keepalive_vencido = (
                            self._ultimo_fotograma_enviado is not None
                            and (ahora - self._marca_ultimo_envio_vision) >= 45.0
                        )
                        if (
                            forzado
                            or self._ultimo_fotograma_enviado is None
                            or cambio >= UMBRAL_CAMBIO_FRAME
                            or keepalive_vencido
                        ):
                            try:
                                await self._cliente.enviar_fotograma(actual.jpeg)
                            except (ConnectionClosed, OSError, ErrorVoz):
                                pass
                            else:
                                self._ultimo_fotograma_enviado = actual
                                self._marca_ultimo_envio_vision = ahora
                                _herr_pantalla.ULTIMO_FOTOGRAMA = actual

                espera_forzado = asyncio.create_task(self._forzar_fotograma.wait())
                espera_fin = asyncio.create_task(self._salir.wait())
                _hechas, pendientes = await asyncio.wait(
                    {espera_forzado, espera_fin},
                    timeout=intervalo,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for p in pendientes:
                    p.cancel()
        except asyncio.CancelledError:
            return

    async def _procesar_parcial_seguimiento(self, texto_parcial: str) -> None:
        try:
            async with self._seguimiento_lock:
                if not self.seguimiento.activo or self.seguimiento.modo != "dictado_vivo":
                    return
                try:
                    await asyncio.to_thread(
                        self.seguimiento.procesar_parcial,
                        texto_parcial,
                        self.sincronizar_fn,
                    )
                except AccionAbortada:
                    self.seguimiento.detener()
                    self._gracia_voz_seguimiento = 0.0
                    self.ui.mostrar("aviso", texto="Detenido por emergencia (Esc x2).")
                    self.ui.ocultar(3)
                except Exception:
                    pass
        finally:
            self._parcial_en_vuelo = False

    async def _procesar_clausula_seguimiento(self, texto_clausula: str) -> None:
        nueva_peticion = ""
        async with self._seguimiento_lock:
            if not self.seguimiento.activo:
                return
            llm = getattr(self.agente, "llm", None)
            es_acciones = self.seguimiento.modo == "acciones_vivas"

            def _ejecutar_paso(inst: str) -> str:
                return self.agente.turno(inst)

            try:
                if es_acciones:
                    async with self._agente_lock:
                        res_seg = await asyncio.to_thread(
                            self.seguimiento.procesar_clausula_final,
                            texto_clausula,
                            llm,
                            self.sincronizar_fn,
                            _ejecutar_paso,
                        )
                else:
                    res_seg = await asyncio.to_thread(
                        self.seguimiento.procesar_clausula_final,
                        texto_clausula,
                        llm,
                        self.sincronizar_fn,
                        None,
                    )
            except AccionAbortada:
                self.seguimiento.detener()
                self._gracia_voz_seguimiento = 0.0
                self.ui.mostrar("aviso", texto="Detenido por emergencia (Esc x2).")
                self.ui.ocultar(3)
                return
            except Exception as exc:
                self.imprimir(f"{ROJO}  Error en seguimiento: {exc}{FIN}")
                return

            if res_seg.accion == "foco_pausado" or getattr(res_seg, "foco_pausado", False):
                destino = self.seguimiento.titulo_objetivo or "original"
                aviso = f"Dictado en pausa: vuelve a la ventana de texto ({destino}) o di terminar"
                self.imprimir(f"{AMARILLO}  {aviso}{FIN}")
                self.ui.mostrar("aviso", texto=aviso)
                self.ui.ocultar(4)
            elif res_seg.accion == "continuar":
                vista = res_seg.texto_pantalla[-180:] if res_seg.texto_pantalla else "Actualizado en vivo."
                self.ui.mostrar("respuesta", usuario=texto_clausula, texto=vista)
                if self.vision and self._forzar_fotograma is not None:
                    self._forzar_fotograma.set()
            elif res_seg.accion == "detener":
                self._gracia_voz_seguimiento = 0.0
                resumen_fin = res_seg.texto_pantalla or res_seg.respuesta_voz or "Listo."
                self.imprimir(f"\n{NEGRITA}{NOMBRE}{FIN} {GRIS}[seguimiento]{FIN} > Listo.")
                self._guardar("asistente", resumen_fin, via="voz")
                self.ui.mostrar("respuesta", usuario=texto_clausula, texto="Seguimiento finalizado")
                self.ui.ocultar(2.5)
            elif res_seg.accion == "cambiar_tarea" and res_seg.nueva_peticion:
                self._gracia_voz_seguimiento = 0.0
                if res_seg.texto_pantalla:
                    self._guardar("asistente", res_seg.texto_pantalla, via="voz")
                nueva_peticion = res_seg.nueva_peticion

        if nueva_peticion:
            await self._atender_por_agente(nueva_peticion, "voz")

    async def _bucle_live(self) -> None:
        assert self._salir is not None and self._reproductor is not None
        try:
            while not self._salir.is_set():
                cliente_actual = self._cliente
                if cliente_actual is None:
                    self._salir.set()
                    break
                rotado = False
                error_cuota_reciente = False
                async for ev in cliente_actual.eventos():
                    if self._salir.is_set():
                        break
                    if ev.tipo == "audio":
                        if self.seguimiento.activo and time.monotonic() > self._gracia_voz_seguimiento:
                            continue
                        self._reproductor.encolar(ev.audio)
                    elif ev.tipo == "interrumpido":
                        self._reproductor.vaciar()
                        if self.escuchando:
                            self.ui.mostrar("escuchando", pista="Modo Live activo · Alt+Espacio pausa")
                    elif ev.tipo == "transcripcion_usuario":
                        tid = ev.transcript_id
                        if tid:
                            self._tid_usuario_actual = tid
                        self._utterance_usuario_en_curso = not ev.final
                        self._ultimo_texto_usuario = ev.texto

                        ignorar_seguimiento = (
                            (bool(tid) and tid in self._ignorar_tids_seguimiento)
                            or (not tid and self._ignorar_proximo_final_sin_tid)
                        )
                        if self.seguimiento.activo and not ignorar_seguimiento:
                            self._gracia_voz_seguimiento = 0.0
                            self._reproductor.vaciar()

                        if ev.final:
                            self._conteo_herramientas_turno.clear()
                            self._total_herramientas_turno = 0
                            if tid:
                                self._ignorar_tids_seguimiento.discard(tid)
                            else:
                                self._ignorar_proximo_final_sin_tid = False
                            self._tid_usuario_actual = ""
                            self.imprimir(f"{VERDE}tú (live) > {FIN}{ev.texto}")
                            self._guardar("usuario", ev.texto, via="voz")
                            if self.seguimiento.activo and not ignorar_seguimiento:
                                self._gracia_voz_seguimiento = 0.0
                                self._reproductor.vaciar()
                                self._registrar_tarea(
                                    asyncio.create_task(self._procesar_clausula_seguimiento(ev.texto))
                                )
                            elif not self.seguimiento.activo:
                                FRENO.armar()
                                self.ui.mostrar("pensando", usuario=ev.texto)
                        else:
                            if self.seguimiento.activo and not ignorar_seguimiento:
                                self._gracia_voz_seguimiento = 0.0
                                self._reproductor.vaciar()
                                self.ui.mostrar(
                                    "escuchando",
                                    usuario=ev.texto,
                                    pista=f"En vivo ({self.seguimiento.modo}) · di cuando termines",
                                )
                                if (
                                    self.seguimiento.modo == "dictado_vivo"
                                    and not self._parcial_en_vuelo
                                    and not self._seguimiento_lock.locked()
                                ):
                                    self._parcial_en_vuelo = True
                                    self._registrar_tarea(
                                        asyncio.create_task(self._procesar_parcial_seguimiento(ev.texto))
                                    )
                            elif not self.seguimiento.activo:
                                self.ui.mostrar("escuchando", usuario=ev.texto)
                    elif ev.tipo == "transcripcion_modelo":
                        if self.seguimiento.activo and time.monotonic() > self._gracia_voz_seguimiento:
                            continue
                        if ev.final:
                            self.imprimir(f"\n{NEGRITA}{NOMBRE}{FIN} {GRIS}[live]{FIN} > {ev.texto}")
                            self._guardar("asistente", ev.texto, via="voz")
                        self.ui.mostrar("respuesta", usuario=self._ultimo_texto_usuario, texto=ev.texto)
                    elif ev.tipo == "turno_completo":
                        if self.seguimiento.activo and time.monotonic() > self._gracia_voz_seguimiento:
                            continue
                        self.chat.enviar(evento="estado", valor="escuchando" if self.escuchando else "libre")
                        if self.escuchando:
                            self.ui.mostrar("escuchando", pista="Modo Live activo · Alt+Espacio pausa")
                    elif ev.tipo == "herramienta":
                        self._registrar_tarea(
                            asyncio.create_task(self._ejecutar_herramienta(ev.call_id, ev.nombre, ev.args))
                        )
                    elif ev.tipo == "error":
                        texto_err = self._limpiar_claves(ev.texto)
                        if _es_error_cuota_o_clave(texto_err) and self._indice_clave + 1 < len(self.claves):
                            error_cuota_reciente = True
                            if await self._rotar_clave_live():
                                rotado = True
                                break
                        self.imprimir(f"{ROJO}  Error Live: {texto_err}{FIN}")
                        self.ui.mostrar("aviso", texto=texto_err)
                        self._guardar("aviso", texto_err, via="voz")
                    elif ev.tipo == "cerrado":
                        if error_cuota_reciente and self._indice_clave + 1 < len(self.claves):
                            if await self._rotar_clave_live():
                                rotado = True
                                break
                        self._salir.set()
                        break

                if rotado:
                    continue
                if not self._salir.is_set():
                    self._salir.set()
                    break
        except asyncio.CancelledError:
            return

    async def ejecutar_async(self) -> int:
        """Arranca la sesión Live y coordina audio, visión, eventos de UI y servidor."""
        if not self.api_key:
            aviso = "Falta GEMINI_API_KEY para iniciar el modo Live."
            self.imprimir(f"{ROJO}{aviso}{FIN}")
            self.ui.mostrar("aviso", texto=aviso)
            return 1

        self._loop = asyncio.get_running_loop()
        self._salir = asyncio.Event()
        self._forzar_fotograma = asyncio.Event()
        self._agente_lock = asyncio.Lock()
        self._herramienta_lock = asyncio.Lock()
        self._seguimiento_lock = asyncio.Lock()
        self._gracia_voz_seguimiento = 0.0
        self._tid_usuario_actual = ""
        self._utterance_usuario_en_curso = False
        self._ignorar_tids_seguimiento.clear()
        self._ignorar_proximo_final_sin_tid = False
        self._parcial_en_vuelo = False
        self._conteo_herramientas_turno.clear()
        self._total_herramientas_turno = 0
        self._ultimo_fotograma_enviado = None
        self._marca_ultima_herramienta = 0.0
        self._marca_ultimo_envio_vision = 0.0
        self._tareas_aux.clear()
        FRENO.armar()

        ctx_agente = getattr(self.agente, "ctx", None)
        confirmar_anterior = getattr(ctx_agente, "confirmar", None) if ctx_agente is not None else None
        if ctx_agente is not None:
            ctx_agente.confirmar = self._confirmar_desde_hilo

        cola_audio: asyncio.Queue[bytes] = asyncio.Queue(maxsize=32)
        self._reproductor = (
            self._reproductor_factory()
            if self._reproductor_factory is not None
            else ReproductorPCM24k(imprimir=self.imprimir)
        )
        self._capturador = (
            self._capturador_factory(self._loop, cola_audio)
            if self._capturador_factory is not None
            else CapturadorPCM16k(self._loop, cola_audio)
        )

        tareas: list[asyncio.Task] = []
        bucle_ui_iniciado = False
        try:
            esquemas_herr = esquemas()
            while True:
                self._cliente = self._crear_cliente(self.api_key)
                prompt_live = self._construir_prompt_live()
                try:
                    await self._cliente.conectar(prompt_live, esquemas_herr)
                    break
                except ErrorVoz as exc:
                    try:
                        await self._cliente.cerrar()
                    except Exception:
                        pass
                    if self._indice_clave + 1 < len(self.claves):
                        clave_fallida = self._indice_clave + 1
                        self._indice_clave += 1
                        self.imprimir(
                            f"{GRIS}  (clave Gemini #{clave_fallida} agotada/rechazada; "
                            f"probando clave #{self._indice_clave + 1}…){FIN}"
                        )
                        registrar(
                            "live_rotacion_clave",
                            fase="inicio",
                            desde=clave_fallida,
                            hacia=self._indice_clave + 1,
                            motivo=self._limpiar_claves(str(exc))[:160],
                        )
                        continue
                    raise

            try:
                self._capturador.iniciar()
            except ErrorSinMicrofono as exc:
                self.imprimir(f"{GRIS}  ({exc}){FIN}")
                self.ui.mostrar("aviso", texto="Sin micrófono: puedes escribirme por el chat.")
                self.chat.abrir()

            self.escuchando = True
            self.ui.mostrar("escuchando", pista="Modo Live activo · Alt+Espacio pausa")
            self.chat.enviar(evento="estado", valor="escuchando")
            self.imprimir(
                f"{GRIS}Modo Live activo ({self.modelo}) · Alt+Espacio pausa · "
                f"Alt+Shift+Espacio chat · Esc x2 parada de emergencia{FIN}"
            )

            tareas.append(asyncio.create_task(self._bucle_eventos_ui()))
            bucle_ui_iniciado = True
            tareas.append(asyncio.create_task(self._bucle_audio_entrada(cola_audio)))
            if self.vision:
                tareas.append(asyncio.create_task(self._bucle_vision()))
            tareas.append(asyncio.create_task(self._bucle_live()))

            await self._salir.wait()
            return 0
        except ErrorVoz as exc:
            detalle_err = self._limpiar_claves(str(exc))
            self.imprimir(f"{ROJO}No se pudo mantener el modo Live: {detalle_err}{FIN}")
            self.ui.mostrar("aviso", texto=detalle_err)
            return 1
        finally:
            if ctx_agente is not None:
                ctx_agente.confirmar = confirmar_anterior
            if self._salir is not None:
                self._salir.set()
            if self._permiso_futuro is not None and not self._permiso_futuro.done():
                self._permiso_futuro.set_result(False)
            if bucle_ui_iniciado:
                self.eventos.poner("_fin_live")

            todas = tareas + list(self._tareas_aux)
            for t in todas:
                if not t.done():
                    t.cancel()
            if todas:
                await asyncio.gather(*todas, return_exceptions=True)

            if self._capturador is not None:
                self._capturador.cerrar()
            if self._reproductor is not None:
                self._reproductor.cerrar()
            if self._cliente is not None:
                await self._cliente.cerrar()
            if self.cerrar_ui:
                self.ui.cerrar()
                self.chat.cerrar()

    def ejecutar(self) -> int:
        """Punto de entrada síncrono del modo Live."""
        try:
            return asyncio.run(self.ejecutar_async())
        except KeyboardInterrupt:
            self.imprimir("")
            return 0
