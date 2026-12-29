"""Herramientas para activar y detener el copiloto continuo en tiempo real."""
from __future__ import annotations

import time

from ..registro import registrar
from ..voz.seguimiento import MODOS_SEGUIMIENTO, SEGUIMIENTO
from . import herramienta


@herramienta(
    "iniciar_seguimiento_en_vivo",
    (
        "Activa el acompañamiento continuo en tiempo real mientras la persona habla, sin que tenga que "
        "repetir la orden ni usar palabras mágicas. Úsala siempre que pida: "
        "(1) escribir o transcribir en vivo lo que va diciendo con autocorrección al vuelo (modo='dictado_vivo'), "
        "(2) ir armando un resumen, apuntes o esquema actualizado mientras habla (modo='sintesis_viva'), o "
        "(3) ir ejecutando acciones o dibujos continuos paso a paso conforme habla, como un mapa de ideas en Paint "
        "(modo='acciones_vivas'). Si la persona pidió abrir una aplicación (como Bloc de notas o Paint) o enfocar un "
        "campo, ábrela o enfócala ANTES o junto con esta llamada. Tras activarlo, responde con solo 2 a 4 palabras "
        "(por ejemplo: 'Adelante, te escucho.') para que empiece a hablar de inmediato."
    ),
    {
        "objetivo": {
            "type": "string",
            "description": (
                "Descripción natural de qué construir, escribir, resumir o dibujar de forma continua "
                "mientras la persona habla."
            ),
        },
        "modo": {
            "type": "string",
            "enum": ["dictado_vivo", "sintesis_viva", "acciones_vivas"],
            "description": (
                "Estrategia continua: 'dictado_vivo' (transcripción instantánea con autocorrección hablada), "
                "'sintesis_viva' (resumen/apuntes vivos) o 'acciones_vivas' (acciones/dibujos incrementales)."
            ),
        },
        "ventana": {
            "type": "string",
            "description": (
                "Nombre opcional de la ventana donde escribir o resumir (ej. 'Notepad', 'Bloc de notas'). "
                "Si se indica, se enfoca al frente antes de fijar el destino del dictado."
            ),
        },
    },
    ["objetivo"],
)
def iniciar_seguimiento_en_vivo(
    ctx,
    objetivo: str,
    modo: str = "dictado_vivo",
    ventana: str = "",
) -> str:
    """Inicia el modo continuo en vivo (dictado, síntesis o acciones incrementales)."""
    objetivo_limpio = (objetivo or "").strip()
    if not objetivo_limpio:
        return "Falta indicar el objetivo del seguimiento en vivo."
    modo_limpio = (modo or "dictado_vivo").strip().lower()
    if modo_limpio not in MODOS_SEGUIMIENTO:
        validos = ", ".join(sorted(MODOS_SEGUIMIENTO))
        return f"Modo inválido «{modo}». Usa uno de: {validos}."
    ventana_limpia = (ventana or "").strip()
    if modo_limpio in ("dictado_vivo", "sintesis_viva"):
        from ..escritorio.accesibilidad import enfocar_ventana, ventana_activa_es_propia

        if ventana_limpia:
            enfocar_ventana(ventana_limpia)
            time.sleep(0.05)
        elif ventana_activa_es_propia():
            enfocar_ventana("")
            time.sleep(0.05)
    res = SEGUIMIENTO.iniciar(objetivo=objetivo_limpio, modo=modo_limpio)
    registrar("seguimiento_inicio", objetivo=objetivo_limpio[:200], modo=modo_limpio, ventana=ventana_limpia[:60])
    return res


@herramienta(
    "detener_seguimiento_en_vivo",
    "Detiene el modo de acompañamiento continuo en vivo (dictado, síntesis o acciones continuas).",
    {},
    [],
)
def detener_seguimiento_en_vivo(ctx) -> str:
    """Detiene cualquier seguimiento continuo activo."""
    res = SEGUIMIENTO.detener()
    registrar("seguimiento_fin")
    return res
