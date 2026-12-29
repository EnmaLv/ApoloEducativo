"""Herramientas de Apolo para ver y controlar cualquier ventana o aplicación en pantalla."""
from __future__ import annotations

from ..escritorio.accesibilidad import ElementoUI, TablaElementos, _normalizar, inspeccionar_ventana
from ..escritorio.accion import (
    AccionAbortada,
    clic_elemento,
    clic_punto,
    desplazar,
    escribir_texto,
    presionar_combinacion,
)
from ..escritorio.captura import Fotograma, capturar_pantalla
from ..registro import registrar
from . import herramienta

ULTIMO_FOTOGRAMA: Fotograma | None = None
ULTIMA_TABLA: TablaElementos | None = None


def _ventana_coincide(tabla: TablaElementos | None, ventana: str) -> bool:
    if tabla is None:
        return False
    if not ventana or not ventana.strip():
        return True
    v = _normalizar(ventana)
    return v in _normalizar(f"{tabla.ventana_titulo} {tabla.proceso}")


def _resolver_objetivo(objetivo: str, ventana: str = "") -> tuple[ElementoUI | None, TablaElementos]:
    global ULTIMA_TABLA
    if ULTIMA_TABLA is not None and _ventana_coincide(ULTIMA_TABLA, ventana):
        encontrado = ULTIMA_TABLA.buscar(objetivo)
        if encontrado is not None:
            return encontrado, ULTIMA_TABLA

    tabla = inspeccionar_ventana(ventana=ventana)
    ULTIMA_TABLA = tabla
    return tabla.buscar(objetivo), tabla


@herramienta(
    "ver_pantalla",
    "Observa la ventana activa (o la indicada en `ventana`), devuelve la lista numerada #1..#N "
    "de botones, enlaces y campos interactivos y adjunta una captura visual de la pantalla. "
    "Úsala antes de hacer clic o cuando necesites saber qué se muestra en pantalla.",
    {
        "ventana": {
            "type": "string",
            "description": "Nombre parcial opcional de la ventana o app (p. ej. 'YouTube', 'Chrome', 'Bloc de notas'). Vacío = ventana activa.",
        },
        "incluir_imagen": {
            "type": "boolean",
            "description": "Si es true (por defecto), adjunta captura JPEG además de la tabla #N.",
        },
    },
)
def ver_pantalla(ctx, ventana: str = "", incluir_imagen: bool = True) -> str | dict:
    global ULTIMO_FOTOGRAMA, ULTIMA_TABLA
    tabla = inspeccionar_ventana(ventana=ventana)
    ULTIMA_TABLA = tabla
    resumen = tabla.formatear()

    if incluir_imagen:
        try:
            fotograma = capturar_pantalla()
            ULTIMO_FOTOGRAMA = fotograma
            texto = (
                f"{resumen}\n"
                f"Captura adjunta: {fotograma.ancho}x{fotograma.alto} px "
                f"(pantalla física: {fotograma.ancho_real}x{fotograma.alto_real} px, "
                f"origen {fotograma.origen_x},{fotograma.origen_y})."
            )
            registrar(
                "pantalla_ver",
                ventana=tabla.ventana_titulo[:80],
                elementos=len(tabla.elementos),
                imagen=True,
                bytes=len(fotograma.jpeg),
            )
            return {"texto": texto, "_imagen_jpeg": fotograma.jpeg, "_fotograma": fotograma}
        except Exception as e:
            registrar("pantalla_ver", ventana=tabla.ventana_titulo[:80], elementos=len(tabla.elementos), imagen=False, error=str(e)[:120])
            return f"{resumen}\n(No se pudo capturar imagen de pantalla: {e})"

    registrar("pantalla_ver", ventana=tabla.ventana_titulo[:80], elementos=len(tabla.elementos), imagen=False)
    return resumen


@herramienta(
    "hacer_clic",
    "Hace clic sobre un elemento de la interfaz por su número '#N', nombre o título "
    "(p. ej. '#5', 'Buscar', 'primer video'), o por coordenadas (x, y) de la última captura.",
    {
        "objetivo": {
            "type": "string",
            "description": "ID '#N', nombre, título parcial o posición ordinal ('primer video', 'segundo botón').",
        },
        "x": {"type": "integer", "description": "Coordenada X en la última captura (si no se usa `objetivo`)."},
        "y": {"type": "integer", "description": "Coordenada Y en la última captura (si no se usa `objetivo`)."},
        "boton": {
            "type": "string",
            "enum": ["izquierdo", "derecho", "medio"],
            "description": "Botón del ratón (por defecto 'izquierdo').",
        },
        "doble": {"type": "boolean", "description": "True para hacer doble clic."},
        "ventana": {"type": "string", "description": "Ventana objetivo opcional si no es la activa."},
    },
)
def hacer_clic(
    ctx,
    objetivo: str = "",
    x: int | None = None,
    y: int | None = None,
    boton: str = "izquierdo",
    doble: bool = False,
    ventana: str = "",
) -> str:
    try:
        if objetivo and objetivo.strip():
            el, tabla = _resolver_objetivo(objetivo, ventana=ventana)
            if el is None:
                titulo = tabla.ventana_titulo or "la ventana activa"
                return (
                    f'No encontré el elemento "{objetivo}" en "{titulo}". '
                    "Usa ver_pantalla para inspeccionar los controles disponibles."
                )
            res = clic_elemento(el, boton=boton, doble=doble)
            registrar("pantalla_clic", objetivo=objetivo[:80], id=el.id, boton=boton, doble=doble)
            return res

        if x is not None and y is not None:
            if ULTIMO_FOTOGRAMA is not None:
                px, py = ULTIMO_FOTOGRAMA.a_pantalla(x, y)
            else:
                px, py = int(round(x)), int(round(y))
            res = clic_punto(px, py, boton=boton, doble=doble)
            registrar("pantalla_clic", x=px, y=py, boton=boton, doble=doble)
            return res

        res = clic_punto(None, None, boton=boton, doble=doble)
        registrar("pantalla_clic", posicion="actual", boton=boton, doble=doble)
        return res
    except (AccionAbortada, ValueError, RuntimeError) as e:
        return str(e)


@herramienta(
    "escribir_en_pantalla",
    "Escribe texto en el campo indicado por `objetivo` (o donde esté el cursor de texto actual), "
    "con opción de borrar antes y pulsar Enter al terminar.",
    {
        "texto": {"type": "string", "description": "Texto exacto a escribir."},
        "objetivo": {
            "type": "string",
            "description": "ID '#N' o nombre del campo de texto donde escribir (opcional).",
        },
        "presionar_enter": {"type": "boolean", "description": "Si es true, pulsa Enter al terminar."},
        "limpiar_antes": {"type": "boolean", "description": "Si es true, borra el contenido actual antes de escribir."},
        "ventana": {"type": "string", "description": "Ventana objetivo opcional."},
    },
    ["texto"],
)
def escribir_en_pantalla(
    ctx,
    texto: str,
    objetivo: str = "",
    presionar_enter: bool = False,
    limpiar_antes: bool = False,
    ventana: str = "",
) -> str:
    try:
        el: ElementoUI | None = None
        if objetivo and objetivo.strip():
            el, tabla = _resolver_objetivo(objetivo, ventana=ventana)
            if el is None:
                titulo = tabla.ventana_titulo or "la ventana activa"
                return (
                    f'No encontré el campo "{objetivo}" en "{titulo}". '
                    "Usa ver_pantalla para ubicar el campo."
                )
        res = escribir_texto(texto, el=el, limpiar=limpiar_antes, enter=presionar_enter)
        registrar(
            "pantalla_escribir",
            objetivo=objetivo[:80],
            longitud=len(texto),
            limpiar=limpiar_antes,
            enter=presionar_enter,
        )
        return res
    except (AccionAbortada, ValueError, RuntimeError) as e:
        return str(e)


@herramienta(
    "presionar_tecla",
    "Pulsa una tecla o combinación de teclado (p. ej. 'enter', 'escape', 'ctrl+t', 'ctrl+l', 'alt+izquierda', 'ctrl+shift+tab').",
    {
        "teclas": {
            "type": "string",
            "description": "Tecla o atajo separado por '+' (ej. 'enter', 'ctrl+t', 'alt+left', 'space').",
        },
    },
    ["teclas"],
)
def presionar_tecla(ctx, teclas: str) -> str:
    try:
        res = presionar_combinacion(teclas)
        registrar("pantalla_tecla", teclas=teclas[:40])
        return res
    except (AccionAbortada, ValueError, RuntimeError) as e:
        return str(e)


@herramienta(
    "desplazar_pantalla",
    "Desplaza (hace scroll) en la pantalla o sobre un elemento concreto hacia abajo, arriba, izquierda o derecha.",
    {
        "direccion": {
            "type": "string",
            "enum": ["abajo", "arriba", "izquierda", "derecha"],
            "description": "Dirección del desplazamiento (por defecto 'abajo').",
        },
        "cantidad": {
            "type": "integer",
            "description": "Cantidad de pasos de rueda (1 a 30, por defecto 4).",
        },
        "objetivo": {
            "type": "string",
            "description": "Elemento opcional '#N' o nombre sobre el cual situar el cursor antes de desplazar.",
        },
        "ventana": {"type": "string", "description": "Ventana objetivo opcional."},
    },
)
def desplazar_pantalla(
    ctx,
    direccion: str = "abajo",
    cantidad: int = 4,
    objetivo: str = "",
    ventana: str = "",
) -> str:
    try:
        d = _normalizar(direccion or "abajo")
        pasos = max(1, min(30, int(cantidad)))
        if d in ("abajo", "down"):
            dy, dx = -pasos, 0
        elif d in ("arriba", "up"):
            dy, dx = pasos, 0
        elif d in ("izquierda", "left"):
            dy, dx = 0, -pasos
        elif d in ("derecha", "right"):
            dy, dx = 0, pasos
        else:
            return f"Dirección no válida: '{direccion}'. Usa abajo, arriba, izquierda o derecha."

        x: int | None = None
        y: int | None = None
        if objetivo and objetivo.strip():
            el, _ = _resolver_objetivo(objetivo, ventana=ventana)
            if el is not None:
                x, y = el.centro()

        res = desplazar(dy_lineas=dy, dx_lineas=dx, x=x, y=y)
        registrar("pantalla_desplazar", direccion=d, cantidad=pasos, objetivo=objetivo[:80])
        return res
    except (AccionAbortada, ValueError, RuntimeError) as e:
        return str(e)
