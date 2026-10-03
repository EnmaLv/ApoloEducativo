"""El modo voz: espera a que lo llamen, escucha, responde hablando.

Formas de darle la palabra:
  1. Un atajo de teclado global, que le envía la señal SIGUSR1 (scripts/hablar.sh).
  2. Un clic en el círculo de la burbuja, cuando está en pantalla.
  3. En una terminal: Enter sin escribir nada, o escribir el mensaje.

Puede correr en una terminal (--voz) o como servicio en segundo plano
(--servicio), sin terminal: entonces todo lo que diría por pantalla sale en
la burbuja.

Volver a pulsar mientras graba corta la grabación; mientras habla, lo calla y
vuelve a escuchar.
"""
import atexit
import os
import signal
import sys
import threading
import time
from collections import deque

from ..config import ARCHIVO_PID, DIR_DATOS, NOMBRE, VOZ_CONFIRMAR
from ..llm import ErrorLLM
from ..registro import registrar
from . import ErrorVoz
from .hablar import notificar
from .texto import es_alucinacion, interpretar_confirmacion, para_hablar, separar

GRIS, AMARILLO, VERDE, ROJO, NEGRITA, FIN = "\033[90m", "\033[33m", "\033[32m", "\033[31m", "\033[1m", "\033[0m"


class Eventos:
    """Cola de cosas que pasan: ("voz", None), ("texto", "hola"), ("salir", None)."""

    def __init__(self):
        self._cola, self._aviso = deque(), threading.Condition()

    def poner(self, tipo: str, dato=None) -> None:
        with self._aviso:
            self._cola.append((tipo, dato))
            self._aviso.notify()

    def esperar(self) -> tuple:
        with self._aviso:
            while not self._cola:
                self._aviso.wait()
            return self._cola.popleft()

    def hay(self) -> bool:
        return bool(self._cola)

    def tomar_si(self, tipo: str):
        with self._aviso:
            if self._cola and self._cola[0][0] == tipo:
                return self._cola.popleft()
        return None


def conectar_entradas(eventos: Eventos, teclado: bool = True) -> None:
    """Conecta a la cola el teclado de la terminal (si lo hay) y las señales:
    SIGUSR1 = el atajo global pide la palabra; SIGTERM = cerrar con orden."""
    def leer_teclado():
        for linea in sys.stdin:
            linea = linea.strip()
            eventos.poner("texto", linea) if linea else eventos.poner("voz")
        eventos.poner("salir")

    # La señal solo escribe un byte en una tubería; un hilo normal lo convierte
    # en evento. Así el manejador de la señal no toca nada delicado.
    lectura, escritura = os.pipe()
    signal.signal(signal.SIGUSR1, lambda *_: os.write(escritura, b"v"))
    signal.signal(signal.SIGTERM, lambda *_: os.write(escritura, b"s"))

    def senales():
        while True:
            byte = os.read(lectura, 1)
            if not byte:
                return
            eventos.poner("voz" if byte == b"v" else "salir")

    if teclado:
        threading.Thread(target=leer_teclado, daemon=True).start()
    threading.Thread(target=senales, daemon=True).start()
    DIR_DATOS.mkdir(parents=True, exist_ok=True)
    ARCHIVO_PID.write_text(str(os.getpid()))
    atexit.register(lambda: ARCHIVO_PID.unlink(missing_ok=True))


class _SinBurbuja:
    activa = False

    def mostrar(self, estado, **datos): ...
    def ocultar(self, espera=0): ...
    def cerrar(self): ...


class SesionVoz:
    def __init__(self, agente, microfono, voz, transcribir, eventos: Eventos, llm=None, imprimir=print,
                 ui=None, teclado: bool = True):
        self.agente, self.mic, self.voz, self.transcribir = agente, microfono, voz, transcribir
        self.eventos, self.llm, self.imprimir = eventos, llm, imprimir
        self.ui = ui or _SinBurbuja()       # la burbuja en pantalla, si la hay
        self.teclado = teclado              # False = servicio en segundo plano, sin terminal
        agente.modo_voz = True
        agente.ctx.confirmar = self.confirmar

    def _aviso(self, texto: str, color: str = GRIS, segundos: float = 3) -> None:
        """Algo salió distinto de lo esperado: se dice en la terminal y en la burbuja."""
        self.imprimir(f"{color}  {texto}{FIN}")
        self.ui.mostrar("aviso", texto=texto)
        self.ui.ocultar(segundos)

    # --- escuchar ---------------------------------------------------------
    def escuchar(self, aviso: bool = True) -> str | None:
        """Graba una frase y la devuelve como texto; None si no se oyó nada útil.
        Con aviso=False no toca la burbuja (la está usando quien llama)."""
        self.voz.callar()
        while self.eventos.tomar_si("voz"):       # toques acumulados: con uno basta
            pass
        if aviso:
            self.ui.mostrar("escuchando")
            if not self.ui.activa:
                notificar(f"{NOMBRE} te escucha", "Habla ahora…", 1500)
        self.imprimir(f"{GRIS}  escuchando…{FIN}")
        try:
            self.mic.tono("inicio")
            audio = self.mic.grabar(parar=self.eventos.hay)
            self.eventos.tomar_si("voz")          # el segundo toque que cortó la grabación
            self.mic.tono("fin")
            if audio is None:
                if aviso:
                    self._aviso("No te escuché.")
                return None
            if aviso:
                self.ui.mostrar("pensando")
            texto = self.transcribir(audio)
        except ErrorVoz as e:
            if aviso:
                self._aviso(str(e), ROJO, 7)
            else:
                self.imprimir(f"{ROJO}{e}{FIN}")
            return None
        if es_alucinacion(texto):
            if aviso:
                self._aviso("No te entendí. ¿Lo repites?")
            return None
        return texto

    # --- responder --------------------------------------------------------
    def atender(self, texto: str) -> None:
        self.ui.mostrar("pensando", usuario=texto)
        try:
            respuesta = self.agente.turno(texto)
        except ErrorLLM as e:
            self.imprimir(f"{ROJO}{e}{FIN}")
            self.ui.mostrar("aviso", texto="No pude conectarme con ningún modelo. Revisa el internet.")
            self.voz.decir("No pude conectarme con ningún modelo. Revisa el internet.")
            self.ui.ocultar(5)
            return
        hablado, pantalla = separar(respuesta)
        via = f" {GRIS}[{self.llm.ultimo}]{FIN}" if self.llm and self.llm.ultimo else ""
        self.imprimir(f"\n{NEGRITA}{NOMBRE}{FIN}{via} > {hablado}" + (f"\n\n{pantalla}" if pantalla else ""))
        self.ui.mostrar("respuesta", usuario=texto, texto=hablado + (f"\n\n{pantalla}" if pantalla else ""))
        inicio = time.monotonic()
        completo = self.voz.decir(hablado, parar=self.eventos.hay)
        if completo:                              # si lo interrumpieron, la burbuja sigue: viene otra frase
            sin_voz = time.monotonic() - inicio < 0.6
            self.ui.ocultar(max(4.0, len(respuesta) / 14) if sin_voz or pantalla else 2.5)

    # --- pedir permiso ----------------------------------------------------
    def confirmar(self, texto: str) -> bool:
        """Permiso por voz. El detalle exacto se muestra SIEMPRE (terminal,
        burbuja o notificación); por voz solo se resume y se espera "confirmo"
        o "cancela". Si no se entiende dos veces, la respuesta es no."""
        self.imprimir(f"\n{AMARILLO}{NEGRITA}¿Autorizas esta acción?{FIN}\n{AMARILLO}{texto}{FIN}")
        resumen = para_hablar(texto.strip().splitlines()[0]).rstrip(":.")
        self.ui.mostrar("permiso", texto=texto)
        if not self.ui.activa:
            notificar(f"{NOMBRE} necesita tu permiso", texto, 15000)

        if VOZ_CONFIRMAR == "teclado" and self.teclado:
            self.voz.decir(f"Necesito tu permiso: {resumen}. Escribe s o n en la terminal.")
            self.imprimir(f"{AMARILLO}[s/N] > {FIN}")
            tipo, dato = self.eventos.esperar()
            decision = tipo == "texto" and interpretar_confirmacion(dato) is True
        else:
            decision = None
            for intento in range(2):
                self.voz.decir(f"Necesito tu permiso: {resumen}. El detalle está en pantalla. "
                               "Di confirmo o cancela." if intento == 0 else
                               "No te entendí. Di confirmo o cancela.", parar=self.eventos.hay)
                escrito = self.eventos.tomar_si("texto")       # también vale escribir s o n
                if not escrito:
                    self.ui.mostrar("permiso", texto=texto, pista="Te escucho: di «confirmo» o «cancela»")
                dicho = None if escrito else self.escuchar(aviso=False)
                escrito = escrito or self.eventos.tomar_si("texto")
                decision = interpretar_confirmacion(escrito[1] if escrito else (dicho or ""))
                if decision is not None:
                    break
                self.ui.mostrar("permiso", texto=texto, pista="No te entendí. Di «confirmo» o «cancela»")
            if decision is None:
                self.voz.decir("No recibí tu confirmación, así que no lo hago.")
            decision = bool(decision)
        self.imprimir(f"{GRIS}  {'autorizado' if decision else 'no autorizado'}{FIN}")
        registrar("confirmacion_voz", autorizado=decision, accion=resumen)
        self.ui.mostrar("pensando")
        return decision

    # --- bucle principal --------------------------------------------------
    def ejecutar(self) -> int:
        if self.teclado:
            self.imprimir(f"{GRIS}Enter (o tu atajo) para hablar · escribe para chatear · /salir{FIN}")
        while True:
            tipo, dato = self.eventos.esperar()
            if tipo == "salir" or (tipo == "texto" and dato in ("/salir", "/exit", "/q")):
                self.voz.callar()
                self.ui.cerrar()
                return 0
            if tipo == "texto" and dato == "/nuevo":
                self.agente.reiniciar()
                self.imprimir(f"{GRIS}Conversación reiniciada.{FIN}")
                continue
            if tipo == "voz":
                dato = self.escuchar()
                if not dato:
                    continue
                self.imprimir(f"{VERDE}tú (voz) > {FIN}{dato}")
            self.atender(dato)