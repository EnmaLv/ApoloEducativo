"""Utilidades puras de texto para voz (lectura accesible en la nube y PWA).

  texto.py     limpieza de texto para leerlo en voz alta en el navegador o bots
"""


class ErrorVoz(Exception):
    """Error al preparar o procesar texto para salida de voz."""
