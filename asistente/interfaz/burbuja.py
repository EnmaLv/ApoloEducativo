#!/usr/bin/env python3
"""La burbuja del asistente: un círculo con su inicial y un globo de texto que
sube desde el borde inferior de la pantalla cuando el asistente escucha o
responde, y vuelve a bajar hasta desaparecer.

Es un programa aparte, a propósito: usa GTK del sistema (python-gobject), que
no está dentro del entorno virtual del asistente. El asistente lo arranca y le
va escribiendo por la entrada estándar una línea JSON por cada cambio:

    {"estado": "escuchando"}
    {"estado": "pensando", "usuario": "abre firefox"}
    {"estado": "respuesta", "usuario": "abre firefox", "texto": "Listo, ya lo abrí."}
    {"estado": "permiso", "texto": "Ejecutar en la terminal: mkdir prueba"}
    {"estado": "aviso", "texto": "No te escuché."}
    {"estado": "oculto", "espera": 3}

Y la burbuja contesta por la salida estándar: "listo <modo>" al arrancar,
"clic" cuando se pulsa el círculo (para volver a hablarle) y "chat" cuando se
pulsa el globo de texto (para abrir la conversación completa).

Modos, según lo que ofrezca el escritorio:
  capa     Wayland con layer-shell (Hyprland, KDE Plasma, Sway...). Es el bueno:
           se dibuja sobre las ventanas, no aparece en la barra y no roba el foco.
  x11      Sesión X11: ventana sin bordes colocada en la esquina.
  ventana  Wayland sin gtk-layer-shell instalado: sale como una ventana corriente.
Para verla sin el asistente:   /usr/bin/python3 burbuja.py --demo
"""
import argparse
import json
import math
import os
import sys
import traceback

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GLib, Gtk, Pango, PangoCairo  # noqa: E402

try:
    gi.require_version("GtkLayerShell", "0.1")
    from gi.repository import GtkLayerShell  # noqa: E402
except (ValueError, ImportError):
    GtkLayerShell = None

# Paleta: Apolo es el dios del sol, así que el logo es un sol sobre un cielo de noche.
SOL = (1.0, 0.788, 0.235)            # #FFC93C  la inicial y todo lo que pide atención
NOCHE_CLARA = (0.208, 0.180, 0.420)  # #352E6B  parte alta del círculo
NOCHE = (0.106, 0.094, 0.204)        # #1B1834  parte baja del círculo y fondo del globo

MARGEN = 18          # separación con los bordes de la pantalla
LADO = 78            # lienzo del círculo (deja sitio para el anillo)
RADIO = 28
MAX_TEXTO = 420      # caracteres; lo demás se queda en el registro
CADUCA = 90          # segundos sin noticias del asistente antes de esconderse sola

CSS = b"""
window, #lienzo { background: transparent; }
#globo {
    background-color: rgba(27, 24, 52, 0.97);
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 18px 18px 5px 18px;
    box-shadow: 0 4px 12px rgba(0, 0, 0, 0.35);
}
#globo.permiso { border: 2px solid #FFC93C; }
#globo label { font-family: "Inter", "Noto Sans", "Cantarell", sans-serif; }
#dicho { color: #A8A2D0; font-size: 12px; }
#texto { color: #F4F1FF; font-size: 15px; }
#globo.aviso #texto { color: #FF9C8A; }
#pista { color: #FFC93C; font-size: 12px; }
"""


class Burbuja(Gtk.Window):
    def __init__(self, nombre: str, demo: bool = False):
        self.capa = bool(GtkLayerShell) and GtkLayerShell.is_supported()
        en_x11 = "X11" in type(Gdk.Display.get_default()).__name__
        self.modo = "capa" if self.capa else "x11" if en_x11 else "ventana"
        # En Wayland una ventana emergente sin "madre" no se puede colocar: solo en X11.
        super().__init__(type=Gtk.WindowType.POPUP if self.modo == "x11" else Gtk.WindowType.TOPLEVEL)
        self.inicial = (nombre.strip() or "A")[0].upper()
        self.estado, self.fase = "oculto", 0.0
        self.reloj = self.espera = self.caducidad = self.deslizador = None
        self.altura, self.asomo, self.destino = 1, 0.0, 0.0   # asomo: 0 = escondida abajo, 1 = arriba del todo
        self.entrada = b""

        self.set_title(nombre)
        self.set_decorated(False)
        self.set_app_paintable(True)
        self.set_resizable(False)
        visual = self.get_screen().get_rgba_visual()
        if visual:
            self.set_visual(visual)

        if self.capa:
            GtkLayerShell.init_for_window(self)
            GtkLayerShell.set_namespace(self, "asistente")
            GtkLayerShell.set_layer(self, GtkLayerShell.Layer.OVERLAY)
            GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.BOTTOM, True)
            GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.RIGHT, True)
            GtkLayerShell.set_margin(self, GtkLayerShell.Edge.RIGHT, MARGEN)
            GtkLayerShell.set_keyboard_mode(self, GtkLayerShell.KeyboardMode.NONE)  # nunca roba el teclado
        else:
            self.set_keep_above(True)
            self.set_accept_focus(False)
            self.set_skip_taskbar_hint(True)
            if self.modo == "x11":
                self.connect("size-allocate", self._colocar)

        # --- contenido: [ globo de texto ][ círculo ] -----------------------
        self.dicho = self._etiqueta("dicho")     # lo que dijo la persona
        self.texto = self._etiqueta("texto")     # lo que dice el asistente
        self.pista = self._etiqueta("pista")     # qué se espera de la persona
        interior = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3,
                           margin_start=16, margin_end=16, margin_top=11, margin_bottom=12)
        for etiqueta in (self.dicho, self.texto, self.pista):
            interior.pack_start(etiqueta, False, False, 0)
        # Los márgenes dejan sitio a la sombra y alinean el globo con la base del círculo.
        fondo = Gtk.Box(name="globo")
        fondo.add(interior)
        self.globo = Gtk.EventBox(visible_window=False, valign=Gtk.Align.END, margin_start=14,
                                  margin_top=12, margin_bottom=(LADO - 2 * RADIO) // 2)
        self.globo.add(fondo)
        self.globo.connect("button-press-event", self._abrir_chat)
        self.fondo = fondo

        self.circulo = Gtk.DrawingArea(valign=Gtk.Align.END)
        self.circulo.set_size_request(LADO, LADO)
        self.circulo.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        self.circulo.connect("draw", self._dibujar)
        self.circulo.connect("button-press-event", lambda *_: self._decir("clic"))

        self.fila = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.fila.pack_start(self.globo, False, False, 0)
        self.fila.pack_start(self.circulo, False, False, 0)
        # La ventana llega hasta el borde inferior de la pantalla y el contenido se
        # desliza dentro de ella: así "sube" y "baja" igual en cualquier escritorio.
        self.lienzo = Gtk.Layout(name="lienzo")
        self.lienzo.put(self.fila, 0, 0)
        self.add(self.lienzo)
        self.lienzo.show_all()

        estilo = Gtk.CssProvider()
        estilo.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(self.get_screen(), estilo,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        if demo:
            self._demo()
        else:
            GLib.io_add_watch(sys.stdin.fileno(), GLib.PRIORITY_DEFAULT,
                              GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self._leer)
        self._decir(f"listo {self.modo}")

    def _demo(self) -> None:
        """Recorre todos los estados sin necesidad del asistente (para ajustar el diseño)."""
        pregunta = "abre mi carpeta de música"
        guion = [
            (0.3, {"estado": "escuchando"}),
            (3.0, {"estado": "pensando", "usuario": pregunta}),
            (5.0, {"estado": "respuesta", "usuario": pregunta, "texto": "Listo, ya abrí tu carpeta de música."}),
            (8.5, {"estado": "permiso", "texto": "Ejecutar en la terminal:\n\n    mkdir ~/Documentos/prueba"}),
            (12.0, {"estado": "aviso", "texto": "No te escuché."}),
            (14.0, {"estado": "oculto", "espera": 0.5}),
        ]
        for cuando, mensaje in guion:
            GLib.timeout_add(int(cuando * 1000), lambda m=mensaje: self.aplicar(m) and False)
        GLib.timeout_add(16000, Gtk.main_quit)

    # --- piezas ---------------------------------------------------------------
    @staticmethod
    def _etiqueta(nombre: str) -> Gtk.Label:
        e = Gtk.Label(name=nombre, xalign=0, wrap=True, max_width_chars=34, no_show_all=True)
        e.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        return e

    @staticmethod
    def _decir(palabra: str) -> None:
        try:
            print(palabra, flush=True)
        except (BrokenPipeError, OSError):
            Gtk.main_quit()

    def _poner(self, etiqueta: Gtk.Label, contenido: str | None) -> None:
        contenido = (contenido or "").strip()
        if len(contenido) > MAX_TEXTO:
            contenido = contenido[:MAX_TEXTO].rstrip() + "…"
        etiqueta.set_text(contenido)
        etiqueta.set_visible(bool(contenido))

    # --- mensajes del asistente -----------------------------------------------
    def _leer(self, fd, condicion) -> bool:
        datos = os.read(fd, 65536) if condicion & GLib.IO_IN else b""
        if not datos:                       # el asistente se cerró: la burbuja también
            Gtk.main_quit()
            return False
        *lineas, self.entrada = (self.entrada + datos).split(b"\n")
        for linea in lineas:
            try:
                self.aplicar(json.loads(linea))
            except Exception:               # un fallo no tumba la burbuja, pero queda escrito
                print(f"burbuja: no pude aplicar {linea[:120]!r}", file=sys.stderr)
                traceback.print_exc()
        return True

    def aplicar(self, m: dict) -> None:
        estado = m.get("estado")
        for temporizador in ("espera", "caducidad"):
            if getattr(self, temporizador):
                GLib.source_remove(getattr(self, temporizador))
                setattr(self, temporizador, None)
        if estado == "oculto":
            self.espera = GLib.timeout_add(int(float(m.get("espera", 0)) * 1000), self._bajar)
            return
        if estado not in ("escuchando", "pensando", "respuesta", "permiso", "aviso"):
            return
        self.estado = estado
        usuario = f"«{m['usuario'].strip()}»" if m.get("usuario") else ""
        self._poner(self.dicho, usuario if estado in ("pensando", "respuesta") else "")
        self._poner(self.texto, {"escuchando": "Te escucho"}.get(estado, m.get("texto")))
        self._poner(self.pista, m.get("pista") or ("Di «confirmo» o «cancela»" if estado == "permiso" else ""))
        self.globo.set_visible(any(e.get_visible() for e in (self.dicho, self.texto, self.pista)))
        clases = self.fondo.get_style_context()
        for clase in ("permiso", "aviso"):
            (clases.add_class if estado == clase else clases.remove_class)(clase)

        self._medir()
        self.show()
        self._deslizar(1.0)
        if estado in ("escuchando", "pensando") and not self.reloj:
            self.reloj = GLib.timeout_add(33, self._latir)
        self.circulo.queue_draw()
        self.caducidad = GLib.timeout_add_seconds(CADUCA, self._bajar)

    def _medir(self) -> None:
        """Ajusta la ventana al tamaño exacto del contenido actual."""
        self.fila.set_size_request(-1, -1)
        ancho = self.fila.get_preferred_width()[1]
        alto = self.fila.get_preferred_height_for_width(ancho)[1]
        self.fila.set_size_request(ancho, alto)
        self.altura = alto + MARGEN
        self.lienzo.set_size_request(ancho, self.altura)
        self.lienzo.set_size(ancho, self.altura)
        self.resize(ancho, self.altura)
        self._mover()

    def _mover(self) -> None:
        suave = 1 - (1 - self.asomo) ** 3                    # frena al llegar
        self.lienzo.move(self.fila, 0, round((1 - suave) * self.altura))

    def _deslizar(self, destino: float) -> None:
        self.destino = destino
        if not self.deslizador:
            self.deslizador = GLib.timeout_add(16, self._paso)

    def _paso(self) -> bool:
        paso = 16 / 280                                      # 280 ms de recorrido completo
        if abs(self.destino - self.asomo) <= paso:
            self.asomo, self.deslizador = self.destino, None
            self._mover()
            if self.asomo == 0:
                self.hide()
            return False
        self.asomo += paso if self.destino > self.asomo else -paso
        self._mover()
        return True

    def _abrir_chat(self, *_) -> None:
        """Un clic en el globo abre la conversación completa, como en un chat."""
        self._decir("chat")
        self._bajar()

    def _bajar(self, *_) -> bool:
        self.espera = None
        self.estado = "oculto"
        self._deslizar(0.0)
        return False

    def _latir(self) -> bool:
        if self.estado not in ("escuchando", "pensando"):
            self.reloj = None
            return False
        self.fase += 0.033
        self.circulo.queue_draw()
        return True

    def _colocar(self, _ventana, tam) -> None:
        """Sin layer-shell (X11): se coloca a mano en la esquina inferior derecha."""
        pantalla = Gdk.Display.get_default()
        monitor = pantalla.get_primary_monitor() or pantalla.get_monitor(0)
        area = monitor.get_workarea()
        self.move(area.x + area.width - tam.width - MARGEN, area.y + area.height - tam.height - MARGEN)

    # --- el círculo -----------------------------------------------------------
    def _dibujar(self, _area, c) -> bool:
        cx = cy = LADO / 2
        c.set_line_cap(1)   # extremos redondeados
        c.set_line_join(1)

        if self.estado == "escuchando":     # ondas que salen del círculo: el micrófono está abierto
            for desfase in (0.0, 0.5):
                t = (self.fase * 0.75 + desfase) % 1.0
                c.set_source_rgba(*SOL, 0.55 * (1 - t))
                c.set_line_width(2.4)
                c.arc(cx, cy, RADIO + 1 + t * 9, 0, 2 * math.pi)
                c.stroke()
        elif self.estado == "pensando":     # un arco que gira: está trabajando
            giro = self.fase * 4.2
            c.set_source_rgba(*SOL, 0.9)
            c.set_line_width(2.6)
            c.arc(cx, cy, RADIO + 5, giro, giro + 1.9)
            c.stroke()
        elif self.estado == "permiso":      # anillo fijo: espera una decisión
            c.set_source_rgba(*SOL, 1)
            c.set_line_width(2.4)
            c.arc(cx, cy, RADIO + 5, 0, 2 * math.pi)
            c.stroke()

        c.set_source_rgba(0, 0, 0, 0.28)    # sombra corta bajo el círculo
        c.arc(cx, cy + 2.5, RADIO + 0.5, 0, 2 * math.pi)
        c.fill()
        cielo = cairo.LinearGradient(cx - RADIO, cy - RADIO, cx + RADIO * 0.6, cy + RADIO)
        cielo.add_color_stop_rgb(0, *NOCHE_CLARA)
        cielo.add_color_stop_rgb(1, *NOCHE)
        c.set_source(cielo)
        c.arc(cx, cy, RADIO, 0, 2 * math.pi)
        c.fill_preserve()
        c.set_source_rgba(1, 1, 1, 0.13)
        c.set_line_width(1)
        c.stroke()

        c.set_source_rgb(*SOL)
        if self.inicial == "A":             # la A del logo, trazada a mano para que sea igual en cualquier equipo
            alto, ancho = 12.5, 11.0
            c.set_line_width(5.0)
            c.move_to(cx - ancho, cy + alto)
            c.line_to(cx, cy - alto - 1)
            c.line_to(cx + ancho, cy + alto)
            c.stroke()
            c.set_line_width(4.2)
            c.move_to(cx - ancho * 0.48, cy + alto * 0.42)
            c.line_to(cx + ancho * 0.48, cy + alto * 0.42)
            c.stroke()
        else:
            letra = PangoCairo.create_layout(c)
            letra.set_font_description(Pango.FontDescription("Inter, Noto Sans, Sans Bold 22"))
            letra.set_text(self.inicial, -1)
            ancho, alto = letra.get_pixel_size()
            c.move_to(cx - ancho / 2, cy - alto / 2)
            PangoCairo.show_layout(c, letra)
        return False


def main() -> int:
    opciones = argparse.ArgumentParser(description="Burbuja flotante del asistente")
    opciones.add_argument("--nombre", default="Apolo")
    opciones.add_argument("--demo", action="store_true", help="muestra todos los estados y termina")
    args = opciones.parse_args()
    burbuja = Burbuja(args.nombre, demo=args.demo)
    if args.demo:
        print({"capa": "Modo capa (layer-shell): debe subir desde la esquina inferior derecha.",
               "x11": "Modo X11: ventana sin bordes en la esquina inferior derecha.",
               "ventana": "Modo ventana: falta gtk-layer-shell, saldrá como una ventana corriente."}[burbuja.modo],
              file=sys.stderr)
    try:
        Gtk.main()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
