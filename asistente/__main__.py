"""Punto de entrada.

    python -m asistente               modo texto (con streaming en vivo)
    python -m asistente --voz         modo voz por turnos en streaming (o Live si VOZ_MODO=live)
    python -m asistente --live        modo Skydive en tiempo real (voz full-duplex + visión con Gemini Live)
    python -m asistente --servicio    en segundo plano, sin terminal: voz, burbuja y chat (lo usan los scripts)
    python -m asistente --probar-voz  comprueba micrófono, reconocimiento y voz
"""
import argparse
import os
import sys

from . import config
from .agente import Agente
from .config import ARCHIVO_HISTORIAL, ARCHIVO_PID, ARCHIVO_REGISTRO, ES_WINDOWS, NOMBRE, VOZ_NOMBRE, VOZ_STT, VOZ_TTS
from .historial import Historial
from .herramientas import REGISTRO
from .llm import CadenaLLM, ErrorLLM

try:
    import readline  # noqa: F401  (flechas e historial al escribir)
except ImportError:
    pass

GRIS, AMARILLO, VERDE, ROJO, NEGRITA, FIN = "\033[90m", "\033[33m", "\033[32m", "\033[31m", "\033[1m", "\033[0m"

AYUDA = f"""Comandos:
  /ayuda         esta lista
  /herramientas  qué puede hacer {NOMBRE}
  /nuevo         borrar la conversación actual
  /salir         terminar"""


def confirmar(texto: str) -> bool:
    """El único camino para que algo delicado se ejecute: un humano escribe 's'."""
    print(f"\n{AMARILLO}{NEGRITA}¿Autorizas esta acción?{FIN}\n{AMARILLO}{texto}{FIN}")
    try:
        return input(f"{AMARILLO}[s/N] > {FIN}").strip().lower() in ("s", "si", "sí")
    except (EOFError, KeyboardInterrupt):
        print()
        return False


def avisar(nombre: str, resumen: str) -> None:
    print(f"{GRIS}  → {nombre}({resumen}){FIN}")


def modo_texto(agente: Agente, llm: CadenaLLM) -> int:
    historial = Historial(ARCHIVO_HISTORIAL)
    while True:
        try:
            texto = input(f"\n{VERDE}tú > {FIN}").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not texto:
            continue
        if texto in ("/salir", "/exit", "/q"):
            return 0
        if texto == "/ayuda":
            print(AYUDA)
            continue
        if texto == "/nuevo":
            agente.reiniciar()
            print(f"{GRIS}Conversación reiniciada.{FIN}")
            continue
        if texto == "/herramientas":
            for h in REGISTRO.values():
                print(f"  {NEGRITA}{h.nombre}{FIN}: {h.descripcion}")
            continue
        cabecera_impresa = [False]
        ultimo_char_nl = [False]

        def al_delta(delta: str) -> None:
            if not delta:
                return
            if not cabecera_impresa[0]:
                if delta == "\n":
                    return
                print(f"\n{NEGRITA}{NOMBRE}{FIN} > ", end="", flush=True)
                cabecera_impresa[0] = True
            print(delta, end="", flush=True)
            ultimo_char_nl[0] = delta.endswith("\n")

        avisar_anterior = agente.avisar

        def avisar_texto(nombre: str, resumen: str) -> None:
            if cabecera_impresa[0]:
                if not ultimo_char_nl[0]:
                    print()
                cabecera_impresa[0] = False
                ultimo_char_nl[0] = True
            avisar_anterior(nombre, resumen)

        agente.avisar = avisar_texto
        try:
            if hasattr(llm, "completar_stream"):
                respuesta = agente.turno(texto, al_delta=al_delta)
            else:
                respuesta = agente.turno(texto)
        except ErrorLLM as e:
            if cabecera_impresa[0]:
                print()
            print(f"{ROJO}{e}{FIN}")
            continue
        except KeyboardInterrupt:
            print(f"\n{GRIS}(interrumpido){FIN}")
            continue
        finally:
            agente.avisar = avisar_anterior
        origen = getattr(agente, "ultimo_origen", None) or llm.ultimo
        via = f" {GRIS}[{origen}]{FIN}" if origen else ""
        if cabecera_impresa[0]:
            print(via if via else "")
        else:
            print(f"\n{NEGRITA}{NOMBRE}{FIN}{via} > {respuesta}")
        historial.agregar("usuario", texto, "terminal")
        historial.agregar("asistente", respuesta, "terminal")


def ya_en_marcha() -> int | None:
    """Devuelve el número de proceso de otro asistente en modo voz, si lo hay."""
    try:
        pid = int(ARCHIVO_PID.read_text())
        if pid == os.getpid():
            return None
        if ES_WINDOWS:
            os.kill(pid, 0)
            return pid
        orden = open(f"/proc/{pid}/cmdline", "rb").read()
    except (OSError, ValueError):
        return None
    return pid if b"asistente" in orden else None


def _ejecutar_sesion_voz(
    agente: Agente,
    llm: CadenaLLM,
    eventos,
    ui,
    chat,
    historial: Historial,
    servicio: bool = False,
) -> int:
    """Arranca el micrófono y ejecuta `SesionVoz` reutilizando UI, chat y eventos abiertos."""
    from .voz import ErrorVoz
    try:
        from .voz.escuchar import Microfono, transcribir
        from .voz.hablar import Voz, notificar
        from .voz.sesion import SesionVoz
        microfono = Microfono()
    except (ErrorVoz, ImportError) as e:
        print(f"{ROJO}No se pudo iniciar la voz: {e}{FIN}")
        if servicio:
            return 1
        print(f"{GRIS}Sigo en modo texto.{FIN}")
        return modo_texto(agente, llm)
    try:
        microfono.medir_ruido(0.6)          # mide el ambiente antes de la primera frase
    except Exception as e:                  # al iniciar sesión el audio puede no estar listo todavía
        print(f"{GRIS}(aún no pude medir el micrófono: {e}; lo haré al escuchar){FIN}")
    escritorio = "Windows" if ES_WINDOWS else os.getenv("XDG_CURRENT_DESKTOP", "?")
    print(f"{GRIS}Micrófono: {microfono.descripcion()} · oído: {VOZ_STT} · voz: {VOZ_TTS} ({VOZ_NOMBRE}) · "
          f"burbuja: {getattr(ui, 'modo', '') or 'no'} · escritorio: {escritorio}{FIN}")
    if servicio and not ui.activa:
        notificar(f"{NOMBRE} está listo", "Pulsa tu atajo para hablar.")
    return SesionVoz(
        agente,
        microfono,
        Voz(),
        transcribir,
        eventos,
        llm,
        ui=ui,
        teclado=not servicio,
        historial=historial,
        chat=chat,
    ).ejecutar()


def modo_live(agente: Agente, llm: CadenaLLM, servicio: bool = False) -> int:
    """Modo Skydive en tiempo real (Gemini Live full-duplex + visión).

    Si falta `GEMINI_API_KEY` o la conexión Live falla al arrancar, cae
    automáticamente al modo voz por turnos en streaming reutilizando la misma UI.
    """
    from .interfaz import puente
    from .voz import ErrorVoz
    from .voz.sesion import Eventos, conectar_entradas

    otro = ya_en_marcha()
    if otro:
        cmd_detener = "scripts\\apolo.bat detener" if ES_WINDOWS else "scripts/servicio.sh detener"
        print(f"{AMARILLO}{NOMBRE} ya está escuchando en segundo plano (proceso {otro}). Usa el atajo, "
              f"o detenlo con: {cmd_detener}{FIN}")
        return 0 if servicio else 1

    eventos = Eventos()
    conectar_entradas(eventos, teclado=not servicio)
    ui = puente.crear(
        al_clic=lambda: eventos.poner("voz"),
        al_fin_sesion=(lambda: eventos.poner("salir")) if servicio else None,
        al_chat=lambda: eventos.poner("abrir_chat"),
    )
    chat = puente.Chat(ARCHIVO_HISTORIAL, al_recibir=eventos.poner)
    historial = Historial(ARCHIVO_HISTORIAL)

    try:
        clave_gemini = os.getenv("GEMINI_API_KEY", "").strip()
        if clave_gemini:
            try:
                from .voz.live import SesionLive
                rc = SesionLive(
                    agente,
                    eventos,
                    ui=ui,
                    chat=chat,
                    historial=historial,
                    cerrar_ui=False,
                ).ejecutar()
            except (ErrorVoz, ImportError) as e:
                print(f"{ROJO}No se pudo iniciar el modo Live: {e}{FIN}")
                rc = 1
            if rc == 0:
                return 0
            print(f"{AMARILLO}Pasando a modo por turnos en streaming...{FIN}")
        else:
            print(f"{AMARILLO}Falta GEMINI_API_KEY para modo Live. Pasando a modo por turnos en streaming...{FIN}")

        return _ejecutar_sesion_voz(agente, llm, eventos, ui, chat, historial, servicio=servicio)
    except KeyboardInterrupt:
        print()
        return 0
    finally:
        ui.cerrar()
        chat.cerrar()


def modo_voz(agente: Agente, llm: CadenaLLM, servicio: bool = False, usar_live: bool = False) -> int:
    """Modo voz. Con servicio=True corre sin terminal: no lee el teclado y
    todo lo que tenga que decir sale por la burbuja."""
    if usar_live or config.VOZ_MODO == "live":
        return modo_live(agente, llm, servicio=servicio)

    otro = ya_en_marcha()
    if otro:
        cmd_detener = "scripts\\apolo.bat detener" if ES_WINDOWS else "scripts/servicio.sh detener"
        print(f"{AMARILLO}{NOMBRE} ya está escuchando en segundo plano (proceso {otro}). Usa el atajo, "
              f"o detenlo con: {cmd_detener}{FIN}")
        return 0 if servicio else 1
    try:
        from .interfaz import puente
        from .voz.sesion import Eventos, conectar_entradas
    except ImportError as e:
        print(f"{ROJO}No se pudo iniciar la voz: {e}{FIN}")
        if servicio:
            return 1
        print(f"{GRIS}Sigo en modo texto.{FIN}")
        return modo_texto(agente, llm)

    eventos = Eventos()
    conectar_entradas(eventos, teclado=not servicio)
    ui = puente.crear(al_clic=lambda: eventos.poner("voz"),
                      al_fin_sesion=(lambda: eventos.poner("salir")) if servicio else None,
                      al_chat=lambda: eventos.poner("abrir_chat"))
    chat = puente.Chat(ARCHIVO_HISTORIAL, al_recibir=eventos.poner)
    historial = Historial(ARCHIVO_HISTORIAL)
    try:
        return _ejecutar_sesion_voz(agente, llm, eventos, ui, chat, historial, servicio=servicio)
    except KeyboardInterrupt:
        print()
        return 0
    finally:
        ui.cerrar()
        chat.cerrar()


def probar_voz() -> int:
    """Comprueba cada pieza de la voz por separado y sugiere el umbral del micrófono."""
    from .voz import ErrorVoz
    from .voz.escuchar import FRECUENCIA, Microfono, transcribir
    from .voz.hablar import DE_ARCHIVO, EN_FLUJO, Voz, _disponible
    from .voz.texto import es_alucinacion

    print(f"{NEGRITA}1. Reproductor de audio{FIN}")
    reproductor = _disponible(EN_FLUJO) or _disponible(DE_ARCHIVO)
    print(f"   {reproductor[0] if reproductor else ROJO + 'ninguno: sudo pacman -S mpv' + FIN}")

    print(f"{NEGRITA}2. Voz ({VOZ_TTS}: {VOZ_NOMBRE}){FIN}")
    try:
        Voz().decir(f"Hola, soy {NOMBRE}. Si me escuchas, mi voz funciona.", estricto=True)
        print("   Enviado al altavoz. Si no sonó, revisa el volumen y la salida de audio del sistema.")
    except ErrorVoz as e:
        print(f"   {ROJO}{e}{FIN}")

    print(f"{NEGRITA}3. Micrófono{FIN}")
    try:
        mic = Microfono()
        print(f"   {mic.descripcion()}\n   Quédate en silencio 2 segundos…")
        ruido = mic.medir_ruido()
        print(f"   Ruido de fondo: {ruido:.0f}. Umbral sugerido: VOZ_UMBRAL={max(250, ruido * 3):.0f}")
        print(f"{NEGRITA}4. Reconocimiento ({VOZ_STT}){FIN}\n   Después del pitido di una frase…")
        mic.tono("inicio")
        audio = mic.grabar()
        mic.tono("fin")
        if audio is None:
            print(f"   {ROJO}No detecté voz. Baja VOZ_UMBRAL o revisa el micrófono.{FIN}")
            return 1
        print(f"   Grabé {len(audio) / FRECUENCIA:.1f} s. Transcribiendo…")
        texto = transcribir(audio)
    except ErrorVoz as e:
        print(f"   {ROJO}{e}{FIN}")
        return 1
    print(f"   Entendí: «{texto}»" + (f" {GRIS}(parece ruido){FIN}" if es_alucinacion(texto) else ""))
    Voz().decir(f"Entendí: {texto}")
    return 0


def main() -> int:
    opciones = argparse.ArgumentParser(
        prog="python -m asistente",
        description=f"{NOMBRE}, asistente de voz y pantalla en tiempo real",
    )
    opciones.add_argument("--voz", action="store_true", help="hablar y escuchar en vez de solo escribir")
    opciones.add_argument(
        "--live",
        action="store_true",
        help="modo Skydive en tiempo real (voz full-duplex + visión de pantalla con Gemini Live)",
    )
    opciones.add_argument("--servicio", action="store_true", help="modo voz en segundo plano, sin terminal")
    opciones.add_argument("--probar-voz", action="store_true", help="comprobar micrófono, reconocimiento y voz")
    args = opciones.parse_args()
    if args.servicio:                       # la salida va a un archivo: que se escriba línea a línea
        sys.stdout.reconfigure(line_buffering=True)
        sys.stderr.reconfigure(line_buffering=True)
    if args.probar_voz:
        return probar_voz()

    llm = CadenaLLM()
    if not llm.clientes:
        print(f"{ROJO}No hay claves de API. Copia .env.example a .env y pon al menos una.{FIN}")
        return 1
    agente = Agente(llm, confirmar, avisar)
    print(f"{NEGRITA}{NOMBRE}{FIN} — asistente de voz y pantalla en tiempo real. /ayuda para ver comandos.")
    print(f"{GRIS}Modelos: {' → '.join(llm.disponibles)}\nRegistro: {ARCHIVO_REGISTRO}{FIN}")
    if args.live:
        return modo_live(agente, llm, servicio=args.servicio)
    if args.voz or args.servicio:
        return modo_voz(agente, llm, servicio=args.servicio)
    return modo_texto(agente, llm)


if __name__ == "__main__":
    sys.exit(main())
