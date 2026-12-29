"""El modo voz: espera a que lo llamen, escucha, responde hablando.

Formas de darle la palabra:
  1. Un atajo de teclado global, que le envía la señal SIGUSR1 (scripts/hablar.sh).
  2. Un clic en el círculo de la burbuja, cuando está en pantalla.
  3. Escribirle en la ventana de chat (scripts/chat.sh, o un clic en el globo).
  4. En una terminal: Enter sin escribir nada, o escribir el mensaje.

Lo que llega por voz se responde hablando; lo que llega por el chat, por
escrito. Todo queda en el mismo historial, que el chat muestra completo.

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

from ..config import ARCHIVO_PID, DIR_DATOS, ES_WINDOWS, NOMBRE, VOZ_CONFIRMAR
from ..escritorio.accion import FRENO, AccionAbortada, sincronizar_texto_incremental
from ..llm import ErrorLLM
from ..registro import registrar
from . import ErrorSinMicrofono, ErrorVoz
from .hablar import notificar
from .seguimiento import SEGUIMIENTO, GestorSeguimiento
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


def _conectar_windows(eventos: Eventos) -> None:
    """En Windows: atajos globales nativos (RegisterHotKey) + socket local para scripts."""
    import ctypes
    from ctypes import wintypes
    import socket

    ARCHIVO_PUERTO = DIR_DATOS / "puerto"

    def servidor_local():
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(5)
        ARCHIVO_PUERTO.write_text(str(srv.getsockname()[1]))
        atexit.register(lambda: ARCHIVO_PUERTO.unlink(missing_ok=True))
        while True:
            try:
                conn, _ = srv.accept()
                with conn:
                    orden = conn.recv(64).decode("utf-8", errors="ignore").strip()
                if orden in ("voz", "abrir_chat", "salir"):
                    eventos.poner(orden)
            except OSError:
                return

    def atajos_globales():
        user32 = ctypes.windll.user32
        MOD_ALT, MOD_SHIFT, MOD_NOREPEAT = 0x0001, 0x0004, 0x4000
        VK_SPACE = 0x20
        WM_HOTKEY = 0x0312
        # Alt+Espacio -> hablar / burbuja ; Alt+Shift+Espacio -> abrir chat
        ok_voz = user32.RegisterHotKey(None, 1, MOD_ALT | MOD_NOREPEAT, VK_SPACE)
        ok_chat = user32.RegisterHotKey(None, 2, MOD_ALT | MOD_SHIFT | MOD_NOREPEAT, VK_SPACE)
        if ok_voz:
            print(f"{GRIS}(atajo global: Alt+Espacio para hablar | Alt+Shift+Espacio para el chat){FIN}")
        else:
            print(f"{GRIS}(no se pudo registrar Alt+Espacio; quizá otro programa lo usa){FIN}")
        if not ok_voz and not ok_chat:
            return
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    if msg.wParam == 1:
                        eventos.poner("voz")
                    elif msg.wParam == 2:
                        eventos.poner("abrir_chat")
        finally:
            if ok_voz:
                user32.UnregisterHotKey(None, 1)
            if ok_chat:
                user32.UnregisterHotKey(None, 2)

    signal.signal(signal.SIGTERM, lambda *_: eventos.poner("salir"))
    threading.Thread(target=servidor_local, daemon=True).start()
    threading.Thread(target=atajos_globales, daemon=True).start()


def conectar_entradas(eventos: Eventos, teclado: bool = True) -> None:
    """Conecta a la cola el teclado de la terminal (si lo hay) y las señales:
    SIGUSR1 = el atajo pide la palabra; SIGUSR2 = abrir el chat; SIGTERM = cerrar con orden."""
    def leer_teclado():
        for linea in sys.stdin:
            linea = linea.strip()
            eventos.poner("texto", linea) if linea else eventos.poner("voz")
        eventos.poner("salir")

    DIR_DATOS.mkdir(parents=True, exist_ok=True)
    if ES_WINDOWS:
        _conectar_windows(eventos)
    else:
        # La señal solo escribe un byte en una tubería; un hilo normal lo convierte
        # en evento. Así el manejador de la señal no toca nada delicado.
        lectura, escritura = os.pipe()
        signal.signal(signal.SIGUSR1, lambda *_: os.write(escritura, b"v"))
        signal.signal(signal.SIGUSR2, lambda *_: os.write(escritura, b"c"))
        signal.signal(signal.SIGTERM, lambda *_: os.write(escritura, b"s"))

        def senales():
            while True:
                byte = os.read(lectura, 1)
                if not byte:
                    return
                eventos.poner({b"v": "voz", b"c": "abrir_chat"}.get(byte, "salir"))

        threading.Thread(target=senales, daemon=True).start()

    if teclado:
        threading.Thread(target=leer_teclado, daemon=True).start()
    ARCHIVO_PID.write_text(str(os.getpid()))
    atexit.register(lambda: ARCHIVO_PID.unlink(missing_ok=True))


class _SinBurbuja:
    activa = False

    def mostrar(self, estado, **datos): ...
    def ocultar(self, espera=0): ...
    def cerrar(self): ...


class _SinChat:
    abierta = False

    def abrir(self): return False
    def enviar(self, **mensaje): ...
    def cerrar(self): ...


class SesionVoz:
    def __init__(self, agente, microfono, voz, transcribir, eventos: Eventos, llm=None, imprimir=print,
                 ui=None, teclado: bool = True, historial=None, chat=None,
                 seguimiento: GestorSeguimiento = SEGUIMIENTO,
                 sincronizar_fn=sincronizar_texto_incremental):
        self.agente, self.mic, self.voz, self.transcribir = agente, microfono, voz, transcribir
        self.eventos, self.llm, self.imprimir = eventos, llm, imprimir
        self.ui = ui or _SinBurbuja()       # la burbuja en pantalla, si la hay
        self.chat = chat or _SinChat()      # la ventana de chat, si la hay
        self.historial = historial          # dónde se guarda la conversación
        self.teclado = teclado              # False = servicio en segundo plano, sin terminal
        self.origen = "voz"                 # por dónde llegó la petición en curso: voz | chat | terminal
        self.seguimiento = seguimiento
        self.sincronizar_fn = sincronizar_fn
        agente.modo_voz = True
        agente.ctx.confirmar = self.confirmar

    def _aviso(self, texto: str, color: str = GRIS, segundos: float = 3) -> None:
        """Algo salió distinto de lo esperado: se dice en la terminal y en la burbuja."""
        self.imprimir(f"{color}  {texto}{FIN}")
        self.ui.mostrar("aviso", texto=texto)
        self.ui.ocultar(segundos)

    def _guardar(self, rol: str, texto: str) -> None:
        """Apunta un mensaje en el historial y avisa al chat para que lo muestre."""
        if self.historial and texto.strip():
            try:
                self.historial.agregar(rol, texto.strip(), self.origen)
            except Exception as e:          # el historial nunca debe tumbar la conversación
                self.imprimir(f"{GRIS}  (no pude guardar en el historial: {e}){FIN}")
        self.chat.enviar(evento="nuevos")

    def abrir_chat(self) -> None:
        if not self.chat.abrir():
            self._aviso("No pude abrir el chat. El motivo está en el registro.", ROJO, 6)

    # --- escuchar ---------------------------------------------------------
    def escuchar(self, aviso: bool = True) -> str | None:
        """Graba una frase y la devuelve como texto; None si no se oyó nada útil.
        Con aviso=False no toca la burbuja (la está usando quien llama)."""
        self.voz.callar()
        while self.eventos.tomar_si("voz"):       # toques acumulados: con uno basta
            pass
        if aviso:
            self.ui.mostrar("escuchando")
            self.chat.enviar(evento="estado", valor="escuchando")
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
        except ErrorSinMicrofono as e:
            # Sin micrófono no hay nada roto: se ofrece escribir.
            self.imprimir(f"{GRIS}  ({e}){FIN}")
            if aviso:
                self._aviso("No encuentro un micrófono. Te abro el chat para que me escribas.", GRIS, 5)
                self.voz.decir("No encuentro un micrófono. Te abro el chat para que me escribas.")
                self.abrir_chat()
            return None
        except ErrorVoz as e:
            if aviso:
                self._aviso(str(e), ROJO, 7)
            else:
                self.imprimir(f"{ROJO}{e}{FIN}")
            return None
        finally:
            self.chat.enviar(evento="estado", valor="libre")
        if es_alucinacion(texto):
            if aviso:
                self._aviso("No te entendí. ¿Lo repites?")
            return None
        return texto

    # --- responder --------------------------------------------------------
    def atender(self, texto: str, origen: str = "voz") -> None:
        """Una petición completa. Por voz (o desde la terminal) se responde
        hablando y con la burbuja; desde el chat, por escrito y en silencio."""
        self.origen = origen
        escrito = origen == "chat"
        self.agente.modo_voz = not escrito
        self._guardar("usuario", texto)
        self.chat.enviar(evento="estado", valor="pensando")
        if not escrito:
            self.ui.mostrar("pensando", usuario=texto)

        usar_stream = (
            not escrito
            and hasattr(self.voz, "crear_cola")
            and hasattr(self.agente.llm, "completar_stream")
        )
        cola_habla = self.voz.crear_cola(parar=self.eventos.hay) if usar_stream else None
        inicio = time.monotonic()

        if cola_habla is not None:
            acumulado: list[str] = []
            ultima_ui = [0.0]

            def al_delta(delta: str) -> None:
                if not delta:
                    return
                cola_habla.alimentar(delta)
                acumulado.append(delta)
                ahora = time.monotonic()
                if ahora - ultima_ui[0] >= 0.25:
                    vista = separar("".join(acumulado))[0]
                    if vista:
                        ultima_ui[0] = ahora
                        self.ui.mostrar("respuesta", usuario=texto, texto=vista)
        else:
            acumulado = []
            al_delta = None

        try:
            respuesta = (
                self.agente.turno(texto, al_delta=al_delta)
                if al_delta is not None
                else self.agente.turno(texto)
            )
        except ErrorLLM as e:
            if cola_habla is not None:
                cola_habla.callar()
            sin_red = "No pude conectarme con ningún modelo. Revisa el internet."
            self.imprimir(f"{ROJO}{e}{FIN}")
            self._guardar("aviso", sin_red)
            self.chat.enviar(evento="estado", valor="libre")
            if not escrito:
                self.ui.mostrar("aviso", texto=sin_red)
                self.voz.decir(sin_red)
                self.ui.ocultar(5)
            return
        except Exception:
            if cola_habla is not None:
                cola_habla.callar()
            raise

        hablado, pantalla = separar(respuesta)
        completo = hablado + (f"\n\n{pantalla}" if pantalla else "")
        origen_modelo = getattr(self.agente, "ultimo_origen", None) or (self.llm.ultimo if self.llm else None)
        via = f" {GRIS}[{origen_modelo}]{FIN}" if origen_modelo else ""
        self.imprimir(f"\n{NEGRITA}{NOMBRE}{FIN}{via} > {completo}")
        self._guardar("asistente", completo)
        self.chat.enviar(evento="estado", valor="libre")
        if escrito:
            return
        self.ui.mostrar("respuesta", usuario=texto, texto=completo)
        if cola_habla is not None:
            if not acumulado and hablado:
                cola_habla.alimentar(hablado)
            terminado = cola_habla.finalizar()
        else:
            inicio = time.monotonic()
            terminado = self.voz.decir(hablado, parar=self.eventos.hay)
        if self.seguimiento.activo and origen == "voz":
            self._acompanar_en_vivo()
            return
        if terminado:                             # si lo interrumpieron, la burbuja sigue: viene otra frase
            sin_voz = time.monotonic() - inicio < 0.6
            self.ui.ocultar(max(4.0, len(respuesta) / 14) if sin_voz or pantalla else 2.5)

    def _grabar_clausula_viva(self):
        try:
            return self.mic.grabar(parar=self.eventos.hay, silencio=0.42, espera=8.0)
        except TypeError:
            return self.mic.grabar(parar=self.eventos.hay)

    def _acompanar_en_vivo(self) -> None:
        """Bucle continuo manos libres mientras `self.seguimiento.activo` está encendido."""
        esperas_silencio = 0
        nueva_peticion = ""
        try:
            while self.seguimiento.activo:
                if self.eventos.hay():
                    if self.eventos.tomar_si("voz"):
                        self.seguimiento.detener()
                        self._aviso("Seguimiento detenido.")
                        self.voz.decir("Listo.")
                    else:
                        self.seguimiento.detener()
                    break

                self.ui.mostrar(
                    "escuchando",
                    pista=f"Escucha continua ({self.seguimiento.modo}) · habla con naturalidad",
                )
                try:
                    audio = self._grabar_clausula_viva()
                except ErrorSinMicrofono as e:
                    self.seguimiento.detener()
                    self._aviso(f"No encuentro un micrófono: {e}", ROJO, 5)
                    break
                except ErrorVoz as e:
                    self.seguimiento.detener()
                    self._aviso(str(e), ROJO, 5)
                    break

                if audio is None:
                    esperas_silencio += 1
                    if self.eventos.hay():
                        continue
                    if esperas_silencio >= 3:
                        esperas_silencio = 0
                        self.ui.mostrar(
                            "escuchando",
                            pista=f"Sigo escuchando ({self.seguimiento.modo}) · di cuando termines",
                        )
                    continue

                esperas_silencio = 0
                try:
                    clausula = self.transcribir(audio)
                except ErrorVoz as e:
                    self._aviso(str(e), ROJO, 5)
                    continue

                if not clausula or not clausula.strip() or es_alucinacion(clausula):
                    continue

                self.imprimir(f"{VERDE}tú (en vivo) > {FIN}{clausula}")
                FRENO.armar()
                try:
                    res = self.seguimiento.procesar_clausula_final(
                        clausula,
                        self.agente.llm,
                        self.sincronizar_fn,
                        ejecutar_agente_fn=lambda inst: self.agente.turno(inst),
                    )
                except AccionAbortada as e:
                    self.seguimiento.detener()
                    self._aviso(str(e), AMARILLO, 4)
                    break

                if res.accion == "foco_pausado" or getattr(res, "foco_pausado", False):
                    destino = self.seguimiento.titulo_objetivo or "original"
                    self._aviso(
                        f"Dictado en pausa: vuelve a la ventana de texto ({destino}) o di terminar",
                        AMARILLO,
                        4,
                    )
                    continue

                if res.accion == "continuar":
                    vista = res.texto_pantalla[-180:] if res.texto_pantalla else "Actualizado."
                    self.ui.mostrar("respuesta", usuario=clausula, texto=vista)
                    continue

                if res.accion == "detener":
                    self._guardar("asistente", res.texto_pantalla or res.respuesta_voz or "Listo.")
                    self.voz.decir(res.respuesta_voz or "Listo.", parar=self.eventos.hay)
                    self.ui.ocultar(2.5)
                    break

                if res.accion == "cambiar_tarea" and res.nueva_peticion:
                    if res.texto_pantalla:
                        self._guardar("asistente", res.texto_pantalla)
                    nueva_peticion = res.nueva_peticion
                    break
        finally:
            if self.seguimiento.activo:
                self.seguimiento.detener()

        if nueva_peticion:
            self.atender(nueva_peticion, origen="voz")

    # --- pedir permiso ----------------------------------------------------
    def confirmar(self, texto: str) -> bool:
        """Pide autorización por el mismo canal por el que llegó la petición:
        con botones en el chat, o por voz. El detalle exacto se muestra SIEMPRE."""
        self.imprimir(f"\n{AMARILLO}{NEGRITA}¿Autorizas esta acción?{FIN}\n{AMARILLO}{texto}{FIN}")
        primera, _, resto = texto.strip().partition("\n")
        resumen = para_hablar(primera).rstrip(":.")
        if self.origen == "chat" and self.chat.abierta:
            decision = self._confirmar_en_chat(texto)
        else:
            decision = self._confirmar_hablando(texto, resumen)
        self.imprimir(f"{GRIS}  {'autorizado' if decision else 'no autorizado'}{FIN}")
        registrar("confirmacion", autorizado=decision, accion=resumen, via=self.origen)
        detalle = " ".join(resto.split())[:200] or resumen
        self._guardar("aviso", f"{'Autorizaste' if decision else 'No autorizaste'}: {detalle}")
        if self.origen != "chat":
            self.ui.mostrar("pensando")
        return decision

    def _confirmar_en_chat(self, texto: str) -> bool:
        """Tarjeta con botones en el chat. También vale escribir "sí" o "no".
        Si se cierra la ventana sin contestar, la respuesta es no."""
        self.chat.enviar(evento="estado", valor="libre")
        self.chat.enviar(evento="permiso", texto=texto)
        while True:
            tipo, dato = self.eventos.esperar()
            if tipo == "permiso":
                return bool(dato)
            if tipo == "chat" and interpretar_confirmacion(dato) is not None:
                self.chat.enviar(evento="permiso_fin")
                return bool(interpretar_confirmacion(dato))
            if tipo in ("chat_cerrado", "salir"):
                if tipo == "salir":
                    self.eventos.poner("salir")
                return False

    def _confirmar_hablando(self, texto: str, resumen: str) -> bool:
        self.ui.mostrar("permiso", texto=texto)
        if not self.ui.activa:
            notificar(f"{NOMBRE} necesita tu permiso", texto, 15000)
        if VOZ_CONFIRMAR == "teclado" and self.teclado:
            self.voz.decir(f"Necesito tu permiso: {resumen}. Escribe s o n en la terminal.")
            self.imprimir(f"{AMARILLO}[s/N] > {FIN}")
            tipo, dato = self.eventos.esperar()
            return tipo == "texto" and interpretar_confirmacion(dato) is True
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
        return bool(decision)

    # --- bucle principal --------------------------------------------------
    def ejecutar(self) -> int:
        if self.teclado:
            self.imprimir(f"{GRIS}Enter (o tu atajo) para hablar · escribe para chatear · /salir{FIN}")
        while True:
            tipo, dato = self.eventos.esperar()
            if tipo == "salir" or (tipo == "texto" and dato in ("/salir", "/exit", "/q")):
                self.voz.callar()
                self.ui.cerrar()
                self.chat.cerrar()
                return 0
            if tipo == "abrir_chat":
                self.abrir_chat()
                continue
            if tipo in ("permiso", "chat_cerrado", "_fin_live"):   # respuestas que ya nadie espera
                continue
            if tipo in ("texto", "chat") and dato == "/nuevo":
                self.agente.reiniciar()
                self.imprimir(f"{GRIS}Conversación reiniciada.{FIN}")
                continue
            origen = {"texto": "terminal", "chat": "chat"}.get(tipo, "voz")
            if tipo == "voz":
                dato = self.escuchar()
                if not dato:
                    continue
                self.imprimir(f"{VERDE}tú (voz) > {FIN}{dato}")
            self.atender(dato, origen)
