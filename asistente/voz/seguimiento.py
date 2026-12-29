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

import json
import re
import threading
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

MODOS_SEGUIMIENTO = frozenset({"dictado_vivo", "sintesis_viva", "acciones_vivas"})

_RUIDO_PURO = frozenset({"", "eh", "ehh", "mmm", "hmm", "ah", "ahh", "este", "um", "uh"})

_PATRON_CIERRE_O_EDICION = re.compile(
    r"\b(?:"
    r"deja de|deja eso|"
    r"para de|para ahora|para ya|"
    r"ya termine|ya acabe|ya esta|ya no escribas|"
    r"deten(?:te|er|lo|la)?\b|"
    r"listo ya|listo hasta|listo gracias|"
    r"hasta ahi|eso es todo|corta\b|termina de|terminamos|no escribas|basta\b|"
    r"no perdon\w*|ah no\b|perdon(?:a|ame)?\b|quise decir|"
    r"mejor pon\b|mejor escribe|"
    r"borra(?:r|lo|la|me|s)?\b|elimina(?:r|lo|la)?\b|cambia\b|corrige\b|deshaz\b|"
    r"nueva linea|punto y aparte"
    r")"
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


def _normalizar(texto: str) -> str:
    """Pasa a minúsculas sin tildes y colapsa puntuación/espacios."""
    sin_tildes = "".join(
        c for c in unicodedata.normalize("NFD", (texto or "").lower())
        if unicodedata.category(c) != "Mn"
    )
    return re.sub(r"[^a-z0-9]+", " ", sin_tildes).strip()


def _es_ruido_o_vacio(fragmento: str) -> bool:
    """True si el fragmento está vacío o contiene solo puntuación/muletillas aisladas."""
    if not fragmento or not fragmento.strip():
        return True
    norm = _normalizar(fragmento)
    return norm in _RUIDO_PURO


def _parece_cierre_tentativo(parcial: str) -> bool:
    """Heurística rápida para retener el tecleo parcial ante posibles órdenes de cierre o edición."""
    norm = _normalizar(parcial)
    if not norm:
        return False
    return _PATRON_CIERRE_O_EDICION.search(norm) is not None


def _extraer_prefijo_estable(texto_parcial: str) -> str:
    """Extrae las palabras ya estabilizadas de una transcripción parcial para evitar parpadeo."""
    if not texto_parcial or not texto_parcial.strip():
        return ""
    termina_en_espacio = texto_parcial[-1].isspace()
    palabras = texto_parcial.split()
    if termina_en_espacio:
        return " ".join(palabras)
    if len(palabras) >= 2:
        return " ".join(palabras[:-1])
    unica = palabras[0]
    return unica if len(unica) >= 6 else ""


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

    accion: str                  # "continuar" | "detener" | "cambiar_tarea"
    texto_pantalla: str = ""     # estado actual del texto en pantalla
    respuesta_voz: str = ""      # vacío "" al continuar en silencio; breve ("Listo.") al detener
    nueva_peticion: str = ""     # poblado cuando accion == "cambiar_tarea"


class GestorSeguimiento:
    """Gestor thread-safe del copiloto continuo en vivo (dictado, síntesis y acciones)."""

    def __init__(self, intervalo_parcial: float = 0.16) -> None:
        self._lock = threading.RLock()
        self.activo: bool = False
        self.objetivo: str = ""
        self.modo: str = "dictado_vivo"
        self.texto_confirmado: str = ""
        self.texto_en_pantalla: str = ""
        self._ultimo_parcial_t: float = 0.0
        self._hubo_parcial: bool = False
        self.intervalo_parcial: float = float(intervalo_parcial)

    def iniciar(
        self,
        objetivo: str,
        modo: str = "dictado_vivo",
        texto_inicial: str = "",
    ) -> str:
        """Activa el seguimiento continuo y reinicia los búferes de documento."""
        modo_norm = (modo or "dictado_vivo").strip().lower()
        if modo_norm not in MODOS_SEGUIMIENTO:
            modo_norm = "dictado_vivo"
        objetivo_limpio = (objetivo or "").strip() or "Acompañar y escribir en tiempo real lo que dice la persona"
        inicial = texto_inicial or ""
        with self._lock:
            self.activo = True
            self.objetivo = objetivo_limpio
            self.modo = modo_norm
            self.texto_confirmado = inicial
            self.texto_en_pantalla = inicial
            self._ultimo_parcial_t = 0.0
            self._hubo_parcial = False
        return f"Seguimiento en vivo activado ({modo_norm}): {objetivo_limpio}."

    def detener(self) -> str:
        """Desactiva el seguimiento continuo y devuelve un resumen breve."""
        with self._lock:
            estaba_activo = self.activo
            modo_previo = self.modo
            self.activo = False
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
            }

    def procesar_parcial(
        self,
        texto_parcial: str,
        sincronizar_fn: Callable[[str, str], str],
        ahora: float | None = None,
    ) -> str | None:
        """Escribe en pantalla el prefijo estable de una transcripción parcial (solo `dictado_vivo`)."""
        with self._lock:
            if not self.activo or self.modo != "dictado_vivo":
                return None
            t_actual = time.monotonic() if ahora is None else float(ahora)
            if self._hubo_parcial and (t_actual - self._ultimo_parcial_t) < self.intervalo_parcial:
                return None
            if not texto_parcial or not texto_parcial.strip():
                return None
            if _parece_cierre_tentativo(texto_parcial):
                return None
            estable = _extraer_prefijo_estable(texto_parcial)
            if not estable:
                return None
            sep = " " if (self.texto_confirmado and not self.texto_confirmado.endswith((" ", "\n"))) else ""
            borrador = f"{self.texto_confirmado}{sep}{estable}"
            self._ultimo_parcial_t = t_actual
            self._hubo_parcial = True
            if borrador != self.texto_en_pantalla:
                self.texto_en_pantalla = sincronizar_fn(self.texto_en_pantalla, borrador)
            return self.texto_en_pantalla

    def procesar_clausula_final(
        self,
        fragmento: str,
        llm,
        sincronizar_fn: Callable[[str, str], str],
        ejecutar_agente_fn: Callable[[str], str] | None = None,
    ) -> ResultadoSeguimiento:
        """Evalúa semánticamente una cláusula hablada completa y aplica actualización, acción o cierre."""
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

        datos: dict | None = None
        try:
            respuesta = llm.completar(mensajes_evaluacion, herramientas=[])
            contenido = respuesta.get("content", "") if isinstance(respuesta, dict) else str(respuesta or "")
            datos = _parsear_json_decision(contenido)
        except Exception:
            datos = None

        if datos is None:
            datos = self._fallback_sin_json(modo, objetivo, doc_actual, texto_limpio)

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
                        self.texto_en_pantalla = sincronizar_fn(self.texto_en_pantalla, texto_final)
                    self.texto_confirmado = texto_final
                self.activo = False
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
                        self.texto_en_pantalla = sincronizar_fn(self.texto_en_pantalla, texto_final)
                    self.texto_confirmado = texto_final
                self.activo = False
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
                self.texto_confirmado = texto_actualizado
                self.texto_en_pantalla = sincronizar_fn(self.texto_en_pantalla, self.texto_confirmado)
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
    def _fallback_sin_json(modo: str, objetivo: str, doc_actual: str, texto_limpio: str) -> dict:
        """Respaldo resiliente si el modelo falla o no devuelve JSON válido."""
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


SEGUIMIENTO = GestorSeguimiento()
