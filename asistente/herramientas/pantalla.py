"""Herramientas de Apolo para ver y controlar cualquier ventana o aplicación en pantalla."""
from __future__ import annotations

import math
import time
import urllib.parse

from ..escritorio import accion as _accion_mod
from ..escritorio.accesibilidad import (
    ElementoUI,
    TablaElementos,
    _normalizar,
    buscar_campo_busqueda,
    enfocar_ventana as _enfocar_ventana_so,
    enfocar_ventana_y_pestana,
    es_ventana_navegador,
    inspeccionar_lienzo_paint,
    inspeccionar_ventana,
    ventana_activa_es_propia,
    ventana_esta_en_frente,
)
from ..escritorio.accion import (
    AccionAbortada,
    arrastrar_punto,
    clic_elemento,
    clic_punto,
    desplazar,
    dibujar_trazo,
    escribir_texto,
    presionar_combinacion,
)
from ..escritorio.captura import Fotograma, capturar_pantalla
from ..registro import registrar
from . import herramienta, sistema

ULTIMO_FOTOGRAMA: Fotograma | None = None
ULTIMA_TABLA: TablaElementos | None = None


def _preparar_foco_accion(ventana: str = "", es_barra_o_escritorio: bool = False) -> None:
    """Asegura que el foco esté en la ventana destino y nunca en el propio Chat de Apolo."""
    if es_barra_o_escritorio:
        return
    v = (ventana or "").strip()
    if v and _normalizar(v) not in ("barra de tareas", "taskbar", "escritorio", "desktop"):
        _accion_mod.FRENO.verificar()
        if _enfocar_ventana_so(v):
            time.sleep(0.05)
    elif not v and ventana_activa_es_propia():
        _accion_mod.FRENO.verificar()
        if _enfocar_ventana_so(""):
            time.sleep(0.05)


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
    encontrado = tabla.buscar(objetivo)
    if encontrado is None and not (ventana or "").strip():
        tabla_esc = inspeccionar_ventana(ventana="escritorio")
        enc_esc = tabla_esc.buscar(objetivo)
        if enc_esc is not None:
            ULTIMA_TABLA = tabla_esc
            return enc_esc, tabla_esc
    return encontrado, tabla


def _capturar_con_escala_1000(**kwargs) -> Fotograma:
    try:
        return capturar_pantalla(escala_1000=True, **kwargs)
    except TypeError:
        return capturar_pantalla(**kwargs)


def _asegurar_herramienta_dibujo_paint(ventana: str = "") -> None:
    """Si Paint quedó en modo Select/Selección, cambia a lápiz o pincel antes de arrastrar."""
    en_paint = "paint" in _normalizar(ventana) or (
        ULTIMA_TABLA is not None and "paint" in _normalizar(ULTIMA_TABLA.ventana_titulo)
    )
    if not en_paint:
        return
    _rect_l, estado_p = inspeccionar_lienzo_paint()
    est_norm = _normalizar(estado_p)
    if "select" in est_norm or "seleccion" in est_norm:
        tp = inspeccionar_ventana("Paint")
        herr_dibujo = (
            tp.buscar("Pencil")
            or tp.buscar("Lápiz")
            or tp.buscar("Brushes")
            or tp.buscar("Pinceles")
        )
        if herr_dibujo is not None:
            clic_elemento(herr_dibujo)
            time.sleep(0.05)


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
    if (
        ventana
        and ventana.strip()
        and getattr(inspeccionar_ventana, "__module__", "").endswith("accesibilidad")
        and not ventana_esta_en_frente(ventana)
    ):
        resumen += (
            "\n[NOTA: Esta ventana está en segundo plano; "
            "usa enfocar_ventana o hacer_clic para traerla al frente.]"
        )

    if incluir_imagen:
        try:
            fotograma = _capturar_con_escala_1000()
            ULTIMO_FOTOGRAMA = fotograma
            texto = (
                f"{resumen}\n"
                f"Captura adjunta: {fotograma.ancho}x{fotograma.alto} px "
                f"(pantalla física: {fotograma.ancho_real}x{fotograma.alto_real} px, "
                f"origen {fotograma.origen_x},{fotograma.origen_y})."
            )
            if getattr(fotograma, "escala_1000", False):
                texto += (
                    " Coordenadas (x, y) en escala 0..1000 sobre la captura "
                    "(0,0 arriba-izquierda; 500,500 centro; 1000,1000 abajo-derecha)."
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
    "enfocar_ventana",
    "Trae al frente una ventana abierta (ej. 'Brave', 'Bloc de notas', 'Desarrollo de Software') y, "
    "si se indica `pestana` (ej. 'primera pestaña', 'Desarrollo de Software', 'Trello'), "
    "hace clic visiblemente sobre esa pestaña para dejarla activa.",
    {
        "ventana": {
            "type": "string",
            "description": "Nombre parcial de la ventana o aplicación abierta (ej. 'Brave', 'Bloc de notas', 'Desarrollo de Software').",
        },
        "pestana": {
            "type": "string",
            "description": "Pestaña opcional a activar dentro de la ventana (ej. 'primera pestaña', 'Desarrollo de Software', 'Trello', '2').",
        },
    },
)
def enfocar_ventana(ctx, ventana: str = "", pestana: str = "") -> str:
    global ULTIMA_TABLA
    try:
        _accion_mod.FRENO.verificar()
        ok, msg, tabla, tab_el, atajo = enfocar_ventana_y_pestana(ventana=ventana, pestana=pestana)
        if not ok:
            registrar(
                "pantalla_enfocar",
                ventana=(ventana or "")[:60],
                pestana=(pestana or "")[:60],
                ok=False,
            )
            return msg

        if tab_el is not None:
            _accion_mod.FRENO.verificar()
            clic_elemento(tab_el)
            time.sleep(0.08)
        elif atajo:
            _accion_mod.FRENO.verificar()
            presionar_combinacion(atajo)
            time.sleep(0.08)

        tabla_final = inspeccionar_ventana()
        if tabla_final.ventana_titulo or tabla_final.elementos or tabla is None:
            ULTIMA_TABLA = tabla_final
        else:
            ULTIMA_TABLA = tabla
        registrar(
            "pantalla_enfocar",
            ventana=(ventana or "")[:60],
            pestana=(pestana or "")[:60],
            ok=True,
            clic_tab=tab_el is not None,
            atajo=atajo,
        )
        return f"{msg}\n{ULTIMA_TABLA.formatear(limite=35)}"
    except (AccionAbortada, ValueError, TypeError, RuntimeError) as e:
        return str(e)


@herramienta(
    "hacer_clic",
    "Hace clic sobre un elemento de la interfaz por su número '#N', nombre o título "
    "(p. ej. '#5', 'Buscar', 'primer video'), o por coordenadas (x, y) de la última captura. "
    "IMPORTANTE: Para iconos de la barra de tareas (ej. 'Brave', 'Windows', 'Inicio', 'Chrome', 'Explorador'), "
    "iconos del escritorio, botones, pestañas, enlaces o campos, pasa SIEMPRE `objetivo` con su nombre "
    "en lugar de estimar coordenadas (x, y).",
    {
        "objetivo": {
            "type": "string",
            "description": "ID '#N', nombre, título parcial o posición ordinal ('primer video', 'segundo botón').",
        },
        "x": {
            "type": "integer",
            "description": "Coordenada X en escala 0 a 1000 de la pantalla (0,0 esquina superior izquierda; 1000,1000 esquina inferior derecha).",
        },
        "y": {
            "type": "integer",
            "description": "Coordenada Y en escala 0 a 1000 de la pantalla (0,0 esquina superior izquierda; 1000,1000 esquina inferior derecha).",
        },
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
            if el is not None:
                es_tb_esc = el.nombre.endswith((" (barra de tareas)", " (escritorio)"))
                _preparar_foco_accion(ventana, es_barra_o_escritorio=es_tb_esc)
                res = clic_elemento(el, boton=boton, doble=doble)
                registrar("pantalla_clic", objetivo=objetivo[:80], id=el.id, boton=boton, doble=doble)
                return res
            if x is None or y is None:
                titulo = tabla.ventana_titulo or "la ventana activa"
                return (
                    f'No encontré el elemento "{objetivo}" en "{titulo}". '
                    "Usa ver_pantalla para inspeccionar los controles disponibles."
                )

        if x is not None and y is not None:
            _preparar_foco_accion(ventana)
            px, py = _a_pantalla(x, y)
            res = clic_punto(px, py, boton=boton, doble=doble)
            registrar("pantalla_clic", x=px, y=py, boton=boton, doble=doble)
            return res

        _preparar_foco_accion(ventana)
        res = clic_punto(None, None, boton=boton, doble=doble)
        registrar("pantalla_clic", posicion="actual", boton=boton, doble=doble)
        return res
    except (AccionAbortada, ValueError, TypeError, RuntimeError) as e:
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
        _preparar_foco_accion(ventana)
        el: ElementoUI | None = None
        tabla: TablaElementos | None = None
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
        titulo_dest = (tabla.ventana_titulo if tabla is not None else "") or (ventana or "").strip()
        if titulo_dest and isinstance(res, str) and res.startswith("Texto escrito"):
            base = res.rstrip(".")
            return f'{base} en ventana "{titulo_dest}".'
        return res
    except (AccionAbortada, ValueError, TypeError, RuntimeError) as e:
        return str(e)


@herramienta(
    "presionar_tecla",
    "Pulsa una tecla o combinación de teclado (p. ej. 'enter', 'escape', 'ctrl+t', 'ctrl+l', 'alt+izquierda', 'ctrl+shift+tab').",
    {
        "teclas": {
            "type": "string",
            "description": "Tecla o atajo separado por '+' (ej. 'enter', 'ctrl+t', 'alt+left', 'space').",
        },
        "ventana": {
            "type": "string",
            "description": "Ventana objetivo opcional donde enviar el atajo.",
        },
    },
    ["teclas"],
)
def presionar_tecla(ctx, teclas: str, ventana: str = "") -> str:
    try:
        _preparar_foco_accion(ventana)
        res = presionar_combinacion(teclas)
        registrar("pantalla_tecla", teclas=teclas[:40], ventana=ventana[:60])
        return res
    except (AccionAbortada, ValueError, TypeError, RuntimeError) as e:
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
        es_tb_esc = False
        if objetivo and objetivo.strip():
            el, _ = _resolver_objetivo(objetivo, ventana=ventana)
            if el is not None:
                es_tb_esc = el.nombre.endswith((" (barra de tareas)", " (escritorio)"))
                x, y = el.centro()

        _preparar_foco_accion(ventana, es_barra_o_escritorio=es_tb_esc)
        res = desplazar(dy_lineas=dy, dx_lineas=dx, x=x, y=y)
        registrar("pantalla_desplazar", direccion=d, cantidad=pasos, objetivo=objetivo[:80])
        return res
    except (AccionAbortada, ValueError, TypeError, RuntimeError) as e:
        return str(e)


def _a_pantalla(x: int | float, y: int | float) -> tuple[int, int]:
    acotar = getattr(_accion_mod, "acotar_a_pantalla", None)
    if ULTIMO_FOTOGRAMA is not None:
        f = ULTIMO_FOTOGRAMA
        fx, fy = float(x), float(y)
        if getattr(f, "escala_1000", False):
            if (
                (fx > 1050 or fy > 1050)
                and (0 <= fx <= f.ancho_real * 1.02 and 0 <= fy <= f.alto_real * 1.02)
            ):
                px = f.origen_x + round(fx)
                py = f.origen_y + round(fy)
            else:
                px = f.origen_x + round(fx * f.ancho_real / 1000.0)
                py = f.origen_y + round(fy * f.alto_real / 1000.0)
        elif (
            # Guarda para coordenadas ya expresadas en píxeles nativos de pantalla
            f.ancho > 0
            and f.alto > 0
            and (fx > f.ancho * 1.05 or fy > f.alto * 1.05)
            and (0 <= fx <= f.ancho_real * 1.02 and 0 <= fy <= f.alto_real * 1.02)
        ):
            px = f.origen_x + round(fx)
            py = f.origen_y + round(fy)
        else:
            px, py = f.a_pantalla(fx, fy)
        # Acotado estricto a los bordes del monitor físico
        if f.ancho_real > 0 and f.alto_real > 0:
            px = max(f.origen_x, min(f.origen_x + f.ancho_real - 1, int(px)))
            py = max(f.origen_y, min(f.origen_y + f.alto_real - 1, int(py)))
        elif callable(acotar):
            px, py = acotar(px, py)
        return int(px), int(py)

    px, py = int(round(float(x))), int(round(float(y)))
    return acotar(px, py) if callable(acotar) else (px, py)


@herramienta(
    "arrastrar_en_pantalla",
    "Arrastra el ratón desde (x1, y1) hasta (x2, y2) (o entre `desde_objetivo` y `hasta_objetivo`), "
    "dibuja un trazo continuo multipunto con `puntos=[[x1,y1],[x2,y2],...]`, o dibuja varios trazos "
    "separados con `trazos=[[[x1,y1],[x2,y2],...], [[x3,y3],[x4,y4],...]]` levantando el lápiz entre cada trazo "
    "para dibujar figuras de varias partes en Paint/pizarras, mover controles deslizantes o arrastrar elementos.",
    {
        "x1": {"type": "integer", "description": "Coordenada X inicial en escala 0 a 1000 de la pantalla (0,0 esquina superior izquierda; 1000,1000 esquina inferior derecha)."},
        "y1": {"type": "integer", "description": "Coordenada Y inicial en escala 0 a 1000 de la pantalla (0,0 esquina superior izquierda; 1000,1000 esquina inferior derecha)."},
        "x2": {"type": "integer", "description": "Coordenada X final en escala 0 a 1000 de la pantalla (0,0 esquina superior izquierda; 1000,1000 esquina inferior derecha)."},
        "y2": {"type": "integer", "description": "Coordenada Y final en escala 0 a 1000 de la pantalla (0,0 esquina superior izquierda; 1000,1000 esquina inferior derecha)."},
        "desde_objetivo": {
            "type": "string",
            "description": "ID '#N' o nombre del elemento origen (alternativa a x1, y1).",
        },
        "hasta_objetivo": {
            "type": "string",
            "description": "ID '#N' o nombre del elemento destino (alternativa a x2, y2).",
        },
        "puntos": {
            "type": "array",
            "description": "Lista de puntos [[x1, y1], [x2, y2], ...] en escala 0 a 1000 de la pantalla (0,0 esquina superior izquierda; 1000,1000 esquina inferior derecha) para dibujar un trazo continuo.",
            "items": {
                "type": "array",
                "items": {"type": "number"},
                "minItems": 2,
                "maxItems": 2,
            },
        },
        "trazos": {
            "type": "array",
            "description": "Lista de varios trazos separados [[[x1,y1],[x2,y2],...], [[x3,y3],[x4,y4],...]] en escala 0 a 1000 de la pantalla (0,0 esquina superior izquierda; 1000,1000 esquina inferior derecha); levanta el ratón entre cada trazo para dibujar figuras de varias partes en Paint sin conectarlas por error.",
            "items": {
                "type": "array",
                "items": {
                    "type": "array",
                    "items": {"type": "number"},
                    "minItems": 2,
                    "maxItems": 2,
                },
            },
        },
        "boton": {
            "type": "string",
            "enum": ["izquierdo", "derecho", "medio"],
            "description": "Botón del ratón (por defecto 'izquierdo').",
        },
        "pasos": {
            "type": "integer",
            "description": "Cantidad de pasos de interpolación para arrastre simple (por defecto 16).",
        },
        "ventana": {"type": "string", "description": "Ventana objetivo opcional si se usan objetivos '#N'."},
    },
)
def arrastrar_en_pantalla(
    ctx,
    x1: int | None = None,
    y1: int | None = None,
    x2: int | None = None,
    y2: int | None = None,
    desde_objetivo: str = "",
    hasta_objetivo: str = "",
    puntos: list[list[float]] | None = None,
    trazos: list[list[list[float]]] | None = None,
    boton: str = "izquierdo",
    pasos: int = 16,
    ventana: str = "",
) -> str:
    try:
        if trazos is not None:
            if not isinstance(trazos, (list, tuple)) or not trazos:
                return "Se requiere al menos 1 trazo con 2 puntos en `trazos`."
            trazos_fisicos: list[list[tuple[int, int]]] = []
            for trazo in trazos:
                if not isinstance(trazo, (list, tuple)) or len(trazo) < 2:
                    return "Cada trazo en `trazos` debe contener al menos 2 puntos [x, y]."
                pts_t: list[tuple[int, int]] = []
                for p in trazo:
                    if not isinstance(p, (list, tuple)) or len(p) != 2:
                        return "Cada punto de `trazos` debe ser una pareja [x, y]."
                    pts_t.append(_a_pantalla(p[0], p[1]))
                trazos_fisicos.append(pts_t)
            _preparar_foco_accion(ventana)
            _asegurar_herramienta_dibujo_paint(ventana)
            fn_trazos = getattr(_accion_mod, "dibujar_trazos", None)
            if callable(fn_trazos):
                res = fn_trazos(trazos_fisicos, boton=boton)
            else:
                for trazo_fis in trazos_fisicos:
                    _accion_mod.FRENO.verificar()
                    dibujar_trazo(trazo_fis, boton=boton)
                total_pts = sum(len(t) for t in trazos_fisicos)
                res = f"Trazos dibujados ({len(trazos_fisicos)} trazos, {total_pts} puntos)."
            registrar("pantalla_arrastrar", modo="trazos", cantidad=len(trazos_fisicos), boton=boton)
            return res

        if puntos is not None:
            if len(puntos) < 2:
                return "Se requieren al menos 2 puntos en `puntos` para dibujar un trazo."
            pts_fisicos: list[tuple[int, int]] = []
            for p in puntos:
                if not isinstance(p, (list, tuple)) or len(p) != 2:
                    return "Cada punto de `puntos` debe ser una pareja [x, y]."
                pts_fisicos.append(_a_pantalla(p[0], p[1]))
            _preparar_foco_accion(ventana)
            _asegurar_herramienta_dibujo_paint(ventana)
            res = dibujar_trazo(pts_fisicos, boton=boton)
            registrar("pantalla_arrastrar", modo="trazo", puntos=len(pts_fisicos), boton=boton)
            return res

        if desde_objetivo and desde_objetivo.strip():
            el1, tabla = _resolver_objetivo(desde_objetivo, ventana=ventana)
            if el1 is None:
                titulo = tabla.ventana_titulo or "la ventana activa"
                return (
                    f'No encontré el elemento origen "{desde_objetivo}" en "{titulo}". '
                    "Usa ver_pantalla para inspeccionar los controles disponibles."
                )
            px1, py1 = el1.centro()
        elif x1 is not None and y1 is not None:
            px1, py1 = _a_pantalla(x1, y1)
        else:
            return "Indica (x1, y1) / `desde_objetivo` y (x2, y2) / `hasta_objetivo`, o una lista `puntos`."

        if hasta_objetivo and hasta_objetivo.strip():
            el2, tabla = _resolver_objetivo(hasta_objetivo, ventana=ventana)
            if el2 is None:
                titulo = tabla.ventana_titulo or "la ventana activa"
                return (
                    f'No encontré el elemento destino "{hasta_objetivo}" en "{titulo}". '
                    "Usa ver_pantalla para inspeccionar los controles disponibles."
                )
            px2, py2 = el2.centro()
        elif x2 is not None and y2 is not None:
            px2, py2 = _a_pantalla(x2, y2)
        else:
            return "Indica también el destino (x2, y2) o `hasta_objetivo`."

        _preparar_foco_accion(ventana)
        _asegurar_herramienta_dibujo_paint(ventana)
        pasos_seg = max(1, min(100, int(pasos)))
        res = arrastrar_punto(px1, py1, px2, py2, boton=boton, pasos=pasos_seg)
        registrar(
            "pantalla_arrastrar",
            modo="arrastre",
            x1=px1,
            y1=py1,
            x2=px2,
            y2=py2,
            boton=boton,
        )
        return res
    except (AccionAbortada, ValueError, TypeError, RuntimeError) as e:
        return str(e)


def _deslizar_o_mover(px: int, py: int) -> None:
    """Desliza visiblemente el puntero si `deslizar_cursor` existe; si no, usa `mover_cursor`."""
    fn = getattr(_accion_mod, "deslizar_cursor", _accion_mod.mover_cursor)
    fn(int(px), int(py))


@herramienta(
    "mover_raton",
    "Desliza visiblemente el puntero del ratón hasta un elemento por su ID '#N', nombre u ordinal "
    "('primer video', 'Buscar'), o hasta las coordenadas (x, y) de la última captura, sin hacer clic. "
    "IMPORTANTE: Para iconos de la barra de tareas (ej. 'Brave', 'Windows', 'Inicio', 'Chrome', 'Explorador'), "
    "iconos del escritorio, botones, pestañas, enlaces o campos, pasa SIEMPRE `objetivo` con su nombre "
    "en lugar de estimar coordenadas (x, y).",
    {
        "objetivo": {
            "type": "string",
            "description": "ID '#N', nombre, título parcial o posición ordinal ('primer video', 'Buscar').",
        },
        "x": {
            "type": "integer",
            "description": "Coordenada X en escala 0 a 1000 de la pantalla (0,0 esquina superior izquierda; 1000,1000 esquina inferior derecha).",
        },
        "y": {
            "type": "integer",
            "description": "Coordenada Y en escala 0 a 1000 de la pantalla (0,0 esquina superior izquierda; 1000,1000 esquina inferior derecha).",
        },
        "ventana": {"type": "string", "description": "Ventana objetivo opcional si no es la activa."},
    },
)
def mover_raton(
    ctx,
    objetivo: str = "",
    x: int | None = None,
    y: int | None = None,
    ventana: str = "",
) -> str:
    try:
        if objetivo and objetivo.strip():
            el, tabla = _resolver_objetivo(objetivo, ventana=ventana)
            if el is not None:
                px, py = el.centro()
                _deslizar_o_mover(px, py)
                registrar("pantalla_mover", objetivo=objetivo[:80], id=el.id, x=px, y=py)
                return f'Cursor movido a #{el.id} "{el.nombre}" ({px}, {py}).'
            if x is None or y is None:
                titulo = tabla.ventana_titulo or "la ventana activa"
                return (
                    f'No encontré el elemento "{objetivo}" en "{titulo}". '
                    "Usa ver_pantalla para inspeccionar los controles disponibles."
                )

        if x is not None and y is not None:
            px, py = _a_pantalla(x, y)
            _deslizar_o_mover(px, py)
            registrar("pantalla_mover", x=px, y=py)
            return f"Cursor movido a ({px}, {py})."

        return "Indica un `objetivo` ('#N' o nombre) o coordenadas (x, y) para mover el ratón."
    except (AccionAbortada, ValueError, TypeError, RuntimeError) as e:
        return str(e)


_SITIOS_WEB: dict[str, tuple[str, str, str, str]] = {
    "youtube": (
        "youtube",
        "youtube.com",
        "https://www.youtube.com",
        "https://www.youtube.com/results?search_query={q}",
    ),
    "google": (
        "google",
        "google.com",
        "https://www.google.com",
        "https://www.google.com/search?q={q}",
    ),
    "wikipedia": (
        "wikipedia",
        "es.wikipedia.org",
        "https://es.wikipedia.org",
        "https://es.wikipedia.org/w/index.php?search={q}",
    ),
    "github": (
        "github",
        "github.com",
        "https://github.com",
        "https://github.com/search?q={q}",
    ),
    "amazon": (
        "amazon",
        "amazon.com",
        "https://www.amazon.com",
        "https://www.amazon.com/s?k={q}",
    ),
    "reddit": (
        "reddit",
        "reddit.com",
        "https://www.reddit.com",
        "https://www.reddit.com/search/?q={q}",
    ),
}


def _resolver_sitio_web(sitio: str) -> tuple[str, str, str, str]:
    """Devuelve `(clave_sitio, dominio, url_inicio, plantilla_fallback_url)`."""
    s = _normalizar(sitio)
    for pref in ("https://", "http://", "www."):
        if s.startswith(pref):
            s = s[len(pref):]
    s = s.strip("/")
    if not s or s in ("web", "internet", "navegador"):
        return ("", "", "https://www.google.com", "https://www.google.com/search?q={q}")
    if s in _SITIOS_WEB:
        return _SITIOS_WEB[s]
    base = s.split("/")[0]
    raiz = base.split(".")[0]
    if raiz in _SITIOS_WEB:
        return _SITIOS_WEB[raiz]
    if "." in base and " " not in base:
        return (raiz, base, f"https://{base}", "")
    return (s, f"{s}.com", f"https://www.{s}.com", "")


def _esta_en_sitio(tabla: TablaElementos, clave_sitio: str, dominio_sitio: str, valor_omni: str) -> bool:
    """Comprueba si la pestaña activa ya está en el sitio pedido usando la URL de omnibox cuando existe."""
    if not clave_sitio:
        return False
    if valor_omni:
        if dominio_sitio and dominio_sitio in valor_omni:
            return True
        url_parse = valor_omni if "://" in valor_omni else f"https://{valor_omni}"
        host = (urllib.parse.urlparse(url_parse).netloc or "").split(":")[0]
        etiquetas = [p for p in host.split(".") if p and p != "www"]
        return clave_sitio in etiquetas
    return clave_sitio in _normalizar(tabla.ventana_titulo)


@herramienta(
    "buscar_en_navegador",
    "Usa el navegador de forma visible como una persona: enfoca o abre el navegador, mueve el ratón "
    "hasta la barra de búsqueda de la página (YouTube, Google, Wikipedia, etc.) o la barra de direcciones, "
    "hace clic, escribe la consulta y pulsa Enter, devolviendo la lista actualizada #1..#N de resultados "
    "sin necesitar capturas lentas.",
    {
        "consulta": {
            "type": "string",
            "description": "Texto que se desea buscar en la web o en el sitio.",
        },
        "sitio": {
            "type": "string",
            "description": "Sitio donde buscar (ej. 'youtube', 'google', 'wikipedia', 'github', 'amazon' o un dominio). Vacío = buscar en la página actual o buscador predeterminado.",
        },
    },
    ["consulta"],
)
def buscar_en_navegador(ctx, consulta: str, sitio: str = "") -> str:
    global ULTIMA_TABLA
    consulta = (consulta or "").strip()
    if not consulta:
        return "Indica qué quieres buscar."

    try:
        _accion_mod.FRENO.verificar()
        sitio_norm = _normalizar(sitio)
        clave_sitio, dominio_sitio, url_inicio, plantilla_fallback = _resolver_sitio_web(sitio)
        es_buscador_generico = sitio_norm in ("", "google", "web", "internet", "navegador")

        # Paso 1: Enfocar navegador existente o abrir página de inicio del sitio
        abrio_nuevo = False
        tabla = inspeccionar_ventana()
        if not es_ventana_navegador(tabla):
            if _enfocar_ventana_so("navegador"):
                time.sleep(0.12)
                _accion_mod.FRENO.verificar()
                tabla = inspeccionar_ventana()
            if not es_ventana_navegador(tabla):
                _accion_mod.FRENO.verificar()
                res_abrir = sistema.abrir(ctx, url_inicio)
                if isinstance(res_abrir, str) and res_abrir.startswith(("BLOQUEADO", "URL inválida", "Falta ")):
                    return res_abrir
                abrio_nuevo = True
                espera_max = 3.2 if not es_buscador_generico else 2.0
                pasos_max = 16 if not es_buscador_generico else 10
                limite_apertura = time.monotonic() + espera_max
                for _ in range(pasos_max):
                    _accion_mod.FRENO.verificar()
                    time.sleep(0.2)
                    _accion_mod.FRENO.verificar()
                    _enfocar_ventana_so("navegador")
                    tabla = inspeccionar_ventana()
                    if es_ventana_navegador(tabla):
                        if es_buscador_generico:
                            break
                        omni_ab, tipo_ab = buscar_campo_busqueda(tabla, preferir_pagina=False)
                        val_ab = _normalizar(omni_ab.valor) if (omni_ab is not None and tipo_ab == "omnibox") else ""
                        campo_ab, tipo_cab = buscar_campo_busqueda(tabla, preferir_pagina=True)
                        if _esta_en_sitio(tabla, clave_sitio, dominio_sitio, val_ab) or (
                            tipo_cab == "pagina" and campo_ab is not None
                        ):
                            break
                    if time.monotonic() >= limite_apertura:
                        break

        # Guardia crítica: nunca pulsar Ctrl+L ni escribir en ventanas que no sean navegador (p. ej. explorer.exe / SearchHost)
        if not es_ventana_navegador(tabla):
            _accion_mod.FRENO.verificar()
            if plantilla_fallback:
                url_directa = plantilla_fallback.format(q=urllib.parse.quote_plus(consulta))
            elif dominio_sitio and not es_buscador_generico:
                url_directa = (
                    "https://www.google.com/search?q="
                    + urllib.parse.quote_plus(f"{consulta} site:{dominio_sitio}")
                )
            else:
                url_directa = (
                    "https://www.google.com/search?q="
                    + urllib.parse.quote_plus(consulta)
                )
            res_fb = sistema.abrir(ctx, url_directa)
            if isinstance(res_fb, str) and res_fb.startswith(("BLOQUEADO", "URL inválida", "Falta ")):
                return res_fb
            _accion_mod.FRENO.verificar()
            time.sleep(0.6)
            _accion_mod.FRENO.verificar()
            _enfocar_ventana_so("navegador")
            tabla_final = inspeccionar_ventana()
            ULTIMA_TABLA = tabla_final
            registrar(
                "pantalla_buscar_web",
                sitio=sitio_norm[:40],
                longitud=len(consulta),
                elementos=len(tabla_final.elementos),
                via="url_directa_fallback",
            )
            sufijo = f" en {sitio.strip()}." if sitio and sitio.strip() else "."
            return f'Búsqueda realizada: "{consulta}"{sufijo}\n{tabla_final.formatear(limite=35)}'

        # Paso 2: Si se pidió un sitio concreto y no estamos aún en él, navegar primero por omnibox
        titulo_norm = _normalizar(tabla.ventana_titulo)
        omni_actual, tipo_omni = buscar_campo_busqueda(tabla, preferir_pagina=False)
        valor_omni = _normalizar(omni_actual.valor) if (omni_actual is not None and tipo_omni == "omnibox") else ""
        ya_en_sitio = _esta_en_sitio(tabla, clave_sitio, dominio_sitio, valor_omni)
        campo_pag_actual, tipo_pag_actual = buscar_campo_busqueda(tabla, preferir_pagina=True)
        tiene_pag_tras_abrir = abrio_nuevo and tipo_pag_actual == "pagina" and campo_pag_actual is not None
        necesita_navegar = (
            (not es_buscador_generico)
            and bool(dominio_sitio)
            and (not ya_en_sitio)
            and (not tiene_pag_tras_abrir)
        )

        busqueda_enviada = False
        if necesita_navegar:
            _accion_mod.FRENO.verificar()
            titulo_previo = titulo_norm
            if omni_actual is not None and tipo_omni == "omnibox":
                escribir_texto(dominio_sitio, el=omni_actual, limpiar=True, enter=True)
            else:
                presionar_combinacion("ctrl+l")
                time.sleep(0.06)
                escribir_texto(dominio_sitio, limpiar=False, enter=True)

            campo_pag: ElementoUI | None = None
            encontro_campo_pag = False
            limite_nav = time.monotonic() + 2.0
            for _ in range(9):
                _accion_mod.FRENO.verificar()
                time.sleep(0.22)
                _accion_mod.FRENO.verificar()
                tabla = inspeccionar_ventana()
                cand_pag, tipo_c = buscar_campo_busqueda(tabla, preferir_pagina=True)
                omni_post, tipo_op = buscar_campo_busqueda(tabla, preferir_pagina=False)
                omni_val = _normalizar(omni_post.valor) if (omni_post is not None and tipo_op == "omnibox") else ""
                en_sitio_post = _esta_en_sitio(tabla, clave_sitio, dominio_sitio, omni_val)
                titulo_cambio = _normalizar(tabla.ventana_titulo) != titulo_previo
                if tipo_c == "pagina" and cand_pag is not None and (en_sitio_post or titulo_cambio):
                    campo_pag = cand_pag
                    encontro_campo_pag = True
                    break
                if time.monotonic() >= limite_nav:
                    break

            if encontro_campo_pag and campo_pag is not None:
                escribir_texto(consulta, el=campo_pag, limpiar=True, enter=True)
                busqueda_enviada = True
            elif plantilla_fallback or dominio_sitio:
                texto_fb = (
                    plantilla_fallback.format(q=urllib.parse.quote_plus(consulta))
                    if plantilla_fallback
                    else f"{consulta} site:{dominio_sitio}"
                )
                omni_fb, tipo_fb = buscar_campo_busqueda(tabla, preferir_pagina=False)
                if omni_fb is not None and tipo_fb == "omnibox":
                    escribir_texto(texto_fb, el=omni_fb, limpiar=True, enter=True)
                else:
                    presionar_combinacion("ctrl+l")
                    time.sleep(0.06)
                    escribir_texto(texto_fb, limpiar=False, enter=True)
                busqueda_enviada = True

        # Paso 3: Ya estamos en el sitio (o búsqueda general en página actual / buscador)
        if not busqueda_enviada:
            _accion_mod.FRENO.verificar()
            if sitio_norm in ("google", "web", "internet", "navegador"):
                titulo_sin_chrome = _normalizar(tabla.ventana_titulo).replace("google chrome", "")
                preferir_pag = "google" in titulo_sin_chrome or "google.com" in valor_omni
            else:
                preferir_pag = True

            campo, _tipo_campo = buscar_campo_busqueda(tabla, preferir_pagina=preferir_pag)
            if campo is not None:
                escribir_texto(consulta, el=campo, limpiar=True, enter=True)
            else:
                presionar_combinacion("ctrl+l")
                time.sleep(0.06)
                if plantilla_fallback and not es_buscador_generico:
                    texto_destino = plantilla_fallback.format(q=urllib.parse.quote_plus(consulta))
                elif dominio_sitio and not es_buscador_generico:
                    texto_destino = f"{consulta} site:{dominio_sitio}"
                else:
                    texto_destino = consulta
                escribir_texto(texto_destino, limpiar=False, enter=True)

        # Paso 4: Actualizar la tabla UIA #1..#N sin capturas lentas
        _accion_mod.FRENO.verificar()
        time.sleep(0.55)
        _accion_mod.FRENO.verificar()
        tabla_final = inspeccionar_ventana()
        ULTIMA_TABLA = tabla_final
        registrar(
            "pantalla_buscar_web",
            sitio=sitio_norm[:40],
            longitud=len(consulta),
            elementos=len(tabla_final.elementos),
        )
        sufijo = f" en {sitio.strip()}." if sitio and sitio.strip() else "."
        return f'Búsqueda realizada: "{consulta}"{sufijo}\n{tabla_final.formatear(limite=35)}'
    except (AccionAbortada, ValueError, TypeError, RuntimeError) as e:
        return str(e)


_COLORES_PAINT: dict[str, tuple[str, ...]] = {
    "red": ("Red", "Rojo"),
    "rojo": ("Red", "Rojo"),
    "dark red": ("Dark red", "Rojo oscuro", "Red", "Rojo"),
    "rojo oscuro": ("Dark red", "Rojo oscuro", "Red", "Rojo"),
    "indigo": ("Indigo", "Índigo", "Blue-gray", "Azul grisáceo", "Blue", "Azul"),
    "azul": ("Indigo", "Índigo", "Blue", "Azul", "Turquoise", "Turquesa"),
    "blue": ("Indigo", "Índigo", "Blue", "Azul", "Turquoise", "Turquesa"),
    "green": ("Green", "Verde"),
    "verde": ("Green", "Verde"),
    "orange": ("Orange", "Naranja"),
    "naranja": ("Orange", "Naranja"),
    "purple": ("Purple", "Púrpura", "Morado", "Lavender", "Lavanda"),
    "morado": ("Purple", "Púrpura", "Morado", "Lavender", "Lavanda"),
    "purpura": ("Purple", "Púrpura", "Morado", "Lavender", "Lavanda"),
    "turquoise": ("Turquoise", "Turquesa", "Light turquoise", "Cyan"),
    "turquesa": ("Turquoise", "Turquesa", "Light turquoise", "Cyan"),
    "gold": ("Gold", "Oro", "Yellow", "Amarillo"),
    "oro": ("Gold", "Oro", "Yellow", "Amarillo"),
    "yellow": ("Yellow", "Amarillo", "Gold", "Oro"),
    "amarillo": ("Yellow", "Amarillo", "Gold", "Oro"),
    "gray": ("Gray", "Gris", "Gray-50%", "Gray-25%", "Black", "Negro"),
    "gris": ("Gray", "Gris", "Gray-50%", "Gray-25%", "Black", "Negro"),
    "black": ("Black", "Negro"),
    "negro": ("Black", "Negro"),
}

_PALETA_DEFECTO_PAINT: tuple[str, ...] = ("Indigo", "Green", "Orange", "Purple", "Turquoise", "Dark red")


def _buscar_herr_paint(tabla_p: TablaElementos, *candidatos: str) -> ElementoUI | None:
    """Busca un botón/herramienta nativo de Paint priorizando coincidencia exacta normalizada."""
    if tabla_p is None or not tabla_p.elementos:
        return None
    objetivos = [_normalizar(c) for c in candidatos if c and c.strip()]
    if not objetivos:
        return None
    for obj in objetivos:
        for el in tabla_p.elementos.values():
            if el.nombre.endswith((" (barra de tareas)", " (escritorio)")):
                continue
            if _normalizar(el.nombre) == obj:
                return el
    for cand in candidatos:
        if not cand or not cand.strip():
            continue
        el = tabla_p.buscar(cand)
        if el is not None and not el.nombre.endswith((" (barra de tareas)", " (escritorio)")):
            return el
    return None


@herramienta(
    "crear_mapa_mental_paint",
    "Crea un mapa mental, mapa conceptual o diagrama limpio en Microsoft Paint usando sus herramientas nativas "
    "(Formas: rectángulo redondeado y líneas conectoras, paleta de Colores y herramienta Texto 'A') dentro del "
    "lienzo blanco detectado.",
    {
        "tema_central": {
            "type": "string",
            "description": "Título corto del nodo central (ej. 'IA Moderna').",
        },
        "nodos": {
            "type": "array",
            "description": "Lista de 2 a 6 ramas conectadas al tema central.",
            "items": {
                "type": "object",
                "properties": {
                    "titulo": {"type": "string", "description": "Título corto de la rama."},
                    "color": {
                        "type": "string",
                        "description": "Color opcional (Indigo, Red, Green, Orange, Purple, Turquoise, Gold).",
                    },
                    "destacado": {
                        "type": "boolean",
                        "description": "Si es true, dibuja doble borde resaltado.",
                    },
                },
                "required": ["titulo"],
            },
        },
        "limpiar_antes": {
            "type": "boolean",
            "description": "Si es true (por defecto), limpia el lienzo antes de dibujar el mapa.",
        },
    },
    ["tema_central", "nodos"],
)
def crear_mapa_mental_paint(
    ctx,
    tema_central: str,
    nodos: list[dict],
    limpiar_antes: bool = True,
) -> str:
    global ULTIMA_TABLA
    tema_limpio = str(tema_central or "").strip()[:34]
    if not tema_limpio:
        return "Indica un `tema_central` para crear el mapa mental."

    ramas: list[dict] = []
    for item in (nodos or [])[:6]:
        if isinstance(item, dict):
            tit = str(item.get("titulo") or item.get("title") or "").strip()[:34]
            if not tit:
                continue
            ramas.append({
                "titulo": tit,
                "color": str(item.get("color") or "").strip(),
                "destacado": bool(item.get("destacado", False)),
            })
        elif isinstance(item, str) and item.strip():
            ramas.append({"titulo": item.strip()[:34], "color": "", "destacado": False})

    if not ramas:
        return "Indica al menos 2 ramas en `nodos` para crear el mapa mental."

    try:
        _accion_mod.FRENO.verificar()
        if not _enfocar_ventana_so("Paint"):
            sistema.abrir_aplicacion(ctx, "Paint")
            time.sleep(0.8)
            _accion_mod.FRENO.verificar()
            _enfocar_ventana_so("Paint")

        tabla_p = inspeccionar_ventana("Paint")
        ULTIMA_TABLA = tabla_p

        rect_lienzo, _ = inspeccionar_lienzo_paint()
        if not rect_lienzo or rect_lienzo[0] < 0 or rect_lienzo[1] < 0:
            time.sleep(0.15)
            tabla_p = inspeccionar_ventana("Paint")
            ULTIMA_TABLA = tabla_p
            rect_lienzo, _ = inspeccionar_lienzo_paint()
        if (
            rect_lienzo
            and rect_lienzo[0] >= 0
            and rect_lienzo[1] >= 0
            and rect_lienzo[2] >= 300
            and rect_lienzo[3] >= 240
        ):
            lx, ly, lw, lh = rect_lienzo
        else:
            lx, ly, lw, lh = (260, 210, 1380, 720)

        def _clic_herr_paint(*candidatos: str) -> bool:
            el = _buscar_herr_paint(tabla_p, *candidatos)
            if el is None:
                return False
            _accion_mod.FRENO.verificar()
            clic_elemento(el)
            time.sleep(0.05)
            return True

        if limpiar_antes:
            _accion_mod.FRENO.verificar()
            clic_punto(lx + lw // 2, ly + lh // 2)
            presionar_combinacion("ctrl+a")
            time.sleep(0.05)
            presionar_combinacion("delete")
            time.sleep(0.06)

        cx = lx + lw // 2
        cy = ly + lh // 2
        cw = min(230, max(140, lw // 5))
        ch = min(84, max(54, lh // 7))
        cx1, cy1 = cx - cw // 2, cy - ch // 2
        cx2, cy2 = cx + cw // 2, cy + ch // 2

        bw = min(210, max(130, lw // 6))
        bh = min(74, max(48, lh // 8))
        rx = lw * 0.31
        ry = lh * 0.31

        angulos_por_n = {
            1: [0],
            2: [-180, 0],
            3: [-145, -35, 90],
            4: [-145, -35, 145, 35],
            5: [-145, -35, 0, 145, 35],
            6: [-145, -35, 180, 0, 145, 35],
        }
        angulos = angulos_por_n.get(len(ramas), [-145, -35, 180, 0, 145, 35][:len(ramas)])

        min_cx = lx + 25 + bw // 2
        max_cx = lx + lw - 25 - bw // 2
        min_cy = ly + 25 + bh // 2
        max_cy = ly + lh - 25 - bh // 2

        nodos_geo: list[dict] = []
        for idx, rama in enumerate(ramas):
            rad = math.radians(angulos[idx])
            nx = max(min_cx, min(max_cx, round(cx + rx * math.cos(rad))))
            ny = max(min_cy, min(max_cy, round(cy + ry * math.sin(rad))))
            bx1, by1 = nx - bw // 2, ny - bh // 2
            bx2, by2 = nx + bw // 2, ny + bh // 2
            color_def = _PALETA_DEFECTO_PAINT[idx % len(_PALETA_DEFECTO_PAINT)]
            color_req = rama["color"] or color_def
            col_aliases = _COLORES_PAINT.get(_normalizar(color_req), (color_req, color_def))
            nodos_geo.append({
                "titulo": rama["titulo"],
                "destacado": rama["destacado"],
                "col_aliases": col_aliases,
                "nx": nx,
                "ny": ny,
                "rect": (bx1, by1, bx2, by2),
            })

        # 1) Líneas conectoras con herramienta nativa Line
        _clic_herr_paint("Line", "Línea")
        _clic_herr_paint("Gray", "Gris", "Black", "Negro")
        for ng in nodos_geo:
            dx = ng["nx"] - cx
            dy = ng["ny"] - cy
            dist = math.hypot(dx, dy) or 1.0
            ux, uy = dx / dist, dy / dist
            t_c = min(
                (cw / 2.0) / abs(ux) if abs(ux) > 1e-6 else 1e9,
                (ch / 2.0) / abs(uy) if abs(uy) > 1e-6 else 1e9,
            )
            t_b = min(
                (bw / 2.0) / abs(ux) if abs(ux) > 1e-6 else 1e9,
                (bh / 2.0) / abs(uy) if abs(uy) > 1e-6 else 1e9,
            )
            sx = round(cx + ux * (t_c + 2))
            sy = round(cy + uy * (t_c + 2))
            ex = round(ng["nx"] - ux * (t_b + 2))
            ey = round(ng["ny"] - uy * (t_b + 2))
            _accion_mod.FRENO.verificar()
            arrastrar_punto(sx, sy, ex, ey, pasos=10)
            _clic_herr_paint("Line", "Línea")

        # 2) Cajas de nodos con Rounded rectangle y paleta de colores
        _clic_herr_paint("Rounded rectangle", "Rectángulo redondeado", "Rectangle", "Rectángulo")
        _clic_herr_paint("Red", "Rojo")
        _accion_mod.FRENO.verificar()
        arrastrar_punto(cx1, cy1, cx2, cy2, pasos=10)
        _clic_herr_paint("Red", "Rojo")
        _accion_mod.FRENO.verificar()
        arrastrar_punto(cx1 - 4, cy1 - 4, cx2 + 4, cy2 + 4, pasos=10)
        _clic_herr_paint("Red", "Rojo")

        for ng in nodos_geo:
            bx1, by1, bx2, by2 = ng["rect"]
            col_aliases = ng["col_aliases"]
            _clic_herr_paint(*col_aliases)
            _accion_mod.FRENO.verificar()
            arrastrar_punto(bx1, by1, bx2, by2, pasos=10)
            _clic_herr_paint(*col_aliases)
            if ng["destacado"]:
                _accion_mod.FRENO.verificar()
                arrastrar_punto(bx1 - 4, by1 - 4, bx2 + 4, by2 + 4, pasos=10)
                _clic_herr_paint(*col_aliases)

        # 3) Etiquetas nítidas con herramienta nativa Text ('A')
        _clic_herr_paint("Text", "Texto")
        cajas_texto: list[tuple[str, int, int, int, int, tuple[str, ...]]] = [
            (tema_limpio, cx1, cy1, cx2, cy2, ("Red", "Rojo")),
        ]
        for ng in nodos_geo:
            bx1, by1, bx2, by2 = ng["rect"]
            cajas_texto.append((ng["titulo"], bx1, by1, bx2, by2, ng["col_aliases"]))

        for texto_nodo, x1, y1, x2, y2, col_aliases in cajas_texto:
            _accion_mod.FRENO.verificar()
            _clic_herr_paint(*col_aliases)
            arrastrar_punto(x1 + 10, y1 + 14, x2 - 10, y2 - 8, pasos=6)
            time.sleep(0.08)
            escribir_texto(str(texto_nodo).strip()[:34], enter=False)
            time.sleep(0.05)
            _clic_herr_paint("Text", "Texto")

        # 4) Dejar Paint listo en modo pincel/lápiz (nunca en Select ni Text)
        _clic_herr_paint("Brushes", "Pinceles", "Pencil", "Lápiz")
        registrar("paint_mapa_mental", nodos=len(ramas))
        return f'Mapa mental "{tema_limpio}" creado en Paint con {len(ramas)} ramas usando formas, colores y texto.'
    except (AccionAbortada, ValueError, TypeError, RuntimeError) as e:
        return str(e)
