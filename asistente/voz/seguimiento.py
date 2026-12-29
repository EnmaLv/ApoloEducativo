"""Copiloto reactivo continuo guiado por intención natural.

Permite acompañar al usuario en tiempo real mientras habla sin depender de
comandos rígidos ni palabras mágicas de salida. Soporta tres estrategias:

  - ``dictado_vivo``: escribe en pantalla palabra a palabra conforme llegan
    transcripciones parciales y aplica autocorrecciones habladas o ediciones
    semánticas al cerrarse cada cláusula.
  - ``sintesis_viva``: mantiene y actualiza un resumen, esquema o apuntes
    limpios en el campo de texto activo tras cada cláusula finalizada.
  - ``acciones_vivas``: ejecuta acciones incrementales en silencio (por ejemplo,
    dibujar nodos en Paint o manipular la UI) a medida que el usuario aporta ideas.
"""
from __future__ import annotations

import inspect
import json
import re
import threading
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

from ..config import NOMBRE
from ..escritorio.accion import FocoCambiado, titulo_ventana_id, ventana_activa_id

MODOS_SEGUIMIENTO = frozenset({"dictado_vivo", "sintesis_viva", "acciones_vivas"})

_RUIDO_PURO = frozenset({"", "eh", "ehh", "mmm", "hmm", "ah", "ahh", "este", "um", "uh"})
_MULETILLAS_BORDE = frozenset({"eh", "ehh", "mmm", "este"})

_PATRON_CIERRE_O_EDICION = re.compile(
    r"\b(?:"
    r"deja de|deja eso|"
    r"para de|para ahora|para ya|"
    r"ya termine|ya acabe|ya no escribas|"
    r"deten(?:te|er|lo|la)?\b|"
    r"listo ya|listo hasta|listo gracias|"
    r"hasta ahi|eso es todo|corta\b|termina de|terminamos|no escribas|basta\b|"
    r"no perdon\w*|ah no\b|perdon(?:a|ame)?\b|quise decir|"
    r"mejor pon\b|mejor escribe|"
    r"borra(?:r|lo|la|me|s)?\b|elimina(?:r|lo|la)?\b|cambia\b|corrige\b|deshaz\b|"
    r"nueva linea|punto y aparte"
    r")"
)

_PATRON_EVALUACION_CLAVE = re.compile(
    r"(?:"
    # Cierre / pausa natural
    r"\b(?:deja de|deja eso|para de|para ahora|para ya|"
    r"ya termine|ya acabe|ya no\b|"
    r"deten(?:te|er|lo|la)?\b|"
    r"hasta ahi|eso es todo|corta\b|termina\b|terminamos\b|"
    r"no escribas|no copies|no anotes|basta\b|salir\b|"
    r"pausa el dictado|fin del dictado)\b|"
    r"(?:^listo\b|\bya listo\b|\blisto\s+(?:ya|hasta|gracias|por ahora|con eso|terminamos|termine|acabe)\b)|"
    # Edición / autocorrección / puntuación hablada
    r"\b(?:borra(?:r|lo|la|me|s)?|elimina(?:r|lo|la|me)?|quita(?:r|lo|la|me)?|suprime(?:r|lo|la)?|"
    r"limpia todo|cambia(?:r|lo|la|me)?|corrige(?:lo|la|me)?|reemplaza(?:r|lo|la|me)?|"
    r"en vez de|en lugar de|no perdon\w*|perdon(?:a|ame)?|quise decir|"
    r"mejor pon|mejor escribe|deshaz(?:lo|la)?|"
    r"nueva linea|salto de linea|punto y aparte|punto y seguido|"
    r"dos puntos|abre comillas|cierra comillas)\b|"
    # Cambio de tarea / interpelación al asistente
    r"^(?:apolo\b|oye apolo\b|abre\b|abreme\b|busca\b|buscame\b)|"
    r"\b(?:oye apolo|cierra la ventana|guarda el archivo)\b"
    r")"
)

_PATRON_YA_ESTA_ACENTUADO = re.compile(r"\bya\s+est[á]\b")
_PATRON_YA_ESTA_FINAL = re.compile(r"\bya\s+esta\s*(?:listo|todo|bien|gracias|por\s+ahora)?$")

_PATRON_DETENER_LOCAL = re.compile(
    r"(?:"
    r"\bdeja de (?:escribir|copiar|anotar|dictar)\b|"
    r"\bdeja de dictar\b|"
    r"\bno estes en modo dictado\b|"
    r"\bsal del modo dictado\b|"
    r"\bdeja eso\b|"
    r"\bpara (?:ahora|ya|de escribir|de dictar|de copiar|de anotar)\b|"
    r"\bya (?:termine|acabe)\b|"
    r"\bhasta ahi\b|"
    r"\beso es todo\b|"
    r"\blisto (?:gracias|ya|hasta ahi)\b|"
    r"^listo$|"
    r"\bdeten\w*|"
    r"\bbasta\b|"
    r"\bcorta\b|"
    r"\bterminamos\b|"
    r"\btermina de (?:escribir|dictar|copiar|anotar)\b|"
    r"\bno (?:escribas|copies|anotes)\b|"
    r"\bpausa el dictado\b|"
    r"\bfin del dictado\b|"
    r"^salir$"
    r")"
)

_PATRON_BORRAR_TODO = re.compile(r"\b(?:borra|limpia|elimina|quita|suprime)\s+todo\b")

_PATRON_BORRAR_FRASE = re.compile(
    r"^\s*(?:por favor\s+)?(?:borra|elimina|quita|suprime)(?:me)?\s+"
    r"(?:(?:todo\s+)?lo\s+que\s+dice\s+|la\s+frase\s+|el\s+texto\s+)?(.+?)\s*$",
    re.IGNORECASE,
)

_PATRON_REEMPLAZAR = re.compile(
    r"^\s*(?:por favor\s+)?(?:"
    r"(?:cambia|reemplaza)(?:me)?\s+(?:lo\s+que\s+dice\s+)?(.+?)\s+por\s+(.+)"
    r"|"
    r"en\s+(?:vez|lugar)\s+de\s+(.+?)\s+(?:pon|escribe|coloca)\s+(.+)"
    r")\s*$",
    re.IGNORECASE,
)

_PROMPT_EVALUADOR = """Eres el evaluador semántico en tiempo real de un copiloto continuo por voz.
Recibirás un JSON con:
- `objetivo_activo`: qué estás construyendo o ejecutando mientras la persona habla.
- `modo`: "dictado_vivo", "sintesis_viva" o "acciones_vivas".
- `documento_actual`: texto confirmado en pantalla (en modos de texto).
- `nuevo_fragmento_hablado`: la cláusula recién pronunciada por la persona.

Responde ÚNICAMENTE con un objeto JSON válido (sin texto adicional ni explicaciones) con esta forma exacta:
{
  "decision": "actualizar" | "actuar" | "detener" | "cambiar_tarea",
  "texto_actualizado": "...",
  "instruccion_accion": "...",
  "nueva_peticion": "...",
  "respuesta_voz": ""
}

Reglas obligatorias:
1. Cierre natural ("detener"): Si la persona expresa de CUALQUIER forma natural que terminó o quiere que dejes de escribir/resumir/dibujar/acompañar (ej. "ya terminé de dictar", "deja de escribir", "para ahora", "eso es todo", "listo gracias", "hasta ahí déjalo", "corta"), devuelve `"decision": "detener"`, `"texto_actualizado"` igual a `documento_actual` (NUNCA incluyas las palabras de cierre en el documento) y `"respuesta_voz": "Listo."`.
2. Cambio de tema ("cambiar_tarea"): Si la persona pide naturalmente parar Y hacer otra tarea distinta (ej. "deja de anotar y búscame música en YouTube" o "ya está, ahora guárdalo y cierra la ventana"), devuelve `"decision": "cambiar_tarea"`, `"texto_actualizado"` igual a `documento_actual`, `"nueva_peticion"` con la nueva orden clara, y `"respuesta_voz": ""`.
3. Dictado en vivo con autocorrección (`modo == "dictado_vivo"`, `"decision": "actualizar"`):
   - Integra `nuevo_fragmento_hablado` en `documento_actual` con puntuación limpia, mayúsculas correctas y sin muletillas ("eh", "este", "mmm").
   - Si la persona se autocorrige al vuelo o da una instrucción de edición sobre el texto ("nos vemos el martes, ah no perdón el jueves", "borra la última palabra", "cambia jueves por viernes", "nueva línea", "punto y aparte"), aplica la corrección directamente sobre `documento_actual` y devuelve el documento COMPLETO actualizado en `"texto_actualizado"`.
   - Mantén `"respuesta_voz": ""` (en silencio para no interrumpir a la persona).
4. Síntesis en vivo (`modo == "sintesis_viva"`, `"decision": "actualizar"`):
   - Integra las nuevas ideas de `nuevo_fragmento_hablado` en `documento_actual` siguiendo `objetivo_activo` (viñetas concisas, esquema, ideas clave; refina puntos previos si la persona corrigió algo).
   - Devuelve el documento COMPLETO actualizado en `"texto_actualizado"` y `"respuesta_voz": ""`.
5. Acciones continuas (`modo == "acciones_vivas"`, `"decision": "actuar"`):
   - Traduce la nueva idea de `nuevo_fragmento_hablado` en un paso concreto ejecutable en `"instruccion_accion"` orientado a `objetivo_activo` (ej. "En la ventana de Paint, dibuja un nuevo nodo conectado para la idea: ...").
   - Mantén `"respuesta_voz": ""` para actuar sin hablar encima del usuario."""


def _sin_tildes_lower(texto: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", (texto or "").lower())
        if unicodedata.category(c) != "Mn"
    )


def _normalizar(texto: str) -> str:
    """Pasa a minúsculas sin tildes y colapsa puntuación/espacios."""
    return re.sub(r"[^a-z0-9]+", " ", _sin_tildes_lower(texto)).strip()


def _es_ruido_o_vacio(fragmento: str) -> bool:
    """True si el fragmento está vacío o contiene solo puntuación/muletillas aisladas."""
    if not fragmento or not fragmento.strip():
        return True
    norm = _normalizar(fragmento)
    return norm in _RUIDO_PURO


def _es_ya_esta_cierre(texto: str, norm: str) -> bool:
    """Detecta 'ya está' acentuado o al final de la frase sin confundirlo con 'ya, esta ...'."""
    if _PATRON_YA_ESTA_ACENTUADO.search((texto or "").lower()):
        return True
    return _PATRON_YA_ESTA_FINAL.search(norm) is not None


def _parece_cierre_tentativo(parcial: str) -> bool:
    """Heurística rápida para retener el tecleo parcial ante posibles órdenes de cierre o edición."""
    norm = _normalizar(parcial)
    if not norm:
        return False
    if _es_ya_esta_cierre(parcial, norm):
        return True
    return _PATRON_CIERRE_O_EDICION.search(norm) is not None


def _requiere_evaluacion_edicion_o_cierre(texto: str) -> bool:
    """True solo si la cláusula contiene indicios de cierre, edición, autocorrección o cambio de tarea."""
    norm = _normalizar(texto)
    if not norm:
        return False
    if _es_ya_esta_cierre(texto, norm):
        return True
    return _PATRON_EVALUACION_CLAVE.search(norm) is not None


def _quitar_muletillas_borde(texto: str) -> str:
    """Elimina muletillas aisladas al inicio o final de una cláusula dictada."""
    palabras = (texto or "").strip().split()
    while palabras and _normalizar(palabras[0]) in _MULETILLAS_BORDE:
        palabras.pop(0)
    while palabras and _normalizar(palabras[-1]) in _MULETILLAS_BORDE:
        palabras.pop()
    return " ".join(palabras)


def _limpiar_y_unir_dictado_directo(doc_actual: str, texto_limpio: str) -> str:
    """Integra una frase normal en `doc_actual` en < 1 ms sin invocar ningún LLM."""
    limpio = _quitar_muletillas_borde(texto_limpio)
    if not limpio:
        return doc_actual
    debe_mayuscula = (not doc_actual) or bool(re.search(r"(?:[.!?]\s*|\n)$", doc_actual))
    if debe_mayuscula:
        for i, ch in enumerate(limpio):
            if ch.isalpha():
                limpio = limpio[:i] + ch.upper() + limpio[i + 1:]
                break
    if not doc_actual:
        return limpio
    if doc_actual.endswith((" ", "\n")):
        return f"{doc_actual}{limpio}"
    return f"{doc_actual} {limpio}"


def _buscar_ultima_subcadena_insensible(doc: str, aguja: str) -> tuple[int, int] | None:
    """Busca la última aparición de `aguja` en `doc` ignorando mayúsculas y tildes."""
    aguja_norm = _sin_tildes_lower(aguja).strip()
    if not aguja_norm or not doc:
        return None
    chars_norm: list[str] = []
    mapa_idx: list[int] = []
    for idx, ch in enumerate(doc):
        des = unicodedata.normalize("NFD", ch.lower())
        base = "".join(c for c in des if unicodedata.category(c) != "Mn")
        for c in base:
            chars_norm.append(c)
            mapa_idx.append(idx)
    texto_norm = "".join(chars_norm)
    pos = texto_norm.rfind(aguja_norm)
    if pos == -1:
        return None
    inicio = mapa_idx[pos]
    fin = mapa_idx[pos + len(aguja_norm) - 1] + 1
    while fin < len(doc) and unicodedata.category(doc[fin]) == "Mn":
        fin += 1
    return inicio, fin


def _limpiar_espacios_edicion(texto: str) -> str:
    """Normaliza dobles espacios y espacios sobrantes antes de signos de puntuación."""
    res = re.sub(r"[ \t]{2,}", " ", texto)
    res = re.sub(r"[ \t]+([.,;:!?])", r"\1", res)
    res = re.sub(r" *\n *", "\n", res)
    return res.strip(" \t")


def _limpiar_arg_frase(frase: str) -> str:
    return (frase or "").strip().strip(".,;:!?\"'«»“”").strip()


def _borrar_ultima_palabra(doc: str) -> str:
    if not doc or not doc.strip():
        return ""
    res = re.sub(r"\s*\S+\s*$", "", doc)
    return res.rstrip(" \t")


def _borrar_ultima_oracion(doc: str, es_linea: bool = False) -> str:
    if not doc or not doc.strip():
        return ""
    if es_linea and "\n" in doc:
        return doc.rsplit("\n", 1)[0].rstrip(" \t")
    limpio = doc.rstrip()
    # Buscar frontera de oración anterior (salto de línea o signo [.!?] seguido de espacio)
    coincidencias = list(re.finditer(r"(?:[.!?]\s+|\n)", limpio[:-1]))
    if not coincidencias:
        return ""
    corte = coincidencias[-1].end()
    return limpio[:corte].rstrip(" \t")


def _es_ventana_apolo(titulo: str) -> bool:
    t = (titulo or "").strip().lower()
    n = (NOMBRE or "").strip().lower()
    return bool(t and n and t == n)


def _llamar_llm_con_timeout(llm, mensajes: list[dict], timeout_max: float):
    """Llama a `llm.completar(..., timeout_max=...)` si la firma lo soporta (compatibilidad con mocks)."""
    try:
        sig = inspect.signature(llm.completar)
        params = sig.parameters
        acepta_timeout = (
            "timeout_max" in params
            or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        )
    except (TypeError, ValueError):
        acepta_timeout = False
    if acepta_timeout:
        return llm.completar(mensajes, herramientas=[], timeout_max=timeout_max)
    return llm.completar(mensajes, herramientas=[])


def _extraer_prefijo_estable(texto_parcial: str) -> str:
    """Extrae las palabras ya estabilizadas de una transcripción parcial para evitar parpadeo."""
    if not texto_parcial or not texto_parcial.strip():
        return ""
    termina_en_espacio = texto_parcial[-1].isspace()
    palabras = texto_parcial.split()
    if termina_en_espacio:
        return " ".join(palabras)
    if len(palabras) >= 2:
        if len(palabras[-1]) >= 4 or palabras[-1][-1] in ".,;:!?":
            return " ".join(palabras)
        return " ".join(palabras[:-1])
    unica = palabras[0]
    return unica if (len(unica) >= 4 or unica[-1] in ".,;:!?") else ""


def _parsear_json_decision(contenido: str) -> dict | None:
    """Extrae un objeto JSON desde la respuesta del LLM, tolerando cercas ```json."""
    bruto = (contenido or "").strip()
    if not bruto:
        return None
    if bruto.startswith("```"):
        bruto = re.sub(r"^```(?:json)?\s*", "", bruto, flags=re.IGNORECASE)
        bruto = re.sub(r"\s*```$", "", bruto).strip()
    try:
        datos = json.loads(bruto)
        if isinstance(datos, dict):
            return datos
    except ValueError:
        pass
    inicio = bruto.find("{")
    fin = bruto.rfind("}")
    if inicio != -1 and fin > inicio:
        try:
            datos = json.loads(bruto[inicio:fin + 1])
            if isinstance(datos, dict):
                return datos
        except ValueError:
            pass
    return None


@dataclass
class ResultadoSeguimiento:
    """Resultado de evaluar una cláusula hablada durante el seguimiento continuo."""

    accion: str                  # "continuar" | "detener" | "cambiar_tarea" | "foco_pausado"
    texto_pantalla: str = ""     # estado actual del texto en pantalla
    respuesta_voz: str = ""      # vacío "" al continuar en silencio; breve ("Listo.") al detener
    nueva_peticion: str = ""     # poblado cuando accion == "cambiar_tarea"
    foco_pausado: bool = False   # True si el usuario cambió de ventana y se protegió el foco


class GestorSeguimiento:
    """Gestor thread-safe del copiloto continuo en vivo (dictado, síntesis y acciones)."""

    def __init__(self, intervalo_parcial: float = 0.05) -> None:
        self._lock = threading.RLock()
        self.activo: bool = False
        self.objetivo: str = ""
        self.modo: str = "dictado_vivo"
        self.texto_confirmado: str = ""
        self.texto_en_pantalla: str = ""
        self.hwnd_objetivo: int | None = None
        self.titulo_objetivo: str = ""
        self._ultimo_parcial_t: float = 0.0
        self._hubo_parcial: bool = False
        self.intervalo_parcial: float = float(intervalo_parcial)

    def iniciar(
        self,
        objetivo: str,
        modo: str = "dictado_vivo",
        texto_inicial: str = "",
        hwnd_objetivo: int | None = None,
    ) -> str:
        """Activa el seguimiento continuo, fija la ventana objetivo y reinicia los búferes."""
        modo_norm = (modo or "dictado_vivo").strip().lower()
        if modo_norm not in MODOS_SEGUIMIENTO:
            modo_norm = "dictado_vivo"
        objetivo_limpio = (objetivo or "").strip() or "Acompañar y escribir en tiempo real lo que dice la persona"
        inicial = texto_inicial or ""

        hwnd_pin = hwnd_objetivo
        titulo_pin = ""
        if modo_norm in ("dictado_vivo", "sintesis_viva"):
            if hwnd_pin is None:
                candidato = ventana_activa_id()
                if candidato is not None:
                    tit = titulo_ventana_id(candidato)
                    if not _es_ventana_apolo(tit):
                        hwnd_pin = candidato
                        titulo_pin = tit
            else:
                titulo_pin = titulo_ventana_id(hwnd_pin)

        with self._lock:
            self.activo = True
            self.objetivo = objetivo_limpio
            self.modo = modo_norm
            self.texto_confirmado = inicial
            self.texto_en_pantalla = inicial
            self.hwnd_objetivo = hwnd_pin
            self.titulo_objetivo = titulo_pin
            self._ultimo_parcial_t = 0.0
            self._hubo_parcial = False
        return f"Seguimiento en vivo activado ({modo_norm}): {objetivo_limpio}."

    def detener(self) -> str:
        """Desactiva el seguimiento continuo y devuelve un resumen breve."""
        with self._lock:
            estaba_activo = self.activo
            modo_previo = self.modo
            self.activo = False
            self.hwnd_objetivo = None
            self.titulo_objetivo = ""
            self._hubo_parcial = False
        if not estaba_activo:
            return "No había ningún seguimiento en vivo activo."
        return f"Seguimiento en vivo detenido ({modo_previo})."

    def estado(self) -> dict:
        """Instantánea thread-safe del estado actual del seguimiento."""
        with self._lock:
            return {
                "activo": self.activo,
                "modo": self.modo,
                "objetivo": self.objetivo,
                "texto_confirmado": self.texto_confirmado,
                "texto_en_pantalla": self.texto_en_pantalla,
                "hwnd_objetivo": self.hwnd_objetivo,
                "titulo_objetivo": self.titulo_objetivo,
            }

    def _llamar_sincronizar(
        self,
        sincronizar_fn: Callable,
        anterior: str,
        nuevo: str,
        marca_origen: float | None = None,
    ) -> str:
        """Invoca `sincronizar_fn` con guarda de foco/antigüedad si la firma los admite."""
        if self.modo in ("dictado_vivo", "sintesis_viva"):
            if self.hwnd_objetivo is None or (not self.texto_confirmado and not self.texto_en_pantalla):
                candidato = ventana_activa_id()
                if candidato is not None and candidato != self.hwnd_objetivo:
                    tit = titulo_ventana_id(candidato)
                    if not _es_ventana_apolo(tit):
                        self.hwnd_objetivo = candidato
                        self.titulo_objetivo = tit

        acepta_kwargs = False
        try:
            sig = inspect.signature(sincronizar_fn)
            params = sig.parameters
            acepta_kwargs = (
                "hwnd_objetivo" in params
                or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
            )
        except (TypeError, ValueError):
            acepta_kwargs = False

        if acepta_kwargs:
            return sincronizar_fn(
                anterior,
                nuevo,
                hwnd_objetivo=self.hwnd_objetivo,
                marca_origen=marca_origen,
                max_edad_s=3.5 if marca_origen is not None else None,
            )
        return sincronizar_fn(anterior, nuevo)

    def procesar_parcial(
        self,
        texto_parcial: str,
        sincronizar_fn: Callable[[str, str], str],
        ahora: float | None = None,
    ) -> str | None:
        """Escribe en pantalla el prefijo estable de una transcripción parcial (solo `dictado_vivo`)."""
        marca_origen = time.monotonic()
        with self._lock:
            if not self.activo or self.modo != "dictado_vivo":
                return None
            t_actual = marca_origen if ahora is None else float(ahora)
            if self._hubo_parcial and (t_actual - self._ultimo_parcial_t) < self.intervalo_parcial:
                return None
            if not texto_parcial or not texto_parcial.strip():
                return None
            if _parece_cierre_tentativo(texto_parcial):
                return None
            estable = _extraer_prefijo_estable(texto_parcial)
            if not estable:
                return None
            borrador = _limpiar_y_unir_dictado_directo(self.texto_confirmado, estable)
            if not borrador.startswith(self.texto_en_pantalla):
                return None
            self._ultimo_parcial_t = t_actual
            self._hubo_parcial = True
            if borrador != self.texto_en_pantalla:
                try:
                    self.texto_en_pantalla = self._llamar_sincronizar(
                        sincronizar_fn,
                        self.texto_en_pantalla,
                        borrador,
                        marca_origen=marca_origen,
                    )
                except FocoCambiado:
                    return None
            return self.texto_en_pantalla

    def procesar_clausula_final(
        self,
        fragmento: str,
        llm,
        sincronizar_fn: Callable[[str, str], str],
        ejecutar_agente_fn: Callable[[str], str] | None = None,
    ) -> ResultadoSeguimiento:
        """Evalúa una cláusula hablada completa y aplica escritura directa, edición, acción o cierre."""
        marca_origen = time.monotonic()
        with self._lock:
            if not self.activo:
                return ResultadoSeguimiento(
                    accion="detener",
                    texto_pantalla=self.texto_en_pantalla,
                    respuesta_voz="",
                )
            texto_limpio = (fragmento or "").strip()
            if _es_ruido_o_vacio(texto_limpio):
                return ResultadoSeguimiento(
                    accion="continuar",
                    texto_pantalla=self.texto_en_pantalla,
                    respuesta_voz="",
                )
            objetivo = self.objetivo
            modo = self.modo
            doc_actual = self.texto_confirmado

        # Ruta instantánea (0 ms, 0 llamadas LLM) para frases normales en dictado_vivo
        if modo == "dictado_vivo" and not _requiere_evaluacion_edicion_o_cierre(texto_limpio):
            texto_actualizado = _limpiar_y_unir_dictado_directo(doc_actual, texto_limpio)
            with self._lock:
                if not self.activo:
                    return ResultadoSeguimiento(
                        accion="detener",
                        texto_pantalla=self.texto_en_pantalla,
                        respuesta_voz="",
                    )
                try:
                    nueva_pantalla = self._llamar_sincronizar(
                        sincronizar_fn,
                        self.texto_en_pantalla,
                        texto_actualizado,
                        marca_origen=marca_origen,
                    )
                except FocoCambiado:
                    return ResultadoSeguimiento(
                        accion="foco_pausado",
                        texto_pantalla=self.texto_en_pantalla,
                        respuesta_voz="",
                        foco_pausado=True,
                    )
                self.texto_confirmado = texto_actualizado
                self.texto_en_pantalla = nueva_pantalla
                self._hubo_parcial = False
                pantalla = self.texto_en_pantalla
            return ResultadoSeguimiento(
                accion="continuar",
                texto_pantalla=pantalla,
                respuesta_voz="",
            )

        payload_usuario: dict[str, str] = {
            "objetivo_activo": objetivo,
            "modo": modo,
            "nuevo_fragmento_hablado": texto_limpio,
        }
        if modo in ("dictado_vivo", "sintesis_viva"):
            payload_usuario["documento_actual"] = doc_actual

        mensajes_evaluacion = [
            {"role": "system", "content": _PROMPT_EVALUADOR},
            {"role": "user", "content": json.dumps(payload_usuario, ensure_ascii=False)},
        ]

        timeout_eval = 6.0 if modo == "acciones_vivas" else 2.5
        datos: dict | None = None
        if llm is not None:
            try:
                respuesta = _llamar_llm_con_timeout(llm, mensajes_evaluacion, timeout_max=timeout_eval)
                contenido = respuesta.get("content", "") if isinstance(respuesta, dict) else str(respuesta or "")
                datos = _parsear_json_decision(contenido)
            except Exception:
                datos = None

        if datos is None:
            datos = self._fallback_local_inteligente(modo, objetivo, doc_actual, texto_limpio)

        decision = str(datos.get("decision") or "").strip().lower()
        if decision not in ("actualizar", "actuar", "detener", "cambiar_tarea"):
            decision = "actuar" if modo == "acciones_vivas" else "actualizar"

        raw_texto = datos.get("texto_actualizado")
        instruccion_accion = str(datos.get("instruccion_accion") or "").strip()
        nueva_peticion = str(datos.get("nueva_peticion") or "").strip()
        respuesta_voz = str(datos.get("respuesta_voz") or "").strip()

        if decision == "detener":
            texto_final = (
                raw_texto
                if isinstance(raw_texto, str) and (raw_texto != "" or not doc_actual)
                else doc_actual
            )
            with self._lock:
                if not self.activo:
                    return ResultadoSeguimiento(
                        accion="detener",
                        texto_pantalla=self.texto_en_pantalla,
                        respuesta_voz="",
                    )
                if modo in ("dictado_vivo", "sintesis_viva"):
                    if self.texto_en_pantalla != texto_final:
                        try:
                            self.texto_en_pantalla = self._llamar_sincronizar(
                                sincronizar_fn,
                                self.texto_en_pantalla,
                                texto_final,
                                marca_origen=marca_origen,
                            )
                        except FocoCambiado:
                            pass
                    self.texto_confirmado = texto_final
                self.activo = False
                self.hwnd_objetivo = None
                self.titulo_objetivo = ""
                self._hubo_parcial = False
                pantalla = self.texto_en_pantalla
            return ResultadoSeguimiento(
                accion="detener",
                texto_pantalla=pantalla,
                respuesta_voz=respuesta_voz or "Listo.",
            )

        if decision == "cambiar_tarea":
            texto_final = (
                raw_texto
                if isinstance(raw_texto, str) and (raw_texto != "" or not doc_actual)
                else doc_actual
            )
            with self._lock:
                if not self.activo:
                    return ResultadoSeguimiento(
                        accion="detener",
                        texto_pantalla=self.texto_en_pantalla,
                        respuesta_voz="",
                    )
                if modo in ("dictado_vivo", "sintesis_viva"):
                    if self.texto_en_pantalla != texto_final:
                        try:
                            self.texto_en_pantalla = self._llamar_sincronizar(
                                sincronizar_fn,
                                self.texto_en_pantalla,
                                texto_final,
                                marca_origen=marca_origen,
                            )
                        except FocoCambiado:
                            pass
                    self.texto_confirmado = texto_final
                self.activo = False
                self.hwnd_objetivo = None
                self.titulo_objetivo = ""
                self._hubo_parcial = False
                pantalla = self.texto_en_pantalla
            return ResultadoSeguimiento(
                accion="cambiar_tarea",
                texto_pantalla=pantalla,
                respuesta_voz=respuesta_voz,
                nueva_peticion=nueva_peticion or texto_limpio,
            )

        if decision == "actualizar":
            texto_actualizado = raw_texto if isinstance(raw_texto, str) else doc_actual
            with self._lock:
                if not self.activo:
                    return ResultadoSeguimiento(
                        accion="detener",
                        texto_pantalla=self.texto_en_pantalla,
                        respuesta_voz="",
                    )
                try:
                    nueva_pantalla = self._llamar_sincronizar(
                        sincronizar_fn,
                        self.texto_en_pantalla,
                        texto_actualizado,
                        marca_origen=marca_origen,
                    )
                except FocoCambiado:
                    return ResultadoSeguimiento(
                        accion="foco_pausado",
                        texto_pantalla=self.texto_en_pantalla,
                        respuesta_voz="",
                        foco_pausado=True,
                    )
                self.texto_confirmado = texto_actualizado
                self.texto_en_pantalla = nueva_pantalla
                self._hubo_parcial = False
                pantalla = self.texto_en_pantalla
            return ResultadoSeguimiento(
                accion="continuar",
                texto_pantalla=pantalla,
                respuesta_voz="",
            )

        # decision == "actuar"
        with self._lock:
            if not self.activo:
                return ResultadoSeguimiento(
                    accion="detener",
                    texto_pantalla=self.texto_en_pantalla,
                    respuesta_voz="",
                )
        if ejecutar_agente_fn is not None and instruccion_accion:
            ejecutar_agente_fn(instruccion_accion)
        with self._lock:
            pantalla = self.texto_en_pantalla
        return ResultadoSeguimiento(
            accion="continuar",
            texto_pantalla=pantalla,
            respuesta_voz="",
        )

    @staticmethod
    def _fallback_local_inteligente(modo: str, objetivo: str, doc_actual: str, texto_limpio: str) -> dict:
        """Respaldo local determinista si el LLM falla, agota timeout o devuelve JSON inválido."""
        norm = _normalizar(texto_limpio)

        # 1. Cierre natural (aplica en todos los modos; nunca escribe la orden en el documento)
        if _PATRON_DETENER_LOCAL.search(norm) or _es_ya_esta_cierre(texto_limpio, norm):
            return {
                "decision": "detener",
                "texto_actualizado": doc_actual,
                "respuesta_voz": "Listo.",
            }

        if modo in ("dictado_vivo", "sintesis_viva"):
            # 2. Borrar / limpiar todo
            if _PATRON_BORRAR_TODO.search(norm):
                return {
                    "decision": "actualizar",
                    "texto_actualizado": "",
                    "respuesta_voz": "",
                }

            # 3. Nueva línea / salto de línea / punto y aparte
            if norm in ("nueva linea", "salto de linea", "punto y aparte"):
                base = doc_actual
                if norm == "punto y aparte" and base and not base.endswith((".", "!", "?", "\n")):
                    base = f"{base}."
                return {
                    "decision": "actualizar",
                    "texto_actualizado": f"{base}\n",
                    "respuesta_voz": "",
                }

            # 4. Reemplazar A por B
            sin_puntuacion_final = texto_limpio.strip().rstrip(".,;:!?")
            m_rep = _PATRON_REEMPLAZAR.match(sin_puntuacion_final)
            if m_rep:
                origen = _limpiar_arg_frase(m_rep.group(1) or m_rep.group(3) or "")
                destino = _limpiar_arg_frase(m_rep.group(2) or m_rep.group(4) or "")
                if origen and destino:
                    rango = _buscar_ultima_subcadena_insensible(doc_actual, origen)
                    if rango is not None:
                        ini, fin = rango
                        nuevo_doc = _limpiar_espacios_edicion(doc_actual[:ini] + destino + doc_actual[fin:])
                        return {
                            "decision": "actualizar",
                            "texto_actualizado": nuevo_doc,
                            "respuesta_voz": "",
                        }
                return {
                    "decision": "actualizar",
                    "texto_actualizado": doc_actual,
                    "respuesta_voz": "",
                }

            # 5. Borrar frase / última palabra / última oración
            m_bor = _PATRON_BORRAR_FRASE.match(sin_puntuacion_final)
            if m_bor:
                objetivo_borrar = _limpiar_arg_frase(m_bor.group(1))
                obj_norm = _normalizar(objetivo_borrar)
                if obj_norm in ("eso", "lo ultimo", "la ultima palabra", "ultima palabra", "esa palabra"):
                    nuevo_doc = _borrar_ultima_palabra(doc_actual)
                elif obj_norm in (
                    "la ultima oracion",
                    "ultima oracion",
                    "la ultima frase",
                    "ultima frase",
                    "la ultima linea",
                    "ultima linea",
                ):
                    nuevo_doc = _borrar_ultima_oracion(doc_actual, es_linea=("linea" in obj_norm))
                else:
                    rango = _buscar_ultima_subcadena_insensible(doc_actual, objetivo_borrar)
                    if rango is not None:
                        ini, fin = rango
                        nuevo_doc = _limpiar_espacios_edicion(doc_actual[:ini] + doc_actual[fin:])
                    else:
                        nuevo_doc = doc_actual
                return {
                    "decision": "actualizar",
                    "texto_actualizado": nuevo_doc,
                    "respuesta_voz": "",
                }

        if modo == "acciones_vivas":
            return {
                "decision": "actuar",
                "instruccion_accion": f"Según el objetivo '{objetivo}', aplica este aporte hablado: {texto_limpio}",
                "respuesta_voz": "",
            }
        if modo == "sintesis_viva":
            prefijo = "\n" if doc_actual and not doc_actual.endswith("\n") else ""
            return {
                "decision": "actualizar",
                "texto_actualizado": f"{doc_actual}{prefijo}- {texto_limpio}",
                "respuesta_voz": "",
            }
        sep = " " if (doc_actual and not doc_actual.endswith((" ", "\n"))) else ""
        return {
            "decision": "actualizar",
            "texto_actualizado": f"{doc_actual}{sep}{texto_limpio}",
            "respuesta_voz": "",
        }

    @staticmethod
    def _fallback_sin_json(modo: str, objetivo: str, doc_actual: str, texto_limpio: str) -> dict:
        """Alias retrocompatible de `_fallback_local_inteligente`."""
        return GestorSeguimiento._fallback_local_inteligente(modo, objetivo, doc_actual, texto_limpio)


SEGUIMIENTO = GestorSeguimiento()
