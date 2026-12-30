"""Funciones de texto para la voz. Son puras (sin audio), así se pueden probar."""
import re
import unicodedata

from ..config import VOZ_VOCABULARIO

MARCA_PANTALLA = "[pantalla]"

_RUTA = re.compile(r"(?<![\w@])[\w.+~-]*(?:/[\w.+@-]+)+/?")


def separar(respuesta: str) -> tuple[str, str]:
    """Divide la respuesta del modelo en (lo que se dice, lo que solo se muestra)."""
    hablado, _, pantalla = respuesta.partition(MARCA_PANTALLA)
    return hablado.strip(), pantalla.strip()


def _nombre_de_ruta(m: re.Match) -> str:
    ruta = m.group(0)
    if re.fullmatch(r"[\d/]+", ruta):                          # fechas: 27/11/2026
        return ruta
    if not (ruta[0] in "~/." or ruta.count("/") >= 2):         # "y/o", "km/h"
        return ruta
    ultimo = ruta.rstrip("/").rsplit("/", 1)[-1].lstrip(".")
    return ultimo or "tu carpeta personal"


def para_hablar(texto: str) -> str:
    """Convierte una respuesta escrita en algo que suene bien leído en voz alta:
    sin asteriscos ni símbolos de formato, sin bloques de código, sin rutas largas."""
    t = separar(texto)[0]
    t = re.sub(r"```.*?(```|$)", " El detalle está en pantalla. ", t, flags=re.S)
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)             # [texto](enlace) -> texto
    t = re.sub(r"https?://\S+", "el enlace", t)
    t = re.sub(r"\(\s*`[^`]*`\s*\)", "", t)                    # (`aclaración técnica`) fuera
    t = re.sub(r"`([^`]*)`", r"\1", t)
    t = re.sub(r"\(\s*[~/.]" + _RUTA.pattern + r"\s*\)", "", t)  # (~/una/ruta) fuera
    t = _RUTA.sub(_nombre_de_ruta, t)
    t = re.sub(r"^\s{0,3}#{1,6}\s*", "", t, flags=re.M)        # títulos
    t = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", t, flags=re.M) # viñetas
    t = re.sub(r"[*~|<>#]+", " ", t)                           # énfasis y restos de formato
    t = re.sub(r"(?<=\w)_(?=\w)", " ", t).replace("_", "")     # border_size -> border size
    t = t.replace("→", ", ").replace("=>", ", ").replace("->", ", ")
    t = "".join(c for c in t if unicodedata.category(c) not in ("So", "Sk", "Cs", "Co", "Cf"))  # sin emojis
    lineas = [l.strip() for l in t.splitlines() if l.strip()]
    t = " ".join(l if l[-1] in ".!?:;," else l + "." for l in lineas)
    t = re.sub(r"\s+([.,;:!?])", r"\1", t)
    t = re.sub(r"([.,;:])\1+", r"\1", t)
    return re.sub(r"\s{2,}", " ", t).strip()


def _normalizar(texto: str) -> str:
    t = unicodedata.normalize("NFD", texto.lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9 ]+", " ", t).strip()


# Whisper, cuando recibe silencio o ruido, a veces "inventa" estas frases
# (vienen de los subtítulos con los que fue entrenado). Se descartan.
ALUCINACIONES = (
    "amara org", "subtitulos realizados por", "subtitulos por la comunidad", "subtitulado por",
    "subtitulos", "gracias por ver", "suscribete", "no olvides suscribirte",
    "thanks for watching", "thank you for watching",
    "apolo educativo matematicas",
)
RUIDOS = {"", "musica", "aplausos", "risas", "silencio", "you", "eh", "mmm", "hmm"}


def _terminos_vocabulario() -> set[str]:
    return {
        re.sub(r"\s+", " ", _normalizar(parte))
        for parte in (VOZ_VOCABULARIO or "").split(",")
        if _normalizar(parte)
    }


def es_alucinacion(texto: str) -> bool:
    """True si la transcripción no es algo que la persona dijo de verdad."""
    bruto = (texto or "").strip()
    if not bruto:
        return True
    if re.fullmatch(r"[\s.,;:!?…\-–—_\"'()\[\]{}]+", bruto):
        return True
    n = re.sub(r"\s+", " ", _normalizar(bruto))
    if n in RUIDOS or len(n) < 2:
        return True
    if any(a in n for a in ALUCINACIONES):
        return True
    if n == re.sub(r"\s+", " ", _normalizar(VOZ_VOCABULARIO)):  # devolvió la pista de vocabulario
        return True
    if "," in bruto:
        terminos_vocab = _terminos_vocabulario()
        segmentos = [
            re.sub(r"\s+", " ", _normalizar(seg))
            for seg in bruto.split(",")
            if _normalizar(seg)
        ]
        if sum(1 for seg in segmentos if seg in terminos_vocab) >= 3:
            return True
    return False


SI = {"confirmo", "confirmado", "confirmar", "autorizo", "autorizado", "afirmativo", "adelante",
      "hazlo", "procede", "si", "dale", "claro", "s"}
NO = {"no", "cancela", "cancelar", "cancelalo", "cancelado", "negativo", "detente", "alto", "nunca", "n"}


def interpretar_confirmacion(texto: str) -> bool | None:
    """True = autoriza, False = rechaza, None = no se entendió.
    Ante la duda (aparecen las dos cosas) gana el NO."""
    palabras = set(_normalizar(texto).split())
    if palabras & NO:
        return False
    if palabras & SI:
        return True
    return None
