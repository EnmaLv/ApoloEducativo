"""Motor de escritorio de Apolo: captura visual, accesibilidad #N y control GUI dual."""
from .accesibilidad import ElementoUI, TablaElementos, inspeccionar_ventana
from .accion import (
    AccionAbortada,
    FRENO,
    FrenoEmergencia,
    OUR_TAG,
    clic_elemento,
    clic_punto,
    desplazar,
    escribir_texto,
    mover_cursor,
    parsear_combinacion,
    presionar_combinacion,
)
from .captura import Fotograma, asegurar_dpi, capturar_pantalla, diferencia

__all__ = [
    "AccionAbortada",
    "ElementoUI",
    "FRENO",
    "Fotograma",
    "FrenoEmergencia",
    "OUR_TAG",
    "TablaElementos",
    "asegurar_dpi",
    "capturar_pantalla",
    "clic_elemento",
    "clic_punto",
    "desplazar",
    "diferencia",
    "escribir_texto",
    "inspeccionar_ventana",
    "mover_cursor",
    "parsear_combinacion",
    "presionar_combinacion",
]
