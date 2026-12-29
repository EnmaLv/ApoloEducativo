"""Hablar: convertir texto en voz y reproducirlo.

Motor principal: edge-tts (las voces neuronales del navegador Edge; gratis,
sin clave, necesita internet). El audio se va reproduciendo mientras llega,
así empieza a sonar en menos de un segundo.
Motor de respaldo sin internet: Piper (opcional).
"""
import asyncio
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import Callable

from ..config import ES_WINDOWS, NOMBRE, VOZ_NOMBRE, VOZ_PIPER_MODELO, VOZ_TTS, VOZ_VELOCIDAD
from ..registro import registrar
from . import ErrorVoz
from .texto import MARCA_PANTALLA, para_hablar

# Reproductores que aceptan audio por la entrada estándar (para ir sonando mientras llega).
EN_FLUJO = [
    ["mpv", "--no-video", "--no-terminal", "--really-quiet", "-"],
    ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", "-i", "pipe:0"],
]
# Reproductores de un archivo ya guardado.
DE_ARCHIVO = [["mpv", "--no-video", "--no-terminal", "--really-quiet"], ["pw-play"], ["paplay"],
              ["aplay", "-q"], ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet"]]

# Reglas de corte de frases para streaming TTS de baja latencia.
_FIN_FRASE = re.compile(r"[.!?;:\n]\s+")
_FIN_COMA = re.compile(r",\s+")
_MIN_FRASE = 10
_MIN_COMA = 55
_PASO_ESPERA = 0.04  # 40 ms para interrumpir rápido al hablar o callar
_FIN_COLA = object()


def _disponible(opciones: list[list[str]]) -> list[str] | None:
    return next((o for o in opciones if shutil.which(o[0])), None)


def _largo_prefijo_pantalla(texto: str) -> int:
    """Devuelve cuántos caracteres finales podrían ser el inicio de `[pantalla]`."""
    max_len = min(len(texto), len(MARCA_PANTALLA) - 1)
    for k in range(max_len, 0, -1):
        if texto.endswith(MARCA_PANTALLA[:k]):
            return k
    return 0


def _vaciar_cola(q: queue.Queue) -> None:
    """Vacía una cola sin bloquear."""
    while True:
        try:
            q.get_nowait()
        except queue.Empty:
            return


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
        self._reproduciendo_sd = False
        self._callar_evt = threading.Event()

    def callar(self) -> None:
        self._callar_evt.set()
        if self.proceso and self.proceso.poll() is None:
            self.proceso.kill()
        if self._reproduciendo_sd:
            try:
                import sounddevice as sd
                sd.stop()
            except Exception:
                pass

    def crear_cola(self, parar: Callable[[], bool] = lambda: False) -> "ColaHabla":
        """Crea un reproductor en streaming frase por frase asociado a esta voz."""
        return ColaHabla(self, parar=parar)

    def _avisar_fallo(self, e: Exception) -> None:
        registrar("fallo_tts", detalle=str(e))
        if not self._avisado:
            print(f"\033[90m(voz no disponible: {e})\033[0m")
            self._avisado = True

    def _esperar(self, parar) -> bool:
        """Espera a que termine de sonar. Devuelve False si se interrumpió."""
        while self.proceso.poll() is None:
            if parar() or self._callar_evt.is_set():
                self.callar()
                return False
            time.sleep(_PASO_ESPERA)
        return True

    def decir(self, texto: str, parar=lambda: False, estricto: bool = False) -> bool:
        """Lee el texto en voz alta. Nunca lanza errores: si la voz falla, avisa
        una vez y el asistente sigue por texto. Devuelve False si se interrumpió.
        Con estricto=True (lo usa --probar-voz) el error sí se lanza."""
        limpio = para_hablar(texto)
        if not limpio or self.motor == "ninguno":
            return True
        self._callar_evt.clear()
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
            if estricto:
                registrar("fallo_tts", detalle=str(e))
                raise
            self._avisar_fallo(e)
            return True

    def _sintetizar_edge(self, texto: str) -> bytes:
        """Descarga el audio MP3 de una frase desde edge-tts."""
        try:
            import edge_tts
        except ImportError as e:
            raise ErrorVoz("falta edge-tts: pip install -r requirements.txt") from e

        trozos: list[bytes] = []

        async def descargar():
            com = edge_tts.Communicate(texto, VOZ_NOMBRE, rate=VOZ_VELOCIDAD)
            async for parte in com.stream():
                if self._callar_evt.is_set():
                    break
                if parte["type"] == "audio":
                    trozos.append(parte["data"])

        try:
            asyncio.run(descargar())
        except Exception as e:
            raise ErrorVoz(f"edge-tts falló ({type(e).__name__}: {str(e)[:120]}).") from e
        datos = b"".join(trozos)
        if not datos and not self._callar_evt.is_set():
            raise ErrorVoz("edge-tts no generó audio.")
        return datos

    def _decodificar_win(self, datos: bytes):
        """Decodifica MP3 en memoria a `(muestras_int16, sample_rate)` o `None` si falta miniaudio."""
        try:
            import miniaudio
            import numpy as np
        except ImportError:
            return None
        dec = miniaudio.decode(datos, output_format=miniaudio.SampleFormat.SIGNED16)
        muestras = np.frombuffer(dec.samples, dtype=np.int16)
        if dec.nchannels > 1:
            muestras = muestras.reshape(-1, dec.nchannels)
        return muestras, dec.sample_rate

    def _reproducir_win(self, datos: bytes, parar, decodificado=None) -> bool:
        """Reproduce audio en Windows vía sounddevice (o MCI si falta miniaudio)."""
        if not datos:
            return not (parar() or self._callar_evt.is_set())
        if parar() or self._callar_evt.is_set():
            return False

        if decodificado is None:
            decodificado = self._decodificar_win(datos)

        if decodificado is not None:
            import sounddevice as sd

            muestras, sample_rate = decodificado
            duracion = len(muestras) / float(sample_rate)
            self._reproduciendo_sd = True
            try:
                sd.play(muestras, samplerate=sample_rate, blocking=False)
                inicio = time.monotonic()
                while time.monotonic() - inicio < duracion:
                    if parar() or self._callar_evt.is_set():
                        sd.stop()
                        return False
                    time.sleep(_PASO_ESPERA)
                if parar() or self._callar_evt.is_set():
                    sd.stop()
                    return False
                sd.wait()
                return True
            finally:
                self._reproduciendo_sd = False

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
                if parar() or self._callar_evt.is_set():
                    mci(f"stop {alias}", None, 0, None)
                    return False
                mci(f"status {alias} mode", buf, 128, None)
                if buf.value.lower() != "playing":
                    return True
                time.sleep(_PASO_ESPERA)
        finally:
            mci(f"close {alias}", None, 0, None)
            archivo.unlink(missing_ok=True)

    def _decir_edge_win(self, texto: str, parar) -> bool:
        """Reproducción nativa en Windows: decodifica MP3 en memoria con miniaudio
        y lo reproduce por el dispositivo de salida predeterminado vía sounddevice."""
        datos = self._sintetizar_edge(texto)
        if self._callar_evt.is_set() or parar():
            return False
        return self._reproducir_win(datos, parar)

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


class ColaHabla:
    """Reproductor de voz en streaming por frases con precarga en paralelo.

    Conforme el LLM emite tokens, `alimentar(delta)` detecta límites de frase
    (respetando la marca `[pantalla]` para nunca leer texto técnico en voz alta)
    y empieza a sintetizar y reproducir la primera frase antes de que termine
    la respuesta completa. En Windows sin reproductor de flujo (mpv/ffplay),
    descarga y decodifica la frase N+1 mientras suena la frase N.
    """

    def __init__(self, voz: Voz, parar: Callable[[], bool] = lambda: False):
        self.voz = voz
        self._parar_externo = parar
        self._noop = getattr(voz, "motor", None) == "ninguno"
        self._lock = threading.Lock()
        self._buf = ""
        self._en_pantalla = False
        self._cerrado = False
        self._hablo = False
        self._interrumpido = False
        self._abortado = threading.Event()
        self._cola_texto: queue.Queue = queue.Queue()
        self._cola_audio: queue.Queue = queue.Queue(maxsize=2)
        self._hilos: list[threading.Thread] = []
        self._iniciado = False
        self._usar_prefetch_win = (
            type(voz) is Voz
            and voz.motor == "edge"
            and ES_WINDOWS
            and _disponible(EN_FLUJO) is None
        )

    @property
    def hablo(self) -> bool:
        """True si al menos una frase se envió a síntesis de voz."""
        return self._hablo

    def _debe_parar(self) -> bool:
        if self._abortado.is_set():
            return True
        if self._parar_externo():
            self._interrumpido = True
            self._abortado.set()
            return True
        return False

    def _iniciar_hilos(self) -> None:
        if self._iniciado or self._noop:
            return
        self._iniciado = True
        if hasattr(self.voz, "_callar_evt"):
            self.voz._callar_evt.clear()
        if self._usar_prefetch_win:
            h_sint = threading.Thread(target=self._bucle_sintesis_win, daemon=True)
            h_rep = threading.Thread(target=self._bucle_reproduccion_win, daemon=True)
            self._hilos = [h_sint, h_rep]
            h_sint.start()
            h_rep.start()
        else:
            h_simple = threading.Thread(target=self._bucle_decir, daemon=True)
            self._hilos = [h_simple]
            h_simple.start()

    def _poner_audio(self, item) -> bool:
        while not self._debe_parar():
            try:
                self._cola_audio.put(item, timeout=0.05)
                return True
            except queue.Full:
                continue
        return False

    def _bucle_sintesis_win(self) -> None:
        try:
            while not self._debe_parar():
                try:
                    frase = self._cola_texto.get(timeout=0.05)
                except queue.Empty:
                    continue
                if frase is _FIN_COLA:
                    break
                limpio = para_hablar(frase)
                if not limpio:
                    continue
                try:
                    datos = self.voz._sintetizar_edge(limpio)
                    if self._debe_parar():
                        break
                    decodificado = self.voz._decodificar_win(datos)
                    if not self._poner_audio(("win", datos, decodificado, limpio)):
                        break
                except ErrorVoz as e:
                    if VOZ_PIPER_MODELO and not self._debe_parar():
                        if not self._poner_audio(("piper", limpio)):
                            break
                    else:
                        self.voz._avisar_fallo(e)
        finally:
            if not self._abortado.is_set():
                while not self._abortado.is_set():
                    try:
                        self._cola_audio.put(_FIN_COLA, timeout=0.05)
                        break
                    except queue.Full:
                        continue

    def _bucle_reproduccion_win(self) -> None:
        while not self._debe_parar():
            try:
                item = self._cola_audio.get(timeout=0.05)
            except queue.Empty:
                continue
            if item is _FIN_COLA:
                break
            tipo = item[0]
            if tipo == "win":
                _, datos, decodificado, _ = item
                try:
                    ok = self.voz._reproducir_win(datos, self._debe_parar, decodificado=decodificado)
                except ErrorVoz as e:
                    self.voz._avisar_fallo(e)
                    ok = True
            else:
                _, limpio = item
                try:
                    ok = self.voz._decir_piper(limpio, self._debe_parar)
                except ErrorVoz as e:
                    self.voz._avisar_fallo(e)
                    ok = True
            if not ok:
                self._interrumpido = True
                self._abortado.set()
                _vaciar_cola(self._cola_texto)
                _vaciar_cola(self._cola_audio)
                break

    def _bucle_decir(self) -> None:
        while not self._debe_parar():
            try:
                frase = self._cola_texto.get(timeout=0.05)
            except queue.Empty:
                continue
            if frase is _FIN_COLA:
                break
            ok = self.voz.decir(frase, parar=self._debe_parar)
            if not ok:
                self._interrumpido = True
                self._abortado.set()
                _vaciar_cola(self._cola_texto)
                break

    def _encolar(self, frase: str) -> None:
        frase = frase.strip()
        if not frase or self._noop or self._debe_parar():
            return
        if not para_hablar(frase):
            return
        self._hablo = True
        self._iniciar_hilos()
        self._cola_texto.put(frase)

    def _extraer_frases(self, seguro: str) -> tuple[list[str], str]:
        """Extrae frases completas de `seguro` y devuelve `(frases, resto)`."""
        # No cortar dentro de un bloque de código markdown abierto (``` ... ```).
        if seguro.count("```") % 2 == 1:
            return [], seguro

        frases: list[str] = []
        resto = seguro
        while resto:
            corte = None
            m_frase = _FIN_FRASE.search(resto)
            if m_frase and len(resto[:m_frase.end()].strip()) >= _MIN_FRASE:
                corte = m_frase.end()
            elif m_frase:
                # Si la puntuación ocurrió muy pronto (< _MIN_FRASE), buscar un corte más adelante.
                pos = m_frase.end()
                while True:
                    siguiente = _FIN_FRASE.search(resto, pos)
                    if not siguiente:
                        break
                    if len(resto[:siguiente.end()].strip()) >= _MIN_FRASE:
                        corte = siguiente.end()
                        break
                    pos = siguiente.end()
            if corte is None:
                m_coma = _FIN_COMA.search(resto)
                while m_coma:
                    if len(resto[:m_coma.end()].strip()) >= _MIN_COMA:
                        corte = m_coma.end()
                        break
                    m_coma = _FIN_COMA.search(resto, m_coma.end())
            if corte is None:
                break
            frases.append(resto[:corte].strip())
            resto = resto[corte:]
        return frases, resto

    def alimentar(self, delta: str) -> None:
        """Añade texto incremental emitido por el LLM y encola frases completas."""
        if not delta or self._noop or self._en_pantalla or self._cerrado:
            return
        if self._debe_parar():
            return

        a_encolar: list[str] = []
        with self._lock:
            if self._en_pantalla or self._cerrado:
                return
            self._buf += delta
            idx = self._buf.find(MARCA_PANTALLA)
            if idx != -1:
                final_hablado = self._buf[:idx].strip()
                self._buf = ""
                self._en_pantalla = True
                if final_hablado:
                    a_encolar.append(final_hablado)
            else:
                retenido = _largo_prefijo_pantalla(self._buf)
                seguro = self._buf[:-retenido] if retenido else self._buf
                cola_prefijo = self._buf[-retenido:] if retenido else ""
                frases, resto = self._extraer_frases(seguro)
                a_encolar.extend(frases)
                self._buf = resto + cola_prefijo

        for frase in a_encolar:
            self._encolar(frase)

    def finalizar(self) -> bool:
        """Encola la última frase pendiente y espera a que termine la reproducción.

        Devuelve True si terminó normalmente o False si se interrumpió.
        """
        if self._noop:
            return not self._abortado.is_set()

        cola_final = ""
        with self._lock:
            self._cerrado = True
            if not self._en_pantalla and self._buf.strip():
                cola_final = self._buf.strip()
            self._buf = ""

        if cola_final and not self._debe_parar():
            self._encolar(cola_final)

        if not self._iniciado:
            return not self._interrumpido and not self._debe_parar()

        if not self._abortado.is_set():
            self._cola_texto.put(_FIN_COLA)

        for hilo in self._hilos:
            while hilo.is_alive():
                if self._debe_parar():
                    self.callar()
                hilo.join(timeout=_PASO_ESPERA)

        return not self._interrumpido and not self._abortado.is_set()

    def callar(self) -> None:
        """Aborta síntesis y detiene inmediatamente la reproducción en curso."""
        self._interrumpido = True
        self._abortado.set()
        with self._lock:
            self._buf = ""
            self._cerrado = True
        _vaciar_cola(self._cola_texto)
        _vaciar_cola(self._cola_audio)
        self.voz.callar()