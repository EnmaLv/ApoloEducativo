"""Inspección de elementos interactivos #1..#N (UI Automation en Windows, AT-SPI/Hyprland en Linux)."""
from __future__ import annotations

import collections
import ctypes
import json
import os
import re
import shutil
import subprocess
import time
import unicodedata
from dataclasses import dataclass, field

from ..config import ES_WINDOWS, entorno_limpio
from .captura import asegurar_dpi

_ROLES_UIA: dict[str, str] = {
    "ButtonControl": "Botón",
    "HyperlinkControl": "Enlace",
    "EditControl": "Campo de texto",
    "ComboBoxControl": "Lista desplegable",
    "MenuItemControl": "Menú",
    "TabItemControl": "Pestaña",
    "ListItemControl": "Elemento",
    "CheckBoxControl": "Casilla",
    "RadioButtonControl": "Opción",
    "SliderControl": "Deslizador",
    "TreeItemControl": "Árbol",
    "DataItemControl": "Dato",
}

_CONTROLES_CAMPO_TEXTO = {"EditControl", "ComboBoxControl"}
_CONTROLES_CON_VALOR = {"EditControl", "ComboBoxControl", "SliderControl"}

_ORDINALES: dict[str, int] = {
    "primero": 0, "primer": 0, "primera": 0, "1ro": 0, "1er": 0, "1ra": 0, "first": 0,
    "segundo": 1, "segunda": 1, "2do": 1, "2da": 1, "second": 1,
    "tercero": 2, "tercer": 2, "tercera": 2, "3ro": 2, "3er": 2, "3ra": 2, "third": 2,
    "cuarto": 3, "cuarta": 3, "4to": 3, "4ta": 3, "fourth": 3,
    "quinto": 4, "quinta": 4, "5to": 4, "5ta": 4, "fifth": 4,
}

_ARTICULOS = {"el", "la", "los", "las", "al", "del", "un", "una", "en", "de"}
_STOPWORDS = _ARTICULOS | {"por", "para", "con", "clic", "click", "pulsar", "abrir"}

_ALIAS_ROLES_ESTRICTO: dict[str, set[str]] = {
    "boton": {"boton"},
    "button": {"boton"},
    "enlace": {"enlace"},
    "link": {"enlace"},
    "vinculo": {"enlace"},
    "campo": {"campo de texto", "lista desplegable"},
    "cuadro": {"campo de texto", "lista desplegable"},
    "buscador": {"campo de texto", "lista desplegable"},
    "input": {"campo de texto", "lista desplegable"},
    "texto": {"campo de texto"},
    "pestana": {"pestana"},
    "tab": {"pestana"},
    "menu": {"menu"},
    "casilla": {"casilla"},
    "checkbox": {"casilla"},
    "opcion": {"opcion", "menu", "elemento"},
    "radio": {"opcion"},
    "desplegable": {"lista desplegable"},
    "selector": {"lista desplegable"},
    "deslizador": {"deslizador"},
    "slider": {"deslizador"},
}

_ALIAS_CONTENIDO = {"video", "resultado", "resultados", "tarjeta", "cancion", "noticia", "item", "elemento"}

_ALIAS_VENTANAS: dict[str, tuple[str, ...]] = {
    "bloc de notas": ("bloc de notas", "notepad"),
    "notepad": ("notepad", "bloc de notas"),
    "calculadora": ("calculadora", "calculator", "calc"),
    "explorador": ("explorador", "explorer"),
    "chrome": ("chrome", "google chrome"),
    "edge": ("edge", "msedge", "microsoft edge"),
    "firefox": ("firefox", "mozilla firefox"),
    "navegador": ("chrome", "msedge", "firefox", "brave", "opera"),
}


def _normalizar(texto: str) -> str:
    """Minúsculas, sin tildes ni espacios repetidos."""
    if not texto:
        return ""
    descompuesto = unicodedata.normalize("NFD", str(texto))
    sin_tildes = "".join(c for c in descompuesto if unicodedata.category(c) != "Mn")
    return " ".join(sin_tildes.lower().split())


@dataclass
class ElementoUI:
    """Control interactivo detectado en la interfaz gráfica."""

    id: int
    rol: str
    nombre: str
    valor: str
    rect: tuple[int, int, int, int]
    habilitado: bool = True
    es_password: bool = False
    _nativo: object = field(default=None, repr=False)

    def centro(self) -> tuple[int, int]:
        x, y, ancho, alto = self.rect
        return (x + ancho // 2, y + alto // 2)


class TablaElementos:
    """Índice #1..#N de elementos visibles de una ventana con formateo y búsqueda difusa."""

    def __init__(
        self,
        ventana_titulo: str = "",
        proceso: str = "",
        rect_ventana: tuple[int, int, int, int] | None = None,
        elementos: dict[int, ElementoUI] | None = None,
        truncada: bool = False,
    ) -> None:
        self.ventana_titulo = ventana_titulo
        self.proceso = proceso
        self.rect_ventana = rect_ventana
        self.elementos: dict[int, ElementoUI] = dict(elementos) if elementos else {}
        self.truncada = truncada

    def formatear(self, limite: int = 80) -> str:
        """Devuelve un resumen compacto y seguro (nunca expone contraseñas) para el LLM."""
        titulo = self.ventana_titulo or "(sin título)"
        proc = f" ({self.proceso})" if self.proceso else ""
        lineas = [f"Ventana: {titulo}{proc}"]
        if not self.elementos:
            lineas.append("(Sin elementos interactivos detectados)")
            return "\n".join(lineas)

        ordenados = [self.elementos[k] for k in sorted(self.elementos)]
        mostrar = ordenados[: max(1, limite)]
        for el in mostrar:
            x, y, w, h = el.rect
            nombre_limpio = " ".join((el.nombre or "").split())[:80]
            parte = f'#{el.id} [{el.rol}] "{nombre_limpio}"'
            if el.es_password:
                parte += " [campo protegido]"
            elif el.valor and el.valor.strip():
                val_limpio = " ".join(el.valor.split())[:60]
                if _normalizar(val_limpio) != _normalizar(nombre_limpio):
                    parte += f' valor="{val_limpio}"'
            parte += f" ({x},{y} {w}x{h})"
            if not el.habilitado:
                parte += " [deshabilitado]"
            lineas.append(parte)

        if self.truncada or len(ordenados) > len(mostrar):
            lineas.append(
                f"... ({len(ordenados)} elementos detectados; mostrando primeros {len(mostrar)})"
            )
        return "\n".join(lineas)

    def _buscar_por_ordinal(self, consulta_norm: str) -> ElementoUI | None:
        tokens = re.findall(r"[a-z0-9]+", consulta_norm)
        while tokens and tokens[0] in _ARTICULOS:
            tokens.pop(0)
        if not tokens or tokens[0] not in _ORDINALES:
            return None

        indice = _ORDINALES[tokens[0]]
        resto = [t for t in tokens[1:] if t not in _ARTICULOS]
        ordenados = [self.elementos[k] for k in sorted(self.elementos)]
        if not ordenados:
            return None

        if not resto:
            return ordenados[indice] if indice < len(ordenados) else None

        primero_resto = resto[0]
        extras = resto[1:]

        # 1) Rol explícito de UI: "segundo botón", "primer enlace", "primer campo"
        if primero_resto in _ALIAS_ROLES_ESTRICTO:
            roles_ok = _ALIAS_ROLES_ESTRICTO[primero_resto]
            candidatos = [e for e in ordenados if _normalizar(e.rol) in roles_ok]
            if extras:
                filtrados = [
                    e for e in candidatos
                    if all(t in _normalizar(e.nombre) for t in extras)
                ]
                if filtrados:
                    candidatos = filtrados
            return candidatos[indice] if indice < len(candidatos) else None

        # 2) Palabra de contenido: "primer video", "segundo resultado", "primer elemento"
        if primero_resto in _ALIAS_CONTENIDO:
            if extras:
                con_extras = [
                    e for e in ordenados
                    if all(t in _normalizar(e.nombre) for t in extras)
                ]
                enlaces_con_extras = [
                    e for e in con_extras if _normalizar(e.rol) in {"enlace", "elemento"}
                ]
                candidatos = enlaces_con_extras or con_extras
                return candidatos[indice] if indice < len(candidatos) else None

            if primero_resto == "elemento":
                return ordenados[indice] if indice < len(ordenados) else None

            enlaces = [
                e for e in ordenados
                if _normalizar(e.rol) in {"enlace", "elemento"} and len(e.nombre.strip()) >= 3
            ]
            if enlaces:
                # Si hay resultados descriptivos (p. ej. títulos de video), preferirlos sobre enlaces de 1-2 chars
                descriptivos = [e for e in enlaces if len(e.nombre.strip()) >= 6]
                candidatos = descriptivos if len(descriptivos) > indice else enlaces
                return candidatos[indice] if indice < len(candidatos) else None
            return ordenados[indice] if indice < len(ordenados) else None

        # 3) Ordinal + palabras clave libres: "segundo tutorial rust"
        candidatos = [
            e for e in ordenados
            if all(t in _normalizar(f"{e.rol} {e.nombre}") for t in resto)
        ]
        return candidatos[indice] if indice < len(candidatos) else None

    def buscar(self, consulta: str) -> ElementoUI | None:
        """Resuelve '#5', '5', 'elemento 5', ordinales ('primer video') o nombre difuso."""
        if not consulta or not self.elementos:
            return None

        texto = consulta.strip()
        if not texto:
            return None

        # 1) Búsqueda directa por ID (#5, 5, elemento 5)
        m = re.fullmatch(r"(?:#\s*|elemento\s*#?\s*|n[uú]mero\s*#?\s*)?(\d+)", texto, re.IGNORECASE)
        if m:
            return self.elementos.get(int(m.group(1)))

        q_norm = _normalizar(texto)
        if not q_norm:
            return None

        # 2) Ordinales en español/inglés ("primer video", "segundo botón", "tercer enlace")
        ordinal_hit = self._buscar_por_ordinal(q_norm)
        if ordinal_hit is not None:
            return ordinal_hit

        # 3) Puntuación insensible a mayúsculas/tildes sobre nombre y rol+nombre
        tokens_crudos = re.findall(r"[a-z0-9]+", q_norm)
        q_tokens = [t for t in tokens_crudos if t not in _STOPWORDS] or tokens_crudos
        if not q_tokens:
            return None

        mejor: ElementoUI | None = None
        mejor_puntaje = 0.0

        for el in self.elementos.values():
            n_norm = _normalizar(el.nombre)
            r_norm = _normalizar(el.rol)
            comb = f"{r_norm} {n_norm}".strip()
            puntaje = 0.0

            if n_norm and n_norm == q_norm:
                puntaje = 100.0
            elif comb == q_norm:
                puntaje = 95.0
            elif n_norm and n_norm.startswith(q_norm):
                puntaje = 86.0
            elif n_norm and re.search(rf"\b{re.escape(q_norm)}\b", n_norm):
                puntaje = 80.0
            elif n_norm and q_norm in n_norm:
                puntaje = 72.0
            else:
                n_tokens = re.findall(r"[a-z0-9]+", n_norm)
                c_tokens = re.findall(r"[a-z0-9]+", comb)
                n_set = set(n_tokens)
                c_set = set(c_tokens)

                hits_nombre = 0.0
                hits_comb = 0.0
                for qt in q_tokens:
                    if qt in n_set:
                        hits_nombre += 1.0
                        hits_comb += 1.0
                    elif len(qt) >= 3 and any(nt.startswith(qt) or qt in nt for nt in n_tokens):
                        hits_nombre += 0.75
                        hits_comb += 0.75
                    elif qt in c_set or (len(qt) >= 3 and any(ct.startswith(qt) for ct in c_tokens)):
                        hits_comb += 0.5

                if hits_comb > 0:
                    cobertura = hits_comb / len(q_tokens)
                    cobertura_nombre = hits_nombre / len(q_tokens)
                    puntaje = 45.0 * cobertura + 20.0 * cobertura_nombre

            if puntaje > 0:
                if el.habilitado:
                    puntaje += 0.5
                # Desempate ligero a favor de nombres más cortos/específicos
                puntaje += max(0.0, 0.4 - len(n_norm) * 0.002)
                if puntaje > mejor_puntaje:
                    mejor_puntaje = puntaje
                    mejor = el

        return mejor if mejor_puntaje > 0 else None


# ---------------------------------------------------------------------------
# Backend Windows (Win32 EnumWindows + UI Automation con COM por hilo)
# ---------------------------------------------------------------------------

def _info_hwnd_win(hwnd: int) -> tuple[str, str, tuple[int, int, int, int] | None]:
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    largo = user32.GetWindowTextLengthW(hwnd)
    if largo > 0:
        buf = ctypes.create_unicode_buffer(largo + 1)
        user32.GetWindowTextW(hwnd, buf, largo + 1)
        titulo = buf.value
    else:
        titulo = ""

    pid = ctypes.c_uint32(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    proceso = ""
    if pid.value:
        # PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        hproc = kernel32.OpenProcess(0x1000, False, pid.value)
        if hproc:
            try:
                tam = ctypes.c_uint32(1024)
                pbuf = ctypes.create_unicode_buffer(tam.value)
                if kernel32.QueryFullProcessImageNameW(hproc, 0, pbuf, ctypes.byref(tam)):
                    proceso = os.path.basename(pbuf.value)
            finally:
                kernel32.CloseHandle(hproc)

    class _RECT(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_long),
            ("top", ctypes.c_long),
            ("right", ctypes.c_long),
            ("bottom", ctypes.c_long),
        ]

    rc = _RECT()
    rect: tuple[int, int, int, int] | None = None
    if user32.GetWindowRect(hwnd, ctypes.byref(rc)):
        rect = (rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top)

    return titulo, proceso, rect


def _buscar_hwnd_win(ventana: str) -> int:
    user32 = ctypes.windll.user32
    if not ventana or not ventana.strip():
        return int(user32.GetForegroundWindow())

    busqueda = _normalizar(ventana)
    objetivos = _ALIAS_VENTANAS.get(busqueda, (busqueda,))

    encontrado_visible: list[int] = []
    encontrado_minimizado: list[int] = []

    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        titulo, proceso, _ = _info_hwnd_win(hwnd)
        if not titulo and not proceso:
            return True
        t_norm = _normalizar(titulo)
        p_norm = _normalizar(proceso)
        p_base = p_norm[:-4] if p_norm.endswith(".exe") else p_norm
        if any(obj in t_norm or obj in p_norm or obj == p_base for obj in objetivos):
            if user32.IsIconic(hwnd):
                encontrado_minimizado.append(int(hwnd))
            else:
                encontrado_visible.append(int(hwnd))
                return False  # EnumWindows recorre en Z-order: el primero visible gana
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    if encontrado_visible:
        return encontrado_visible[0]
    if encontrado_minimizado:
        return encontrado_minimizado[0]
    return 0


def _inspeccionar_windows(ventana: str, max_elementos: int) -> TablaElementos:
    asegurar_dpi()
    hwnd = _buscar_hwnd_win(ventana)
    if not hwnd:
        return TablaElementos(ventana_titulo="", proceso="", rect_ventana=None, elementos={})

    titulo, proceso, rect_ventana = _info_hwnd_win(hwnd)

    try:
        import uiautomation as auto
    except ImportError:
        return TablaElementos(
            ventana_titulo=titulo,
            proceso=proceso,
            rect_ventana=rect_ventana,
            elementos={},
        )

    elementos: dict[int, ElementoUI] = {}
    truncada = False
    limite_tiempo = time.monotonic() + 2.5
    max_profundidad = 14
    siguiente_id = 1

    try:
        with auto.UIAutomationInitializerInThread():
            raiz = auto.ControlFromHandle(hwnd)
            if raiz is None:
                return TablaElementos(titulo, proceso, rect_ventana, {})

            # BFS garantiza capturar primero barra superior/pestañas/buscador antes de DOM profundos
            cola = collections.deque([(raiz, 0)])
            visitados = 0
            max_nodos_visitar = max(max_elementos * 12, 800)

            while cola:
                if time.monotonic() >= limite_tiempo or visitados >= max_nodos_visitar:
                    truncada = True
                    break
                if len(elementos) >= max_elementos:
                    truncada = True
                    break

                ctrl, profundidad = cola.popleft()
                visitados += 1

                if profundidad > 0:
                    try:
                        tipo = ctrl.ControlTypeName
                    except Exception:
                        tipo = ""

                    if tipo in _ROLES_UIA:
                        try:
                            offscreen = bool(ctrl.IsOffscreen)
                        except Exception:
                            offscreen = False

                        if not offscreen:
                            try:
                                r = ctrl.BoundingRectangle
                                w = int(r.right - r.left)
                                h = int(r.bottom - r.top)
                                rx, ry = int(r.left), int(r.top)
                            except Exception:
                                rx = ry = w = h = 0

                            if w > 2 and h > 2:
                                try:
                                    nombre = (ctrl.Name or "").strip()
                                except Exception:
                                    nombre = ""

                                try:
                                    es_password = bool(ctrl.IsPassword)
                                except Exception:
                                    # Fail-closed en EditControl: ante error, nunca leer ValuePattern
                                    es_password = tipo == "EditControl"

                                if not nombre and tipo in _CONTROLES_CAMPO_TEXTO:
                                    nombre = "(campo de texto)" if tipo == "EditControl" else "(lista desplegable)"

                                if nombre:
                                    try:
                                        habilitado = bool(ctrl.IsEnabled)
                                    except Exception:
                                        habilitado = True

                                    valor = ""
                                    # NUNCA leer ValuePattern si el control es contraseña
                                    if (not es_password) and (tipo in _CONTROLES_CON_VALOR):
                                        try:
                                            vp = ctrl.GetPattern(auto.PatternId.ValuePattern)
                                            if vp is not None:
                                                v = vp.Value
                                                if v:
                                                    valor = str(v)[:120]
                                        except Exception:
                                            valor = ""

                                    elementos[siguiente_id] = ElementoUI(
                                        id=siguiente_id,
                                        rol=_ROLES_UIA[tipo],
                                        nombre=nombre[:160],
                                        valor=valor,
                                        rect=(rx, ry, w, h),
                                        habilitado=habilitado,
                                        es_password=es_password,
                                        _nativo=ctrl,
                                    )
                                    siguiente_id += 1

                if profundidad < max_profundidad:
                    try:
                        hijos = ctrl.GetChildren()
                    except Exception:
                        hijos = []
                    for hijo in hijos:
                        cola.append((hijo, profundidad + 1))
    except Exception:
        pass

    return TablaElementos(
        ventana_titulo=titulo,
        proceso=proceso,
        rect_ventana=rect_ventana,
        elementos=elementos,
        truncada=truncada,
    )


# ---------------------------------------------------------------------------
# Backend Linux (AT-SPI si está instalado + fallback hyprctl / xdotool)
# ---------------------------------------------------------------------------

_ROLES_ATSPI: dict[str, str] = {
    "push button": "Botón",
    "toggle button": "Botón",
    "link": "Enlace",
    "text": "Campo de texto",
    "entry": "Campo de texto",
    "password text": "Campo de texto",
    "combo box": "Lista desplegable",
    "menu item": "Menú",
    "page tab": "Pestaña",
    "list item": "Elemento",
    "check box": "Casilla",
    "radio button": "Opción",
    "slider": "Deslizador",
}


def _correr_corto(argv: list[str], tiempo: float = 2.0) -> tuple[int, str]:
    try:
        r = subprocess.run(
            argv,
            env=entorno_limpio(),
            capture_output=True,
            text=True,
            timeout=tiempo,
            check=False,
        )
        return r.returncode, (r.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def _metadata_ventana_linux() -> tuple[str, str, tuple[int, int, int, int] | None]:
    if shutil.which("hyprctl"):
        cod, sal = _correr_corto(["hyprctl", "activewindow", "-j"])
        if cod == 0 and sal:
            try:
                datos = json.loads(sal)
                titulo = str(datos.get("title") or "")
                proceso = str(datos.get("class") or "")
                at = datos.get("at")
                size = datos.get("size")
                rect = None
                if isinstance(at, list) and isinstance(size, list) and len(at) == 2 and len(size) == 2:
                    rect = (int(at[0]), int(at[1]), int(size[0]), int(size[1]))
                return titulo, proceso, rect
            except (ValueError, TypeError):
                pass
    if shutil.which("xdotool"):
        cod, sal = _correr_corto(["xdotool", "getactivewindow", "getwindowname"])
        if cod == 0 and sal:
            return sal, "", None
    return "", "", None


def _inspeccionar_linux(ventana: str, max_elementos: int) -> TablaElementos:
    titulo, proceso, rect_ventana = _metadata_ventana_linux()
    elementos: dict[int, ElementoUI] = {}
    truncada = False

    try:
        import gi  # type: ignore[import-not-found]
        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi  # type: ignore[import-not-found]
    except Exception:
        return TablaElementos(titulo, proceso, rect_ventana, elementos, truncada=False)

    try:
        escritorio = Atspi.get_desktop(0)
        busqueda = _normalizar(ventana)
        raiz = None

        for i in range(escritorio.get_child_count()):
            app = escritorio.get_child_at_index(i)
            if app is None:
                continue
            for j in range(app.get_child_count()):
                win = app.get_child_at_index(j)
                if win is None:
                    continue
                nombre_w = win.get_name() or ""
                estados = win.get_state_set()
                es_activa = bool(estados and estados.contains(Atspi.StateType.ACTIVE))
                if busqueda:
                    if busqueda in _normalizar(nombre_w) or busqueda in _normalizar(app.get_name() or ""):
                        raiz = win
                        titulo = nombre_w or titulo
                        proceso = app.get_name() or proceso
                        break
                elif es_activa:
                    raiz = win
                    titulo = nombre_w or titulo
                    proceso = app.get_name() or proceso
                    break
            if raiz is not None:
                break

        if raiz is not None:
            cola = collections.deque([(raiz, 0)])
            limite_tiempo = time.monotonic() + 2.5
            siguiente_id = 1
            while cola:
                if time.monotonic() >= limite_tiempo or len(elementos) >= max_elementos:
                    truncada = True
                    break
                nodo, prof = cola.popleft()
                if prof > 0:
                    rol_crudo = (nodo.get_role_name() or "").lower()
                    if rol_crudo in _ROLES_ATSPI:
                        es_password = rol_crudo == "password text"
                        nombre = (nodo.get_name() or "").strip()
                        if not nombre and rol_crudo in ("text", "entry", "password text", "combo box"):
                            nombre = "(campo de texto)"
                        try:
                            comp = nodo.get_component_iface()
                            ext = comp.get_extents(Atspi.CoordType.SCREEN) if comp else None
                            rx, ry, rw, rh = (ext.x, ext.y, ext.width, ext.height) if ext else (0, 0, 0, 0)
                        except Exception:
                            rx = ry = rw = rh = 0
                        if nombre and rw > 2 and rh > 2:
                            elementos[siguiente_id] = ElementoUI(
                                id=siguiente_id,
                                rol=_ROLES_ATSPI[rol_crudo],
                                nombre=nombre[:160],
                                valor="",
                                rect=(int(rx), int(ry), int(rw), int(rh)),
                                habilitado=True,
                                es_password=es_password,
                                _nativo=nodo,
                            )
                            siguiente_id += 1
                if prof < 14:
                    for k in range(min(nodo.get_child_count(), 120)):
                        hijo = nodo.get_child_at_index(k)
                        if hijo is not None:
                            cola.append((hijo, prof + 1))
    except Exception:
        pass

    return TablaElementos(titulo, proceso, rect_ventana, elementos, truncada=truncada)


def inspeccionar_ventana(ventana: str = "", max_elementos: int = 90) -> TablaElementos:
    """Inspecciona los controles interactivos de la ventana activa o la que coincida con `ventana`."""
    if ES_WINDOWS:
        return _inspeccionar_windows(ventana=ventana, max_elementos=max_elementos)
    return _inspeccionar_linux(ventana=ventana, max_elementos=max_elementos)
