"""Escuchar: grabar del micrófono hasta que la persona termina de hablar y
convertir ese audio en texto.

La grabación se corta sola: `Detector` mide el volumen de cada trocito de
audio (30 ms) y decide cuándo empezó la voz y cuándo hubo suficiente silencio.
La transcripción prueba varios motores en orden: Whisper en Groq, Gemini
(con la clave que ya se usa para el chat) y, si está instalado, faster-whisper
en la propia máquina. El primero se elige con VOZ_STT en .env.
"""
import base64
import io
import os
import queue
import time
import wave
from collections import deque
from contextlib import contextmanager

import numpy as np

from ..config import (TIEMPO_LLM, VOZ_DISPOSITIVO, VOZ_ESPERA, VOZ_MAXIMO, VOZ_SILENCIO,
                      VOZ_STT, VOZ_STT_LOCAL, VOZ_STT_MODELO, VOZ_TONOS, VOZ_UMBRAL, VOZ_VOCABULARIO,
                      obtener_claves)
from ..registro import registrar
from . import ErrorSinMicrofono, ErrorVoz

FRECUENCIA = 16000                 # Hz; lo que usa Whisper
MUESTRAS_BLOQUE = 480              # 30 ms
BLOQUE = MUESTRAS_BLOQUE / FRECUENCIA


def volumen(bloque: np.ndarray) -> float:
    """Volumen medio (RMS) de un bloque de audio de 16 bits."""
    return float(np.sqrt(np.mean(bloque.astype(np.float64) ** 2))) if len(bloque) else 0.0


class Detector:
    """Recibe bloques de audio y responde: "sigue", "fin" o "nada" (nadie habló).

    `piso` es el volumen del ambiente medido antes (lo recuerda el micrófono
    entre una grabación y otra). El listón para considerar algo "voz" es el
    mayor entre el umbral fijo y 2,5 veces ese piso: en un aula ruidosa sube solo.
    """

    def __init__(self, umbral=VOZ_UMBRAL, silencio=VOZ_SILENCIO, espera=VOZ_ESPERA, maximo=VOZ_MAXIMO,
                 piso: float | None = None):
        self.umbral, self.silencio, self.espera, self.maximo = umbral, silencio, espera, maximo
        self.piso = piso
        self.previo = deque(maxlen=10)      # 0,3 s antes de la voz, para no cortar la primera sílaba
        self.niveles: list[float] = []      # volumen de cada bloque
        self.bloques: list[np.ndarray] = []
        self.hablando = False
        self.seguidos = 0                   # bloques con voz consecutivos
        self.callado = 0.0                  # segundos de silencio desde la última voz
        self.transcurrido = 0.0

    def ambiente(self) -> float | None:
        """Volumen de los momentos más callados de lo que se ha oído."""
        return float(np.percentile(self.niveles, 10)) if len(self.niveles) >= 5 else self.piso

    def alimentar(self, bloque: np.ndarray) -> str:
        self.transcurrido += len(bloque) / FRECUENCIA
        nivel = volumen(bloque)
        self.niveles.append(nivel)
        if not self.hablando:
            # Sin una medida del ambiente no se decide nada: se esperan 5 bloques (150 ms).
            piso = self.piso if len(self.niveles) < 5 else self.ambiente()
            con_voz = piso is not None and nivel > max(self.umbral, piso * 2.5)
            self.previo.append(bloque)
            self.seguidos = self.seguidos + 1 if con_voz else 0
            if self.seguidos >= 3:          # 90 ms seguidos: es voz, no un golpe
                self.hablando = True
                self.piso = piso            # el listón queda fijo mientras habla
                self.bloques = list(self.previo)
                self.transcurrido = 0.0
            elif self.transcurrido >= self.espera:
                return "nada"
            return "sigue"
        self.bloques.append(bloque)
        con_voz = nivel > max(self.umbral, self.piso * 2.5)
        self.callado = 0.0 if con_voz else self.callado + len(bloque) / FRECUENCIA
        if self.callado >= self.silencio or self.transcurrido >= self.maximo:
            return "fin"
        return "sigue"

    def audio(self) -> np.ndarray | None:
        return np.concatenate(self.bloques) if self.hablando and self.bloques else None


def a_wav(audio: np.ndarray) -> bytes:
    memoria = io.BytesIO()
    with wave.open(memoria, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(FRECUENCIA)
        w.writeframes(audio.astype(np.int16).tobytes())
    return memoria.getvalue()


class Microfono:
    def __init__(self):
        try:
            import sounddevice
        except OSError as e:
            raise ErrorVoz("Falta la librería de audio del sistema: sudo pacman -S portaudio") from e
        except ImportError as e:
            raise ErrorVoz("Falta instalar las dependencias de voz: pip install -r requirements.txt") from e
        self.sd = sounddevice
        self.dispositivo = int(VOZ_DISPOSITIVO) if (VOZ_DISPOSITIVO or "").isdigit() else VOZ_DISPOSITIVO
        self.piso: float | None = None      # ruido del ambiente; se actualiza en cada grabación

    @contextmanager
    def _flujo(self, cola):
        """Abre el micrófono y va dejando los bloques de audio en `cola`."""
        def recibir(datos, cuadros, tiempo, estado):
            cola.put(datos[:, 0].copy())
        try:
            flujo = self.sd.InputStream(samplerate=FRECUENCIA, channels=1, dtype="int16",
                                        blocksize=MUESTRAS_BLOQUE, device=self.dispositivo, callback=recibir)
            flujo.__enter__()
        except Exception as e:              # no hay micrófono, está ocupado o el audio no arrancó
            raise ErrorSinMicrofono(f"no pude abrir el micrófono: {e}") from e
        try:
            yield flujo
        finally:
            flujo.__exit__(None, None, None)

    def descripcion(self) -> str:
        try:
            info = self.sd.query_devices(self.dispositivo, "input")
            return f"{info['name']} ({int(info['default_samplerate'])} Hz)"
        except Exception as e:
            return f"desconocido ({e})"

    def grabar(
        self,
        parar=lambda: False,
        silencio: float | None = None,
        espera: float | None = None,
    ) -> np.ndarray | None:
        """Graba hasta que la persona termina de hablar. `parar()` permite
        cortar antes (por ejemplo, al volver a pulsar el atajo)."""
        cola = queue.Queue()
        detector = Detector(
            silencio=VOZ_SILENCIO if silencio is None else silencio,
            espera=VOZ_ESPERA if espera is None else espera,
            piso=self.piso,
        )
        with self._flujo(cola):
            while True:
                try:
                    estado = detector.alimentar(cola.get(timeout=3))
                except queue.Empty:
                    raise ErrorVoz("El micrófono no entrega audio. Revisa que no esté silenciado.") from None
                if estado != "sigue" or parar():
                    break
        self.piso = detector.ambiente() or self.piso
        return detector.audio()

    def medir_ruido(self, segundos: float = 2.0) -> float:
        cola, niveles = queue.Queue(), []
        with self._flujo(cola):
            for _ in range(int(segundos / BLOQUE)):
                niveles.append(volumen(cola.get(timeout=3)))
        if niveles:
            self.piso = float(np.percentile(niveles, 10))
        return float(np.percentile(niveles, 80)) if niveles else 0.0

    def tono(self, tipo: str) -> None:
        """Pitido corto: agudo = te escucho, grave = ya terminé de escuchar."""
        if not VOZ_TONOS:
            return
        try:
            hz = {"inicio": 880, "fin": 520}.get(tipo, 660)
            t = np.arange(int(44100 * 0.11)) / 44100
            onda = 0.18 * np.sin(2 * np.pi * hz * t) * np.minimum(1, (t[::-1]) * 60)
            self.sd.play(onda.astype(np.float32), 44100)
            self.sd.wait()
        except Exception:
            pass  # un pitido que falla no debe impedir escuchar


class ErrorPermanente(ErrorVoz):
    """Fallo que no se arregla reintentando (sin clave, acceso denegado, no instalado):
    ese motor se descarta hasta reiniciar el asistente."""


GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
# Modelo de Gemini para transcribir. Es distinto del modelo del chat a propósito:
# cada modelo tiene su propia cuota gratuita, así hablar no le quita peticiones al chat.
VOZ_STT_GEMINI = os.getenv("VOZ_STT_GEMINI", "gemini-3.1-flash-lite")
PEDIDO_GEMINI = (
    "Transcribe literalmente lo que dice la persona en este audio. Está en español. "
    "Devuelve solo la transcripción, sin comillas ni comentarios, y no respondas a lo que dice. "
    "Si no se entiende ninguna palabra, devuelve exactamente [nada]. "
    "Palabras que pueden aparecer: ")

_modelo_local = None
_claves_stt_reposo: dict[str, float] = {}
_MARCADORES_CUOTA_STT = ("quota", "rate_limit", "rate limit", "resource_exhausted", "too many requests")


def _ocultar_claves_stt(texto: str, claves: list[str] | None) -> str:
    if not texto or not claves:
        return texto
    resultado = texto
    for clave in sorted(claves, key=len, reverse=True):
        if clave and clave in resultado:
            resultado = resultado.replace(clave, "[clave-oculta]")
    return resultado


def _candidatas_stt(motor: str, claves: list[str]) -> list[str]:
    ahora = time.time()
    activas = [c for c in claves if _claves_stt_reposo.get(f"{motor}:{c}", 0.0) < ahora]
    return activas or list(claves)


def _es_cuota_stt(e: Exception) -> bool:
    codigo = getattr(e, "status_code", None)
    if codigo == 429:
        return True
    texto = str(e).lower()
    return any(m in texto for m in _MARCADORES_CUOTA_STT)


def _error_api(nombre: str, e: Exception, claves: list[str] | None = None) -> ErrorVoz:
    codigo = getattr(e, "status_code", None)
    detalle = _ocultar_claves_stt(str(e), claves)[:140]
    mensaje = _ocultar_claves_stt(f"{nombre} no pudo transcribir ({codigo or type(e).__name__}): {detalle}", claves)
    return ErrorPermanente(mensaje) if codigo in (401, 403, 404) else ErrorVoz(mensaje)


def _transcribir_local(audio: np.ndarray) -> str:
    global _modelo_local
    try:
        from faster_whisper import WhisperModel
    except ImportError as e:
        raise ErrorPermanente("reconocimiento local no instalado (pip install faster-whisper)") from e
    try:
        if _modelo_local is None:
            _modelo_local = WhisperModel(VOZ_STT_LOCAL, device="cpu", compute_type="int8")
        segmentos, _ = _modelo_local.transcribe(audio.astype(np.float32) / 32768.0, language="es",
                                                beam_size=1, initial_prompt=VOZ_VOCABULARIO)
        return " ".join(s.text.strip() for s in segmentos).strip()
    except Exception as e:
        raise ErrorVoz(f"el reconocimiento local falló: {e}") from e


def _transcribir_groq(audio: np.ndarray) -> str:
    claves = obtener_claves("GROQ_API_KEY")
    if not claves:
        raise ErrorPermanente("falta GROQ_API_KEY en .env")
    from openai import APIError, OpenAI

    wav_bytes = a_wav(audio)
    fallos_perm: list[ErrorPermanente] = []
    fallos_trans: list[ErrorVoz] = []
    for clave in _candidatas_stt("groq", claves):
        cliente = OpenAI(api_key=clave, base_url="https://api.groq.com/openai/v1",
                         timeout=TIEMPO_LLM, max_retries=1)
        try:
            r = cliente.audio.transcriptions.create(
                model=VOZ_STT_MODELO, file=("voz.wav", wav_bytes, "audio/wav"),
                language="es", temperature=0, prompt=VOZ_VOCABULARIO)
        except APIError as e:
            err = _error_api("Groq", e, claves)
            codigo = getattr(e, "status_code", None)
            if codigo in (401, 403, 404):
                _claves_stt_reposo[f"groq:{clave}"] = time.time() + 3600
                fallos_perm.append(err if isinstance(err, ErrorPermanente) else ErrorPermanente(str(err)))
            else:
                if _es_cuota_stt(e):
                    _claves_stt_reposo[f"groq:{clave}"] = time.time() + 600
                fallos_trans.append(err)
            continue
        _claves_stt_reposo.pop(f"groq:{clave}", None)
        return (getattr(r, "text", "") or "").strip()

    if fallos_perm and not fallos_trans:
        if len(fallos_perm) == 1:
            raise fallos_perm[0]
        raise ErrorPermanente("; ".join(str(f) for f in fallos_perm))
    todos = fallos_trans + fallos_perm
    if len(todos) == 1:
        raise todos[0]
    raise ErrorVoz("; ".join(str(f) for f in todos))


def _transcribir_gemini(audio: np.ndarray) -> str:
    """Gemini escucha el audio y devuelve el texto. Usa las claves configuradas con rotación."""
    claves = obtener_claves("GEMINI_API_KEY")
    if not claves:
        raise ErrorPermanente("falta GEMINI_API_KEY en .env")
    from openai import APIError, OpenAI

    audio_b64 = base64.b64encode(a_wav(audio)).decode()
    fallos_perm: list[ErrorPermanente] = []
    fallos_trans: list[ErrorVoz] = []
    for clave in _candidatas_stt("gemini", claves):
        cliente = OpenAI(api_key=clave, base_url=GEMINI_URL, timeout=TIEMPO_LLM, max_retries=1)
        try:
            r = cliente.chat.completions.create(
                model=VOZ_STT_GEMINI, temperature=0,
                messages=[{"role": "user", "content": [
                    {"type": "text", "text": PEDIDO_GEMINI + VOZ_VOCABULARIO},
                    {"type": "input_audio", "input_audio": {
                        "data": audio_b64, "format": "wav"}},
                ]}])
        except APIError as e:
            err = _error_api("Gemini", e, claves)
            codigo = getattr(e, "status_code", None)
            if codigo in (401, 403, 404):
                _claves_stt_reposo[f"gemini:{clave}"] = time.time() + 3600
                fallos_perm.append(err if isinstance(err, ErrorPermanente) else ErrorPermanente(str(err)))
            else:
                if _es_cuota_stt(e):
                    _claves_stt_reposo[f"gemini:{clave}"] = time.time() + 600
                fallos_trans.append(err)
            continue
        _claves_stt_reposo.pop(f"gemini:{clave}", None)
        texto = ((r.choices[0].message.content if r.choices else "") or "").strip().strip('"«»“”')
        return "" if "[nada]" in texto.lower() else texto

    if fallos_perm and not fallos_trans:
        if len(fallos_perm) == 1:
            raise fallos_perm[0]
        raise ErrorPermanente("; ".join(str(f) for f in fallos_perm))
    todos = fallos_trans + fallos_perm
    if len(todos) == 1:
        raise todos[0]
    raise ErrorVoz("; ".join(str(f) for f in todos))


MOTORES = {"groq": _transcribir_groq, "gemini": _transcribir_gemini, "local": _transcribir_local}
ORDEN = {"groq": ["groq", "gemini", "local"], "gemini": ["gemini", "groq", "local"],
         "local": ["local", "gemini", "groq"]}
descartados: set[str] = set()      # motores que fallaron de forma permanente en esta sesión
ultimo_motor: str | None = None


def transcribir(audio: np.ndarray) -> str:
    """Audio -> texto. Empieza por el motor de VOZ_STT y, si falla, prueba los demás."""
    global ultimo_motor
    fallos = []
    for nombre in ORDEN.get(VOZ_STT, ORDEN["groq"]):
        if nombre in descartados:
            continue
        try:
            texto = MOTORES[nombre](audio)
        except ErrorVoz as e:
            fallos.append(str(e))
            registrar("fallo_stt", motor=nombre, detalle=str(e))
            if isinstance(e, ErrorPermanente):
                descartados.add(nombre)
                if nombre == VOZ_STT:   # el preferido no sirve aquí: se avisa una vez
                    print(f"\033[90m  (reconocimiento con {nombre} no disponible: {e}; pruebo otro)\033[0m")
            continue
        if ultimo_motor != nombre:
            print(f"\033[90m  (reconocimiento de voz: {nombre})\033[0m")
        ultimo_motor = nombre
        registrar("voz_entrada", texto=texto, motor=nombre, segundos=round(len(audio) / FRECUENCIA, 1))
        return texto
    raise ErrorVoz("Ningún motor de reconocimiento funcionó:\n   - " + "\n   - ".join(fallos or ["todos descartados"]))
