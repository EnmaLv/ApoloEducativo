"""Canales de mensajería para Apolo Educativo (Bot y Mini App de Telegram)."""

from .telegram import (
    ClienteTelegram,
    construir_teclado_guias,
    construir_teclado_telegram,
    formatear_respuesta_telegram,
    procesar_update_telegram,
)

__all__ = [
    "ClienteTelegram",
    "construir_teclado_guias",
    "construir_teclado_telegram",
    "formatear_respuesta_telegram",
    "procesar_update_telegram",
]
