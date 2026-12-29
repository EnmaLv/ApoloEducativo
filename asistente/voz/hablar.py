"""Hablar: convertir texto en voz y reproducirlo.

Motor principal: edge-tts (las voces neuronales del navegador Edge; gratis,
sin clave, necesita internet). El audio se va reproduciendo mientras llega,
así empieza a sonar en menos de un segundo.
Motor de respaldo sin internet: Piper (opcional).
"""
import asyncio
import shutil
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path

from ..config import ES_WINDOWS, NOMBRE, VOZ_NOMBRE, VOZ_PIPER_MODELO, VOZ_TTS, VOZ_VELOCIDAD
from ..registro import registrar
from . import ErrorVoz
from .texto import para_hablar

# Reproductores que aceptan audio por la entrada estándar (para ir sonando mientras llega).
EN_FLUJO = [
    ["mpv", "--no-video", "--no-terminal", "--really-quiet", "-"],
    ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", "-i", "pipe:0"],
]
# Reproductores de un archivo ya guardado.
DE_ARCHIVO = [["mpv", "--no-video", "--no-terminal", "--really-quiet"], ["pw-play"], ["paplay"],
              ["aplay", "-q"], ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet"]]


def _disponible(opciones: list[list[str]]) -> list[str] | None:
    return next((o for o in opciones if shutil.which(o[0])), None)


def notificar(titulo: str, cuerpo: str = "", milisegundos: int = 2500) -> None:
    """Aviso de escritorio (útil cuando la terminal del asistente no está a la vista)."""
    if shutil.which("notify-send"):
        subprocess.Popen(["notify-send", "-a", NOMBRE, "-t", str(milisegundos), titulo, cuerpo[:300]],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class Voz:
    def __init__(self, motor: str = VOZ_TTS):
        self.motor = motor
        self.proceso: subprocess.Popen | None = None
        self._piper = None
        self._avisado = False

    def callar(self) -> None:
        if self.proceso and self.proceso.poll() is None:
            self.proceso.kill()

    def _esperar(self, parar) -> bool:
        """Espera a que termine de sonar. Devuelve False si se interrumpió."""
        while self.proceso.poll() is None:
            if parar():
                self.callar()
                return False
            time.sleep(0.05)
        return True

    def decir(self, texto: str, parar=lambda: False, estricto: bool = False) -> bool:
        """Lee el texto en voz alta. Nunca lanza errores: si la voz falla, avisa
        una vez y el asistente sigue por texto. Devuelve False si se interrumpió.
        Con estricto=True (lo usa --probar-voz) el error sí se lanza."""
        limpio = para_hablar(texto)
        if not limpio or self.motor == "ninguno":
            return True
        try:
            if self.motor == "piper":
                return self._decir_piper(limpio, parar)
            try:
                return self._decir_edge(limpio, parar)
            except ErrorVoz:
                if VOZ_PIPER_MODELO:
                    return self._decir_piper(limpio, parar)
                raise
        except ErrorVoz as e:
            registrar("fallo_tts", detalle=str(e))
            if estricto:
                raise
            if not self._avisado:
                print(f"\033[90m(voz no disponible: {e})\033[0m")
                self._avisado = True
            return True

    def _decir_edge_win(self, texto: str, parar) -> bool:
        """Reproducción nativa en Windows: decodifica MP3 en memoria con miniaudio
        y lo reproduce por el dispositivo de salida predeterminado vía sounddevice."""
        import edge_tts

        trozos: list[bytes] = []

        async def descargar():
            com = edge_tts.Communicate(texto, VOZ_NOMBRE, rate=VOZ_VELOCIDAD)
            async for parte in com.stream():
                if parte["type"] == "audio":
                    trozos.append(parte["data"])

        try:
            asyncio.run(descargar())
        except Exception as e:
            raise ErrorVoz(f"edge-tts falló ({type(e).__name__}: {str(e)[:120]}).") from e
        datos = b"".join(trozos)
        if not datos:
            raise ErrorVoz("edge-tts no generó audio.")

        try:
            import miniaudio
            import numpy as np
            import sounddevice as sd

            dec = miniaudio.decode(datos, output_format=miniaudio.SampleFormat.SIGNED16)
            muestras = np.frombuffer(dec.samples, dtype=np.int16)
            if dec.nchannels > 1:
                muestras = muestras.reshape(-1, dec.nchannels)
            duracion = len(muestras) / float(dec.sample_rate)
            sd.play(muestras, samplerate=dec.sample_rate, blocking=False)
            inicio = time.monotonic()
            while time.monotonic() - inicio < duracion:
                if parar():
                    sd.stop()
                    return False
                time.sleep(0.05)
            sd.wait()
            return True
        except ImportError:
            # Respaldo con MCI (winmm.dll) si faltara miniaudio
            import ctypes
            archivo = Path(tempfile.gettempdir()) / f"apolo-voz-{int(time.time() * 1000)}.mp3"
            archivo.write_bytes(datos)
            mci = ctypes.windll.winmm.mciSendStringW
            alias = f"apolo_{int(time.time() * 1000) % 100000}"
            buf = ctypes.create_unicode_buffer(128)
            try:
                if mci(f'open "{archivo}" type mpegvideo alias {alias}', None, 0, None) != 0:
                    raise ErrorVoz("Windows MCI no pudo abrir el audio MP3.")
                mci(f"play {alias}", None, 0, None)
                while True:
                    if parar():
                        mci(f"stop {alias}", None, 0, None)
                        return False
                    mci(f"status {alias} mode", buf, 128, None)
                    if buf.value.lower() != "playing":
                        return True
                    time.sleep(0.05)
            finally:
                mci(f"close {alias}", None, 0, None)
                archivo.unlink(missing_ok=True)

    def _decir_edge(self, texto: str, parar) -> bool:
        try:
            import edge_tts
        except ImportError as e:
            raise ErrorVoz("falta edge-tts: pip install -r requirements.txt") from e
        reproductor = _disponible(EN_FLUJO)
        if not reproductor:
            if ES_WINDOWS:
                return self._decir_edge_win(texto, parar)
            raise ErrorVoz("no hay reproductor de audio: sudo pacman -S mpv")
        self.proceso = subprocess.Popen(reproductor, stdin=subprocess.PIPE,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        proceso, errores, recibido = self.proceso, [], [0]

        async def flujo():
            comunicacion = edge_tts.Communicate(texto, VOZ_NOMBRE, rate=VOZ_VELOCIDAD)
            async for parte in comunicacion.stream():
                if parte["type"] == "audio":
                    proceso.stdin.write(parte["data"])
                    proceso.stdin.flush()
                    recibido[0] += len(parte["data"])

        def alimentar():
            try:
                asyncio.run(flujo())
            except BrokenPipeError:
                pass                       # se interrumpió: el reproductor ya se cerró
            except Exception as e:         # sin internet, voz inexistente, servicio caído...
                if "closed file" not in str(e):
                    errores.append(e)
            finally:
                try:
                    proceso.stdin.close()
                except OSError:
                    pass

        hilo = threading.Thread(target=alimentar, daemon=True)
        hilo.start()
        completo = self._esperar(parar)
        hilo.join(timeout=2)
        if completo and not recibido[0]:
            detalle = f"{type(errores[0]).__name__}: {str(errores[0])[:120]}" if errores else "no llegó audio"
            raise ErrorVoz(f"edge-tts falló ({detalle}). Revisa el internet y que VOZ_NOMBRE={VOZ_NOMBRE!r} "
                           f"y VOZ_VELOCIDAD={VOZ_VELOCIDAD!r} sean válidos (edge-tts --list-voices).")
        if completo and proceso.returncode not in (0, None):
            raise ErrorVoz(f"el reproductor {reproductor[0]} terminó con error {proceso.returncode}; "
                           f"prueba en la terminal: mpv /usr/share/sounds/freedesktop/stereo/bell.oga")
        return completo

    def _decir_piper(self, texto: str, parar) -> bool:
        modelo = Path(VOZ_PIPER_MODELO).expanduser()
        if not VOZ_PIPER_MODELO or not modelo.is_file():
            raise ErrorVoz("define VOZ_PIPER_MODELO con la ruta a una voz .onnx de Piper")
        reproductor = _disponible(DE_ARCHIVO)
        if not reproductor:
            raise ErrorVoz("no hay reproductor de audio: sudo pacman -S mpv")
        try:
            from piper import PiperVoice
        except ImportError as e:
            raise ErrorVoz("falta Piper: pip install piper-tts") from e
        try:
            if self._piper is None:
                self._piper = PiperVoice.load(str(modelo))
            archivo = Path(tempfile.gettempdir()) / "apolo-voz.wav"
            with wave.open(str(archivo), "wb") as w:
                self._piper.synthesize_wav(texto, w)
        except Exception as e:
            raise ErrorVoz(f"Piper falló: {e}") from e
        self.proceso = subprocess.Popen([*reproductor, str(archivo)],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return self._esperar(parar)