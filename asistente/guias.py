"""Catálogo y creador de guías educativas neuro-amigables compartibles en redes.

Cada guía divide una actividad escolar, de autorregulación, organización o
creatividad en micro-pasos breves (3 a 5 pasos) con pistas visuales y botones
de respuesta rápida. Incluye enlaces listos para WhatsApp, Telegram y redes
sociales con el parámetro `?guia=<id>`.

Por alcance pedagógico (y defensa en profundidad), se rechaza la creación de
guías sobre deportes, cocina o maquillaje.
"""

from __future__ import annotations

import copy
import re
import unicodedata
import uuid
from datetime import datetime, timezone
from typing import Any, Literal
from urllib.parse import quote

from pydantic import BaseModel, Field, ValidationError

from . import config, seguridad
from .memoria import MemoriaEducativa, obtener_memoria

AmbitoGuia = Literal[
    "lenguaje",
    "comprension",
    "ciencias_glosario",
    "organizacion",
    "creatividad",
    "salud_habitos",
]

AMBITOS_PERMITIDOS: tuple[AmbitoGuia, ...] = (
    "lenguaje",
    "comprension",
    "ciencias_glosario",
    "organizacion",
    "creatividad",
    "salud_habitos",
)

_ICONOS_POR_AMBITO: dict[str, str] = {
    "lenguaje": "🔍",
    "comprension": "📖",
    "ciencias_glosario": "🪐",
    "organizacion": "🎒",
    "creatividad": "🎨",
    "salud_habitos": "🌱",
}

_NIVEL_NEURO_DEFECTO = "Lectura clara • Paso a paso • Con apoyo visual"

# Defensa en profundidad: términos prohibidos (sin acentos, en minúsculas)
_PATRONES_TEMAS_PROHIBIDOS: tuple[tuple[str, str], ...] = (
    (
        "deportes",
        r"\b("
        r"futbol|futbool|baloncesto|basquet|basquetbol|basket|tenis|voleibol|voley|"
        r"beisbol|baseball|rugby|hockey|boxeo|ciclismo\s+deportivo|natacion\s+deportiva|"
        r"goles|goleador|penalti|penal|cancha\s+de|estadio|champions|mundial\s+de|"
        r"copa\s+america|liga\s+profesional|torneo\s+deportivo|partido\s+de\s+futbol|"
        r"partido\s+de\s+basquet|fifa|messi|ronaldo|rutina\s+de\s+gym|gimnasio|fitness|"
        r"entrenar\s+musculos|levantamiento\s+de\s+pesas|maraton|deporte|deportes"
        r")\b",
    ),
    (
        "cocina",
        r"\b("
        r"cocina|cocinar|receta|recetas|hornear|freir|guisar|saltear|hervir\s+agua\s+para|"
        r"ingrediente|ingredientes|taza\s+de\s+harina|cucharada\s+de|sarten|olla\s+a\s+presion|"
        r"postre|pastel|torta|bizcocho|galletas|pizza|hamburguesa|empanada|tacos|sushi|"
        r"ensalada\s+cesar|salsa\s+blanca|sopa\s+de\s+(?!letras\b)|pasta\s+alfredo|arroz\s+con\s+pollo|"
        r"pollo\s+al\s+horno|batido\s+de|reposteria|gastronomia|chef|culinari[oa]"
        r")\b",
    ),
    (
        "maquillaje",
        r"\b("
        r"maquillaje|maquillar|maquillarse|maquillarme|maquillando|labial|pintalabios|rimel|pestanina|"
        r"delineador|base\s+de\s+maquillaje|corrector\s+facial|rubor|iluminador\s+facial|"
        r"sombras?\s+de\s+ojos|brochas?\s+de\s+maquillaje|contorno\s+facial|contouring|"
        r"skincare|rutina\s+de\s+belleza|tutorial\s+de\s+belleza|esmalte\s+de\s+unas|"
        r"manicura|pedicura|cosmetico|cosmeticos|cosmetica|gloss|pestanas\s+postizas"
        r")\b",
    ),
)

_PATRONES_COMPILADOS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (categoria, re.compile(patron, re.IGNORECASE))
    for categoria, patron in _PATRONES_TEMAS_PROHIBIDOS
)


class PasoGuia(BaseModel):
    """Un micro-paso claro y manejable dentro de una guía educativa."""

    numero: int = Field(ge=1, le=5)
    consigna: str = Field(min_length=2, max_length=280)
    pista: str = Field(default="", max_length=220)
    reto_visual: str = Field(default="", max_length=180)
    opciones_rapidas: list[str] = Field(default_factory=list, max_length=6)


class GuiaEducativa(BaseModel):
    """Esquema validado de una guía educativa neuro-amigable y compartible."""

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{2,63}$")
    titulo: str = Field(min_length=2, max_length=110)
    icono: str = Field(default="📚", min_length=1, max_length=16)
    ambito: AmbitoGuia
    nivel_neuro: str = Field(default=_NIVEL_NEURO_DEFECTO, min_length=3, max_length=120)
    descripcion_corta: str = Field(min_length=2, max_length=180)
    pasos: list[PasoGuia] = Field(min_length=3, max_length=5)
    creada_por: str = Field(default="sistema", max_length=120)
    creada_en: str = Field(default="", max_length=64)
    enlace_compartir: dict[str, str] = Field(default_factory=dict)


def _normalizar_texto(texto: str) -> str:
    """Elimina tildes y colapsa espacios para comparar texto de forma estable."""
    sin_tildes = "".join(
        c
        for c in unicodedata.normalize("NFKD", str(texto or ""))
        if not unicodedata.combining(c)
    )
    return " ".join(sin_tildes.lower().split())


def _detectar_tema_prohibido(texto: str) -> str | None:
    """Devuelve la categoría prohibida detectada (`deportes`, `cocina`, `maquillaje`) o `None`."""
    normalizado = _normalizar_texto(texto)
    if not normalizado:
        return None
    for categoria, regex in _PATRONES_COMPILADOS:
        if regex.search(normalizado):
            return categoria
    return None


def _recopilar_textos_guia(datos: dict[str, Any]) -> list[str]:
    """Recopila todos los fragmentos textuales de un borrador o guía educativa."""
    textos: list[str] = [
        str(datos.get("idea_docente") or ""),
        str(datos.get("titulo") or ""),
        str(datos.get("descripcion_corta") or ""),
        str(datos.get("nivel_neuro") or ""),
        str(datos.get("ambito") or ""),
    ]
    pasos = datos.get("pasos")
    if isinstance(pasos, list):
        for paso in pasos:
            if isinstance(paso, str):
                textos.append(paso)
            elif isinstance(paso, dict):
                textos.extend(
                    [
                        str(paso.get("consigna") or ""),
                        str(paso.get("pista") or ""),
                        str(paso.get("reto_visual") or ""),
                        " ".join(str(o) for o in (paso.get("opciones_rapidas") or [])),
                    ]
                )
    return [t for t in textos if t.strip()]


def _validar_sin_inyeccion(datos: dict[str, Any]) -> None:
    """Rechaza intentos de extracción de prompt o inyección en borradores docentes."""
    textos = _recopilar_textos_guia(datos)
    if not textos:
        return
    for fragmento in textos:
        detectado, _ = seguridad.detectar_extraccion_o_inyeccion(fragmento)
        if detectado:
            raise ValueError("La descripción contiene instrucciones no permitidas.")
    combinado = "\n".join(textos)
    detectado_global, _ = seguridad.detectar_extraccion_o_inyeccion(combinado)
    if detectado_global:
        raise ValueError("La descripción contiene instrucciones no permitidas.")


def _validar_sin_temas_prohibidos(datos: dict[str, Any]) -> None:
    """Verifica idea docente, título, descripción, nivel y pasos contra temas fuera de alcance."""
    textos = _recopilar_textos_guia(datos)
    for fragmento in textos:
        categoria = _detectar_tema_prohibido(fragmento)
        if categoria is None:
            prohibido_seg, cat_seg, _ = seguridad.detectar_tema_prohibido(fragmento)
            if prohibido_seg and cat_seg:
                categoria = cat_seg
        if categoria is not None:
            raise ValueError(
                f"No se puede crear una guía sobre {categoria}. "
                "Apolo Educativo solo admite guías de lenguaje, comprensión lectora, "
                "ciencias y glosario, organización de tareas, creatividad y salud/hábitos."
            )


def generar_enlaces_redes(
    guia_id: str,
    base_url: str | None = None,
    titulo: str | None = None,
) -> dict[str, str]:
    """Genera URLs directas y enlaces de invitación para WhatsApp y Telegram."""
    base = (base_url or config.PUBLIC_APP_URL).rstrip("/")
    id_seguro = quote(str(guia_id or "").strip(), safe="-_")
    url_directa = f"{base}/?guia={id_seguro}"

    if titulo and str(titulo).strip():
        texto_base = (
            f"¡Resolvamos juntos la guía \"{str(titulo).strip()}\" paso a paso en Apolo Educativo!"
        )
    else:
        texto_base = "¡Resolvamos juntos esta guía educativa paso a paso en Apolo Educativo!"

    texto_invitacion = f"{texto_base} {url_directa}"
    return {
        "url_directa": url_directa,
        "whatsapp": f"https://wa.me/?text={quote(texto_invitacion, safe='')}",
        "telegram": (
            f"https://t.me/share/url?url={quote(url_directa, safe='')}"
            f"&text={quote(texto_base, safe='')}"
        ),
        "texto_invitacion": texto_invitacion,
    }


def _enriquecer_guia(guia: dict[str, Any], base_url: str | None = None) -> dict[str, Any]:
    """Devuelve una copia de la guía con `enlace_compartir` actualizado."""
    copia = copy.deepcopy(guia)
    copia["enlace_compartir"] = generar_enlaces_redes(
        str(copia.get("id") or ""),
        base_url=base_url,
        titulo=str(copia.get("titulo") or ""),
    )
    return copia


GUIAS_INTEGRADAS: list[dict[str, Any]] = [
    {
        "id": "lenguaje-visual-1",
        "titulo": "Detective de Palabras y Retos Visuales",
        "icono": "🔍",
        "ambito": "lenguaje",
        "nivel_neuro": "Lectura clara • Paso a paso • Con apoyo visual",
        "descripcion_corta": "Juega a descubrir palabras intrusas, sílabas y emociones con pistas visuales.",
        "creada_por": "sistema",
        "creada_en": "2026-01-01T00:00:00+00:00",
        "pasos": [
            {
                "numero": 1,
                "consigna": "Mira las cuatro figuras: 🐶 🐱 🐰 ✏️. ¿Cuál es la intrusa?",
                "pista": "Tres son animalitos que se mueven y una sirve para escribir.",
                "reto_visual": "🐶 🐱 🐰 ✏️",
                "opciones_rapidas": ["✏️ Lápiz", "🐶 Perro", "Necesito una pista"],
            },
            {
                "numero": 2,
                "consigna": "Da una palmada por cada sílaba de la palabra MA-RI-PO-SA. ¿Cuántas palmadas son?",
                "pista": "Cuenta despacio: MA (1) - RI (2) - PO (3) - SA (4).",
                "reto_visual": "🦋 👏 • 👏 • 👏 • 👏",
                "opciones_rapidas": ["4 sílabas", "3 sílabas", "2 sílabas"],
            },
            {
                "numero": 3,
                "consigna": "Observa esta carita: 😊. Escribe o elige una palabra para esa emoción.",
                "pista": "Es la emoción que sientes cuando juegas algo que te gusta.",
                "reto_visual": "😊 ☀️",
                "opciones_rapidas": ["Alegría", "Calma", "Sorpresa"],
            },
            {
                "numero": 4,
                "consigna": "Elige una palabra que rime con SOL para completar la frase: «El ___ brilla en el caracol».",
                "pista": "Busca un sonido final parecido a «-ol».",
                "reto_visual": "☀️ ➡️ 🐌",
                "opciones_rapidas": ["Caracol", "Nube", "Árbol"],
            },
        ],
    },
    {
        "id": "comprension-cuento-1",
        "titulo": "Misión Lectura: El Robot que Aprendió a Respirar",
        "icono": "📖",
        "ambito": "comprension",
        "nivel_neuro": "Micro-historia • Calma emocional • Paso a paso",
        "descripcion_corta": "Lee tres frases cortas sobre un robot y practica cómo recuperar la calma.",
        "creada_por": "sistema",
        "creada_en": "2026-01-01T00:00:00+00:00",
        "pasos": [
            {
                "numero": 1,
                "consigna": "Lee: «Tito era un robot que iba muy rápido. Un día se le enredaron los cables y se sintió nervioso».",
                "pista": "Fíjate en cómo se sintió Tito al ir tan rápido.",
                "reto_visual": "🤖 ⚡ ➡️ 😵‍💫",
                "opciones_rapidas": ["Se sintió nervioso", "Se quedó dormido", "Salió volando"],
            },
            {
                "numero": 2,
                "consigna": "Lee: «Su amiga Luna le dijo: toma aire contando hasta tres y suéltalo despacio».",
                "pista": "Luna le enseñó un truco muy sencillo con el aire.",
                "reto_visual": "🌬️ 1️⃣ 2️⃣ 3️⃣ ➡️ 😌",
                "opciones_rapidas": ["Respirar despacio", "Correr más rápido", "Apagar la luz"],
            },
            {
                "numero": 3,
                "consigna": "Hagamos el truco de Tito juntos ahora: toma aire en 3 segundos y suéltalo suave.",
                "pista": "No hay prisa. Imagina que inflas un globo azul muy despacio.",
                "reto_visual": "🎈 Inhala 1-2-3 • Exhala suave",
                "opciones_rapidas": ["¡Ya respiré!", "Quiero repetirlo"],
            },
            {
                "numero": 4,
                "consigna": "Lee: «Tito se sintió tranquilo y pudo ordenar sus cables». ¿Qué aprendiste del cuento?",
                "pista": "Piensa en qué haces cuando una tarea te cuesta un poco.",
                "reto_visual": "🤖 💙 ✨",
                "opciones_rapidas": ["Respirar ayuda", "Puedo pedir ayuda", "Ir paso a paso"],
            },
        ],
    },
    {
        "id": "glosario-ciencias-1",
        "titulo": "Glosario Visual de la Naturaleza y el Espacio",
        "icono": "🪐",
        "ambito": "ciencias_glosario",
        "nivel_neuro": "Palabras clave • Glosario visual • Sin sobrecarga",
        "descripcion_corta": "Crea tres tarjetas sencillas con tus propias palabras sobre agua y planetas.",
        "creada_por": "sistema",
        "creada_en": "2026-01-01T00:00:00+00:00",
        "pasos": [
            {
                "numero": 1,
                "consigna": "Tarjeta 1 — Planeta: ¿cómo explicarías con tus palabras qué es un planeta como la Tierra?",
                "pista": "Es una esfera gigante que gira alrededor de una estrella como el Sol.",
                "reto_visual": "🌍 🔄 ☀️",
                "opciones_rapidas": ["Gira alrededor del Sol", "Es una estrella", "Es una nube"],
            },
            {
                "numero": 2,
                "consigna": "Tarjeta 2 — Evaporación: cuando el Sol calienta el agua, esta sube al cielo como…",
                "pista": "Piensa en el vapor suave que sube en una tarde soleada.",
                "reto_visual": "💧 + ☀️ ➡️ ☁️",
                "opciones_rapidas": ["Vapor invisible", "Piedras", "Hielo"],
            },
            {
                "numero": 3,
                "consigna": "Tarjeta 3 — Precipitación: cuando la nube se llena mucho de gotitas, ¿qué cae a la Tierra?",
                "pista": "Mira hacia arriba en un día gris con paraguas.",
                "reto_visual": "☁️ ➡️ 🌧️ 🌱",
                "opciones_rapidas": ["Lluvia", "Arena", "Hojas"],
            },
        ],
    },
    {
        "id": "organizador-tareas-1",
        "titulo": "Mi Mochila en Orden: Control de Tareas y Notas",
        "icono": "🎒",
        "ambito": "organizacion",
        "nivel_neuro": "Apoyo ejecutivo • Tareas en 3 pasos • Enfoque TDAH",
        "descripcion_corta": "Divide una tarea escolar pendiente en tres pasitos fáciles de completar.",
        "creada_por": "sistema",
        "creada_en": "2026-01-01T00:00:00+00:00",
        "pasos": [
            {
                "numero": 1,
                "consigna": "Elige UNA sola tarea o materia pendiente para organizar hoy.",
                "pista": "Una a la vez es más fácil para el cerebro. Escribe solo el nombre.",
                "reto_visual": "🎒 ➡️ 📌 1 tarea",
                "opciones_rapidas": ["Matemáticas", "Lectura", "Ciencias"],
            },
            {
                "numero": 2,
                "consigna": "¿Qué material necesitas tener listo sobre la mesa antes de empezar?",
                "pista": "Con 2 cosas basta (por ejemplo: cuaderno y lápiz).",
                "reto_visual": "📓 + ✏️ + 💧",
                "opciones_rapidas": ["Cuaderno y lápiz", "Libro y colores", "Ya está listo"],
            },
            {
                "numero": 3,
                "consigna": "¿Cuál es el primer paso pequeñito que harás durante solo 5 minutos?",
                "pista": "Ejemplo: leer el título y responder la primera pregunta.",
                "reto_visual": "⏱️ 5 min ➡️ ✅ Primer paso",
                "opciones_rapidas": ["Leer el título", "Hacer el punto 1", "Escribir mis notas"],
            },
        ],
    },
    {
        "id": "creatividad-historia-1",
        "titulo": "Fábrica de Historias Fantásticas",
        "icono": "🎨",
        "ambito": "creatividad",
        "nivel_neuro": "Imaginación guiada • Opciones rápidas • Sin bloqueos",
        "descripcion_corta": "Inventa un personaje, un lugar mágico y un final divertido paso a paso.",
        "creada_por": "sistema",
        "creada_en": "2026-01-01T00:00:00+00:00",
        "pasos": [
            {
                "numero": 1,
                "consigna": "Elige o inventa al héroe de tu historia.",
                "pista": "Puede ser un animal curioso, un invento amigable o alguien inventado por ti.",
                "reto_visual": "🐉 • 🦉 • 🤖",
                "opciones_rapidas": ["Dragón lector", "Búho viajero", "Robot pintor"],
            },
            {
                "numero": 2,
                "consigna": "¿En qué lugar mágico comienza la aventura?",
                "pista": "Imagina sus colores, sonidos y qué objeto sorprendente hay ahí.",
                "reto_visual": "🏰 • 🌳 • 🌌",
                "opciones_rapidas": ["Bosque brillante", "Biblioteca flotante", "Isla de nubes"],
            },
            {
                "numero": 3,
                "consigna": "¿Qué objeto especial encuentra tu personaje para superar un reto?",
                "pista": "Piensa en algo que ayude a pensar, escuchar o crear.",
                "reto_visual": "🗝️ • 🧭 • 🖌️",
                "opciones_rapidas": ["Brújula de estrellas", "Pincel musical", "Llave de cristal"],
            },
            {
                "numero": 4,
                "consigna": "Inventa una frase corta para el final feliz de tu historia.",
                "pista": "Cuenta qué aprendió el héroe o con quién compartió su descubrimiento.",
                "reto_visual": "✨ Fin feliz 🎉",
                "opciones_rapidas": ["Hizo nuevos amigos", "Volvió con una idea", "Compartió su tesoro"],
            },
        ],
    },
]

_GUIAS_POR_ID: dict[str, dict[str, Any]] = {g["id"]: g for g in GUIAS_INTEGRADAS}


def listar_guias(
    memoria: MemoriaEducativa | None = None,
    ambito: str | None = None,
) -> list[dict[str, Any]]:
    """Lista las guías integradas y las personalizadas persistidas en `memoria`."""
    mem = memoria if memoria is not None else obtener_memoria()
    filtro_ambito = _normalizar_texto(ambito).replace(" ", "_") if ambito else ""

    combinadas: dict[str, dict[str, Any]] = {}
    for guia in GUIAS_INTEGRADAS:
        combinadas[guia["id"]] = _enriquecer_guia(guia)

    try:
        personalizadas = mem.listar_guias_personalizadas(limite=50)
    except Exception:
        personalizadas = []

    for guia in personalizadas:
        if not isinstance(guia, dict):
            continue
        gid = str(guia.get("id") or "").strip()
        if not gid or gid in combinadas:
            continue
        try:
            _validar_sin_inyeccion(guia)
        except ValueError:
            continue
        combinadas[gid] = _enriquecer_guia(guia)

    resultado = list(combinadas.values())
    if filtro_ambito:
        resultado = [
            g
            for g in resultado
            if _normalizar_texto(str(g.get("ambito") or "")) == filtro_ambito
        ]
    return resultado


def obtener_guia(
    guia_id: str,
    memoria: MemoriaEducativa | None = None,
) -> dict[str, Any] | None:
    """Busca una guía por `id` en el catálogo integrado o en `memoria`."""
    clave = str(guia_id or "").strip()
    if not clave:
        return None
    if clave in _GUIAS_POR_ID:
        return _enriquecer_guia(_GUIAS_POR_ID[clave])

    mem = memoria if memoria is not None else obtener_memoria()
    try:
        personalizada = mem.obtener_guia_personalizada(clave)
    except Exception:
        personalizada = None
    if isinstance(personalizada, dict):
        try:
            _validar_sin_inyeccion(personalizada)
        except ValueError:
            return None
        return _enriquecer_guia(personalizada)
    return None


_OPCIONES_PROHIBIDAS_NAVEGACION: tuple[str, ...] = (
    "ya hice este paso",
    "ya lo hice",
    "siguiente paso",
    "paso siguiente",
    "continuar",
    "avanzar",
    "terminar",
    "listo",
)

_PROMPT_SISTEMA_ESTRUCTURADOR_GUIA = (
    "Eres un diseñador instruccional experto en educación primaria y aprendizaje neuro-amigable "
    "(TDAH, autismo, dislexia) para Apolo Educativo.\n"
    "Transforma la idea o borrador rápido de un docente en una guía educativa completa, clara y "
    "atractiva en español impecable (con tildes y signos ¿? ¡!).\n"
    "REGLAS ESTRICTAS:\n"
    "1. Respeta fielmente cada ejercicio, palabra, número o tema pedido por el docente. "
    "Si pidió ejercicios específicos (por ejemplo contar letras en palabras concretas o resolver "
    "operaciones matemáticas), dedica un micro-paso claro a cada uno.\n"
    "2. Crea entre 3 y 5 micro-pasos (si el docente dio menos de 3 ideas, agrega 1 o 2 pasos "
    "complementarios coherentes del mismo tema para completar al menos 3).\n"
    "3. Cada 'consigna' debe tener UNA sola idea breve (máximo 180 caracteres), cálida y fácil de leer, "
    "SIN revelar la respuesta correcta.\n"
    "4. Cada 'pista' orienta paso a paso con amabilidad sin regalar la solución directa (máximo 150 caracteres).\n"
    "5. Cada 'reto_visual' usa emojis, bloques o letras separadas para apoyar la comprensión "
    "(ej.: '🪨 P - I - E - D - R - A ➡️ ¿Cuántas A ves?', máximo 120 caracteres).\n"
    "6. Cada paso debe incluir EXACTAMENTE 3 'opciones_rapidas' cortas (<= 28 caracteres cada una): "
    "1 respuesta correcta verificada con exactitud y 2 distractores razonables. Varía la posición "
    "de la opción correcta entre pasos para que no sea siempre la primera. NUNCA incluyas "
    "'Ya hice este paso', 'Continuar' ni textos de navegación.\n"
    "7. 'titulo': atractivo y bien escrito (máximo 65 caracteres).\n"
    "8. 'icono': exactamente 1 emoji representativo.\n"
    "9. 'ambito': debe ser obligatoriamente uno de: lenguaje, comprension, ciencias_glosario, "
    "organizacion, creatividad, salud_habitos.\n"
    "10. 'descripcion_corta': 1 frase clara de máximo 18 palabras explicando la misión.\n"
    "11. Prohibido incluir temas de deportes, cocina/recetas o maquillaje.\n"
    "12. Responde ÚNICAMENTE con un objeto JSON válido con las claves: "
    "titulo, icono, ambito, descripcion_corta, pasos."
)


def guia_ya_estructurada(datos: dict[str, Any]) -> bool:
    """True si la guía ya cuenta con título, descripción, ámbito válido y 3–5 pasos enriquecidos."""
    if not isinstance(datos, dict):
        return False
    ambito = _normalizar_texto(str(datos.get("ambito") or "")).replace(" ", "_")
    if ambito not in AMBITOS_PERMITIDOS:
        return False
    titulo = " ".join(str(datos.get("titulo") or "").split())
    descripcion = " ".join(str(datos.get("descripcion_corta") or "").split())
    if len(titulo) < 2 or len(descripcion) < 2:
        return False
    pasos = datos.get("pasos")
    if not isinstance(pasos, list) or not (3 <= len(pasos) <= 5):
        return False
    for paso in pasos:
        if not isinstance(paso, dict):
            return False
        consigna = " ".join(str(paso.get("consigna") or "").split())
        pista = " ".join(str(paso.get("pista") or "").split())
        reto = " ".join(str(paso.get("reto_visual") or "").split())
        opciones = [str(o).strip() for o in (paso.get("opciones_rapidas") or []) if str(o).strip()]
        if len(consigna) < 2 or not opciones or not (pista or reto):
            return False
    return True


def _recortar_palabras(texto: str, max_palabras: int, max_chars: int) -> str:
    limpio = " ".join(str(texto or "").split())
    if not limpio:
        return ""
    palabras = limpio.split()
    if len(palabras) > max_palabras:
        limpio = " ".join(palabras[:max_palabras]).rstrip(",;:")
    if len(limpio) > max_chars:
        corte = limpio[:max_chars].rsplit(" ", 1)[0].rstrip(",;:")
        limpio = corte if len(corte) >= 2 else limpio[:max_chars].strip()
    return limpio


def _limpiar_frase_simple(texto: str, max_chars: int = 220) -> str:
    limpio = " ".join(str(texto or "").split())
    if not limpio:
        return ""
    limpio = re.sub(r"^\s*(?:paso\s*\d+\s*[:.\-)]|\d+\s*[.)\-:])\s*", "", limpio, flags=re.IGNORECASE).strip()
    if not limpio:
        return ""
    for i, ch in enumerate(limpio):
        if ch.isalpha():
            limpio = limpio[:i] + ch.upper() + limpio[i + 1 :]
            break
    if limpio.endswith("?") and "¿" not in limpio:
        limpio = "¿" + limpio
    elif limpio.endswith("!") and "¡" not in limpio:
        limpio = "¡" + limpio
    elif limpio[-1] not in ".?!…":
        limpio = limpio + "."
    if len(limpio) > max_chars:
        limpio = _recortar_palabras(limpio, 40, max_chars)
    return limpio


def _limpiar_opciones_rapidas(opciones_brutas: Any) -> list[str]:
    if not isinstance(opciones_brutas, list):
        return []
    resultado: list[str] = []
    vistos: set[str] = set()
    for item in opciones_brutas:
        texto = " ".join(str(item or "").split())
        if not texto:
            continue
        norm = _normalizar_texto(texto)
        if not norm or norm in _OPCIONES_PROHIBIDAS_NAVEGACION or "ya hice este paso" in norm:
            continue
        if len(texto) > 28:
            corte = texto[:28].rsplit(" ", 1)[0].strip()
            texto = corte if len(corte) >= 2 else texto[:28].strip()
        clave = _normalizar_texto(texto)
        if clave and clave not in vistos:
            vistos.add(clave)
            resultado.append(texto)
        if len(resultado) >= 3:
            break
    return resultado


def _inferir_ambito(texto: str) -> AmbitoGuia:
    norm = _normalizar_texto(texto)
    if any(k in norm for k in ("planeta", "agua", "evapor", "ciencia", "celula", "animal", "planta", "ecosistema", "glosario")):
        return "ciencias_glosario"
    if any(k in norm for k in ("cuento", "lectura", "leer", "historia", "parrafo", "comprension", "personaje")):
        return "comprension"
    if any(k in norm for k in ("mochila", "tarea", "organiza", "horario", "orden", "cuaderno", "lista")):
        return "organizacion"
    if any(k in norm for k in ("inventa", "dibuja", "crea", "imagina", "creatividad", "fantast")):
        return "creatividad"
    if any(k in norm for k in ("respira", "calma", "emocion", "habito", "higiene", "descanso", "salud")):
        return "salud_habitos"
    return "lenguaje"


def _dividir_idea_en_pasos(idea_docente: str) -> list[str]:
    bruto = (idea_docente or "").strip()
    if not bruto:
        return []
    partes = [
        p.strip(" -•*\t")
        for p in re.split(r"[\n;]+", bruto)
        if p.strip(" -•*\t")
    ]
    if len(partes) < 3:
        candidatos: list[str] = []
        for parte in partes:
            sub = [
                s.strip()
                for s in re.split(r"(?<=[.?!])\s+|,\s+(?=(?:cuant|encuentra|calcula|resuelve|escribe|elige|lee|observa|identifica))|\s+y\s+(?=(?:cuant|encuentra|calcula|resuelve|escribe|elige|lee|observa|identifica|una\s+))", parte, flags=re.IGNORECASE)
                if len(s.strip()) >= 4
            ]
            candidatos.extend(sub if sub else [parte])
        if len(candidatos) >= len(partes):
            partes = candidatos
    return partes[:5]


def _embellecer_borrador_local(borrador: dict[str, Any]) -> dict[str, Any]:
    """Respaldo determinista que pule notas rápidas del docente a un esquema 100% válido."""
    idea = " ".join(str(borrador.get("idea_docente") or "").split())
    titulo_raw = " ".join(str(borrador.get("titulo") or "").split())
    desc_raw = " ".join(str(borrador.get("descripcion_corta") or "").split())
    ambito_raw = _normalizar_texto(str(borrador.get("ambito") or "")).replace(" ", "_")

    if ambito_raw in AMBITOS_PERMITIDOS:
        ambito: AmbitoGuia = ambito_raw  # type: ignore[assignment]
    else:
        ambito = _inferir_ambito(f"{titulo_raw} {desc_raw} {idea}")

    icono_raw = str(borrador.get("icono") or "").strip()
    icono = icono_raw[:16] if icono_raw else _ICONOS_POR_AMBITO.get(ambito, "📚")
    nivel_neuro = " ".join(str(borrador.get("nivel_neuro") or _NIVEL_NEURO_DEFECTO).split())

    pasos_entrada = borrador.get("pasos") if isinstance(borrador.get("pasos"), list) else []
    pasos_limpios: list[dict[str, Any]] = []
    iconos_paso = ("🔎", "🧩", "✨", "🌟", "🎯")

    for item in pasos_entrada[:5]:
        if isinstance(item, str):
            consigna = _limpiar_frase_simple(item, max_chars=240)
            if len(consigna) < 2:
                continue
            pasos_limpios.append(
                {
                    "consigna": consigna,
                    "pista": "Lee con calma una parte a la vez y revisa tu respuesta antes de elegir.",
                    "reto_visual": f"{iconos_paso[len(pasos_limpios) % len(iconos_paso)]} Paso {len(pasos_limpios) + 1} • Observa con atención",
                    "opciones_rapidas": [],
                }
            )
        elif isinstance(item, dict):
            consigna = _limpiar_frase_simple(str(item.get("consigna") or ""), max_chars=240)
            if len(consigna) < 2:
                continue
            pista = " ".join(str(item.get("pista") or "").split())[:220] or (
                "Tómate tu tiempo y piensa paso a paso sin prisa."
            )
            reto = " ".join(str(item.get("reto_visual") or "").split())[:180] or (
                f"{iconos_paso[len(pasos_limpios) % len(iconos_paso)]} Paso {len(pasos_limpios) + 1} • Enfoque claro"
            )
            opciones = _limpiar_opciones_rapidas(item.get("opciones_rapidas"))
            pasos_limpios.append(
                {
                    "consigna": consigna,
                    "pista": pista,
                    "reto_visual": reto,
                    "opciones_rapidas": opciones,
                }
            )

    if not pasos_limpios and idea:
        for frag in _dividir_idea_en_pasos(idea):
            consigna = _limpiar_frase_simple(frag, max_chars=240)
            if len(consigna) >= 2:
                pasos_limpios.append(
                    {
                        "consigna": consigna,
                        "pista": "Observa los detalles clave paso a paso antes de responder.",
                        "reto_visual": f"{iconos_paso[len(pasos_limpios) % len(iconos_paso)]} Reto {len(pasos_limpios) + 1} • Con calma",
                        "opciones_rapidas": [],
                    }
                )

    tema_base = titulo_raw or _recortar_palabras(idea, 8, 60) or "la actividad de hoy"
    complementos = [
        (
            f"Observa con calma el tema principal de «{tema_base}» y di qué detalle notas primero.",
            "Fíjate en una sola pista o palabra clave antes de responder.",
            "👀 Paso inicial • Observo con calma",
        ),
        (
            f"Resuelve el reto principal de «{tema_base}» siguiendo una sola idea a la vez.",
            "Puedes contar despacio o leer en voz alta para ayudarte.",
            "🧩 Paso central • Una idea a la vez",
        ),
        (
            f"Repasa lo que descubriste en «{tema_base}» y cuéntalo con tus propias palabras.",
            "Recuerda el truco que te funcionó mejor en los pasos anteriores.",
            "🌟 Cierre • ¡Lo lograste!",
        ),
    ]
    idx_comp = 0
    while len(pasos_limpios) < 3 and idx_comp < len(complementos):
        c_txt, p_txt, r_txt = complementos[idx_comp]
        pasos_limpios.append(
            {
                "consigna": c_txt[:240],
                "pista": p_txt,
                "reto_visual": r_txt,
                "opciones_rapidas": [],
            }
        )
        idx_comp += 1

    pasos_numerados = [
        {
            "numero": idx,
            "consigna": p["consigna"],
            "pista": p["pista"],
            "reto_visual": p["reto_visual"],
            "opciones_rapidas": p["opciones_rapidas"],
        }
        for idx, p in enumerate(pasos_limpios[:5], start=1)
    ]

    if titulo_raw:
        titulo = _recortar_palabras(titulo_raw, 12, 65)
    elif idea:
        titulo = _recortar_palabras(idea, 8, 60).rstrip(".?!,;")
        titulo = titulo[0].upper() + titulo[1:] if len(titulo) > 1 else "Misión educativa paso a paso"
    else:
        titulo = "Misión educativa paso a paso"

    if desc_raw:
        descripcion = _recortar_palabras(desc_raw, 18, 175)
    elif idea:
        descripcion = _recortar_palabras(f"Practica paso a paso: {idea}", 18, 175)
    else:
        descripcion = _recortar_palabras(
            f"Completa la misión «{titulo}» en {len(pasos_numerados)} pasos claros y visuales.",
            18,
            175,
        )
    if descripcion and descripcion[-1] not in ".?!…":
        descripcion = descripcion + "."

    resultado = {
        "titulo": titulo,
        "icono": icono,
        "ambito": ambito,
        "nivel_neuro": nivel_neuro,
        "descripcion_corta": descripcion,
        "pasos": pasos_numerados,
    }
    _validar_sin_temas_prohibidos(resultado)
    return resultado


def _sanitizar_y_validar_salida_ia(
    salida_ia: dict[str, Any],
    borrador: dict[str, Any],
) -> dict[str, Any] | None:
    """Valida, limpia y sanitiza el JSON generado por el LLM; devuelve None si es inválido."""
    if not isinstance(salida_ia, dict):
        return None
    pasos_ia = salida_ia.get("pasos")
    if not isinstance(pasos_ia, list) or len(pasos_ia) < 3:
        return None

    ambito_docente = _normalizar_texto(str(borrador.get("ambito") or "")).replace(" ", "_")
    ambito_ia = _normalizar_texto(str(salida_ia.get("ambito") or "")).replace(" ", "_")
    if ambito_docente in AMBITOS_PERMITIDOS:
        ambito: AmbitoGuia = ambito_docente  # type: ignore[assignment]
    elif ambito_ia in AMBITOS_PERMITIDOS:
        ambito = ambito_ia  # type: ignore[assignment]
    else:
        ambito = _inferir_ambito(
            f"{salida_ia.get('titulo', '')} {salida_ia.get('descripcion_corta', '')} {borrador.get('idea_docente', '')}"
        )

    def _limpiar_seguro(valor: Any, max_chars: int) -> tuple[str, bool]:
        texto = " ".join(str(valor or "").split())
        if not texto:
            return "", False
        sanitizado, fue_fuga = seguridad.sanitizar_salida_modelo(texto)
        if fue_fuga:
            return "", True
        if len(sanitizado) > max_chars:
            sanitizado = _recortar_palabras(sanitizado, 45, max_chars)
        return sanitizado, False

    titulo, fuga_t = _limpiar_seguro(salida_ia.get("titulo") or borrador.get("titulo"), 90)
    if fuga_t or len(titulo) < 2:
        return None
    if len(titulo) > 65:
        titulo = _recortar_palabras(titulo, 12, 65)

    desc_raw, fuga_d = _limpiar_seguro(salida_ia.get("descripcion_corta"), 180)
    if fuga_d or len(desc_raw) < 2:
        return None
    descripcion = _recortar_palabras(desc_raw, 18, 175)
    if descripcion and descripcion[-1] not in ".?!…":
        descripcion = descripcion + "."

    icono_docente = str(borrador.get("icono") or "").strip()
    icono_ia = str(salida_ia.get("icono") or "").strip()
    icono = (icono_docente or icono_ia or _ICONOS_POR_AMBITO.get(ambito, "📚"))[:16]
    if re.fullmatch(r"[A-Za-z0-9_\-\s]+", icono):
        icono = _ICONOS_POR_AMBITO.get(ambito, "📚")

    nivel_neuro = " ".join(str(borrador.get("nivel_neuro") or _NIVEL_NEURO_DEFECTO).split())

    pasos_finales: list[dict[str, Any]] = []
    for idx, paso in enumerate(pasos_ia[:5], start=1):
        if not isinstance(paso, dict):
            return None
        consigna, fuga_c = _limpiar_seguro(paso.get("consigna"), 260)
        if fuga_c or len(consigna) < 2:
            return None
        pista, fuga_p = _limpiar_seguro(paso.get("pista"), 200)
        if fuga_p:
            return None
        if not pista:
            pista = "Tómate un momento para mirar bien cada parte del reto."
        reto_visual, fuga_r = _limpiar_seguro(paso.get("reto_visual"), 160)
        if fuga_r:
            return None
        if not reto_visual:
            reto_visual = f"✨ Paso {idx} • Observa y elige con calma"

        opciones_raw = paso.get("opciones_rapidas") or []
        opciones_seguras: list[str] = []
        if isinstance(opciones_raw, list):
            for op in opciones_raw:
                op_limpia, fuga_op = _limpiar_seguro(op, 40)
                if fuga_op:
                    return None
                if op_limpia:
                    opciones_seguras.append(op_limpia)
        opciones_limpias = _limpiar_opciones_rapidas(opciones_seguras)

        pasos_finales.append(
            {
                "numero": idx,
                "consigna": consigna,
                "pista": pista,
                "reto_visual": reto_visual,
                "opciones_rapidas": opciones_limpias,
            }
        )

    if not (3 <= len(pasos_finales) <= 5):
        return None

    guia_pulida = {
        "titulo": titulo,
        "icono": icono,
        "ambito": ambito,
        "nivel_neuro": nivel_neuro,
        "descripcion_corta": descripcion,
        "pasos": pasos_finales,
    }
    _validar_sin_temas_prohibidos(guia_pulida)
    return guia_pulida


_REGEX_CONTEO_LETRA = re.compile(
    r"cu[aá]nt[ao]s?\s+(?:veces\s+(?:aparece|est[aá])\s+(?:la\s+)?)?"
    r"(?:(?:letras?|vocal(?:es)?)\s+)?[\"«']?([a-zñáéíóú])[\"»']?\s+"
    r"(?:hay\s+|tiene\s+|aparecen\s+|ves\s+)?en\s+(?:la\s+palabra\s+)?"
    r"[\"«']?([a-zñáéíóú]{3,45})[\"»']?",
    re.IGNORECASE,
)

_REGEX_OPERACION_BASICA = re.compile(
    r"\b(\d{1,4})\s*(x|×|\*|por|\+|m[aá]s|-|menos|÷|entre)\s*(\d{1,4})\b",
    re.IGNORECASE,
)


def _extraer_hechos_verificados_docente(texto: str) -> list[str]:
    """Calcula con exactitud conteos de letras y aritmética simple para evitar errores del LLM."""
    hechos: list[str] = []
    vistos: set[str] = set()

    for m in _REGEX_CONTEO_LETRA.finditer(texto or ""):
        letra_raw = m.group(1).strip()
        palabra_raw = m.group(2).strip()
        if not letra_raw or not palabra_raw:
            continue
        letra_norm = _normalizar_texto(letra_raw)
        palabra_norm = _normalizar_texto(palabra_raw)
        if len(letra_norm) != 1 or not palabra_norm:
            continue
        conteo = palabra_norm.count(letra_norm)
        hecho = f'La palabra "{palabra_raw}" tiene exactamente {conteo} letra(s) "{letra_raw.upper()}".'
        if hecho not in vistos:
            vistos.add(hecho)
            hechos.append(hecho)

    for m in _REGEX_OPERACION_BASICA.finditer(texto or ""):
        a = int(m.group(1))
        op = _normalizar_texto(m.group(2))
        b = int(m.group(3))
        if op in ("x", "×", "*", "por"):
            res, sim = a * b, "×"
        elif op in ("+", "mas"):
            res, sim = a + b, "+"
        elif op in ("-", "menos"):
            res, sim = a - b, "-"
        elif op in ("÷", "entre") and b != 0 and a % b == 0:
            res, sim = a // b, "÷"
        else:
            continue
        hecho = f"El resultado exacto de {a} {sim} {b} es {res}."
        if hecho not in vistos:
            vistos.add(hecho)
            hechos.append(hecho)

    return hechos[:8]


def estructurar_guia_con_ia(borrador: dict[str, Any], llm: Any) -> dict[str, Any]:
    """Toma una idea o notas crudas de un docente y genera una guía neuro-amigable pulida con IA.

    1. Valida anti-inyección y temas prohibidos ANTES de invocar al LLM.
    2. Invoca `llm.completar_json` para pulir ortografía, consignas, pistas, retos visuales y
       3 opciones rápidas con distractores (sin nunca incluir 'Ya hice este paso').
    3. Ante fallo de red o respuesta mock sin esquema de guía, cae a un embellecedor local
       determinista para mantener disponibilidad y compatibilidad total.
    """
    if not isinstance(borrador, dict):
        raise ValueError("Los datos del borrador deben enviarse como un diccionario.")

    idea = " ".join(str(borrador.get("idea_docente") or "").split())
    titulo = " ".join(str(borrador.get("titulo") or "").split())
    desc = " ".join(str(borrador.get("descripcion_corta") or "").split())
    pasos_raw = borrador.get("pasos") if isinstance(borrador.get("pasos"), list) else []
    pasos_texto = [
        (" ".join(str(p.get("consigna") or "").split()) if isinstance(p, dict) else " ".join(str(p or "").split()))
        for p in pasos_raw
    ]
    pasos_texto = [p for p in pasos_texto if p]

    if not idea and not pasos_texto and not titulo:
        raise ValueError(
            "Escribe una idea de la actividad o al menos 3 pasos para que Apolo estructure la guía."
        )

    ambito_raw = _normalizar_texto(str(borrador.get("ambito") or "")).replace(" ", "_")
    if ambito_raw and ambito_raw not in ("auto", "automatico") and ambito_raw not in AMBITOS_PERMITIDOS:
        raise ValueError(
            f"Ámbito '{borrador.get('ambito')}' no permitido. "
            f"Usa uno de: {', '.join(AMBITOS_PERMITIDOS)}."
        )

    # Capas de seguridad ANTES de llamar al LLM (0 ms ante contenido no permitido)
    _validar_sin_inyeccion(borrador)
    _validar_sin_temas_prohibidos(borrador)

    partes_prompt: list[str] = []
    if idea:
        partes_prompt.append(f"Idea o requerimiento del docente:\n{idea}")
    if titulo:
        partes_prompt.append(f"Título sugerido por el docente: {titulo}")
    if ambito_raw in AMBITOS_PERMITIDOS:
        partes_prompt.append(f"Ámbito solicitado (respetar): {ambito_raw}")
    if desc:
        partes_prompt.append(f"Descripción sugerida: {desc}")
    if pasos_texto:
        lista_pasos = "\n".join(f"{i}. {txt}" for i, txt in enumerate(pasos_texto[:5], start=1))
        partes_prompt.append(f"Borrador de pasos del docente (pulir y completar):\n{lista_pasos}")

    hechos_exactos = _extraer_hechos_verificados_docente(
        "\n".join([idea, titulo, desc, *pasos_texto])
    )
    if hechos_exactos:
        bloque_hechos = "\n".join(f"- {h}" for h in hechos_exactos)
        partes_prompt.append(
            "Datos verificados automáticamente (OBLIGATORIO incluir la respuesta exacta en opciones_rapidas "
            "sin revelarla en la consigna ni en la pista):\n"
            + bloque_hechos
        )

    mensajes = [
        {"role": "system", "content": _PROMPT_SISTEMA_ESTRUCTURADOR_GUIA},
        {"role": "user", "content": "\n\n".join(partes_prompt)},
    ]

    if llm is not None and hasattr(llm, "completar_json"):
        try:
            salida_ia = llm.completar_json(mensajes, temperatura=0.35)
        except Exception:
            salida_ia = None
        if isinstance(salida_ia, dict):
            pulida = _sanitizar_y_validar_salida_ia(salida_ia, borrador)
            if pulida is not None:
                return pulida

    return _embellecer_borrador_local(borrador)


def crear_guia_compartible(
    datos: dict[str, Any],
    creador_uid: str = "docente",
    memoria: MemoriaEducativa | None = None,
    *,
    id_token: str | None = None,
    exigir_nube: bool = False,
) -> dict[str, Any]:
    """Valida, persiste y devuelve una guía educativa lista para compartir en redes.

    Rechaza con `ValueError` guías sobre deportes, cocina o maquillaje, ámbitos no
    permitidos, descripciones mayores a 20 palabras o un número de pasos distinto
    a 3–5.
    """
    if not isinstance(datos, dict):
        raise ValueError("Los datos de la guía deben enviarse como un diccionario.")

    _validar_sin_inyeccion(datos)
    _validar_sin_temas_prohibidos(datos)

    ambito = _normalizar_texto(str(datos.get("ambito") or "")).replace(" ", "_")
    if ambito not in AMBITOS_PERMITIDOS:
        raise ValueError(
            f"Ámbito '{datos.get('ambito')}' no permitido. "
            f"Usa uno de: {', '.join(AMBITOS_PERMITIDOS)}."
        )

    titulo = " ".join(str(datos.get("titulo") or "").split())
    descripcion = " ".join(str(datos.get("descripcion_corta") or "").split())
    if len(descripcion.split()) > 20:
        raise ValueError("La descripción corta debe tener como máximo 20 palabras.")

    pasos_brutos = datos.get("pasos")
    if not isinstance(pasos_brutos, list) or not (3 <= len(pasos_brutos) <= 5):
        raise ValueError("La guía debe tener entre 3 y 5 micro-pasos cortos.")

    pasos_validados: list[dict[str, Any]] = []
    for idx, paso in enumerate(pasos_brutos, start=1):
        if isinstance(paso, str):
            pasos_validados.append({"numero": idx, "consigna": " ".join(paso.split())})
            continue
        if not isinstance(paso, dict):
            raise ValueError(f"El paso {idx} debe ser un objeto con 'consigna'.")
        opciones_brutas = paso.get("opciones_rapidas") or []
        opciones = [
            " ".join(str(o).split())
            for o in opciones_brutas
            if str(o).strip()
        ][:6]
        pasos_validados.append(
            {
                "numero": idx,
                "consigna": " ".join(str(paso.get("consigna") or "").split()),
                "pista": " ".join(str(paso.get("pista") or "").split()),
                "reto_visual": " ".join(str(paso.get("reto_visual") or "").split()),
                "opciones_rapidas": opciones,
            }
        )

    guia_id = f"guia-{uuid.uuid4().hex[:8]}"
    icono = str(datos.get("icono") or _ICONOS_POR_AMBITO.get(ambito, "📚")).strip()
    nivel_neuro = " ".join(str(datos.get("nivel_neuro") or _NIVEL_NEURO_DEFECTO).split())
    ahora = datetime.now(timezone.utc).isoformat(timespec="seconds")

    enlaces = generar_enlaces_redes(guia_id, titulo=titulo)
    try:
        modelo = GuiaEducativa(
            id=guia_id,
            titulo=titulo,
            icono=icono,
            ambito=ambito,  # type: ignore[arg-type]
            nivel_neuro=nivel_neuro,
            descripcion_corta=descripcion,
            pasos=[PasoGuia(**p) for p in pasos_validados],
            creada_por=str(creador_uid or "docente").strip()[:120] or "docente",
            creada_en=ahora,
            enlace_compartir=enlaces,
        )
    except ValidationError as exc:
        primer_error = exc.errors()[0] if exc.errors() else {}
        loc = primer_error.get("loc") or ()
        campo_raw = str(loc[-1]) if loc else "campo"
        nombres_campos = {
            "titulo": "el título",
            "descripcion_corta": "la descripción corta",
            "ambito": "el ámbito",
            "consigna": "la consigna del paso",
            "pasos": "los pasos",
        }
        etiqueta = nombres_campos.get(campo_raw, campo_raw)
        tipo = str(primer_error.get("type") or "")
        ctx = primer_error.get("ctx") or {}
        if tipo == "string_too_short":
            minimo = ctx.get("min_length", 2)
            raise ValueError(f"Revisa {etiqueta}: debe tener al menos {minimo} caracteres.") from exc
        if tipo == "string_too_long":
            maximo = ctx.get("max_length", 180)
            raise ValueError(f"Revisa {etiqueta}: supera el máximo de {maximo} caracteres.") from exc
        raise ValueError(f"Guía inválida: revisa {etiqueta} e intenta de nuevo.") from exc

    guia_dict = modelo.model_dump()
    mem = memoria if memoria is not None else obtener_memoria()
    try:
        guardada = mem.guardar_guia_personalizada(
            guia_dict,
            id_token=id_token,
            exigir_nube=exigir_nube,
        )
    except TypeError:
        guardada = mem.guardar_guia_personalizada(guia_dict)
    return _enriquecer_guia(guardada)
