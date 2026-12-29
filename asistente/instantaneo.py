"""Motor de comandos instantáneos en local (<1 ms, sin LLM ni red).

Reconoce órdenes simples de un solo paso en español e inglés (scroll, atajos
de navegador/sistema, clics en la posición actual, texto citado y apertura
directa de apps o URLs) y devuelve ``None`` cuando la frase requiere
razonamiento del LLM o contiene varios pasos.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
import time
import unicodedata

VENTANA_REPETIR_DEFECTO = 15.0
LONGITUD_MAXIMA = 240

_TLDS_URL = (
    "gob.ve",
    "com.ve",
    "com",
    "org",
    "net",
    "io",
    "es",
    "ve",
    "edu",
    "gov",
    "dev",
    "ai",
    "tv",
    "app",
    "me",
    "co",
    "gg",
    "sh",
    "run",
)
_RE_TLDS = "|".join(re.escape(tld) for tld in _TLDS_URL)

_PATRON_CITAS = re.compile(r'"[^"]*"|\'[^\']*\'|«[^»]*»|“[^”]*”')
_PATRON_CITA_EXACTA = re.compile(
    r'^(?:"([^"]+)"|\'([^\']+)\'|«([^»]+)»|“([^”]+)”)$'
)
_PATRON_URL_EXPLICITA = re.compile(
    r"^https?://[A-Za-z0-9.-]+(?::\d{1,5})?(?:/\S*)?$",
    re.IGNORECASE,
)
_PATRON_DOMINIO = re.compile(
    rf"^(?:www\.)?[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?"
    rf"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)*\.(?:{_RE_TLDS})"
    rf"(?::\d{{1,5}})?(?:/\S*)?$",
    re.IGNORECASE,
)
_PATRON_URL_EN_TEXTO = re.compile(r"https?://\S+", re.IGNORECASE)

_PATRON_PREFIJO_CORTESIA = re.compile(
    r"^(?:(?:(?:oye|hola|hey)\s+)?apolo[\s,.:!]*|por\s+favor[\s,.:!]*|"
    r"please[\s,.:!]*|(?:me\s+)?(?:puedes|podr[ií]as)\s+)",
    re.IGNORECASE,
)
_PATRON_SUFIJO_CORTESIA = re.compile(
    r"[\s,]+(?:por\s+favor|please)$",
    re.IGNORECASE,
)
_PATRON_PUNTUACION_INICIAL = re.compile(r"^[¿¡\s]+")
_PATRON_PUNTUACION_FINAL = re.compile(r"[.!?]+$")

# Si aparece fuera de comillas, la frase es de varios pasos o requiere LLM.
_PATRON_COMPLEJO = re.compile(
    r"\b(?:y|e|luego|despues|entonces|para|donde|cuando|porque|si|con|sobre|"
    r"acerca|busca|buscar|encuentra|resume|explica|dime|cuanto|que|como|"
    r"cual|primero|segundo|video)\b"
)
_PATRON_SEPARADOR_EXTERNO = re.compile(r"[,;]|:(?!//)")

_PATRON_SCROLL_NUM = re.compile(
    r"^(baja|sube|scroll\s+down|scroll\s+up)\s+(\d+)(?:\s+(?:lineas?|pasos?|lines?|steps?))?$"
)
_PATRON_PRESIONA = re.compile(r"^(?:presiona|pulsa|aprieta|press)\s+(.+)$")
_PATRON_ESCRIBE = re.compile(r"^(?:escribe|escribir|type)\s+(.+)$", re.IGNORECASE)
_PATRON_PALABRA_SIMPLE = re.compile(r"^[A-Za-zÁÉÍÓÚÜÑáéíóúüñ0-9._-]+$")
_PATRON_ABRE = re.compile(r"^(?:abre|abrir|abreme|open)\s+(.+)$", re.IGNORECASE)
_PATRON_ARTICULO_INICIAL = re.compile(r"^(?:el|la|los|las|the)\s+", re.IGNORECASE)
_PATRON_PALABRA_APP = re.compile(r"^[A-Za-zÁÉÍÓÚÜÑáéíóúüñ0-9.+-]+$")
_PATRON_NO_APP = re.compile(r"\b(?:en|in|modo|desde|hasta|sin|bajo)\b")

_SCROLL_FIJO: dict[str, tuple[int, str]] = {
    "baja": (-4, "Bajando."),
    "bajar": (-4, "Bajando."),
    "scroll down": (-4, "Bajando."),
    "sube": (4, "Subiendo."),
    "subir": (4, "Subiendo."),
    "scroll up": (4, "Subiendo."),
    "baja un poco": (-2, "Bajando."),
    "baja poco": (-2, "Bajando."),
    "scroll down a bit": (-2, "Bajando."),
    "scroll down a little": (-2, "Bajando."),
    "sube un poco": (2, "Subiendo."),
    "sube poco": (2, "Subiendo."),
    "scroll up a bit": (2, "Subiendo."),
    "scroll up a little": (2, "Subiendo."),
    "baja mucho": (-10, "Bajando."),
    "baja bastante": (-10, "Bajando."),
    "scroll down a lot": (-10, "Bajando."),
    "sube mucho": (10, "Subiendo."),
    "sube bastante": (10, "Subiendo."),
    "scroll up a lot": (10, "Subiendo."),
    "baja media pagina": (-7, "Bajando."),
    "scroll down half a page": (-7, "Bajando."),
    "sube media pagina": (7, "Subiendo."),
    "scroll up half a page": (7, "Subiendo."),
    "baja una pagina": (-14, "Bajando."),
    "baja pagina": (-14, "Bajando."),
    "pagina abajo": (-14, "Bajando."),
    "page down": (-14, "Bajando."),
    "sube una pagina": (14, "Subiendo."),
    "sube pagina": (14, "Subiendo."),
    "pagina arriba": (14, "Subiendo."),
    "page up": (14, "Subiendo."),
}

_ATAJOS: dict[str, tuple[str, str]] = {
    "siguiente pestana": ("ctrl+tab", "Pestaña siguiente."),
    "proxima pestana": ("ctrl+tab", "Pestaña siguiente."),
    "cambia de pestana": ("ctrl+tab", "Pestaña siguiente."),
    "cambiar pestana": ("ctrl+tab", "Pestaña siguiente."),
    "next tab": ("ctrl+tab", "Pestaña siguiente."),
    "pestana anterior": ("ctrl+shift+tab", "Pestaña anterior."),
    "previa pestana": ("ctrl+shift+tab", "Pestaña anterior."),
    "previous tab": ("ctrl+shift+tab", "Pestaña anterior."),
    "prev tab": ("ctrl+shift+tab", "Pestaña anterior."),
    "nueva pestana": ("ctrl+t", "Nueva pestaña."),
    "abre una nueva pestana": ("ctrl+t", "Nueva pestaña."),
    "abre nueva pestana": ("ctrl+t", "Nueva pestaña."),
    "abrir nueva pestana": ("ctrl+t", "Nueva pestaña."),
    "new tab": ("ctrl+t", "Nueva pestaña."),
    "cerrar pestana": ("ctrl+w", "Cerrando pestaña."),
    "cierra la pestana": ("ctrl+w", "Cerrando pestaña."),
    "cierra pestana": ("ctrl+w", "Cerrando pestaña."),
    "close tab": ("ctrl+w", "Cerrando pestaña."),
    "recargar": ("ctrl+r", "Recargando."),
    "recarga": ("ctrl+r", "Recargando."),
    "recarga la pagina": ("ctrl+r", "Recargando."),
    "actualiza la pagina": ("ctrl+r", "Recargando."),
    "actualizar pagina": ("ctrl+r", "Recargando."),
    "reload": ("ctrl+r", "Recargando."),
    "refresh": ("ctrl+r", "Recargando."),
    "atras": ("alt+left", "Volviendo atrás."),
    "volver atras": ("alt+left", "Volviendo atrás."),
    "ve atras": ("alt+left", "Volviendo atrás."),
    "ir atras": ("alt+left", "Volviendo atrás."),
    "go back": ("alt+left", "Volviendo atrás."),
    "adelante": ("alt+right", "Avanzando."),
    "ve adelante": ("alt+right", "Avanzando."),
    "ir adelante": ("alt+right", "Avanzando."),
    "go forward": ("alt+right", "Avanzando."),
    "acercar": ("ctrl+plus", "Acercando."),
    "haz zoom": ("ctrl+plus", "Acercando."),
    "mas zoom": ("ctrl+plus", "Acercando."),
    "zoom in": ("ctrl+plus", "Acercando."),
    "alejar": ("ctrl+minus", "Alejando."),
    "menos zoom": ("ctrl+minus", "Alejando."),
    "quita zoom": ("ctrl+minus", "Alejando."),
    "zoom out": ("ctrl+minus", "Alejando."),
    "deshacer": ("ctrl+z", "Deshaciendo."),
    "undo": ("ctrl+z", "Deshaciendo."),
    "copiar": ("ctrl+c", "Copiado."),
    "copy": ("ctrl+c", "Copiado."),
    "pegar": ("ctrl+v", "Pegado."),
    "paste": ("ctrl+v", "Pegado."),
    "seleccionar todo": ("ctrl+a", "Todo seleccionado."),
    "selecciona todo": ("ctrl+a", "Todo seleccionado."),
    "select all": ("ctrl+a", "Todo seleccionado."),
    "pausa": ("space", "Listo."),
    "pausar": ("space", "Listo."),
    "reproducir": ("space", "Listo."),
    "continuar": ("space", "Listo."),
    "play": ("space", "Listo."),
    "pause": ("space", "Listo."),
    "silenciar": ("volumemute", "Silenciado."),
    "silencia": ("volumemute", "Silenciado."),
    "mute": ("volumemute", "Silenciado."),
    "quita el sonido": ("volumemute", "Silenciado."),
    "quitar el sonido": ("volumemute", "Silenciado."),
    "sube el volumen": ("volumeup", "Subiendo volumen."),
    "subir el volumen": ("volumeup", "Subiendo volumen."),
    "volume up": ("volumeup", "Subiendo volumen."),
    "baja el volumen": ("volumedown", "Bajando volumen."),
    "bajar el volumen": ("volumedown", "Bajando volumen."),
    "volume down": ("volumedown", "Bajando volumen."),
}

_CLICS: dict[str, tuple[dict, str]] = {
    "clic": ({"boton": "izquierdo", "doble": False}, "Clic."),
    "click": ({"boton": "izquierdo", "doble": False}, "Clic."),
    "haz clic": ({"boton": "izquierdo", "doble": False}, "Clic."),
    "haz click": ({"boton": "izquierdo", "doble": False}, "Clic."),
    "da clic": ({"boton": "izquierdo", "doble": False}, "Clic."),
    "clic izquierdo": ({"boton": "izquierdo", "doble": False}, "Clic."),
    "haz clic izquierdo": ({"boton": "izquierdo", "doble": False}, "Clic."),
    "left click": ({"boton": "izquierdo", "doble": False}, "Clic."),
    "doble clic": ({"boton": "izquierdo", "doble": True}, "Doble clic."),
    "doble click": ({"boton": "izquierdo", "doble": True}, "Doble clic."),
    "haz doble clic": ({"boton": "izquierdo", "doble": True}, "Doble clic."),
    "haz doble click": ({"boton": "izquierdo", "doble": True}, "Doble clic."),
    "double click": ({"boton": "izquierdo", "doble": True}, "Doble clic."),
    "clic derecho": ({"boton": "derecho", "doble": False}, "Clic derecho."),
    "click derecho": ({"boton": "derecho", "doble": False}, "Clic derecho."),
    "haz clic derecho": ({"boton": "derecho", "doble": False}, "Clic derecho."),
    "haz click derecho": ({"boton": "derecho", "doble": False}, "Clic derecho."),
    "right click": ({"boton": "derecho", "doble": False}, "Clic derecho."),
}

_MODIFICADORES: dict[str, str] = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "alt": "alt",
    "shift": "shift",
    "mayus": "shift",
    "mayusculas": "shift",
    "win": "win",
    "super": "win",
    "windows": "win",
    "meta": "win",
}
_ORDEN_MODIFICADORES = ("ctrl", "alt", "shift", "win")

_TECLAS_SEGURAS: dict[str, str] = {
    "enter": "enter",
    "intro": "enter",
    "return": "enter",
    "escape": "escape",
    "esc": "escape",
    "space": "space",
    "espacio": "space",
    "tab": "tab",
    "tabulador": "tab",
    "backspace": "backspace",
    "retroceso": "backspace",
    "delete": "delete",
    "suprimir": "delete",
    "supr": "delete",
    "del": "delete",
    "up": "up",
    "arriba": "up",
    "down": "down",
    "abajo": "down",
    "left": "left",
    "izquierda": "left",
    "right": "right",
    "derecha": "right",
    "home": "home",
    "inicio": "home",
    "end": "end",
    "fin": "end",
    "pageup": "pageup",
    "repag": "pageup",
    "pagedown": "pagedown",
    "avpag": "pagedown",
    **{f"f{i}": f"f{i}" for i in range(1, 13)},
}

_COMBOS_BLOQUEADOS: set[str] = {
    "ctrl+alt+delete",
    "ctrl+alt+backspace",
    "win+l",
}


@dataclass
class AccionInstantanea:
    """Acción simple resuelta localmente sin invocar al LLM."""

    tipo: str        # "scroll" | "tecla" | "clic" | "escribir" | "abrir"
    datos: dict      # parámetros para ejecución
    respuesta: str   # confirmación breve en español (1-3 palabras, sin markdown)


def _normalizar(texto: str) -> str:
    """Pasa a minúsculas y elimina acentos/diacríticos."""
    sin_acentos = "".join(
        c for c in unicodedata.normalize("NFD", texto)
        if unicodedata.category(c) != "Mn"
    )
    return re.sub(r"\s+", " ", sin_acentos.lower()).strip()


def _limpiar_frase(texto: str) -> str:
    """Elimina fórmulas de cortesía y puntuación periférica preservando citas y dominios."""
    s = texto.strip()
    while s:
        nuevo = _PATRON_PUNTUACION_INICIAL.sub("", s)
        nuevo = _PATRON_PREFIJO_CORTESIA.sub("", nuevo)
        nuevo = _PATRON_PUNTUACION_INICIAL.sub("", nuevo)
        nuevo = _PATRON_PUNTUACION_FINAL.sub("", nuevo)
        nuevo = _PATRON_SUFIJO_CORTESIA.sub("", nuevo).strip()
        if nuevo == s:
            break
        s = nuevo
    return s


def _normalizar_combo(raw: str) -> str | None:
    """Valida y canonicaliza una tecla o combinación segura."""
    partes = [p for p in re.split(r"[\s+]+", _normalizar(raw)) if p]
    if not partes:
        return None

    mods: list[str] = []
    teclas: list[str] = []

    for p in partes:
        if p in _MODIFICADORES:
            m = _MODIFICADORES[p]
            if m in mods:
                return None
            mods.append(m)
        elif p in _TECLAS_SEGURAS:
            teclas.append(_TECLAS_SEGURAS[p])
        elif mods and re.fullmatch(r"[a-z0-9]", p):
            teclas.append(p)
        else:
            return None

    if len(teclas) != 1:
        return None

    mods_ordenados = sorted(mods, key=_ORDEN_MODIFICADORES.index)
    combo = "+".join([*mods_ordenados, teclas[0]])
    if combo in _COMBOS_BLOQUEADOS:
        return None
    return combo


class MotorInstantaneo:
    """Reconocedor rápido de comandos locales con memoria de último scroll."""

    VENTANA_REPETIR = VENTANA_REPETIR_DEFECTO

    def __init__(self) -> None:
        self._ultimo_scroll: tuple[float, int, int] | None = None

    def interpretar(self, texto: str, ahora: float | None = None) -> AccionInstantanea | None:
        """Interpreta una orden breve. Devuelve ``None`` si requiere al LLM."""
        if not texto:
            return None

        bruto = texto.strip()
        if not bruto or "\n" in bruto or "\r" in bruto or len(bruto) > LONGITUD_MAXIMA:
            return None

        limpio = _limpiar_frase(bruto)
        if not limpio:
            return None

        sin_citas = _PATRON_CITAS.sub("", limpio)
        sin_urls = _PATRON_URL_EN_TEXTO.sub("", sin_citas)
        if _PATRON_SEPARADOR_EXTERNO.search(sin_urls):
            return None

        norm_sin_citas = _normalizar(sin_citas)
        if _PATRON_COMPLEJO.search(norm_sin_citas):
            return None

        norm = _normalizar(limpio)
        t = time.monotonic() if ahora is None else ahora

        # 1. Escritura literal (antes de evaluar atajos por si el texto citado contiene palabras clave).
        accion = self._interpretar_escribir(limpio)
        if accion is not None:
            return accion

        # 2. Atajos de navegador, edición y volumen (antes de scroll para "baja/sube el volumen").
        if norm in _ATAJOS:
            teclas, resp = _ATAJOS[norm]
            return AccionInstantanea(tipo="tecla", datos={"teclas": teclas}, respuesta=resp)

        # 3. Tecla o combo explícito ("presiona enter", "pulsa ctrl+t").
        m_tecla = _PATRON_PRESIONA.match(norm)
        if m_tecla:
            combo = _normalizar_combo(m_tecla.group(1))
            if combo is None:
                return None
            return AccionInstantanea(tipo="tecla", datos={"teclas": combo}, respuesta="Listo.")

        # 4. Clics simples en la posición actual del cursor.
        if norm in _CLICS:
            datos, resp = _CLICS[norm]
            return AccionInstantanea(tipo="clic", datos=dict(datos), respuesta=resp)

        # 5. Repetición de scroll reciente.
        accion = self._interpretar_repetir_scroll(norm, t)
        if accion is not None:
            return accion

        # 6. Scroll explícito.
        accion = self._interpretar_scroll(norm, t)
        if accion is not None:
            return accion

        # 7. Apertura directa de URL o aplicación.
        return self._interpretar_abrir(limpio)

    def _interpretar_repetir_scroll(self, norm: str, ahora: float) -> AccionInstantanea | None:
        if norm not in ("otra vez", "de nuevo", "mas", "sigue bajando", "un poco mas"):
            return None
        if self._ultimo_scroll is None:
            return None

        marca, dx, dy = self._ultimo_scroll
        dt = ahora - marca
        if dt < 0 or dt > self.VENTANA_REPETIR:
            return None

        if norm == "un poco mas":
            nuevo_dy = (
                (-max(1, abs(dy) // 2) if dy < 0 else max(1, abs(dy) // 2))
                if dy != 0
                else 0
            )
            nuevo_dx = (
                (-max(1, abs(dx) // 2) if dx < 0 else max(1, abs(dx) // 2))
                if dx != 0
                else 0
            )
            self._ultimo_scroll = (ahora, dx, dy)
            resp = "Bajando." if nuevo_dy < 0 else ("Subiendo." if nuevo_dy > 0 else "Listo.")
            return AccionInstantanea(
                tipo="scroll",
                datos={"dy": nuevo_dy, "dx": nuevo_dx},
                respuesta=resp,
            )

        if norm == "sigue bajando" and dy >= 0:
            dy_exec = -abs(dy) if dy != 0 else -4
            self._ultimo_scroll = (ahora, dx, dy_exec)
            return AccionInstantanea(
                tipo="scroll",
                datos={"dy": dy_exec, "dx": dx},
                respuesta="Bajando.",
            )

        self._ultimo_scroll = (ahora, dx, dy)
        resp = "Bajando." if dy < 0 else ("Subiendo." if dy > 0 else "Listo.")
        return AccionInstantanea(
            tipo="scroll",
            datos={"dy": dy, "dx": dx},
            respuesta=resp,
        )

    def _interpretar_scroll(self, norm: str, ahora: float) -> AccionInstantanea | None:
        if norm in _SCROLL_FIJO:
            dy, resp = _SCROLL_FIJO[norm]
            self._ultimo_scroll = (ahora, 0, dy)
            return AccionInstantanea(tipo="scroll", datos={"dy": dy, "dx": 0}, respuesta=resp)

        m = _PATRON_SCROLL_NUM.match(norm)
        if m:
            verbo, cantidad_str = m.group(1), m.group(2)
            cantidad = int(cantidad_str)
            if not (1 <= cantidad <= 50):
                return None
            es_bajar = verbo.startswith("baja") or verbo.endswith("down")
            dy = -cantidad if es_bajar else cantidad
            resp = "Bajando." if es_bajar else "Subiendo."
            self._ultimo_scroll = (ahora, 0, dy)
            return AccionInstantanea(tipo="scroll", datos={"dy": dy, "dx": 0}, respuesta=resp)

        return None

    def _interpretar_escribir(self, limpio: str) -> AccionInstantanea | None:
        m = _PATRON_ESCRIBE.match(limpio)
        if not m:
            return None

        cuerpo = m.group(1).strip()
        if not cuerpo:
            return None

        m_cita = _PATRON_CITA_EXACTA.match(cuerpo)
        if m_cita:
            texto = next(g for g in m_cita.groups() if g is not None)
            if not texto:
                return None
            return AccionInstantanea(
                tipo="escribir",
                datos={"texto": texto},
                respuesta="Escribiendo.",
            )

        if _PATRON_PALABRA_SIMPLE.fullmatch(cuerpo):
            return AccionInstantanea(
                tipo="escribir",
                datos={"texto": cuerpo},
                respuesta="Escribiendo.",
            )

        return None

    def _interpretar_abrir(self, limpio: str) -> AccionInstantanea | None:
        m = _PATRON_ABRE.match(limpio)
        if not m:
            return None

        destino = m.group(1).strip()
        if not destino:
            return None

        if _PATRON_URL_EXPLICITA.fullmatch(destino):
            return AccionInstantanea(
                tipo="abrir",
                datos={"destino": destino, "es_url": True},
                respuesta="Abriendo.",
            )

        if _PATRON_DOMINIO.fullmatch(destino):
            return AccionInstantanea(
                tipo="abrir",
                datos={"destino": f"https://{destino}", "es_url": True},
                respuesta="Abriendo.",
            )

        destino_app = _PATRON_ARTICULO_INICIAL.sub("", destino).strip()
        norm_app = _normalizar(destino_app)
        if not destino_app or _PATRON_NO_APP.search(norm_app):
            return None

        palabras = destino_app.split()
        if not (1 <= len(palabras) <= 4):
            return None
        if not all(_PATRON_PALABRA_APP.fullmatch(p) for p in palabras):
            return None

        return AccionInstantanea(
            tipo="abrir",
            datos={"destino": destino_app, "es_url": False},
            respuesta="Abriendo.",
        )
