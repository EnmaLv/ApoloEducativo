"""Captura de pantalla consciente de DPI y detección rápida de cambios."""
from __future__ import annotations

import ctypes
import io
import sys
import threading
import time
from dataclasses import dataclass

from ..config import PANTALLA_MAX_LADO

try:
    import mss
except ImportError:  # pragma: no cover - dependencia opcional en entornos mínimos
    mss = None  # type: ignore[assignment]

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None  # type: ignore[assignment]

_DPI_LOCK = threading.Lock()
_DPI_CONFIGURADO = False


def asegurar_dpi() -> None:
    """Activa Per-Monitor DPI Awareness v2 en Windows una sola vez de forma segura.

    Sin esto, pantallas con escala 125%/150% devuelven coordenadas lógicas en lugar
    de píxeles físicos y los clics caen desplazados respecto a la captura y UIA.
    """
    global _DPI_CONFIGURADO
    if sys.platform != "win32" or _DPI_CONFIGURADO:
        return
    with _DPI_LOCK:
        if _DPI_CONFIGURADO:
            return
        aplicado = False
        try:
            user32 = ctypes.windll.user32
            fn = user32.SetProcessDpiAwarenessContext
            fn.argtypes = [ctypes.c_void_p]
            fn.restype = ctypes.c_bool
            # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = (DPI_AWARENESS_CONTEXT)-4
            aplicado = bool(fn(ctypes.c_void_p(-4)))
        except (AttributeError, OSError, ValueError):
            aplicado = False
        if not aplicado:
            try:
                # PROCESS_PER_MONITOR_DPI_AWARE = 2
                ctypes.windll.shcore.SetProcessDpiAwareness(2)
            except (AttributeError, OSError, ValueError):
                pass
        _DPI_CONFIGURADO = True


@dataclass
class Fotograma:
    """Captura JPEG escalada junto con su relación a píxeles físicos y miniatura 32x32."""

    jpeg: bytes
    ancho: int
    alto: int
    origen_x: int
    origen_y: int
    ancho_real: int
    alto_real: int
    marca: float
    miniatura: bytes
    escala_1000: bool = False

    @property
    def escala_x(self) -> float:
        return (self.ancho_real / self.ancho) if self.ancho > 0 else 1.0

    @property
    def escala_y(self) -> float:
        return (self.alto_real / self.alto) if self.alto > 0 else 1.0

    def a_pantalla(self, x_img: int | float, y_img: int | float) -> tuple[int, int]:
        """Convierte coordenadas (x, y) del JPEG (o grilla 0..1000) a píxeles físicos de pantalla."""
        if self.escala_1000:
            px = self.origen_x + round(float(x_img) * self.ancho_real / 1000.0)
            py = self.origen_y + round(float(y_img) * self.alto_real / 1000.0)
            return (px, py)
        if self.ancho <= 0 or self.alto <= 0:
            return (self.origen_x + round(x_img), self.origen_y + round(y_img))
        px = self.origen_x + round(float(x_img) * self.ancho_real / self.ancho)
        py = self.origen_y + round(float(y_img) * self.alto_real / self.alto)
        return (px, py)


def _codificar_jpeg(imagen, calidad: int) -> bytes:
    buf = io.BytesIO()
    q = max(15, min(95, int(calidad)))
    try:
        imagen.save(buf, format="JPEG", quality=q, subsampling=2, optimize=True)
    except TypeError:
        buf = io.BytesIO()
        imagen.save(buf, format="JPEG", quality=q, optimize=True)
    return buf.getvalue()


def _ajustar_imagen_a_bytes(img_final, calidad_actual: int, max_bytes: int | None):
    """Comprime y, si hace falta, reduce resolución hasta cumplir `len(jpeg) <= max_bytes`."""
    jpeg = _codificar_jpeg(img_final, calidad_actual)
    if max_bytes is None or max_bytes <= 0 or len(jpeg) <= max_bytes:
        return img_final, jpeg

    # Paso 1: bajar calidad JPEG progresivamente
    for q_objetivo in (min(calidad_actual - 16, 56), 42, 30, 22):
        if q_objetivo >= calidad_actual:
            continue
        calidad_actual = q_objetivo
        jpeg = _codificar_jpeg(img_final, calidad_actual)
        if len(jpeg) <= max_bytes:
            return img_final, jpeg

    # Paso 2: si aún excede (p. ej. imagen muy ruidosa), reducir resolución
    intentos = 0
    while len(jpeg) > max_bytes and min(img_final.size) > 120 and intentos < 8:
        intentos += 1
        w, h = img_final.size
        img_final = img_final.resize(
            (max(1, round(w * 0.78)), max(1, round(h * 0.78))),
            Image.Resampling.BILINEAR,
        )
        jpeg = _codificar_jpeg(img_final, max(15, calidad_actual - 2 * intentos))

    return img_final, jpeg


def ajustar_fotograma_live(fotograma: Fotograma, max_bytes: int = 46_000) -> Fotograma:
    """Ajusta un `Fotograma` en memoria para cumplir `len(jpeg) <= max_bytes`.

    Actualiza `ancho`, `alto` y `jpeg` manteniendo intactos `origen_x`, `origen_y`,
    `ancho_real` y `alto_real` para que `a_pantalla(x, y)` siga siendo exacto.
    """
    if max_bytes <= 0 or len(fotograma.jpeg) <= max_bytes or Image is None:
        return fotograma
    with Image.open(io.BytesIO(fotograma.jpeg)) as abierta:
        img = abierta.convert("RGB")
    img_final, jpeg = _ajustar_imagen_a_bytes(img, calidad_actual=65, max_bytes=max_bytes)
    ancho_final, alto_final = img_final.size
    return Fotograma(
        jpeg=jpeg,
        ancho=ancho_final,
        alto=alto_final,
        origen_x=fotograma.origen_x,
        origen_y=fotograma.origen_y,
        ancho_real=fotograma.ancho_real,
        alto_real=fotograma.alto_real,
        marca=fotograma.marca,
        miniatura=fotograma.miniatura,
        escala_1000=fotograma.escala_1000,
    )


def capturar_pantalla(
    max_lado: int = PANTALLA_MAX_LADO,
    calidad: int = 72,
    region: tuple[int, int, int, int] | None = None,
    max_bytes: int | None = None,
    escala_1000: bool = False,
) -> Fotograma:
    """Captura el monitor principal (o `region=(x, y, ancho, alto)`) como `Fotograma`.

    Si `max_bytes` está definido (p. ej. 46_000 para Gemini Live), reduce calidad y
    tamaño progresivamente hasta garantizar `len(jpeg) <= max_bytes` manteniendo
    `ancho` y `alto` sincronizados con el JPEG final.
    """
    if mss is None or Image is None:
        raise RuntimeError("Faltan las librerías 'mss' y/o 'Pillow' para capturar la pantalla.")

    asegurar_dpi()

    fabrica_mss = getattr(mss, "MSS", None) or mss.mss
    with fabrica_mss() as sct:
        if region is not None:
            rx, ry, rw, rh = region
            monitor = {
                "left": int(rx),
                "top": int(ry),
                "width": max(1, int(rw)),
                "height": max(1, int(rh)),
            }
        else:
            monitor = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]

        crudo = sct.grab(monitor)
        img = Image.frombytes("RGB", crudo.size, crudo.rgb)
        origen_x = int(monitor["left"])
        origen_y = int(monitor["top"])
        ancho_real, alto_real = img.size

    miniatura = img.convert("L").resize((32, 32), Image.Resampling.BILINEAR).tobytes()

    if max_lado and max(ancho_real, alto_real) > max_lado:
        factor = max_lado / max(ancho_real, alto_real)
        nuevo_w = max(1, round(ancho_real * factor))
        nuevo_h = max(1, round(alto_real * factor))
        img_final = img.resize((nuevo_w, nuevo_h), Image.Resampling.LANCZOS)
    else:
        img_final = img

    img_final, jpeg = _ajustar_imagen_a_bytes(img_final, int(calidad), max_bytes)

    ancho_final, alto_final = img_final.size
    return Fotograma(
        jpeg=jpeg,
        ancho=ancho_final,
        alto=alto_final,
        origen_x=origen_x,
        origen_y=origen_y,
        ancho_real=ancho_real,
        alto_real=alto_real,
        marca=time.monotonic(),
        miniatura=miniatura,
        escala_1000=bool(escala_1000),
    )


def diferencia(anterior: Fotograma | None, actual: Fotograma) -> float:
    """Diferencia media normalizada (0.0 idéntico .. 1.0 opuesto) entre miniaturas 32x32."""
    if anterior is None:
        return 1.0
    m1, m2 = anterior.miniatura, actual.miniatura
    if not m1 or len(m1) != len(m2):
        return 1.0
    total = sum(abs(a - b) for a, b in zip(m1, m2))
    return total / (len(m2) * 255.0)
