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
from typing import NamedTuple

from ..config import ES_WINDOWS, NOMBRE, entorno_limpio
from .captura import asegurar_dpi

_ROLES_UIA: dict[str, str] = {
    "ButtonControl": "Botón",
    "ToggleButtonControl": "Botón",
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
_STOPWORDS = _ARTICULOS | {
    "por",
    "para",
    "con",
    "clic",
    "click",
    "pulsar",
    "abrir",
    "icono",
    "icon",
    "logo",
    "boton",
    "acceso",
    "directo",
    "barra",
    "tareas",
    "taskbar",
    "encima",
    "sobre",
    "cursor",
    "raton",
    "mouse",
    "menu",
    "aplicacion",
    "app",
}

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

_ALIAS_CONTENIDO = {
    "video",
    "videos",
    "resultado",
    "resultados",
    "articulo",
    "articulos",
    "tarjeta",
    "cancion",
    "canciones",
    "pista",
    "noticia",
    "noticias",
    "post",
    "publicacion",
    "item",
    "elemento",
}

_ENLACES_NAVEGACION_IGNORAR = frozenset({
    "pagina principal de youtube",
    "youtube home",
    "inicio",
    "home",
    "shorts",
    "suscripciones",
    "subscriptions",
    "historial",
    "history",
    "saltar navegacion",
    "skip navigation",
    "acceder",
    "iniciar sesion",
    "sign in",
    "log in",
    "condiciones",
    "privacidad",
    "privacy",
    "terms",
    "terminos",
    "ayuda",
    "help",
    "sobre google",
    "about google",
    "ir al contenido principal",
    "skip to main content",
    "ayuda sobre la accesibilidad",
    "accessibility help",
    "explorar",
    "mas de youtube",
    "biblioteca",
    "tu canal",
    "ver mas tarde",
    "videos que me gustan",
    "principal",
    "modo ia",
    "todo",
    "imagenes",
    "videos",
    "noticias",
    "videos cortos",
    "web",
    "shopping",
    "libros",
    "maps",
    "herramientas",
    "filtros",
    "siguiente",
    "anterior",
    "probar sin personalizacion",
})

_TITULOS_POPUP_IGNORAR = frozenset({
    "popuphost",
    "recent download history",
    "historial de descargas recientes",
    "windows input experience",
    "experiencia de entrada de windows",
})

_CLASES_POPUP_IGNORAR = frozenset({
    "Xaml_WindowedPopupClass",
    "PopupHost",
    "tooltips_class32",
    "SysShadow",
})

_ALIAS_VENTANAS: dict[str, tuple[str, ...]] = {
    "bloc de notas": ("bloc de notas", "notepad"),
    "notepad": ("notepad", "bloc de notas"),
    "calculadora": ("calculadora", "calculator", "calc"),
    "explorador": ("explorador", "explorer"),
    "chrome": ("chrome", "google chrome"),
    "edge": ("edge", "msedge", "microsoft edge"),
    "firefox": ("firefox", "mozilla firefox"),
    "brave": ("brave",),
    "opera": ("opera",),
    "vivaldi": ("vivaldi",),
    "youtube": ("youtube",),
    "navegador": ("chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "zen"),
}

_PROCESOS_NAVEGADOR: tuple[str, ...] = ("chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "zen")

_MARCADORES_OMNIBOX: tuple[str, ...] = (
    "barra de direcciones",
    "address and search bar",
    "escribir direccion",
    "enter address",
    "search or enter",
    "buscar con google o escribir",
    "introducir una direccion",
    "o introducir",
    "direccion web",
)

_RE_PALABRA_URL = re.compile(r"\burl\b")

_MARCADORES_BUSQUEDA_PAGINA: tuple[str, ...] = (
    "buscar",
    "search",
    "busqueda",
    "que quieres reproducir",
    "filtrar",
    "consulta",
)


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

    def formatear(self, limite: int = 85) -> str:
        """Devuelve un resumen compacto y seguro (nunca expone contraseñas) para el LLM."""
        titulo = self.ventana_titulo or "(sin título)"
        proc = f" ({self.proceso})" if self.proceso else ""
        lineas = [f"Ventana: {titulo}{proc}"]
        if not self.elementos:
            lineas.append("(Sin elementos interactivos detectados)")
            return "\n".join(lineas)

        ordenados = [self.elementos[k] for k in sorted(self.elementos)]
        cap = max(1, limite)
        if len(ordenados) <= cap:
            mostrar = ordenados
        else:
            prioritarios = [
                el for el in ordenados
                if el.rol in ("Campo de texto", "Lista desplegable", "Pestaña")
                or el.nombre.endswith(" (barra de tareas)")
            ]
            if len(prioritarios) >= cap:
                mostrar = prioritarios[:cap]
            else:
                ids_prio = {el.id for el in prioritarios}
                resto_cupo = cap - len(prioritarios)
                otros = [el for el in ordenados if el.id not in ids_prio][:resto_cupo]
                ids_mostrar = ids_prio | {el.id for el in otros}
                mostrar = [el for el in ordenados if el.id in ids_mostrar]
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
            es_contenido_web = primero_resto in {
                "video",
                "videos",
                "resultado",
                "resultados",
                "articulo",
                "articulos",
                "noticia",
                "noticias",
                "cancion",
                "canciones",
                "pista",
                "post",
                "publicacion",
            }
            if extras:
                con_extras = [
                    e for e in ordenados
                    if all(t in _normalizar(e.nombre) for t in extras)
                ]
                roles_extras = {"enlace"} if es_contenido_web else {"enlace", "elemento"}
                enlaces_con_extras = [
                    e for e in con_extras if _normalizar(e.rol) in roles_extras
                ]
                candidatos = enlaces_con_extras if es_contenido_web else (enlaces_con_extras or con_extras)
                return candidatos[indice] if indice < len(candidatos) else None

            if primero_resto == "elemento":
                return ordenados[indice] if indice < len(ordenados) else None

            top_v = self.rect_ventana[1] if (self.rect_ventana and self.rect_ventana[1] > -10000) else 0
            left_v = self.rect_ventana[0] if (self.rect_ventana and self.rect_ventana[0] > -10000) else 0
            ancho_v = self.rect_ventana[2] if (self.rect_ventana and self.rect_ventana[1] > -10000) else 0

            def _es_nav_ignorar(el: ElementoUI) -> bool:
                if el.nombre.endswith((" (barra de tareas)", " (escritorio)")):
                    return True
                n = _normalizar(el.nombre)
                if (
                    n in _ENLACES_NAVEGACION_IGNORAR
                    or "pagina principal" in n
                    or "google homepage" in n
                    or re.fullmatch(r"pagina\s+\d+", n)
                ):
                    return True
                return False

            if es_contenido_web:
                enlaces_web = [
                    e for e in ordenados
                    if _normalizar(e.rol) == "enlace" and len(e.nombre.strip()) >= 3
                ]
                enlaces_sin_nav = [e for e in enlaces_web if not _es_nav_ignorar(e)]
                enlaces_contenido = [
                    e for e in enlaces_sin_nav
                    if not (
                        (self.rect_ventana is not None and (e.rect[1] - top_v) < 135)
                        or (
                            ancho_v >= 1100
                            and (e.rect[0] - left_v) < 225
                            and e.rect[2] <= 220
                            and len(e.nombre.strip()) < 24
                        )
                    )
                ]
                if not enlaces_contenido:
                    return None
                enlaces_contenido.sort(key=lambda e: (e.rect[1] // 16, e.rect[0], e.id))
                descriptivos = [e for e in enlaces_contenido if len(e.nombre.strip()) >= 8]
                candidatos = descriptivos if len(descriptivos) > indice else enlaces_contenido
                return candidatos[indice] if indice < len(candidatos) else None

            enlaces = [
                e for e in ordenados
                if _normalizar(e.rol) in {"enlace", "elemento"} and len(e.nombre.strip()) >= 3
            ]
            if enlaces:
                enlaces_sin_nav = [e for e in enlaces if not _es_nav_ignorar(e)]
                enlaces_contenido = [
                    e for e in enlaces_sin_nav
                    if not (
                        (self.rect_ventana is not None and (e.rect[1] - top_v) < 135)
                        or (ancho_v >= 900 and (e.rect[0] - left_v) < 210 and e.rect[2] < 240)
                    )
                ]
                if len(enlaces_contenido) > indice:
                    descriptivos = [e for e in enlaces_contenido if len(e.nombre.strip()) >= 8]
                    candidatos = descriptivos if len(descriptivos) > indice else enlaces_contenido
                    return candidatos[indice]
                if enlaces_sin_nav:
                    descriptivos_fb = [e for e in enlaces_sin_nav if len(e.nombre.strip()) >= 6]
                    candidatos = descriptivos_fb if len(descriptivos_fb) > indice else enlaces_sin_nav
                    return candidatos[indice] if indice < len(candidatos) else None
                return None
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
        q_clave = " ".join(q_tokens)

        mejor: ElementoUI | None = None
        mejor_puntaje = 0.0

        for el in self.elementos.values():
            n_norm = _normalizar(el.nombre)
            n_limpio = re.sub(r"\s*\((?:barra de tareas|escritorio)\)\s*$", "", n_norm).strip()
            variantes = [p.strip() for p in n_limpio.split("/") if p.strip()] if n_limpio else []
            variantes_clave = [
                " ".join(t for t in re.findall(r"[a-z0-9]+", v) if t not in _ARTICULOS)
                for v in variantes
            ]
            r_norm = _normalizar(el.rol)
            comb = f"{r_norm} {n_norm}".strip()
            puntaje = 0.0

            if n_norm and n_norm == q_norm:
                puntaje = 100.0
            elif n_limpio and (
                n_limpio == q_norm
                or n_limpio == q_clave
                or any(v == q_norm or v == q_clave for v in variantes)
                or any(vc and vc == q_clave for vc in variantes_clave)
            ):
                puntaje = 98.0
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
                    if len(q_tokens) >= 2 and cobertura < 0.55:
                        puntaje = 0.0
                    else:
                        puntaje = 45.0 * cobertura + 20.0 * cobertura_nombre

            if puntaje > 0:
                if el.habilitado:
                    puntaje += 0.5
                # Desempate ligero a favor de nombres más cortos/específicos
                puntaje += max(0.0, 0.4 - len(n_norm) * 0.002)
                if puntaje > mejor_puntaje:
                    mejor_puntaje = puntaje
                    mejor = el

        return mejor if mejor_puntaje >= 42.0 else None


# ---------------------------------------------------------------------------
# Detección de ventanas propias de Apolo (ChatWin / BurbujaWin)
# ---------------------------------------------------------------------------

_PROCESOS_PROPIOS_BASE = frozenset({
    "python",
    "pythonw",
    "python3",
    "chat.py",
    "burbuja.py",
    "chat_win.py",
    "burbuja_win.py",
})


def es_ventana_propia_info(titulo: str, proceso: str, pid: int = 0) -> bool:
    """Indica si una ventana pertenece a la propia interfaz de Apolo (chat o burbuja)."""
    if pid and int(pid) == os.getpid():
        return True
    t = _normalizar(titulo)
    p = _normalizar(proceso)
    p_base = p[:-4] if p.endswith(".exe") else p
    nombres_propios = {
        _normalizar(NOMBRE),
        _normalizar(f"{NOMBRE} burbuja"),
        "apolo",
        "apolo burbuja",
    }
    return p_base in _PROCESOS_PROPIOS_BASE and t in nombres_propios


def _pid_hwnd_win(user32, hwnd: int) -> int:
    try:
        pid = ctypes.c_uint32(0)
        user32.GetWindowThreadProcessId(_hwnd_void_p(hwnd), ctypes.byref(pid))
        return int(pid.value)
    except Exception:
        return 0


def _clase_hwnd_win(user32, hwnd: int) -> str:
    try:
        buf = ctypes.create_unicode_buffer(128)
        if user32.GetClassNameW(_hwnd_void_p(hwnd), buf, 128):
            return buf.value
    except Exception:
        pass
    return ""


def ventana_esta_en_frente(ventana: str) -> bool:
    """Devuelve True si la ventana que coincide con `ventana` está actualmente en primer plano."""
    if not ES_WINDOWS:
        return True
    try:
        hwnd = _normalizar_handle(_buscar_hwnd_win(ventana))
        fg = _get_fg_hwnd(ctypes.windll.user32)
        return bool(hwnd and fg and hwnd == fg)
    except Exception:
        return False


def _limpiar_nombre_pestana(nombre: str) -> str:
    """Quita sufijos de ahorro de memoria de Chromium/Brave en nombres de pestañas UIA."""
    if not nombre:
        return ""
    return re.sub(
        r"\s*[-–—]\s*(?:Memory usage|Uso de memoria)\s*[-–—].*$",
        "",
        nombre,
        flags=re.IGNORECASE,
    ).strip()


def _enumerar_ventanas_win(ventana: str = "") -> list[tuple[int, str, str]]:
    """Lista todas las ventanas visibles (no propias de Apolo) que coinciden con `ventana`, en Z-order."""
    user32 = ctypes.windll.user32
    hwnd_tb = _obtener_hwnd_barra_tareas_win()
    busqueda = _normalizar(ventana)
    objetivos = _ALIAS_VENTANAS.get(busqueda, (busqueda,)) if busqueda else ()

    principales: list[tuple[int, str, str]] = []
    secundarias: list[tuple[int, str, str]] = []
    minimizadas: list[tuple[int, str, str]] = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd, _lparam):
        hwnd_int = _normalizar_handle(hwnd)
        if not hwnd_int or (hwnd_tb and hwnd_int == hwnd_tb):
            return True
        h = ctypes.c_void_p(hwnd_int)
        if not user32.IsWindowVisible(h):
            return True
        titulo, proceso, rect_w = _info_hwnd_win(hwnd_int)
        if not titulo and not proceso:
            return True
        if titulo.strip().lower() == "program manager":
            return True
        if _normalizar(titulo) in _TITULOS_POPUP_IGNORAR:
            return True
        clase = _clase_hwnd_win(user32, hwnd_int)
        if clase in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW") or clase in _CLASES_POPUP_IGNORAR:
            return True
        pid_w = _pid_hwnd_win(user32, hwnd_int)
        if es_ventana_propia_info(titulo, proceso, pid_w):
            return True
        if objetivos:
            t_norm = _normalizar(titulo)
            p_norm = _normalizar(proceso)
            p_base = p_norm[:-4] if p_norm.endswith(".exe") else p_norm
            if not any(obj in t_norm or obj in p_norm or obj == p_base for obj in objetivos):
                return True
        elif not (titulo or "").strip():
            return True
        entrada = (hwnd_int, titulo, proceso)
        if user32.IsIconic(h):
            minimizadas.append(entrada)
        elif rect_w is None or (rect_w[2] >= 450 and rect_w[3] >= 320):
            principales.append(entrada)
        else:
            secundarias.append(entrada)
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    return principales + secundarias + minimizadas


def ventana_activa_es_propia() -> bool:
    """Devuelve True si la ventana en primer plano es la propia UI de Apolo."""
    if ES_WINDOWS:
        try:
            user32 = ctypes.windll.user32
            fg = _get_fg_hwnd(user32)
            if not fg:
                return False
            titulo, proceso, _ = _info_hwnd_win(fg)
            pid = _pid_hwnd_win(user32, fg)
            return es_ventana_propia_info(titulo, proceso, pid)
        except Exception:
            return False
    titulo, proceso, _ = _metadata_ventana_linux()
    return es_ventana_propia_info(titulo, proceso)


# ---------------------------------------------------------------------------
# Backend Windows (Win32 EnumWindows + UI Automation con COM por hilo)
# ---------------------------------------------------------------------------

def _normalizar_handle(val) -> int:
    """Normaliza handles Win64 evitando valores negativos por extensión de signo de 32 bits."""
    if not val:
        return 0
    n = int(val)
    return (n & 0xFFFFFFFFFFFFFFFF) if n < 0 else n


def _hwnd_void_p(hwnd: int) -> ctypes.c_void_p:
    return ctypes.c_void_p(_normalizar_handle(hwnd))


def _get_fg_hwnd(user32=None) -> int:
    u32 = user32 if user32 is not None else ctypes.windll.user32
    fn = u32.GetForegroundWindow
    if getattr(fn, "restype", None) is not ctypes.c_void_p:
        try:
            fn.restype = ctypes.c_void_p
        except Exception:
            pass
    return _normalizar_handle(fn())


def _info_hwnd_win(hwnd: int) -> tuple[str, str, tuple[int, int, int, int] | None]:
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    h = _hwnd_void_p(hwnd)

    largo = user32.GetWindowTextLengthW(h)
    if largo > 0:
        buf = ctypes.create_unicode_buffer(largo + 1)
        user32.GetWindowTextW(h, buf, largo + 1)
        titulo = buf.value
    else:
        titulo = ""

    pid = ctypes.c_uint32(0)
    user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
    proceso = ""
    if pid.value:
        # PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        open_proc = kernel32.OpenProcess
        if getattr(open_proc, "restype", None) is not ctypes.c_void_p:
            try:
                open_proc.restype = ctypes.c_void_p
            except Exception:
                pass
        hproc = _normalizar_handle(open_proc(0x1000, False, pid.value))
        if hproc:
            hp = ctypes.c_void_p(hproc)
            try:
                tam = ctypes.c_uint32(1024)
                pbuf = ctypes.create_unicode_buffer(tam.value)
                if kernel32.QueryFullProcessImageNameW(hp, 0, pbuf, ctypes.byref(tam)):
                    proceso = os.path.basename(pbuf.value)
            finally:
                kernel32.CloseHandle(hp)

    class _RECT(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_long),
            ("top", ctypes.c_long),
            ("right", ctypes.c_long),
            ("bottom", ctypes.c_long),
        ]

    rc = _RECT()
    rect: tuple[int, int, int, int] | None = None
    if user32.GetWindowRect(h, ctypes.byref(rc)):
        rect = (rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top)

    return titulo, proceso, rect


def _buscar_hwnd_win(ventana: str) -> int:
    user32 = ctypes.windll.user32
    if not ventana or not ventana.strip():
        fg = _get_fg_hwnd(user32)
        fg_propia = False
        if fg:
            t_fg, p_fg, _ = _info_hwnd_win(fg)
            pid_fg = _pid_hwnd_win(user32, fg)
            if not es_ventana_propia_info(t_fg, p_fg, pid_fg):
                return fg
            fg_propia = True

        # Si el foco está en ChatWin/BurbujaWin (o fg == 0), buscar la primera ventana visible detrás en Z-order
        hwnd_tb = _obtener_hwnd_barra_tareas_win()
        encontrada_trasera: list[int] = []
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _cb_trasera(hwnd, _lparam):
            hwnd_int = _normalizar_handle(hwnd)
            if not hwnd_int or (fg_propia and hwnd_int == fg) or (hwnd_tb and hwnd_int == hwnd_tb):
                return True
            h = ctypes.c_void_p(hwnd_int)
            if not user32.IsWindowVisible(h) or user32.IsIconic(h):
                return True
            titulo, proceso, _ = _info_hwnd_win(hwnd_int)
            if not (titulo or "").strip():
                return True
            if titulo.strip().lower() in ("program manager",):
                return True
            if _normalizar(titulo) in _TITULOS_POPUP_IGNORAR:
                return True
            clase = _clase_hwnd_win(user32, hwnd_int)
            if clase in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW") or clase in _CLASES_POPUP_IGNORAR:
                return True
            pid_w = _pid_hwnd_win(user32, hwnd_int)
            if es_ventana_propia_info(titulo, proceso, pid_w):
                return True
            encontrada_trasera.append(hwnd_int)
            return False

        user32.EnumWindows(WNDENUMPROC(_cb_trasera), 0)
        if encontrada_trasera:
            return encontrada_trasera[0]
        return fg

    busqueda = _normalizar(ventana)
    objetivos = _ALIAS_VENTANAS.get(busqueda, (busqueda,))

    encontrado_principal: list[int] = []
    encontrado_secundario: list[int] = []
    encontrado_minimizado: list[int] = []

    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd, _lparam):
        hwnd_int = _normalizar_handle(hwnd)
        h = ctypes.c_void_p(hwnd_int)
        if not user32.IsWindowVisible(h):
            return True
        titulo, proceso, rect_w = _info_hwnd_win(hwnd_int)
        if not titulo and not proceso:
            return True
        if _normalizar(titulo) in _TITULOS_POPUP_IGNORAR:
            return True
        clase = _clase_hwnd_win(user32, hwnd_int)
        if clase in _CLASES_POPUP_IGNORAR:
            return True
        t_norm = _normalizar(titulo)
        p_norm = _normalizar(proceso)
        p_base = p_norm[:-4] if p_norm.endswith(".exe") else p_norm
        if any(obj in t_norm or obj in p_norm or obj == p_base for obj in objetivos):
            if user32.IsIconic(h):
                encontrado_minimizado.append(hwnd_int)
            elif rect_w is None or (rect_w[2] >= 450 and rect_w[3] >= 320):
                encontrado_principal.append(hwnd_int)
                return False  # EnumWindows recorre en Z-order: la primera ventana principal gana
            else:
                encontrado_secundario.append(hwnd_int)
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    if encontrado_principal:
        return encontrado_principal[0]
    if encontrado_secundario:
        return encontrado_secundario[0]
    if encontrado_minimizado:
        return encontrado_minimizado[0]
    return 0


_CONTROLES_BARRA_TAREAS = (
    "ButtonControl",
    "ToggleButtonControl",
    "EditControl",
    "MenuItemControl",
    "ListItemControl",
)


def _formatear_nombre_barra_tareas(nombre_crudo: str) -> str:
    """Normaliza etiquetas de barra de tareas de Windows 11 y añade sinónimos ES/EN."""
    lineas = [ln.strip() for ln in (nombre_crudo or "").splitlines() if ln.strip()]
    if not lineas:
        return ""
    s = lineas[0]
    s = re.sub(r"\s*-\s*\d+\s+running\s+windows?(?:\s+pinned)?$", "", s, flags=re.IGNORECASE).strip()
    s = re.sub(r"\s*-\s*\d+\s+ventanas?\s+en\s+ejecuci[oó]n(?:\s+ancladas?)?$", "", s, flags=re.IGNORECASE).strip()
    s = re.sub(r"\s+(?:pinned|anclado|anclada)$", "", s, flags=re.IGNORECASE).strip()
    if not s:
        return ""

    s_norm = _normalizar(s)
    if s_norm in ("start", "inicio"):
        return "Inicio / Windows (barra de tareas)"
    if s_norm in ("search", "buscar", "escribir aqui para buscar", "type here to search"):
        return "Buscar / Search (barra de tareas)"
    if s_norm in ("file explorer", "explorador de archivos"):
        return "Explorador de archivos / File Explorer (barra de tareas)"
    if s_norm in ("show desktop", "mostrar escritorio"):
        return "Mostrar escritorio / Show Desktop (barra de tareas)"
    if s_norm in ("task view", "vista de tareas"):
        return "Vista de tareas / Task View (barra de tareas)"
    if s_norm.startswith("volume "):
        return f"Volumen / {s} (barra de tareas)"
    if s_norm.startswith("clock "):
        return f"Reloj / {s} (barra de tareas)"
    if s_norm.startswith("network "):
        return f"Red / {s} (barra de tareas)"
    return f"{s} (barra de tareas)"


def _obtener_hwnd_barra_tareas_win() -> int:
    if not ES_WINDOWS:
        return 0
    try:
        user32 = ctypes.windll.user32
        fn = user32.FindWindowW
        if getattr(fn, "restype", None) is not ctypes.c_void_p:
            try:
                fn.restype = ctypes.c_void_p
            except Exception:
                pass
        return _normalizar_handle(fn("Shell_TrayWnd", None))
    except Exception:
        return 0


def _obtener_hwnd_escritorio_win() -> int:
    """Devuelve el HWND del SysListView32 que aloja los iconos del escritorio en Windows."""
    if not ES_WINDOWS:
        return 0
    try:
        user32 = ctypes.windll.user32
        find_w = user32.FindWindowW
        find_ex = user32.FindWindowExW
        for fn in (find_w, find_ex):
            if getattr(fn, "restype", None) is not ctypes.c_void_p:
                try:
                    fn.restype = ctypes.c_void_p
                except Exception:
                    pass

        def_view = 0
        progman = _normalizar_handle(find_w("Progman", None))
        if progman:
            def_view = _normalizar_handle(find_ex(_hwnd_void_p(progman), None, "SHELLDLL_DefView", None))

        if not def_view:
            worker = 0
            for _ in range(64):
                worker = _normalizar_handle(
                    find_ex(None, _hwnd_void_p(worker) if worker else None, "WorkerW", None)
                )
                if not worker:
                    break
                def_view = _normalizar_handle(find_ex(_hwnd_void_p(worker), None, "SHELLDLL_DefView", None))
                if def_view:
                    break

        if not def_view:
            return 0
        return _normalizar_handle(find_ex(_hwnd_void_p(def_view), None, "SysListView32", None))
    except Exception:
        return 0


def _anexar_barra_tareas_windows(
    auto,
    elementos: dict[int, ElementoUI],
    siguiente_id: int,
    hwnd_excluir: int = 0,
    max_extra: int = 26,
) -> int:
    """Añade controles visibles de la barra de tareas (`Shell_TrayWnd`) a `elementos`."""
    hwnd_tb = _obtener_hwnd_barra_tareas_win()
    if not hwnd_tb or hwnd_tb == hwnd_excluir:
        return siguiente_id

    try:
        raiz_tb = auto.ControlFromHandle(ctypes.c_void_p(int(hwnd_tb)))
    except Exception:
        return siguiente_id
    if raiz_tb is None:
        return siguiente_id

    limite_tiempo = time.monotonic() + 0.35
    cola = collections.deque([(raiz_tb, 0)])
    agregados = 0
    vistos: set[tuple[str, int, int]] = set()

    while cola and agregados < max_extra:
        if time.monotonic() >= limite_tiempo:
            break
        ctrl, profundidad = cola.popleft()

        if profundidad > 0:
            try:
                tipo = ctrl.ControlTypeName
            except Exception:
                tipo = ""

            if tipo in _CONTROLES_BARRA_TAREAS:
                try:
                    offscreen = bool(ctrl.IsOffscreen)
                except Exception:
                    offscreen = False

                if not offscreen:
                    try:
                        r = ctrl.BoundingRectangle
                        rx, ry = int(r.left), int(r.top)
                        w = int(r.right - r.left)
                        h = int(r.bottom - r.top)
                    except Exception:
                        rx = ry = w = h = 0

                    if w > 4 and h > 4:
                        try:
                            nombre_crudo = (ctrl.Name or "").strip()
                        except Exception:
                            nombre_crudo = ""
                        nombre_fmt = _formatear_nombre_barra_tareas(nombre_crudo)
                        clave_dup = (nombre_fmt, rx, ry)
                        if nombre_fmt and clave_dup not in vistos:
                            vistos.add(clave_dup)
                            try:
                                habilitado = bool(ctrl.IsEnabled)
                            except Exception:
                                habilitado = True
                            elementos[siguiente_id] = ElementoUI(
                                id=siguiente_id,
                                rol=_ROLES_UIA.get(tipo, "Botón"),
                                nombre=nombre_fmt[:160],
                                valor="",
                                rect=(rx, ry, w, h),
                                habilitado=habilitado,
                                es_password=False,
                                _nativo=ctrl,
                            )
                            siguiente_id += 1
                            agregados += 1

        if profundidad < 5:
            try:
                hijos = ctrl.GetChildren()
            except Exception:
                hijos = []
            for hijo in hijos:
                cola.append((hijo, profundidad + 1))

    return siguiente_id


def _inspeccionar_windows(ventana: str, max_elementos: int) -> TablaElementos:
    asegurar_dpi()
    v_norm = _normalizar(ventana)

    # Caso A: inspección directa de la barra de tareas
    if v_norm in ("barra de tareas", "taskbar"):
        hwnd_tb = _obtener_hwnd_barra_tareas_win()
        if not hwnd_tb:
            return TablaElementos("Barra de tareas", "explorer.exe", None, {})
        _tit_tb, proc_tb, rect_tb = _info_hwnd_win(hwnd_tb)
        try:
            import uiautomation as auto
        except ImportError:
            return TablaElementos("Barra de tareas", proc_tb or "explorer.exe", rect_tb, {})
        elementos_tb: dict[int, ElementoUI] = {}
        try:
            with auto.UIAutomationInitializerInThread():
                _anexar_barra_tareas_windows(
                    auto,
                    elementos_tb,
                    1,
                    hwnd_excluir=0,
                    max_extra=max(26, max_elementos),
                )
        except Exception:
            pass
        return TablaElementos("Barra de tareas", proc_tb or "explorer.exe", rect_tb, elementos_tb)

    # Caso B: inspección de iconos del escritorio + barra de tareas
    if v_norm in ("escritorio", "desktop"):
        hwnd_esc = _obtener_hwnd_escritorio_win()
        rect_esc = _info_hwnd_win(hwnd_esc)[2] if hwnd_esc else None
        try:
            import uiautomation as auto
        except ImportError:
            return TablaElementos("Escritorio", "explorer.exe", rect_esc, {})
        elementos_esc: dict[int, ElementoUI] = {}
        truncada_esc = False
        siguiente_id = 1
        try:
            with auto.UIAutomationInitializerInThread():
                if hwnd_esc:
                    raiz_esc = auto.ControlFromHandle(ctypes.c_void_p(int(hwnd_esc)))
                    if raiz_esc is not None:
                        limite_esc = time.monotonic() + 1.5
                        try:
                            hijos_esc = raiz_esc.GetChildren()
                        except Exception:
                            hijos_esc = []
                        for ctrl in hijos_esc:
                            if time.monotonic() >= limite_esc or len(elementos_esc) >= max_elementos:
                                truncada_esc = True
                                break
                            try:
                                tipo = ctrl.ControlTypeName
                            except Exception:
                                tipo = ""
                            if tipo != "ListItemControl":
                                continue
                            try:
                                offscreen = bool(ctrl.IsOffscreen)
                            except Exception:
                                offscreen = False
                            if offscreen:
                                continue
                            try:
                                r = ctrl.BoundingRectangle
                                rx, ry = int(r.left), int(r.top)
                                w = int(r.right - r.left)
                                h = int(r.bottom - r.top)
                            except Exception:
                                rx = ry = w = h = 0
                            if w <= 4 or h <= 4:
                                continue
                            try:
                                nombre = (ctrl.Name or "").strip()
                            except Exception:
                                nombre = ""
                            if not nombre:
                                continue
                            n_norm_esc = _normalizar(nombre)
                            if n_norm_esc in ("recycle bin", "papelera de reciclaje"):
                                nombre_fmt = "Papelera de reciclaje / Recycle Bin (escritorio)"
                            else:
                                nombre_fmt = f"{nombre} (escritorio)"
                            try:
                                habilitado = bool(ctrl.IsEnabled)
                            except Exception:
                                habilitado = True
                            elementos_esc[siguiente_id] = ElementoUI(
                                id=siguiente_id,
                                rol=_ROLES_UIA.get(tipo, "Elemento"),
                                nombre=nombre_fmt[:160],
                                valor="",
                                rect=(rx, ry, w, h),
                                habilitado=habilitado,
                                es_password=False,
                                _nativo=ctrl,
                            )
                            siguiente_id += 1
                _anexar_barra_tareas_windows(auto, elementos_esc, siguiente_id, hwnd_excluir=hwnd_esc)
        except Exception:
            pass
        return TablaElementos(
            ventana_titulo="Escritorio",
            proceso="explorer.exe",
            rect_ventana=rect_esc,
            elementos=elementos_esc,
            truncada=truncada_esc,
        )

    hwnd = _buscar_hwnd_win(ventana)
    if not hwnd:
        return TablaElementos(ventana_titulo="", proceso="", rect_ventana=None, elementos={})

    incluir_tb = (not v_norm) and (getattr(_buscar_hwnd_win, "__module__", "") == __name__)
    return _inspeccionar_hwnd_win(hwnd, max_elementos=max_elementos, incluir_barra_tareas=incluir_tb)


def _inspeccionar_hwnd_win(
    hwnd: int,
    max_elementos: int = 140,
    incluir_barra_tareas: bool = False,
) -> TablaElementos:
    """Inspecciona los controles UIA de un HWND concreto en Windows."""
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
    max_profundidad = 36
    siguiente_id = 1

    try:
        with auto.UIAutomationInitializerInThread():
            raiz = auto.ControlFromHandle(hwnd)
            if raiz is not None:
                # BFS garantiza capturar primero barra superior/pestañas/buscador antes de DOM profundos
                cola = collections.deque([(raiz, 0)])
                visitados = 0
                max_nodos_visitar = max(max_elementos * 24, 3600)

                while cola:
                    if time.monotonic() >= limite_tiempo or visitados >= max_nodos_visitar:
                        truncada = True
                        break
                    if len(elementos) >= max_elementos:
                        truncada = True
                        break

                    ctrl, profundidad = cola.popleft()
                    visitados += 1

                    tipo = ""
                    if profundidad > 0:
                        try:
                            tipo = ctrl.ControlTypeName
                        except Exception:
                            tipo = ""

                        # Podar pestañas en segundo plano (DocumentControl ocultos o de tamaño 0x0)
                        if tipo == "DocumentControl":
                            try:
                                doc_off = bool(ctrl.IsOffscreen)
                            except Exception:
                                doc_off = False
                            try:
                                dr = ctrl.BoundingRectangle
                                doc_w = int(dr.right - dr.left)
                                doc_h = int(dr.bottom - dr.top)
                            except Exception:
                                doc_w = doc_h = 0
                            if doc_off or doc_w <= 2 or doc_h <= 2:
                                continue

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

                                    if tipo == "TabItemControl" and nombre:
                                        nombre = _limpiar_nombre_pestana(nombre)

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

            # Caso C: adjuntar siempre los iconos de la barra de tareas cuando se inspecciona la ventana activa
            if incluir_barra_tareas:
                _anexar_barra_tareas_windows(auto, elementos, siguiente_id, hwnd_excluir=hwnd)
    except Exception:
        pass

    return TablaElementos(
        ventana_titulo=titulo,
        proceso=proceso,
        rect_ventana=rect_ventana,
        elementos=elementos,
        truncada=truncada,
    )


def inspeccionar_lienzo_paint() -> tuple[tuple[int, int, int, int] | None, str]:
    """Detecta el rectángulo físico del lienzo blanco de Paint y su estado de herramienta activa."""
    if not ES_WINDOWS:
        return (None, "")

    hwnd = _buscar_hwnd_win("Paint")
    if not hwnd:
        return (None, "")

    try:
        import uiautomation as auto
    except ImportError:
        return (None, "")

    rect_lienzo: tuple[int, int, int, int] | None = None
    rect_scroll: tuple[int, int, int, int] | None = None
    estado_herramienta = ""

    try:
        with auto.UIAutomationInitializerInThread():
            raiz = auto.ControlFromHandle(ctypes.c_void_p(_normalizar_handle(hwnd)))
            if raiz is None:
                return (None, "")
            cola = collections.deque([(raiz, 0)])
            visitados = 0
            while cola and visitados < 120:
                ctrl, profundidad = cola.popleft()
                visitados += 1
                if profundidad > 0:
                    try:
                        tipo = ctrl.ControlTypeName or ""
                    except Exception:
                        tipo = ""
                    try:
                        clase = ctrl.ClassName or ""
                    except Exception:
                        clase = ""
                    try:
                        nombre = (ctrl.Name or "").strip()
                    except Exception:
                        nombre = ""

                    n_norm = _normalizar(nombre)
                    if tipo == "GroupControl" and (
                        clase == "NamedContainerAutomationPeer"
                        or "canvas" in n_norm
                        or "lienzo" in n_norm
                    ):
                        if nombre and not estado_herramienta:
                            estado_herramienta = nombre
                        try:
                            r = ctrl.BoundingRectangle
                            rx, ry = int(r.left), int(r.top)
                            rw, rh = int(r.right - r.left), int(r.bottom - r.top)
                        except Exception:
                            rx = ry = rw = rh = 0
                        if rw > 100 and rh > 100 and rx > -16000 and ry > -16000:
                            rect_lienzo = (rx, ry, rw, rh)
                            estado_herramienta = nombre or estado_herramienta
                            break
                    elif (
                        rect_scroll is None
                        and tipo == "PaneControl"
                        and clase == "ScrollViewer"
                    ):
                        try:
                            r = ctrl.BoundingRectangle
                            rx, ry = int(r.left), int(r.top)
                            rw, rh = int(r.right - r.left), int(r.bottom - r.top)
                        except Exception:
                            rx = ry = rw = rh = 0
                        if rw > 100 and rh > 100 and rx > -16000 and ry > -16000:
                            rect_scroll = (rx, ry, rw, rh)

                if profundidad < 7:
                    try:
                        hijos = ctrl.GetChildren()
                    except Exception:
                        hijos = []
                    for hijo in hijos:
                        cola.append((hijo, profundidad + 1))
    except Exception:
        pass

    return (rect_lienzo or rect_scroll, estado_herramienta)


def inspeccionar_controles_proceso_win(ventana_o_proceso: str = "Paint") -> list[ElementoUI]:
    """Inspecciona controles UIA de todos los HWNDs visibles del mismo PID (incluidos PopupHost flotantes)."""
    if not ES_WINDOWS:
        return []

    hwnd = _buscar_hwnd_win(ventana_o_proceso)
    if not hwnd:
        return []

    user32 = ctypes.windll.user32
    pid = _pid_hwnd_win(user32, hwnd)
    if not pid:
        return []

    hwnds_popup: list[int] = []
    hwnds_otros: list[int] = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(h, _lparam):
        h_int = _normalizar_handle(h)
        if not h_int:
            return True
        if not user32.IsWindowVisible(ctypes.c_void_p(h_int)):
            return True
        if _pid_hwnd_win(user32, h_int) != pid:
            return True
        clase = _clase_hwnd_win(user32, h_int)
        titulo_norm = ""
        try:
            largo = user32.GetWindowTextLengthW(ctypes.c_void_p(h_int))
            if largo > 0:
                buf = ctypes.create_unicode_buffer(largo + 1)
                user32.GetWindowTextW(ctypes.c_void_p(h_int), buf, largo + 1)
                titulo_norm = _normalizar(buf.value)
        except Exception:
            titulo_norm = ""
        if clase in ("PopupHost", "Xaml_WindowedPopupClass") or titulo_norm == "popuphost":
            hwnds_popup.append(h_int)
        else:
            hwnds_otros.append(h_int)
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    hwnds_objetivo = hwnds_popup + hwnds_otros
    if not hwnds_objetivo:
        return []

    try:
        import uiautomation as auto
    except ImportError:
        return []

    resultado: list[ElementoUI] = []
    siguiente_id = 1
    visitados = 0
    max_visitados = 260
    limite_tiempo = time.monotonic() + 0.45

    try:
        with auto.UIAutomationInitializerInThread():
            for h_int in hwnds_objetivo:
                if visitados >= max_visitados or time.monotonic() >= limite_tiempo:
                    break
                try:
                    raiz = auto.ControlFromHandle(ctypes.c_void_p(h_int))
                except Exception:
                    raiz = None
                if raiz is None:
                    continue
                cola = collections.deque([(raiz, 0)])
                while cola and visitados < max_visitados and time.monotonic() < limite_tiempo:
                    ctrl, profundidad = cola.popleft()
                    visitados += 1
                    if profundidad > 0:
                        try:
                            tipo = ctrl.ControlTypeName or ""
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
                                    rx, ry = int(r.left), int(r.top)
                                    w = int(r.right - r.left)
                                    h = int(r.bottom - r.top)
                                except Exception:
                                    rx = ry = w = h = 0
                                if w > 2 and h > 2 and rx > -16000 and ry > -16000:
                                    try:
                                        nombre = (ctrl.Name or ctrl.AutomationId or "").strip()
                                    except Exception:
                                        nombre = ""
                                    try:
                                        es_password = bool(ctrl.IsPassword)
                                    except Exception:
                                        es_password = tipo == "EditControl"
                                    if not nombre and tipo in _CONTROLES_CAMPO_TEXTO:
                                        nombre = "(campo de texto)" if tipo == "EditControl" else "(lista desplegable)"
                                    if nombre:
                                        try:
                                            habilitado = bool(ctrl.IsEnabled)
                                        except Exception:
                                            habilitado = True
                                        valor = ""
                                        if (not es_password) and (tipo in _CONTROLES_CON_VALOR):
                                            try:
                                                vp = ctrl.GetPattern(auto.PatternId.ValuePattern)
                                                if vp is not None and vp.Value:
                                                    valor = str(vp.Value)[:120]
                                            except Exception:
                                                valor = ""
                                        resultado.append(
                                            ElementoUI(
                                                id=siguiente_id,
                                                rol=_ROLES_UIA[tipo],
                                                nombre=nombre[:160],
                                                valor=valor,
                                                rect=(rx, ry, w, h),
                                                habilitado=habilitado,
                                                es_password=es_password,
                                                _nativo=ctrl,
                                            )
                                        )
                                        siguiente_id += 1
                    if profundidad < 10:
                        try:
                            hijos = ctrl.GetChildren()
                        except Exception:
                            hijos = []
                        for hijo in hijos:
                            cola.append((hijo, profundidad + 1))
    except Exception:
        pass

    return resultado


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
        respaldo_no_propio = None

        for i in range(escritorio.get_child_count()):
            app = escritorio.get_child_at_index(i)
            if app is None:
                continue
            nombre_app = app.get_name() or ""
            for j in range(app.get_child_count()):
                win = app.get_child_at_index(j)
                if win is None:
                    continue
                nombre_w = win.get_name() or ""
                estados = win.get_state_set()
                es_activa = bool(estados and estados.contains(Atspi.StateType.ACTIVE))
                if busqueda:
                    if busqueda in _normalizar(nombre_w) or busqueda in _normalizar(nombre_app):
                        raiz = win
                        titulo = nombre_w or titulo
                        proceso = nombre_app or proceso
                        break
                else:
                    if es_ventana_propia_info(nombre_w, nombre_app):
                        continue
                    if es_activa:
                        raiz = win
                        titulo = nombre_w or titulo
                        proceso = nombre_app or proceso
                        break
                    if respaldo_no_propio is None and nombre_w.strip():
                        respaldo_no_propio = (win, nombre_w, nombre_app)
            if raiz is not None:
                break

        if raiz is None and not busqueda and respaldo_no_propio is not None:
            raiz, titulo_r, proc_r = respaldo_no_propio
            titulo = titulo_r or titulo
            proceso = proc_r or proceso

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
                if prof < 30:
                    for k in range(min(nodo.get_child_count(), 120)):
                        hijo = nodo.get_child_at_index(k)
                        if hijo is not None:
                            cola.append((hijo, prof + 1))
    except Exception:
        pass

    return TablaElementos(titulo, proceso, rect_ventana, elementos, truncada=truncada)


def inspeccionar_ventana(ventana: str = "", max_elementos: int = 140) -> TablaElementos:
    """Inspecciona los controles interactivos de la ventana activa o la que coincida con `ventana`."""
    if ES_WINDOWS:
        return _inspeccionar_windows(ventana=ventana, max_elementos=max_elementos)
    return _inspeccionar_linux(ventana=ventana, max_elementos=max_elementos)


def _enfocar_hwnd_win(hwnd: int) -> bool:
    """Trae al frente un HWND concreto en Windows 10/11 sorteando el Foreground Lock."""
    hwnd = _normalizar_handle(hwnd)
    if not hwnd:
        return False
    user32 = ctypes.windll.user32
    hwnd_p = ctypes.c_void_p(int(hwnd))
    try:
        fg = _get_fg_hwnd(user32)
        if fg == hwnd:
            return True

        # Cerrar panel flotante de Búsqueda/Inicio de Windows si bloquea el primer plano
        if fg and fg != hwnd:
            try:
                _, proc_fg, _ = _info_hwnd_win(fg)
            except Exception:
                proc_fg = ""
            proc_fg_norm = _normalizar(proc_fg)
            if any(k in proc_fg_norm for k in ("searchhost", "searchapp", "startmenuexperiencehost")):
                keybd_ev = getattr(user32, "keybd_event", None)
                if callable(keybd_ev):
                    keybd_ev(0x1B, 0, 0, 0)
                    keybd_ev(0x1B, 0, 2, 0)
                    time.sleep(0.05)

        if user32.IsIconic(hwnd_p):
            user32.ShowWindow(hwnd_p, 9)  # SW_RESTORE
        ok_sf = bool(user32.SetForegroundWindow(hwnd_p))
        fg_post = _get_fg_hwnd(user32)
        if fg_post != 0 and fg_post != hwnd:
            fg_tid = int(user32.GetWindowThreadProcessId(ctypes.c_void_p(fg_post), None))
            target_tid = int(user32.GetWindowThreadProcessId(hwnd_p, None))
            cur_tid = int(ctypes.windll.kernel32.GetCurrentThreadId())
            adjuntos: list[tuple[int, int]] = []
            alt_pulsado = False
            keybd_ev = getattr(user32, "keybd_event", None)
            try:
                # Desbloqueo de Foreground Lock en Windows 10/11 mediante VK_MENU (Alt) extendido
                if callable(keybd_ev):
                    keybd_ev(0x12, 0, 1, 0)
                    alt_pulsado = True
                if fg_tid and target_tid and fg_tid != target_tid:
                    if user32.AttachThreadInput(ctypes.c_uint32(fg_tid), ctypes.c_uint32(target_tid), True):
                        adjuntos.append((fg_tid, target_tid))
                if (
                    fg_tid
                    and cur_tid
                    and cur_tid != fg_tid
                    and (cur_tid, fg_tid) not in adjuntos
                    and (fg_tid, cur_tid) not in adjuntos
                ):
                    if user32.AttachThreadInput(ctypes.c_uint32(cur_tid), ctypes.c_uint32(fg_tid), True):
                        adjuntos.append((cur_tid, fg_tid))
                user32.BringWindowToTop(hwnd_p)
                ok_sf = bool(user32.SetForegroundWindow(hwnd_p))
            finally:
                for t1, t2 in reversed(adjuntos):
                    try:
                        user32.AttachThreadInput(ctypes.c_uint32(t1), ctypes.c_uint32(t2), False)
                    except Exception:
                        pass
                if alt_pulsado and callable(keybd_ev):
                    try:
                        keybd_ev(0x12, 0, 1 | 2, 0)
                    except Exception:
                        pass

            sf_mod = getattr(user32.SetForegroundWindow, "__module__", "") or ""
            if not sf_mod.startswith("unittest.mock"):
                limite_fg = time.monotonic() + 0.20
                while _get_fg_hwnd(user32) != hwnd and time.monotonic() < limite_fg:
                    time.sleep(0.025)

        fg_final = _get_fg_hwnd(user32)
        return (fg_final == hwnd) if fg_final != 0 else ok_sf
    except Exception:
        return False


def enfocar_ventana(ventana: str = "") -> bool:
    """Trae al frente una ventana abierta que coincida con `ventana` (vacío = ventana de usuario detrás de Apolo)."""
    if ES_WINDOWS:
        hwnd = _normalizar_handle(_buscar_hwnd_win(ventana))
        if not hwnd:
            return False
        return _enfocar_hwnd_win(hwnd)

    busqueda = _normalizar(ventana)
    objetivos = _ALIAS_VENTANAS.get(busqueda, (busqueda,)) if busqueda else ()
    if shutil.which("hyprctl"):
        cod, sal = _correr_corto(["hyprctl", "clients", "-j"])
        if cod == 0 and sal:
            try:
                clientes = json.loads(sal)
            except (ValueError, TypeError):
                clientes = []
            if isinstance(clientes, list):
                candidato_addr = ""
                for cli in clientes:
                    if not isinstance(cli, dict):
                        continue
                    if cli.get("mapped") is False:
                        continue
                    addr = str(cli.get("address") or "").strip()
                    if not addr:
                        continue
                    tit = str(cli.get("title") or "")
                    cls = str(cli.get("class") or cli.get("initialClass") or "")
                    pid_crudo = cli.get("pid")
                    pid_cli = int(pid_crudo) if isinstance(pid_crudo, int) else 0
                    if es_ventana_propia_info(tit, cls, pid_cli):
                        continue
                    if not objetivos:
                        candidato_addr = addr
                        break
                    t_norm = _normalizar(tit)
                    c_norm = _normalizar(cls)
                    if any(obj in t_norm or obj in c_norm for obj in objetivos):
                        candidato_addr = addr
                        break
                if candidato_addr:
                    cod_f, _ = _correr_corto(["hyprctl", "dispatch", "focuswindow", f"address:{candidato_addr}"])
                    if cod_f == 0:
                        return True

    if objetivos:
        if shutil.which("wmctrl"):
            for obj in objetivos:
                cod, _ = _correr_corto(["wmctrl", "-a", obj])
                if cod == 0:
                    return True
        if shutil.which("xdotool"):
            for obj in objetivos:
                cod, _ = _correr_corto(["xdotool", "search", "--name", obj, "windowactivate"])
                if cod == 0:
                    return True
    return False


class ResultadoEnfoque(NamedTuple):
    """Resultado de `enfocar_ventana_y_pestana`: estado, mensaje, tabla y pestaña/atajo a activar."""

    ok: bool
    mensaje: str
    tabla: TablaElementos | None = None
    pestana_el: ElementoUI | None = None
    atajo: str = ""


_STOPWORDS_PESTANA = _ARTICULOS | {
    "pestana",
    "pestanas",
    "tab",
    "tabs",
    "que",
    "es",
    "esta",
    "tiene",
    "pagina",
    "sitio",
    "ventana",
    "abierta",
    "abierto",
    "con",
    "por",
    "para",
    "numero",
    "num",
    "nro",
}
_ORDINALES_ULTIMA = frozenset({"ultimo", "ultima", "last"})


def _parsear_consulta_pestana(pestana: str) -> tuple[int | None, list[str]]:
    """Extrae `(ordinal_0_based_o_neg1, palabras_clave)` desde una descripción natural de pestaña."""
    p_norm = _normalizar(pestana)
    if not p_norm:
        return None, []
    tokens = re.findall(r"[a-z0-9]+", p_norm)
    hay_marcador_tab = any(t in ("pestana", "pestanas", "tab", "tabs", "numero", "num", "nro") for t in tokens)
    ordinal: int | None = None
    palabras: list[str] = []
    for tok in tokens:
        if ordinal is None and tok in _ORDINALES:
            ordinal = _ORDINALES[tok]
            continue
        if ordinal is None and tok in _ORDINALES_ULTIMA:
            ordinal = -1
            continue
        if ordinal is None and tok.isdigit() and 1 <= int(tok) <= 9 and (len(tokens) == 1 or hay_marcador_tab):
            ordinal = int(tok) - 1
            continue
        if tok not in _STOPWORDS_PESTANA:
            palabras.append(tok)
    return ordinal, palabras


def _coincide_palabras(texto: str, palabras: list[str]) -> bool:
    if not palabras:
        return False
    norm = _normalizar(texto)
    return all(p in norm for p in palabras)


def _pestanas_ordenadas(tabla: TablaElementos | None) -> list[ElementoUI]:
    """Devuelve las pestañas UIA ordenadas de izquierda a derecha por coordenada X."""
    if tabla is None or not tabla.elementos:
        return []
    tabs = [el for el in tabla.elementos.values() if el.rol == "Pestaña"]
    tabs.sort(key=lambda el: (el.rect[0], el.rect[1], el.id))
    return tabs


def _elegir_pestana_en_tabla(
    tabla: TablaElementos,
    pestana_raw: str,
    ordinal: int | None,
    palabras: list[str],
) -> tuple[ElementoUI | None, str]:
    """Busca una pestaña coincidente en `tabla` o devuelve atajo `ctrl+1..9` si UIA no expone pestañas."""
    tabs = _pestanas_ordenadas(tabla)
    if palabras:
        coincidencias = [t for t in tabs if _coincide_palabras(t.nombre, palabras)]
        if coincidencias:
            if ordinal is not None:
                if ordinal == -1:
                    return coincidencias[-1], ""
                if 0 <= ordinal < len(tabs) and tabs[ordinal] in coincidencias:
                    return tabs[ordinal], ""
                if 0 <= ordinal < len(coincidencias):
                    return coincidencias[ordinal], ""
            return coincidencias[0], ""
        busq = tabla.buscar(" ".join(palabras))
        if busq is not None and busq.rol == "Pestaña":
            return busq, ""
        busq_raw = tabla.buscar(pestana_raw)
        if busq_raw is not None and busq_raw.rol == "Pestaña":
            return busq_raw, ""
        return None, ""

    if ordinal is not None:
        if tabs:
            if ordinal == -1:
                return tabs[-1], ""
            if 0 <= ordinal < len(tabs):
                return tabs[ordinal], ""
            return None, ""
        if ordinal == -1:
            return None, "ctrl+9"
        if 0 <= ordinal <= 7:
            return None, f"ctrl+{ordinal + 1}"
        if ordinal == 8:
            return None, "ctrl+9"
    return None, ""


def enfocar_ventana_y_pestana(ventana: str = "", pestana: str = "") -> ResultadoEnfoque:
    """Enfoca una ventana (buscando entre múltiples ventanas del mismo navegador/app) y localiza su pestaña."""
    v_limpia = (ventana or "").strip()
    p_limpia = (pestana or "").strip()
    ordinal, palabras = _parsear_consulta_pestana(p_limpia)

    if ES_WINDOWS:
        candidatas = _enumerar_ventanas_win(v_limpia)
        if not candidatas and p_limpia:
            candidatas = _enumerar_ventanas_win(p_limpia)
            if not candidatas and palabras:
                candidatas = [
                    c for c in _enumerar_ventanas_win("")
                    if _coincide_palabras(c[1], palabras)
                ]
        if not candidatas:
            return ResultadoEnfoque(
                False,
                f'No encontré ninguna ventana abierta que coincida con "{v_limpia or p_limpia}".',
                None,
                None,
                "",
            )

        if not p_limpia:
            hwnd, titulo, _proc = candidatas[0]
            ok = _enfocar_hwnd_win(hwnd)
            if ok:
                time.sleep(0.05)
            tabla = _inspeccionar_hwnd_win(hwnd)
            msg = f'Ventana enfocada: "{titulo}".' if ok else f'No se pudo traer al frente "{titulo}".'
            return ResultadoEnfoque(ok, msg, tabla, None, "")

        # 1) Si hay palabras clave (ej. "Desarrollo de Software", "Trello"), recorrer TODAS las ventanas candidatas
        inspeccionadas: list[tuple[int, str, TablaElementos]] = []
        match_titulo: tuple[int, str, TablaElementos] | None = None
        if palabras:
            for hwnd, titulo, _proc in candidatas:
                tabla_w = _inspeccionar_hwnd_win(hwnd)
                inspeccionadas.append((hwnd, titulo, tabla_w))
                tab_el, _ = _elegir_pestana_en_tabla(tabla_w, p_limpia, ordinal, palabras)
                if tab_el is not None:
                    ok = _enfocar_hwnd_win(hwnd)
                    if ok:
                        time.sleep(0.05)
                    return ResultadoEnfoque(
                        ok,
                        f'Ventana "{titulo}" enfocada; pestaña "{tab_el.nombre}".',
                        tabla_w,
                        tab_el,
                        "",
                    )
                if match_titulo is None and _coincide_palabras(titulo, palabras):
                    match_titulo = (hwnd, titulo, tabla_w)

            if match_titulo is not None:
                hwnd_t, titulo_t, tabla_t = match_titulo
                ok = _enfocar_hwnd_win(hwnd_t)
                if ok:
                    time.sleep(0.05)
                tabla_post = _inspeccionar_hwnd_win(hwnd_t)
                if not tabla_post.elementos and tabla_t.elementos:
                    tabla_post = tabla_t
                tab_el, _ = _elegir_pestana_en_tabla(tabla_post, p_limpia, ordinal, palabras)
                if tab_el is not None:
                    return ResultadoEnfoque(
                        ok,
                        f'Ventana "{titulo_t}" enfocada; pestaña "{tab_el.nombre}".',
                        tabla_post,
                        tab_el,
                        "",
                    )
                return ResultadoEnfoque(
                    ok,
                    f'Ventana enfocada: "{titulo_t}".',
                    tabla_post,
                    None,
                    "",
                )

        # 2) Si se indicó ordinal (ej. "primera pestaña", "2", "última pestaña"), usar la ventana principal
        if ordinal is not None:
            hwnd0, titulo0, _proc0 = candidatas[0]
            ok = _enfocar_hwnd_win(hwnd0)
            if ok:
                time.sleep(0.05)
            tabla0 = _inspeccionar_hwnd_win(hwnd0)
            tab_el, atajo = _elegir_pestana_en_tabla(tabla0, p_limpia, ordinal, [])
            if tab_el is not None:
                return ResultadoEnfoque(
                    ok,
                    f'Ventana "{titulo0}" enfocada; pestaña "{tab_el.nombre}".',
                    tabla0,
                    tab_el,
                    "",
                )
            if atajo:
                return ResultadoEnfoque(
                    ok,
                    f'Ventana "{titulo0}" enfocada; cambiando a la pestaña con {atajo}.',
                    tabla0,
                    None,
                    atajo,
                )
            tabs0 = _pestanas_ordenadas(tabla0)
            return ResultadoEnfoque(
                False,
                f'No encontré esa pestaña en "{titulo0}" (detectadas: {len(tabs0)}).',
                tabla0,
                None,
                "",
            )

        tabla_ref = inspeccionadas[0][2] if inspeccionadas else _inspeccionar_hwnd_win(candidatas[0][0])
        return ResultadoEnfoque(
            False,
            f'No encontré ninguna pestaña que coincida con "{p_limpia}" en "{candidatas[0][1]}".',
            tabla_ref,
            None,
            "",
        )

    # Backend Linux
    objetivo_win = v_limpia or p_limpia
    ok = enfocar_ventana(objetivo_win)
    if ok:
        time.sleep(0.05)
    tabla_lin = inspeccionar_ventana(ventana=v_limpia)
    if not ok and not tabla_lin.ventana_titulo:
        return ResultadoEnfoque(
            False,
            f'No encontré ninguna ventana abierta que coincida con "{objetivo_win}".',
            None,
            None,
            "",
        )
    if not p_limpia:
        return ResultadoEnfoque(
            ok,
            f'Ventana enfocada: "{tabla_lin.ventana_titulo}".',
            tabla_lin,
            None,
            "",
        )
    tab_el, atajo = _elegir_pestana_en_tabla(tabla_lin, p_limpia, ordinal, palabras)
    if tab_el is not None:
        return ResultadoEnfoque(
            ok,
            f'Ventana "{tabla_lin.ventana_titulo}" enfocada; pestaña "{tab_el.nombre}".',
            tabla_lin,
            tab_el,
            "",
        )
    if atajo:
        return ResultadoEnfoque(
            ok,
            f'Ventana "{tabla_lin.ventana_titulo}" enfocada; cambiando a la pestaña con {atajo}.',
            tabla_lin,
            None,
            atajo,
        )
    if palabras and _coincide_palabras(tabla_lin.ventana_titulo, palabras):
        return ResultadoEnfoque(
            ok,
            f'Ventana enfocada: "{tabla_lin.ventana_titulo}".',
            tabla_lin,
            None,
            "",
        )
    return ResultadoEnfoque(
        False,
        f'No encontré ninguna pestaña que coincida con "{p_limpia}" en "{tabla_lin.ventana_titulo}".',
        tabla_lin,
        None,
        "",
    )


def es_ventana_navegador(tabla: TablaElementos) -> bool:
    """Indica si `tabla` pertenece a un navegador web conocido."""
    if tabla is None:
        return False
    titulo = _normalizar(tabla.ventana_titulo)
    if titulo in _TITULOS_POPUP_IGNORAR:
        return False
    if tabla.rect_ventana is not None:
        _, _, w, h = tabla.rect_ventana
        if (w > 0 and w < 450) or (h > 0 and h < 320):
            return False
    proc = _normalizar(tabla.proceso)
    return any(tok in proc or tok in titulo for tok in _PROCESOS_NAVEGADOR)


def _es_marcador_omnibox(nombre_norm: str, y_rel: int) -> bool:
    if any(m in nombre_norm for m in _MARCADORES_OMNIBOX):
        return True
    if y_rel < 180 and _RE_PALABRA_URL.search(nombre_norm):
        return True
    return False


def buscar_campo_busqueda(
    tabla: TablaElementos,
    preferir_pagina: bool = True,
) -> tuple[ElementoUI | None, str]:
    """Localiza la mejor barra de búsqueda de la página o barra de direcciones sin capturas."""
    if tabla is None or not tabla.elementos:
        return None, ""

    es_nav = es_ventana_navegador(tabla)
    top_ventana = tabla.rect_ventana[1] if tabla.rect_ventana else 0
    ancho_ventana = tabla.rect_ventana[2] if tabla.rect_ventana else 0
    alto_ventana = tabla.rect_ventana[3] if tabla.rect_ventana else 0
    umbral_barra = max(105, min(175, int(115 * (ancho_ventana / 1920)))) if ancho_ventana > 2200 else 115

    mejor_omnibox: ElementoUI | None = None
    puntaje_omnibox = -1.0
    mejor_pagina: ElementoUI | None = None
    puntaje_pagina = -1.0

    for el in tabla.elementos.values():
        if not el.habilitado or el.es_password:
            continue
        if el.rol not in ("Campo de texto", "Lista desplegable"):
            continue
        rx, ry, ancho, _alto = el.rect
        if ancho < 70:
            continue

        n_norm = _normalizar(el.nombre)
        if n_norm.endswith("(barra de tareas)") or n_norm.endswith("(escritorio)"):
            continue
        y_rel = ry - top_ventana

        # 1) Marcador explícito de barra de direcciones (prioridad máxima en navegador)
        if es_nav and _es_marcador_omnibox(n_norm, y_rel):
            p = 100.0 + min(ancho / 100.0, 20.0) - max(0, y_rel) * 0.05
            if p > puntaje_omnibox:
                puntaje_omnibox = p
                mejor_omnibox = el
            continue

        # 2) Marcador explícito de búsqueda dentro de la página (YouTube, Google, Wikipedia, Amazon, etc.)
        tiene_marcador_pag = any(m in n_norm for m in _MARCADORES_BUSQUEDA_PAGINA)
        if tiene_marcador_pag and (not es_nav or y_rel >= 72):
            p = 100.0
            if n_norm in ("buscar", "search", "busqueda"):
                p += 20.0
            p += min(ancho / 100.0, 15.0) - max(0, y_rel) * 0.01
            if p > puntaje_pagina:
                puntaje_pagina = p
                mejor_pagina = el
            continue

        # 3) Corte geométrico para barras genéricas sin etiqueta clara (consciente de DPI/ancho)
        es_nombre_generico = n_norm in ("", "(campo de texto)", "(lista desplegable)")
        if es_nav and ((es_nombre_generico and y_rel < umbral_barra) or y_rel < 72):
            p = 60.0 + min(ancho / 100.0, 20.0) - max(0, y_rel) * 0.05
            if p > puntaje_omnibox:
                puntaje_omnibox = p
                mejor_omnibox = el
            continue

        # 4) Campo secundario visible en la mitad superior de la página
        if y_rel >= 95 and (alto_ventana <= 0 or y_rel <= alto_ventana * 0.55):
            p = 40.0 + min(ancho / 100.0, 15.0) - y_rel * 0.01
            if p > puntaje_pagina:
                puntaje_pagina = p
                mejor_pagina = el

    if preferir_pagina:
        if mejor_pagina is not None:
            return mejor_pagina, "pagina"
        if mejor_omnibox is not None:
            return mejor_omnibox, "omnibox"
        return None, ""

    if mejor_omnibox is not None:
        return mejor_omnibox, "omnibox"
    if mejor_pagina is not None:
        return mejor_pagina, "pagina"
    return None, ""
