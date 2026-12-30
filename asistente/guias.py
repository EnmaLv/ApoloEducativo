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

from . import config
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


def _validar_sin_temas_prohibidos(datos: dict[str, Any]) -> None:
    """Verifica título, descripción, nivel y cada paso contra temas fuera de alcance."""
    textos: list[str] = [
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
    for fragmento in textos:
        categoria = _detectar_tema_prohibido(fragmento)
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
        return _enriquecer_guia(personalizada)
    return None


def crear_guia_compartible(
    datos: dict[str, Any],
    creador_uid: str = "docente",
    memoria: MemoriaEducativa | None = None,
) -> dict[str, Any]:
    """Valida, persiste y devuelve una guía educativa lista para compartir en redes.

    Rechaza con `ValueError` guías sobre deportes, cocina o maquillaje, ámbitos no
    permitidos, descripciones mayores a 20 palabras o un número de pasos distinto
    a 3–5.
    """
    if not isinstance(datos, dict):
        raise ValueError("Los datos de la guía deben enviarse como un diccionario.")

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
    guardada = mem.guardar_guia_personalizada(guia_dict)
    return _enriquecer_guia(guardada)
