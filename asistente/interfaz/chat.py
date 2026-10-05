#!/usr/bin/env python3
"""Ventana de chat del asistente: para escribirle cuando no hay micrófono (o no
apetece hablar) y para repasar toda la conversación, también la hablada.

Como la burbuja, es un programa aparte que corre con el Python del sistema.
Lee el historial directamente del archivo SQLite, por páginas: al abrir carga
los últimos mensajes y, al subir hasta arriba, va trayendo los anteriores.

Recibe del asistente (una línea JSON por la entrada estándar):
    {"evento": "nuevos"}                          hay mensajes nuevos en el historial
    {"evento": "estado", "valor": "pensando"}     pensando | escuchando | libre
    {"evento": "permiso", "texto": "..."}         pide autorización con botones
    {"evento": "permiso_fin"}                     ya se contestó por otro lado
    {"evento": "mostrar"}                         traer la ventana al frente
Y le envía (una línea JSON por la salida estándar):
    {"tipo": "mensaje", "texto": "..."}   {"tipo": "permiso", "valor": true}   {"tipo": "voz"}

Para verla sin el asistente:   /usr/bin/python3 chat.py --demo
"""
import argparse
import json
import math
import os
import sys
import tempfile
import textwrap
import time
import traceback
from pathlib import Path

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from asistente.historial import PAGINA, Historial  # noqa: E402

SOL = (1.0, 0.788, 0.235)
MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]

CSS = b"""
#chat { background-color: #13112B; }
#chat label { font-family: "Inter", "Noto Sans", "Cantarell", sans-serif; }
#cabecera { background-color: #1B1834; border-bottom: 1px solid rgba(255, 255, 255, 0.08); }
#nombre { color: #F4F1FF; font-size: 15px; font-weight: bold; }
#estado { color: #A8A2D0; font-size: 12px; }
#lista, #lista viewport { background-color: transparent; }
.globo { padding: 0; }
.globo.usuario { background-color: #3A3278; border-radius: 16px 16px 4px 16px; }
.globo.asistente { background-color: #1F1B3D; border: 1px solid rgba(255, 255, 255, 0.08);
                   border-radius: 16px 16px 16px 4px; }
.texto { color: #F4F1FF; font-size: 14px; }
.texto selection, .orden selection { background-color: #FFC93C; color: #1B1834; }
.meta { color: #8E88BD; font-size: 11px; }
.aviso { color: #A8A2D0; font-size: 12px; }
.bloque { background-color: #0D0B1F; border-radius: 9px; }
.orden { color: #FFE08A; font-family: "JetBrains Mono", "Fira Code", "DejaVu Sans Mono", monospace; font-size: 13px; }
#chat button { background-image: none; box-shadow: none; text-shadow: none; border-radius: 10px;
               font-size: 12px; padding: 4px 10px; }
#chat button.discreto { background-color: transparent; color: #A8A2D0; border: 1px solid rgba(255, 255, 255, 0.16); }
#chat button.discreto:hover { color: #F4F1FF; border-color: rgba(255, 255, 255, 0.4); }
#chat button.principal { background-color: #FFC93C; color: #1B1834; border: none; font-weight: bold;
                         font-size: 13px; padding: 7px 16px; }
#chat button.principal:hover { background-color: #FFD665; }
#chat button:focus { outline: 2px solid #FFC93C; outline-offset: 2px; }
.permiso { background-color: #1F1B3D; border: 2px solid #FFC93C; border-radius: 14px; }
.permiso .titulo { color: #FFC93C; font-size: 12px; font-weight: bold; }
#pie { background-color: #1B1834; border-top: 1px solid rgba(255, 255, 255, 0.08); }
#marco { background-color: #26224B; border-radius: 12px; border: 1px solid rgba(255, 255, 255, 0.10); }
#entrada, #entrada text { background-color: transparent; color: #F4F1FF; font-size: 14px; caret-color: #FFC93C; }
#entrada text selection { background-color: #FFC93C; color: #1B1834; }
"""


def cuando_legible(marca: str) -> str:
    """'2026-10-04 21:15:03' -> '21:15', 'ayer 21:15' o '3 oct 21:15'."""
    try:
        t = time.strptime(marca, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return ""
    hora = time.strftime("%H:%M", t)
    hoy = time.localtime()
    dias = (time.mktime(hoy[:3] + (0,) * 6) - time.mktime(t[:3] + (0,) * 6)) / 86400
    if dias < 0.5:
        return hora
    if dias < 1.5:
        return f"ayer {hora}"
    return f"{t.tm_mday} {MESES[t.tm_mon - 1]} {hora}"


def partir(texto: str) -> list[tuple[str, str]]:
    """Separa un mensaje en trozos de texto y órdenes de terminal. Una orden es
    una línea que empieza por "$ ": se muestra aparte, con su botón de copiar."""
    trozos, prosa = [], []
    for linea in texto.strip().splitlines():
        if linea.lstrip().startswith("$ "):
            if "\n".join(prosa).strip():
                trozos.append(("texto", "\n".join(prosa).strip()))
            prosa = []
            trozos.append(("orden", linea.lstrip()[2:].strip()))
        else:
            prosa.append(linea)
    if "\n".join(prosa).strip():
        trozos.append(("texto", "\n".join(prosa).strip()))
    return trozos


class Chat(Gtk.Window):
    def __init__(self, nombre: str, historial: Historial, demo: bool = False):
        super().__init__(title=nombre, name="chat")
        self.nombre, self.historial, self.demo = nombre, historial, demo
        self.mas_viejo = self.mas_nuevo = None
        self.quedan_anteriores = self.cargando = False
        self.tarjeta = None                  # la petición de permiso en pantalla, si la hay
        self.entrada_std = b""
        self.set_default_size(440, 640)
        self.connect("destroy", Gtk.main_quit)

        todo = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(todo)

        # --- cabecera: logo, nombre y qué está haciendo ----------------------
        cabecera = Gtk.Box(name="cabecera", spacing=10)
        logo = Gtk.DrawingArea(margin_start=14, margin_top=10, margin_bottom=10)
        logo.set_size_request(36, 36)
        logo.connect("draw", self._dibujar_logo)
        titulos = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
        titulos.pack_start(Gtk.Label(label=nombre, name="nombre", xalign=0), False, False, 0)
        self.estado = Gtk.Label(name="estado", xalign=0)
        titulos.pack_start(self.estado, False, False, 0)
        hablar = Gtk.Button(label="Hablar", valign=Gtk.Align.CENTER, margin_end=14,
                            tooltip_text="Hablarle por el micrófono")
        hablar.get_style_context().add_class("discreto")
        hablar.connect("clicked", lambda *_: self._decir({"tipo": "voz"}))
        cabecera.pack_start(logo, False, False, 0)
        cabecera.pack_start(titulos, True, True, 0)
        cabecera.pack_end(hablar, False, False, 0)
        todo.pack_start(cabecera, False, False, 0)

        # --- lista de mensajes ----------------------------------------------
        self.anteriores = Gtk.Button(label="Ver mensajes anteriores", halign=Gtk.Align.CENTER,
                                     margin_top=10, no_show_all=True)
        self.anteriores.get_style_context().add_class("discreto")
        self.anteriores.connect("clicked", lambda *_: self.cargar_anteriores())
        self.mensajes = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                                margin_start=12, margin_end=12, margin_top=6, margin_bottom=12)
        columna = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        columna.pack_start(self.anteriores, False, False, 0)
        columna.pack_start(self.mensajes, False, False, 0)
        self.lista = Gtk.ScrolledWindow(name="lista", hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.lista.add(columna)
        self.barra = self.lista.get_vadjustment()
        self.barra.connect("value-changed", self._al_desplazar)
        todo.pack_start(self.lista, True, True, 0)

        # --- pie: caja para escribir ----------------------------------------
        pie = Gtk.Box(name="pie", spacing=8)
        self.entrada = Gtk.TextView(name="entrada", wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False,
                                    left_margin=10, right_margin=10, top_margin=8, bottom_margin=8)
        self.entrada.connect("key-press-event", self._tecla)
        marco = Gtk.ScrolledWindow(name="marco", hscrollbar_policy=Gtk.PolicyType.NEVER,
                                   max_content_height=120, propagate_natural_height=True,
                                   margin_start=12, margin_top=10, margin_bottom=10)
        marco.add(self.entrada)
        enviar = Gtk.Button(label="Enviar", valign=Gtk.Align.END, margin_end=12, margin_bottom=10)
        enviar.get_style_context().add_class("principal")
        enviar.connect("clicked", lambda *_: self.enviar())
        pie.pack_start(marco, True, True, 0)
        pie.pack_end(enviar, False, False, 0)
        todo.pack_start(pie, False, False, 0)

        estilo = Gtk.CssProvider()
        estilo.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(self.get_screen(), estilo,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.poner_estado("libre")
        self.cargar_ultimos()
        self.show_all()
        self.entrada.grab_focus()
        GLib.timeout_add_seconds(2, self._revisar)       # por si se pierde algún aviso de "nuevos"
        if not demo:
            GLib.io_add_watch(sys.stdin.fileno(), GLib.PRIORITY_DEFAULT,
                              GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self._leer)
        self._decir("listo")

    # --- dibujo ---------------------------------------------------------------
    def _dibujar_logo(self, _area, c) -> bool:
        cx = cy = 18
        cielo = cairo.LinearGradient(0, 0, 30, 36)
        cielo.add_color_stop_rgb(0, 0.208, 0.180, 0.420)
        cielo.add_color_stop_rgb(1, 0.106, 0.094, 0.204)
        c.set_source(cielo)
        c.arc(cx, cy, 18, 0, 2 * math.pi)
        c.fill()
        c.set_source_rgb(*SOL)
        c.set_line_cap(1)
        c.set_line_join(1)
        c.set_line_width(3.3)
        c.move_to(cx - 7, cy + 8)
        c.line_to(cx, cy - 9)
        c.line_to(cx + 7, cy + 8)
        c.stroke()
        c.set_line_width(2.8)
        c.move_to(cx - 3.4, cy + 3.4)
        c.line_to(cx + 3.4, cy + 3.4)
        c.stroke()
        return False

    # --- construir mensajes ---------------------------------------------------
    def _etiqueta(self, texto: str, clase: str, ancho: int = 44) -> Gtk.Label:
        e = Gtk.Label(label=texto, xalign=0, wrap=True, selectable=True, max_width_chars=ancho)
        e.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        e.get_style_context().add_class(clase)
        return e

    def _orden(self, orden: str) -> Gtk.Widget:
        """Una orden de terminal: letra de máquina, seleccionable y con botón de copiar."""
        bloque = Gtk.Box(spacing=8)
        bloque.get_style_context().add_class("bloque")
        texto = self._etiqueta(orden, "orden", 36)
        for lado in ("start", "top", "bottom"):
            getattr(texto, f"set_margin_{lado}")(9)
        copiar = Gtk.Button(label="Copiar", valign=Gtk.Align.CENTER, margin_end=7)
        copiar.get_style_context().add_class("discreto")

        def al_copiar(boton):
            Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(orden, -1)
            boton.set_label("Copiado")
            GLib.timeout_add(1400, lambda: boton.set_label("Copiar") and False)
        copiar.connect("clicked", al_copiar)
        bloque.pack_start(texto, True, True, 0)
        bloque.pack_end(copiar, False, False, 0)
        return bloque

    def _fila(self, m: dict) -> Gtk.Widget:
        if m["rol"] == "aviso":
            aviso = self._etiqueta(m["texto"], "aviso", 52)
            aviso.set_halign(Gtk.Align.CENTER)
            aviso.set_justify(Gtk.Justification.CENTER)
            return aviso
        dentro = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                         margin_start=13, margin_end=13, margin_top=9, margin_bottom=8)
        for tipo, contenido in partir(m["texto"]) or [("texto", "")]:
            dentro.pack_start(self._orden(contenido) if tipo == "orden" else self._etiqueta(contenido, "texto"),
                              False, False, 0)
        meta = cuando_legible(m["cuando"]) + (", por voz" if m["via"] == "voz" else "")
        etiqueta_meta = Gtk.Label(label=meta, xalign=1 if m["rol"] == "usuario" else 0)
        etiqueta_meta.get_style_context().add_class("meta")
        dentro.pack_start(etiqueta_meta, False, False, 0)
        globo = Gtk.Box(halign=Gtk.Align.END if m["rol"] == "usuario" else Gtk.Align.START)
        for clase in ("globo", m["rol"]):
            globo.get_style_context().add_class(clase)
        globo.add(dentro)
        return globo

    # --- cargar por páginas -----------------------------------------------------
    def cargar_ultimos(self) -> None:
        pagina = self.historial.pagina()
        for m in pagina:
            self.mensajes.pack_start(self._fila(m), False, False, 0)
        if pagina:
            self.mas_viejo, self.mas_nuevo = pagina[0]["id"], pagina[-1]["id"]
        self.quedan_anteriores = len(pagina) == PAGINA
        self.anteriores.set_visible(self.quedan_anteriores)
        self._al_fondo()

    def cargar_anteriores(self) -> None:
        """Trae la página anterior y la pone arriba sin mover lo que se está leyendo."""
        if self.cargando or not self.quedan_anteriores:
            return
        self.cargando = True
        pagina = self.historial.pagina(antes_de=self.mas_viejo)
        alto_antes, posicion = self.barra.get_upper(), self.barra.get_value()
        for indice, m in enumerate(pagina):
            fila = self._fila(m)
            self.mensajes.pack_start(fila, False, False, 0)
            self.mensajes.reorder_child(fila, indice)
            fila.show_all()
        if pagina:
            self.mas_viejo = pagina[0]["id"]
        self.quedan_anteriores = len(pagina) == PAGINA
        self.anteriores.set_visible(self.quedan_anteriores)

        def recolocar(barra, conexion=[]):
            barra.disconnect(conexion[0])
            barra.set_value(posicion + barra.get_upper() - alto_antes)
            self.cargando = False
        conexion = [self.barra.connect("changed", lambda b: recolocar(b, conexion))]
        GLib.timeout_add(400, lambda: setattr(self, "cargando", False) and False)   # si no cambió el alto

    def cargar_nuevos(self) -> None:
        nuevos = self.historial.desde(self.mas_nuevo or 0)
        if not nuevos:
            return
        abajo = self.barra.get_value() + self.barra.get_page_size() >= self.barra.get_upper() - 60
        for m in nuevos:
            fila = self._fila(m)
            self.mensajes.pack_start(fila, False, False, 0)
            fila.show_all()
        self.mas_nuevo = nuevos[-1]["id"]
        if self.mas_viejo is None:
            self.mas_viejo = nuevos[0]["id"]
        if self.tarjeta:                     # el permiso pendiente se queda siempre al final
            self.mensajes.reorder_child(self.tarjeta, -1)
        if abajo:
            self._al_fondo()

    def _al_desplazar(self, barra) -> None:
        if barra.get_value() < 30 and barra.get_upper() > barra.get_page_size():
            self.cargar_anteriores()

    def _al_fondo(self) -> None:
        def bajar():
            self.barra.set_value(self.barra.get_upper() - self.barra.get_page_size())
            return False
        GLib.idle_add(bajar)
        GLib.timeout_add(120, bajar)

    def _revisar(self) -> bool:
        self.cargar_nuevos()
        return True

    # --- escribir y enviar ------------------------------------------------------
    def _tecla(self, _vista, evento) -> bool:
        intro = evento.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter)
        if intro and not evento.state & Gdk.ModifierType.SHIFT_MASK:     # Mayús+Intro = línea nueva
            self.enviar()
            return True
        return False

    def enviar(self) -> None:
        bufer = self.entrada.get_buffer()
        texto = bufer.get_text(bufer.get_start_iter(), bufer.get_end_iter(), False).strip()
        if not texto:
            return
        bufer.set_text("")
        if self.demo:
            self.historial.agregar("usuario", texto, "chat")
            self.historial.agregar("asistente", "Esto es la demostración: aquí respondería el asistente.\n$ uname -a", "chat")
            self.cargar_nuevos()
        else:
            self._decir({"tipo": "mensaje", "texto": texto})
        self._al_fondo()

    def poner_estado(self, valor: str) -> None:
        self.estado.set_text({"pensando": "Pensando…", "escuchando": "Te escucho…"}.get(
            valor, "Escríbeme aquí o pulsa tu atajo para hablar"))

    # --- permisos -----------------------------------------------------------------
    def pedir_permiso(self, texto: str) -> None:
        self.quitar_permiso()
        dentro = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                         margin_start=14, margin_end=14, margin_top=11, margin_bottom=12)
        titulo = Gtk.Label(label="Necesito tu permiso", xalign=0)
        titulo.get_style_context().add_class("titulo")
        dentro.pack_start(titulo, False, False, 0)
        primera, _, resto = texto.strip().partition("\n")
        dentro.pack_start(self._etiqueta(primera, "texto"), False, False, 0)
        if resto.strip():
            detalle = Gtk.Box()
            detalle.get_style_context().add_class("bloque")
            orden = self._etiqueta(textwrap.dedent(resto).strip()[:1500], "orden", 40)
            for lado in ("start", "end", "top", "bottom"):
                getattr(orden, f"set_margin_{lado}")(9)
            detalle.add(orden)
            dentro.pack_start(detalle, False, False, 0)
        botones = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        for etiqueta, valor, clase in (("Cancelar", False, "discreto"), ("Autorizar", True, "principal")):
            boton = Gtk.Button(label=etiqueta)
            boton.get_style_context().add_class(clase)
            boton.connect("clicked", lambda _b, v=valor: self._responder_permiso(v))
            botones.pack_start(boton, False, False, 0)
        dentro.pack_start(botones, False, False, 0)
        self.tarjeta = Gtk.Box()
        self.tarjeta.get_style_context().add_class("permiso")
        self.tarjeta.add(dentro)
        self.mensajes.pack_start(self.tarjeta, False, False, 0)
        self.tarjeta.show_all()
        self.present()
        self._al_fondo()

    def _responder_permiso(self, valor: bool) -> None:
        self.quitar_permiso()
        self._decir({"tipo": "permiso", "valor": valor})

    def quitar_permiso(self) -> None:
        if self.tarjeta:
            self.tarjeta.destroy()
            self.tarjeta = None

    # --- hablar con el asistente --------------------------------------------------
    @staticmethod
    def _decir(mensaje) -> None:
        try:
            print(mensaje if isinstance(mensaje, str) else json.dumps(mensaje, ensure_ascii=False), flush=True)
        except (BrokenPipeError, OSError):
            Gtk.main_quit()

    def _leer(self, fd, condicion) -> bool:
        datos = os.read(fd, 65536) if condicion & GLib.IO_IN else b""
        if not datos:
            Gtk.main_quit()
            return False
        *lineas, self.entrada_std = (self.entrada_std + datos).split(b"\n")
        for linea in lineas:
            try:
                m = json.loads(linea)
                evento = m.get("evento")
                if evento == "nuevos":
                    self.cargar_nuevos()
                elif evento == "estado":
                    self.poner_estado(m.get("valor", "libre"))
                elif evento == "permiso":
                    self.pedir_permiso(m.get("texto", ""))
                elif evento == "permiso_fin":
                    self.quitar_permiso()
                elif evento == "mostrar":
                    self.present()
            except Exception:
                print(f"chat: no pude aplicar {linea[:120]!r}", file=sys.stderr)
                traceback.print_exc()
        return True


def historial_de_muestra() -> Historial:
    h = Historial(Path(tempfile.mkdtemp(prefix="chat-demo-")) / "demo.db")
    for n in range(1, 36):
        h.agregar("usuario", f"Pregunta de ejemplo número {n}", "voz" if n % 3 == 0 else "chat")
        h.agregar("asistente", f"Respuesta de ejemplo número {n}.", "chat")
    h.agregar("usuario", "¿Cómo veo cuánto espacio libre me queda?", "chat")
    h.agregar("asistente", "Con este comando ves el espacio de cada disco en un formato fácil de leer:\n"
                           "$ df -h\nLa columna Disp es lo que te queda libre.", "chat")
    h.agregar("usuario", "abre mi carpeta de música", "voz")
    h.agregar("asistente", "Listo, ya abrí tu carpeta de música.", "voz")
    return h


def main() -> int:
    opciones = argparse.ArgumentParser(description="Ventana de chat del asistente")
    opciones.add_argument("--nombre", default="Apolo")
    opciones.add_argument("--db", help="archivo del historial (SQLite)")
    opciones.add_argument("--demo", action="store_true", help="abre con una conversación de muestra")
    args = opciones.parse_args()
    if not args.demo and not args.db:
        opciones.error("hace falta --db o --demo")
    GLib.set_prgname("apolo-chat")
    chat = Chat(args.nombre, historial_de_muestra() if args.demo else Historial(args.db), demo=args.demo)
    if args.demo:
        GLib.timeout_add(1500, lambda: chat.pedir_permiso(
            "Ejecutar en una terminal (necesita tu contraseña de administrador):\n\n    sudo pacman -S vlc") and False)
    try:
        Gtk.main()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
