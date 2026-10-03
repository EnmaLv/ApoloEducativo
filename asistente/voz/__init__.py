"""Voz del asistente: escuchar (micrófono + Whisper) y hablar (edge-tts).

  escuchar.py  micrófono, detección de cuándo terminas de hablar, transcripción
  hablar.py    síntesis de voz y reproducción
  texto.py     limpieza de texto para leerlo en voz alta
  sesion.py    el bucle del modo voz
"""


class ErrorVoz(Exception):
    """Algo falló con el audio. El asistente sigue funcionando por texto."""
