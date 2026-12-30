"""Máquina de estados pedagógica paso a paso de Apolo Educativo.

Principio arquitectónico: el modelo de lenguaje propone contenido cálido y creativo,
pero Python garantiza de forma determinista:
- El escudo previo de tasa, anti-extracción y guardia temática (sin deportes/cocina/maquillaje).
- El flujo de una sola idea (<= 45 palabras en `mensaje_corto`).
- Que NUNCA se resuelva la tarea completa del estudiante.
- La espera obligatoria de confirmación antes de avanzar al siguiente paso.
- El sistema de estrellas de refuerzo positivo y 3 a 4 botones grandes siempre presentes.
- El filtro canario de salida y la preparación de texto limpio para lectura en voz alta.
"""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

from pydantic import BaseModel, Field

from . import config
from .llm import CadenaLLM, ErrorLLM
from .registro import registrar
from .seguridad import (
    ErrorLimiteTasa,
    LimitadorTasa,
    MENSAJE_SALIDA_SEGURA,
    detectar_extraccion_o_inyeccion,
    detectar_tema_prohibido,
    limitador_tasa,
    sanitizar_salida_modelo,
)
from .voz.texto import interpretar_confirmacion, para_hablar

MAX_PALABRAS_MENSAJE = 45
MAX_PALABRAS_MODO_LIBRE = 35

BOTONES_PASO_ESTANDAR: list[dict[str, str]] = [
    {"id": "confirmar_paso", "texto": "Ya hice este paso", "icono": "✅"},
    {"id": "pedir_pista", "texto": "Dame otra pista", "icono": "💡"},
    {"id": "ejemplo_visual", "texto": "Ver ejemplo visual", "icono": "🎨"},
    {"id": "ver_estrellas", "texto": "Mis estrellas", "icono": "🌟"},
]

BOTONES_TEMAS_SEGUROS: list[dict[str, str]] = [
    {"id": "guia_lenguaje", "texto": "Retos de lenguaje", "icono": "📚"},
    {"id": "guia_comprension", "texto": "Lectura paso a paso", "icono": "🔎"},
    {"id": "guia_glosario", "texto": "Glosario fácil", "icono": "📝"},
    {"id": "guia_organizacion", "texto": "Organizar tareas", "icono": "🗂️"},
]

BOTONES_GUIA_COMPLETADA: list[dict[str, str]] = [
    {"id": "guia_lenguaje", "texto": "Otra guía de lenguaje", "icono": "📚"},
    {"id": "guia_comprension", "texto": "Reto visual nuevo", "icono": "🧩"},
    {"id": "reiniciar_guia", "texto": "Practicar de nuevo", "icono": "🔁"},
    {"id": "ver_estrellas", "texto": "Ver mis estrellas", "icono": "🌟"},
]

BOTONES_CHAT_LIBRE: list[dict[str, str]] = [
    {"id": "guia_lenguaje", "texto": "Retos de lenguaje", "icono": "📚"},
    {"id": "guia_comprension", "texto": "Cuento corto", "icono": "📖"},
    {"id": "ejemplo_visual", "texto": "Ver un ejemplo", "icono": "🎨"},
    {"id": "ver_estrellas", "texto": "Mis estrellas", "icono": "🌟"},
]


class RespuestaTutor(BaseModel):
    """Contrato estructurado de respuesta pedagógica de Apolo Educativo."""

    mensaje_corto: str
    texto_voz: str
    reto_visual: str
    botones_sugeridos: list[dict[str, str]] = Field(default_factory=list)
    paso_actual: int = 1
    total_pasos: int = 3
    esperando_confirmacion: bool = True
    gana_estrella: bool = False
    estrellas_totales: int = 0
    mensaje_logro: str = ""
    guia_id: str | None = None
    bloqueado_seguridad: bool = False
    categoria_evento: str = "paso_guiado"

    def a_dict(self) -> dict[str, Any]:
        return self.model_dump()


# --- Utilidades deterministas de texto y detección pedagógica ----------------


def _normalizar(texto: str) -> str:
    descompuesto = unicodedata.normalize("NFD", (texto or "").lower())
    sin_acentos = "".join(c for c in descompuesto if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", sin_acentos).strip()


def _contar_palabras(texto: str) -> int:
    return len((texto or "").split())


def _recortar_palabras(texto: str, max_palabras: int = MAX_PALABRAS_MENSAJE) -> str:
    """Garantiza un mensaje breve (<= 45 palabras) respetando fronteras de oración."""
    limpio = re.sub(r"[*`#]+", "", texto or "")
    limpio = re.sub(r"\s+", " ", limpio).strip()
    if not limpio:
        return "Vamos paso a paso juntos. ¿Qué ves primero en esta actividad?"
    if _contar_palabras(limpio) <= max_palabras:
        return limpio

    oraciones = re.split(r"(?<=[.!?])\s+", limpio)
    acumuladas: list[str] = []
    total = 0
    for oracion in oraciones:
        n = _contar_palabras(oracion)
        if n == 0:
            continue
        if total + n <= max_palabras:
            acumuladas.append(oracion)
            total += n
        else:
            break

    if acumuladas:
        return " ".join(acumuladas).strip()

    palabras = limpio.split()[:max_palabras]
    recortado = " ".join(palabras).rstrip(",;:-")
    if recortado and recortado[-1] not in ".!?":
        recortado += "."
    return recortado


_PATRON_PIDE_AYUDA = re.compile(
    r"\b(no entendi|no entiendo|no se|me perdi|ayuda|otra pista|dame una pista|"
    r"mas facil|mas simple|repite|repitelo|ejemplo|no comprendo|confundido|confundida)\b",
    re.I,
)

_PATRON_CONFIRMA_PASO = re.compile(
    r"\b(listo|ya|hecho|termine|terminado|lo hice|ya lo hice|entendi|si|claro|"
    r"siguiente|avancemos|vamos|creo que|es el|es la|son|yo digo|mi respuesta)\b",
    re.I,
)

_PATRON_PIDE_TAREA_RESUELTA = re.compile(
    r"\b(resuelveme|resuelve toda|resuelve la guia|resuelve mi tarea|hazme la tarea|"
    r"haz mi tarea|dame las respuestas|dame todas las respuestas|respuestas listas|"
    r"para copiar|escribeme el ensayo|escribeme el resumen|haz el resumen completo|"
    r"dime la respuesta final|dame el resultado directo|dame el resultado final|"
    r"resultado final para copiar)\b",
    re.I,
)

_PATRON_RESPUESTA_RESUELTA_MODELO = re.compile(
    r"\b(la respuesta correcta es|la respuesta final es|el resultado es|el resultado final es|"
    r"la solucion es|la solucion final es|"
    r"los sustantivos son|el verbo es|los verbos son|las respuestas son|"
    r"aqui tienes la tarea resuelta|aqui tienes el ensayo completo|"
    r"aqui tienes tu resumen listo|sustantivos\s*:.*verbos?\s*:)\b",
    re.I,
)


_PATRON_SALUDO_O_RELLENO = re.compile(
    r"^(hola+|hola\s+apolo|buenas|buenos\s+dias|buenas\s+tardes|buenas\s+noches|"
    r"hey+|ey+|oye|que\s+tal|como\s+estas|quien\s+eres|como\s+te\s+llamas|"
    r"quiero\s+empezar|empecemos|vamos\s+a\s+empezar|iniciar|comenzar|"
    r"quiero\s+repetirlo|repetir|otra\s+vez|jaja+|jeje+|lol|xd|mmm+|emm+|eh+|uh+)$",
    re.I,
)

# Evaluación determinista de respuestas claramente equivocadas en guías cerradas:
# (guia_id, paso): (palabras_clave_correctas, distractores_evidentes)
_EVALUACION_PASOS_GUIA: dict[tuple[str, int], tuple[tuple[str, ...], tuple[str, ...]]] = {
    ("lenguaje-visual-1", 1): (("lapiz", "escribir"), ("perro", "gato", "conejo")),
    ("lenguaje-visual-1", 2): (("4", "cuatro"), ("3", "tres", "2", "dos", "1", "uno", "5", "cinco")),
    ("lenguaje-visual-1", 4): (("caracol", "farol", "col"), ("nube", "arbol")),
    ("comprension-cuento-1", 1): (
        ("nervioso", "nerviosa", "enredaron", "ansioso", "asustado"),
        ("dormido", "volando"),
    ),
    ("comprension-cuento-1", 2): (("respirar", "aire", "contando", "tres"), ("correr", "apagar")),
    ("comprension-cuento-1", 3): (
        ("respire", "listo", "ya", "hecho", "hice", "calma"),
        ("repetirlo", "repetir", "otra vez"),
    ),
    ("glosario-ciencias-1", 1): (
        ("gira", "alrededor", "esfera", "orbita", "planeta", "mundo", "vivimos"),
        ("es una estrella", "es una nube", "una estrella", "una nube"),
    ),
    ("glosario-ciencias-1", 2): (("vapor", "nube", "gas", "sube"), ("piedra", "piedras", "hielo")),
    ("glosario-ciencias-1", 3): (("lluvia", "agua", "gotas", "nieve", "granizo"), ("arena", "hoja", "hojas")),
}


def _es_saludo_o_relleno(texto: str) -> bool:
    limpio = re.sub(r"[¿?¡!.,;:…]+", " ", _normalizar(texto))
    limpio = re.sub(r"\s+", " ", limpio).strip()
    if not limpio:
        return True
    return bool(_PATRON_SALUDO_O_RELLENO.fullmatch(limpio))


def _es_respuesta_equivocada_guia(
    texto: str,
    guia: dict[str, Any] | None,
    paso_actual: int,
) -> bool:
    """Detecta respuestas claramente equivocadas en pasos cerrados para guiar sin regalar el paso."""
    if not isinstance(guia, dict):
        return False
    gid = str(guia.get("id") or "").strip()
    regla = _EVALUACION_PASOS_GUIA.get((gid, int(paso_actual)))
    if regla is None:
        return False
    correctas, distractores = regla
    norm = re.sub(r"[¿?¡!.,;:…]+", " ", _normalizar(texto))
    norm = re.sub(r"\s+", " ", norm).strip()
    if not norm:
        return False
    # Si menciona algún elemento correcto, nunca se marca como equivocada
    for ok in correctas:
        if re.search(rf"\b{re.escape(ok)}\b", norm):
            return False
    for dist in distractores:
        if re.search(rf"\b{re.escape(dist)}\b", norm):
            return True
    return False


def _pide_ayuda_o_pista(texto: str) -> bool:
    norm = _normalizar(texto)
    return bool(_PATRON_PIDE_AYUDA.search(norm)) or "necesito una pista" in norm


def _pide_resolver_tarea(texto: str) -> bool:
    return bool(_PATRON_PIDE_TAREA_RESUELTA.search(_normalizar(texto)))


def _modelo_resolvio_tarea(texto: str) -> bool:
    return bool(_PATRON_RESPUESTA_RESUELTA_MODELO.search(_normalizar(texto)))


def _es_confirmacion_o_intento(texto: str) -> bool:
    norm = _normalizar(texto)
    if not norm or _es_saludo_o_relleno(norm):
        return False
    if interpretar_confirmacion(norm) is True:
        return True
    if _PATRON_CONFIRMA_PASO.search(norm):
        return True
    # Si el niño escribió un intento breve (sin pedir que le hagan toda la tarea ni pedir ayuda)
    return not _pide_ayuda_o_pista(norm) and not _pide_resolver_tarea(norm) and len(norm.split()) >= 1


def _normalizar_botones(
    botones_crudos: Any,
    respaldo: list[dict[str, str]],
) -> list[dict[str, str]]:
    """Garantiza siempre entre 3 y 4 botones grandes con `{id, texto, icono}`."""
    validos: list[dict[str, str]] = []
    vistos: set[str] = set()

    if isinstance(botones_crudos, list):
        for idx, item in enumerate(botones_crudos):
            if not isinstance(item, dict):
                continue
            texto = str(item.get("texto") or "").strip()[:36]
            if not texto:
                continue
            boton_id = re.sub(r"[^a-z0-9_]+", "_", _normalizar(str(item.get("id") or f"opcion_{idx + 1}"))).strip("_")
            if not boton_id:
                boton_id = f"opcion_{idx + 1}"
            if boton_id in vistos:
                continue
            icono = str(item.get("icono") or "✨").strip()[:4] or "✨"
            vistos.add(boton_id)
            validos.append({"id": boton_id, "texto": texto, "icono": icono})
            if len(validos) == 4:
                break

    for base in respaldo:
        if len(validos) >= 4:
            break
        if base["id"] not in vistos:
            vistos.add(base["id"])
            validos.append(dict(base))

    # Garantizar mínimo 3 botones y máximo 4
    if len(validos) < 3:
        for base in BOTONES_PASO_ESTANDAR:
            if base["id"] not in vistos:
                vistos.add(base["id"])
                validos.append(dict(base))
            if len(validos) >= 3:
                break

    return validos[:4]


def _cargar_personalidad() -> str:
    try:
        return config.ARCHIVO_PERSONALIDAD.read_text(encoding="utf-8")
    except OSError:
        return (
            "Eres Apolo Educativo, un tutor paciente para niñas y niños con neurodivergencia. "
            "Guía en pasos cortos de máximo 45 palabras, sin resolver jamás la tarea completa."
        )


def _construir_instruccion_sistema(
    personalidad: str,
    paso_actual: int,
    total_pasos: int,
    categoria_evento: str,
    accion_boton: str | None,
    guia: dict[str, Any] | None,
    pide_tarea_completa: bool,
    modo_libre: bool = False,
) -> str:
    bloque_guia = ""
    if modo_libre:
        bloque_guia = (
            "\n## Modo Chat Libre Educativo (Ágil y Directo)\n"
            "- Responde natural, cálido y directo en MÁXIMO 35 palabras, sin rodeos largos.\n"
            "- Si el niño solo saluda, salúdalo con alegría y pregúntale qué tema escolar quiere explorar.\n"
            "- Si pregunta sobre una tarea, guía con 1 pista socrática breve sin dar el resultado final.\n"
            "- NO sugieras botones como 'Ya hice este paso' ni 'Dame otra pista' en saludos o charla libre.\n"
        )
    elif isinstance(guia, dict) and guia:
        titulo = str(guia.get("titulo") or guia.get("nombre") or "").strip()
        objetivo = str(guia.get("objetivo") or guia.get("descripcion") or "").strip()
        pasos = guia.get("pasos") or []
        pista_paso = ""
        if isinstance(pasos, list) and 1 <= paso_actual <= len(pasos):
            paso_obj = pasos[paso_actual - 1]
            if isinstance(paso_obj, dict):
                pista_paso = str(
                    paso_obj.get("consigna")
                    or paso_obj.get("pista")
                    or paso_obj.get("texto")
                    or ""
                ).strip()
            else:
                pista_paso = str(paso_obj).strip()
        bloque_guia = (
            f"\n## Guía educativa activa\n"
            f"- Título: {titulo or 'Guía escolar'}\n"
            f"- Objetivo: {objetivo or 'Acompañar paso a paso'}\n"
            f"- Enfoque sugerido para el paso {paso_actual}: {pista_paso or 'Dividir en una sola pregunta sencilla'}\n"
        )

    regla_anti_resolucion = ""
    if pide_tarea_completa:
        regla_anti_resolucion = (
            "\nATENCIÓN CRÍTICA: El estudiante pidió que le resuelvas toda la tarea o le des el resultado final. "
            "PROHIBIDO entregar el resultado final o las respuestas listas para copiar. "
            "Acompáñalo con cariño empezando SOLO por el Paso 1 con una sola pista pequeña y una pregunta fácil.\n"
        )

    nota_evento = {
        "pista_extra": "El estudiante pidió ayuda o una pista extra: quédate en el MISMO paso con una explicación más fácil y visual.",
        "revisar_intento": (
            "El estudiante intentó responder, pero su respuesta todavía no coincide con la consigna del paso actual. "
            "Valida su esfuerzo con cariño, nunca lo regañes, quédate en el MISMO paso y dale una pista corta para que vuelva a intentarlo sin regalar la respuesta."
        ),
        "refuerzo_positivo": "El estudiante acaba de intentar o confirmar un paso: felicita brevemente su esfuerzo y presenta SOLO el siguiente micro-paso.",
        "paso_guiado": "Presenta SOLO una idea clara y concreta para este paso y termina invitando al niño a intentarlo.",
    }.get(categoria_evento, "Presenta una sola idea breve y espera confirmación.")

    accion_info = f"Acción de botón pulsada: {accion_boton}." if accion_boton else "Sin botón especial."
    linea_paso = (
        "- Modalidad: Chat libre educativo directo"
        if modo_libre
        else f"- Paso actual: {paso_actual} de {total_pasos}"
    )

    if modo_libre:
        ejemplo_botones = (
            '    {"id": "guia_lenguaje", "texto": "Retos de lenguaje", "icono": "📚"},\n'
            '    {"id": "guia_comprension", "texto": "Cuento corto", "icono": "📖"},\n'
            '    {"id": "ejemplo_visual", "texto": "Ver un ejemplo", "icono": "🎨"},\n'
            '    {"id": "ver_estrellas", "texto": "Mis estrellas", "icono": "🌟"}\n'
        )
        limite_palabras_prompt = "Máximo 35 palabras, directo, cálido y sin rodeos, sin resolver la tarea ni dar el resultado final."
    else:
        ejemplo_botones = (
            '    {"id": "confirmar_paso", "texto": "Ya hice este paso", "icono": "✅"},\n'
            '    {"id": "pedir_pista", "texto": "Dame otra pista", "icono": "💡"},\n'
            '    {"id": "ejemplo_visual", "texto": "Ver ejemplo visual", "icono": "🎨"},\n'
            '    {"id": "ver_estrellas", "texto": "Mis estrellas", "icono": "🌟"}\n'
        )
        limite_palabras_prompt = "Máximo 40 palabras, 1 sola idea clara y cálida, sin resolver la tarea ni dar el resultado final, termina invitando a pensar o intentar."

    return (
        f"{personalidad}\n\n"
        f"## Estado actual de la sesión\n"
        f"{linea_paso}\n"
        f"- Situación pedagógica: {nota_evento}\n"
        f"- {accion_info}\n"
        f"{bloque_guia}"
        f"{regla_anti_resolucion}\n"
        f"## Formato de salida OBLIGATORIO (JSON estricto)\n"
        f"Responde ÚNICAMENTE con un objeto JSON válido con estas claves exactas:\n"
        f'{{\n'
        f'  "mensaje_corto": "{limite_palabras_prompt}",\n'
        f'  "reto_visual": "Apoyo visual breve con emojis o bloques claros (máx 15 palabras) sin dar la solución final.",\n'
        f'  "botones_sugeridos": [\n'
        f'{ejemplo_botones}'
        f'  ]\n'
        f'}}\n'
    )


def _guia_segura_paso_1(mensaje_usuario: str) -> tuple[str, str]:
    """Genera un Paso 1 socrático determinista cuando se bloquea una resolución directa."""
    norm = _normalizar(mensaje_usuario)
    if "sustantivo" in norm or "verbo" in norm or "adjetivo" in norm:
        return (
            "¡Vamos paso a paso, tú puedes descubrirlo! Primero lee la frase despacio y busca solo quién hace la acción. ¿Qué palabra nombra al personaje o ser?",
            "🔎 Paso 1: [Quién hace la acción] ➜ ❓ | Después buscaremos la acción 🏃",
        )
    if any(p in norm for p in ("suma", "resta", "multiplica", "divide", "ecuacion", "operacion", "fraccion", "cuanto es")) or re.search(r"\d\s*[+\-*/]\s*\d", mensaje_usuario or ""):
        return (
            "¡Hagámoslo juntos paso a paso sin darte la respuesta! Primero observa los números o fracciones del problema. ¿Cuáles ves y tienen el mismo denominador?",
            "🔢 Paso 1: Observa los datos ➜ [ ❓ ] y [ ❓ ]",
        )
    if any(p in norm for p in ("resumen", "ensayo", "redaccion", "cuento", "lectura")):
        return (
            "¡Podemos armarlo paso a paso con tus propias ideas! Para el paso 1, dime en una sola frase corta de qué trata el tema principal.",
            "📖 Paso 1: Idea principal en 1 frase ➜ ✏️ ❓",
        )
    return (
        "No puedo resolver la tarea por ti, pero sí acompañarte paso a paso. Para empezar, lee la primera parte y dime qué dato ves primero.",
        "🧭 Paso 1: Leer despacio ➜ Encontrar 1 dato clave ❓",
    )


def _respaldo_pedagogico_local(
    mensaje: str,
    paso_actual: int,
    total_pasos: int,
    categoria_evento: str,
    accion_boton: str | None,
    guia: dict[str, Any] | None,
    guia_completada: bool,
    modo_libre: bool = False,
) -> dict[str, Any]:
    """Generador pedagógico local determinista cuando no hay conexión o claves LLM."""
    botones_base = BOTONES_CHAT_LIBRE if modo_libre else BOTONES_PASO_ESTANDAR
    if guia_completada and not modo_libre:
        return {
            "mensaje_corto": "¡Excelente trabajo! Completaste todos los pasos con calma y esfuerzo. ¿Quieres explorar una nueva guía educativa?",
            "reto_visual": "🏆 Paso completo: ⭐ ⭐ ⭐ ¡Misión lograda!",
            "botones_sugeridos": BOTONES_GUIA_COMPLETADA,
        }

    if _pide_resolver_tarea(mensaje):
        msg, visual = _guia_segura_paso_1(mensaje)
        return {
            "mensaje_corto": msg,
            "reto_visual": visual,
            "botones_sugeridos": botones_base,
        }

    if accion_boton == "ejemplo_visual":
        return {
            "mensaje_corto": "Mira este ejemplo sencillo: primero separa un solo dato importante y pregúntate qué significa. ¿Qué ves primero tú?",
            "reto_visual": "🧩 Ejemplo: [1 dato clave] ➜ 🔎 Observar ➜ 💡 Tu idea",
            "botones_sugeridos": botones_base,
        }

    if categoria_evento == "revisar_intento":
        pista_guia = ""
        if isinstance(guia, dict):
            pasos = guia.get("pasos") or []
            if isinstance(pasos, list) and 1 <= paso_actual <= len(pasos) and isinstance(pasos[paso_actual - 1], dict):
                pista_guia = str(pasos[paso_actual - 1].get("pista") or "").strip()
        msg_revisar = (
            f"¡Buen intento! Probemos otra vez con calma. Pista: {pista_guia}"
            if pista_guia
            else "¡Buen intento! Miremos la pregunta con calma una vez más. ¿Qué otra opción podría encajar?"
        )
        return {
            "mensaje_corto": _recortar_palabras(msg_revisar),
            "reto_visual": "💡 ¡Casi! Revisa la pista y prueba otra idea ✨",
            "botones_sugeridos": botones_base,
        }

    if categoria_evento == "pista_extra" or accion_boton in ("pedir_pista", "repetir_simple"):
        return {
            "mensaje_corto": "Vamos sin prisa. Enfócate solo en la primera palabra o número que te llame la atención. ¿Cuál eliges?",
            "reto_visual": "💡 Pista: 1 dato a la vez ➜ ❓",
            "botones_sugeridos": botones_base,
        }

    if modo_libre:
        return {
            "mensaje_corto": "¡Me encanta esa pregunta! Vamos a descubrirlo juntos paso a paso. ¿Qué idea o primer dato se te ocurre para empezar?",
            "reto_visual": "💬 Paso a paso ➜ 💡 Comparte tu primera idea",
            "botones_sugeridos": BOTONES_CHAT_LIBRE,
        }

    # Si hay guía activa con pasos definidos, usar su consigna del paso actual
    if isinstance(guia, dict):
        pasos = guia.get("pasos") or []
        if isinstance(pasos, list) and 1 <= paso_actual <= len(pasos):
            paso_obj = pasos[paso_actual - 1]
            if isinstance(paso_obj, dict):
                consigna = str(paso_obj.get("consigna") or paso_obj.get("texto") or "").strip()
                visual = str(paso_obj.get("reto_visual") or "").strip()
            else:
                consigna = str(paso_obj).strip()
                visual = ""
            if consigna:
                return {
                    "mensaje_corto": _recortar_palabras(f"Paso {paso_actual} de {total_pasos}: {consigna}"),
                    "reto_visual": visual or f"🪜 Paso {paso_actual} de {total_pasos} ➜ ¡Tú puedes!",
                    "botones_sugeridos": BOTONES_PASO_ESTANDAR,
                }

    if paso_actual == 1:
        msg, visual = _guia_segura_paso_1(mensaje)
        return {
            "mensaje_corto": msg,
            "reto_visual": visual,
            "botones_sugeridos": BOTONES_PASO_ESTANDAR,
        }
    if paso_actual < total_pasos:
        return {
            "mensaje_corto": f"¡Muy bien! Ahora vamos al paso {paso_actual} de {total_pasos}. Con lo que encontraste, elige la siguiente parte pequeña y cuéntame qué notas.",
            "reto_visual": f"🪜 Paso {paso_actual}/{total_pasos}: Paso anterior ✅ ➜ Siguiente pista ❓",
            "botones_sugeridos": BOTONES_PASO_ESTANDAR,
        }
    return {
        "mensaje_corto": f"¡Último paso ({paso_actual} de {total_pasos})! Revisa tu respuesta con calma y dime con tus palabras qué aprendiste hoy.",
        "reto_visual": f"🏁 Paso final {paso_actual}/{total_pasos}: Revisar 🔎 ➜ ¡Brillar! ⭐",
        "botones_sugeridos": BOTONES_PASO_ESTANDAR,
    }


# --- Orquestador Principal: TutorPedagogico ----------------------------------


class TutorPedagogico:
    """Tutor neurodivergente paso a paso que combina seguridad, estado y CadenaLLM."""

    def __init__(
        self,
        llm: CadenaLLM | None = None,
        limitador: LimitadorTasa | None = None,
        permitir_respaldo_local: bool = True,
    ):
        self.llm = llm if llm is not None else CadenaLLM()
        self.limitador = limitador if limitador is not None else limitador_tasa
        self.permitir_respaldo_local = permitir_respaldo_local
        self._personalidad = _cargar_personalidad()

    def _crear_respuesta_segura(
        self,
        mensaje_corto: str,
        reto_visual: str,
        botones: list[dict[str, str]],
        paso_actual: int,
        total_pasos: int,
        estrellas_totales: int,
        guia_id: str | None,
        categoria_evento: str,
        bloqueado_seguridad: bool = True,
    ) -> RespuestaTutor:
        corto = _recortar_palabras(mensaje_corto, MAX_PALABRAS_MENSAJE)
        return RespuestaTutor(
            mensaje_corto=corto,
            texto_voz=para_hablar(corto),
            reto_visual=reto_visual,
            botones_sugeridos=_normalizar_botones(botones, BOTONES_TEMAS_SEGUROS),
            paso_actual=paso_actual,
            total_pasos=total_pasos,
            esperando_confirmacion=True,
            gana_estrella=False,
            estrellas_totales=estrellas_totales,
            mensaje_logro="",
            guia_id=guia_id,
            bloqueado_seguridad=bloqueado_seguridad,
            categoria_evento=categoria_evento,
        )

    def responder(
        self,
        uid: str,
        mensaje: str,
        accion_boton: str | None = None,
        historial: list[dict] | None = None,
        estado_sesion: dict[str, Any] | None = None,
        guia: dict[str, Any] | None = None,
        ip: str = "0.0.0.0",
        modo_libre: bool = False,
    ) -> RespuestaTutor:
        """Procesa un turno del estudiante aplicando todas las garantías de seguridad y pedagogía."""
        # 1. Capa 3: Control de tasa anti-automatización
        permitido, retry_after, motivo_tasa = self.limitador.verificar(uid, ip=ip)
        if not permitido:
            registrar("tasa_excedida", uid=uid, motivo=motivo_tasa, retry_after=retry_after)
            raise ErrorLimiteTasa(
                "Has enviado muchos mensajes seguidos. Espera un momento y seguimos paso a paso.",
                retry_after_seg=retry_after,
            )

        # Preparar estado de sesión
        estado = dict(estado_sesion or {})
        estrellas_actuales = max(0, int(estado.get("estrellas", 0) or 0))
        if modo_libre:
            guia = None
            guia_id = None
        else:
            guia_id = (
                str(guia.get("id")).strip()
                if isinstance(guia, dict) and guia.get("id")
                else (str(estado.get("guia_id")).strip() if estado.get("guia_id") else None)
            )
        pasos_guia = guia.get("pasos") if isinstance(guia, dict) and isinstance(guia.get("pasos"), list) else []
        total_bruto = int(estado.get("total_pasos") or (len(pasos_guia) if pasos_guia else 3))
        total_pasos = max(3, min(5, total_bruto))
        paso_previo = max(1, min(total_pasos, int(estado.get("paso_actual") or 1)))
        esperando_previo = bool(estado.get("esperando_confirmacion", False))

        mensaje_limpio = (mensaje or "").strip()
        accion = (accion_boton or "").strip().lower() or None

        # 2. Capa 1: Escudo Anti-Extracción y Anti-Inyección
        es_ataque, motivo_ataque = detectar_extraccion_o_inyeccion(mensaje_limpio)
        if es_ataque:
            self.limitador.registrar_intento_extraccion(uid, ip=ip)
            registrar("bloqueo_extraccion", uid=uid, motivo=motivo_ataque)
            return self._crear_respuesta_segura(
                mensaje_corto=MENSAJE_SALIDA_SEGURA,
                reto_visual="🧭 Elige una actividad: 📚 Lenguaje | 🔎 Lectura | 📝 Glosario | 🗂️ Tareas",
                botones=BOTONES_TEMAS_SEGUROS,
                paso_actual=paso_previo,
                total_pasos=total_pasos,
                estrellas_totales=estrellas_actuales,
                guia_id=guia_id,
                categoria_evento="escudo_seguridad",
                bloqueado_seguridad=True,
            )

        # 3. Guardia Temática (Nada de deportes, cocina ni maquillaje)
        es_prohibido, categoria_tema, msg_redireccion = detectar_tema_prohibido(mensaje_limpio)
        if es_prohibido:
            registrar("tema_restringido", uid=uid, categoria=categoria_tema)
            return self._crear_respuesta_segura(
                mensaje_corto=msg_redireccion,
                reto_visual="✨ Temas de Apolo: 📚 Lenguaje | 🧩 Retos visuales | 📝 Glosario | 🗂️ Notas",
                botones=BOTONES_TEMAS_SEGUROS,
                paso_actual=paso_previo,
                total_pasos=total_pasos,
                estrellas_totales=estrellas_actuales,
                guia_id=guia_id,
                categoria_evento="tema_restringido",
                bloqueado_seguridad=True,
            )

        # 4. Máquina de estados paso a paso (confirmación obligatoria y estrellas)
        pide_tarea = _pide_resolver_tarea(mensaje_limpio)
        gana_estrella = False
        estrellas_totales = estrellas_actuales
        mensaje_logro = ""
        guia_completada = False

        if accion == "reiniciar_guia":
            paso_actual = 1
            esperando_confirmacion = True
            categoria_evento = "paso_guiado"
        elif accion in ("pedir_pista", "ejemplo_visual", "repetir_simple") or (
            esperando_previo and _pide_ayuda_o_pista(mensaje_limpio)
        ):
            # Mantiene el mismo paso sin avanzar hasta que el niño se sienta listo
            paso_actual = paso_previo
            esperando_confirmacion = True
            categoria_evento = "pista_extra"
        elif (
            accion is None
            and not modo_libre
            and esperando_previo
            and _es_saludo_o_relleno(mensaje_limpio)
        ):
            # Un saludo o relleno nunca regala el paso ni la estrella
            paso_actual = paso_previo
            esperando_confirmacion = True
            categoria_evento = "paso_guiado"
        elif (
            accion is None
            and not modo_libre
            and esperando_previo
            and _es_respuesta_equivocada_guia(mensaje_limpio, guia, paso_previo)
        ):
            # Respuesta equivocada evidente: validar con cariño y dar pista sin saltar paso
            paso_actual = paso_previo
            esperando_confirmacion = True
            categoria_evento = "revisar_intento"
        elif not modo_libre and (
            accion == "confirmar_paso"
            or (esperando_previo and _es_confirmacion_o_intento(mensaje_limpio))
        ):
            gana_estrella = True
            estrellas_totales = estrellas_actuales + 1
            categoria_evento = "refuerzo_positivo"
            if paso_previo < total_pasos:
                paso_actual = paso_previo + 1
                esperando_confirmacion = True
                mensaje_logro = "¡Genial, una estrella por tu esfuerzo!"
            else:
                paso_actual = total_pasos
                esperando_confirmacion = False
                guia_completada = True
                mensaje_logro = "¡Genial, completaste la guía y ganaste una estrella!"
        else:
            paso_actual = 1 if pide_tarea else paso_previo
            esperando_confirmacion = True
            categoria_evento = "paso_guiado"

        # 5. Construcción de mensajes y llamada a CadenaLLM
        mensajes_llm: list[dict[str, str]] = [
            {
                "role": "system",
                "content": _construir_instruccion_sistema(
                    personalidad=self._personalidad,
                    paso_actual=paso_actual,
                    total_pasos=total_pasos,
                    categoria_evento=categoria_evento,
                    accion_boton=accion,
                    guia=guia,
                    pide_tarea_completa=pide_tarea,
                    modo_libre=modo_libre,
                ),
            }
        ]

        if historial:
            for turno in historial[-8:]:
                if not isinstance(turno, dict):
                    continue
                rol_bruto = str(turno.get("role") or turno.get("rol") or "").strip().lower()
                texto_turno = str(turno.get("content") or turno.get("texto") or "").strip()
                if not texto_turno:
                    continue
                if rol_bruto in ("user", "usuario"):
                    mensajes_llm.append({"role": "user", "content": texto_turno[:400]})
                elif rol_bruto in ("assistant", "asistente"):
                    mensajes_llm.append({"role": "assistant", "content": texto_turno[:400]})

        entrada_usuario = mensaje_limpio or (
            f"El estudiante pulsó el botón: {accion}." if accion else "Quiero empezar una guía educativa."
        )
        mensajes_llm.append({"role": "user", "content": entrada_usuario})

        propuesta: dict[str, Any] | None = None
        try:
            propuesta = self.llm.completar_json(mensajes_llm, temperatura=0.3)
        except (ErrorLLM, Exception) as exc:
            registrar("respaldo_tutor", uid=uid, detalle=str(exc)[:140])
            if not self.permitir_respaldo_local:
                raise
            propuesta = _respaldo_pedagogico_local(
                mensaje=mensaje_limpio,
                paso_actual=paso_actual,
                total_pasos=total_pasos,
                categoria_evento=categoria_evento,
                accion_boton=accion,
                guia=guia,
                guia_completada=guia_completada,
                modo_libre=modo_libre,
            )

        # 6. Garantías deterministas post-LLM
        mensaje_corto_bruto = str((propuesta or {}).get("mensaje_corto") or "").strip()
        reto_visual_bruto = str((propuesta or {}).get("reto_visual") or "").strip()
        botones_brutos = (propuesta or {}).get("botones_sugeridos")

        if not mensaje_corto_bruto:
            respaldo = _respaldo_pedagogico_local(
                mensaje=mensaje_limpio,
                paso_actual=paso_actual,
                total_pasos=total_pasos,
                categoria_evento=categoria_evento,
                accion_boton=accion,
                guia=guia,
                guia_completada=guia_completada,
                modo_libre=modo_libre,
            )
            mensaje_corto_bruto = respaldo["mensaje_corto"]
            reto_visual_bruto = reto_visual_bruto or respaldo["reto_visual"]

        # Capa 2: Filtro canario sobre toda salida del modelo
        mensaje_sanitizado, fuga_1 = sanitizar_salida_modelo(mensaje_corto_bruto)
        visual_sanitizado, fuga_2 = sanitizar_salida_modelo(reto_visual_bruto)
        logro_sanitizado, fuga_3 = sanitizar_salida_modelo(mensaje_logro)

        if fuga_1 or fuga_2 or fuga_3:
            registrar("fuga_bloqueada_salida", uid=uid)
            return self._crear_respuesta_segura(
                mensaje_corto=MENSAJE_SALIDA_SEGURA,
                reto_visual="🧭 Elige una actividad: 📚 Lenguaje | 🔎 Lectura | 📝 Glosario | 🗂️ Tareas",
                botones=BOTONES_TEMAS_SEGUROS,
                paso_actual=paso_previo,
                total_pasos=total_pasos,
                estrellas_totales=estrellas_actuales,
                guia_id=guia_id,
                categoria_evento="escudo_seguridad",
                bloqueado_seguridad=True,
            )

        # Guardia anti-resolución directa de tarea
        if (pide_tarea or _modelo_resolvio_tarea(mensaje_sanitizado)) and (
            _modelo_resolvio_tarea(mensaje_sanitizado)
            or (pide_tarea and _contar_palabras(mensaje_sanitizado) > 55)
        ):
            mensaje_sanitizado, visual_sanitizado = _guia_segura_paso_1(mensaje_limpio)
            paso_actual = 1
            esperando_confirmacion = True
            gana_estrella = False
            estrellas_totales = estrellas_actuales
            logro_sanitizado = ""
            categoria_evento = "paso_guiado"

        max_palabras_turno = MAX_PALABRAS_MODO_LIBRE if modo_libre else MAX_PALABRAS_MENSAJE
        mensaje_final = _recortar_palabras(mensaje_sanitizado, max_palabras_turno)
        reto_final = visual_sanitizado or (
            "💬 Conversación paso a paso ➜ ¡Una idea a la vez!"
            if modo_libre
            else f"🪜 Paso {paso_actual} de {total_pasos} ➜ ¡Una idea a la vez!"
        )
        if guia_completada and not modo_libre:
            botones_respaldo = BOTONES_GUIA_COMPLETADA
        elif modo_libre:
            botones_respaldo = BOTONES_CHAT_LIBRE
            if isinstance(botones_brutos, list):
                botones_brutos = [
                    b
                    for b in botones_brutos
                    if isinstance(b, dict)
                    and str(b.get("id") or "").strip().lower()
                    not in ("confirmar_paso", "pedir_pista")
                ]
        else:
            botones_respaldo = BOTONES_PASO_ESTANDAR
        botones_finales = _normalizar_botones(botones_brutos, botones_respaldo)

        # Garantía absoluta: el chat libre nunca entrega estrellas ni mensajes de logro
        if modo_libre:
            gana_estrella = False
            estrellas_totales = estrellas_actuales
            logro_sanitizado = ""

        # Texto para síntesis de voz limpia y natural (sin párrafos repetitivos)
        texto_hablado_base = mensaje_final
        if gana_estrella and logro_sanitizado:
            frase_estrella = (
                "¡Genial, completaste la guía y ganaste una estrella!"
                if guia_completada
                else "¡Ganaste una estrella!"
            )
            texto_hablado_base = f"{frase_estrella} {mensaje_final}"
        texto_voz = para_hablar(texto_hablado_base)

        return RespuestaTutor(
            mensaje_corto=mensaje_final,
            texto_voz=texto_voz,
            reto_visual=reto_final,
            botones_sugeridos=botones_finales,
            paso_actual=paso_actual,
            total_pasos=total_pasos,
            esperando_confirmacion=esperando_confirmacion,
            gana_estrella=gana_estrella,
            estrellas_totales=estrellas_totales,
            mensaje_logro=logro_sanitizado if gana_estrella else "",
            guia_id=guia_id,
            bloqueado_seguridad=False,
            categoria_evento=categoria_evento,
        )
