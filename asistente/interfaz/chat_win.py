#!/usr/bin/env python3
"""Ventana de chat de Apolo para Windows (CustomTkinter).

Mismo protocolo JSON por stdin/stdout y misma paleta visual que chat.py (GTK),
leyendo el historial directamente del archivo SQLite compartido.
"""
import argparse
import json
import queue
import sys
import tempfile
import threading
import time
import tkinter as tk
from pathlib import Path

import customtkinter as ctk

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from asistente.historial import PAGINA, Historial  # noqa: E402

FONDO = "#13112B"
CABECERA = "#1B1834"
BORDE = "#2B264F"
GLOBO_USR = "#3A3278"
GLOBO_AST = "#1F1B3D"
BLOQUE = "#0D0B1F"
ENTRADA = "#26224B"
SOL = "#FFC93C"
SOL_HOVER = "#FFD665"
TEXTO = "#F4F1FF"
SECUNDARIO = "#A8A2D0"
META = "#8E88BD"
ORDEN = "#FFE08A"
MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


def cuando_legible(marca: str) -> str:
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


class ChatWin(ctk.CTk):
    def __init__(self, nombre: str, historial: Historial, demo: bool = False):
        ctk.set_appearance_mode("dark")
        super().__init__()
        self.nombre, self.historial, self.demo = nombre, historial, demo
        self.inicial = (nombre.strip() or "A")[0].upper()
        self.mas_viejo = self.mas_nuevo = None
        self.quedan_anteriores = False
        self.tarjeta_permiso = None
        self.cola: queue.Queue = queue.Queue()

        self.title(nombre)
        self.geometry("450x650")
        self.minsize(380, 480)
        self.configure(fg_color=FONDO)

        # --- Cabecera ---
        cab = ctk.CTkFrame(self, fg_color=CABECERA, corner_radius=0, height=58)
        cab.pack(fill="x", side="top")
        cab.pack_propagate(False)

        logo = tk.Canvas(cab, width=38, height=38, bg=CABECERA, highlightthickness=0, bd=0)
        logo.pack(side="left", padx=(14, 10), pady=10)
        logo.create_oval(2, 2, 36, 36, fill="#352E6B", outline=SOL, width=1.5)
        logo.create_text(19, 19, text=self.inicial, fill=SOL, font=("Segoe UI", 14, "bold"))

        titulos = ctk.CTkFrame(cab, fg_color="transparent")
        titulos.pack(side="left", fill="y", pady=8)
        ctk.CTkLabel(titulos, text=nombre, text_color=TEXTO,
                     font=("Segoe UI", 15, "bold"), anchor="w").pack(anchor="w")
        self.lbl_estado = ctk.CTkLabel(titulos, text="En línea", text_color=SECUNDARIO,
                                       font=("Segoe UI", 11), anchor="w")
        self.lbl_estado.pack(anchor="w")

        ctk.CTkButton(
            cab, text="Hablar", width=72, height=30, corner_radius=10,
            fg_color="transparent", hover_color=ENTRADA, text_color=SECUNDARIO,
            border_width=1, border_color=BORDE, font=("Segoe UI", 12),
            command=lambda: self._decir({"tipo": "voz"}),
        ).pack(side="right", padx=14)

        ctk.CTkFrame(self, fg_color=BORDE, height=1, corner_radius=0).pack(fill="x")

        # --- Pie (caja de texto) ---
        pie = ctk.CTkFrame(self, fg_color=CABECERA, corner_radius=0)
        pie.pack(fill="x", side="bottom")
        ctk.CTkFrame(pie, fg_color=BORDE, height=1, corner_radius=0).pack(fill="x", side="top")

        fila_pie = ctk.CTkFrame(pie, fg_color="transparent")
        fila_pie.pack(fill="x", padx=12, pady=10)

        self.entrada = ctk.CTkTextbox(
            fila_pie, height=44, corner_radius=12, fg_color=ENTRADA,
            text_color=TEXTO, border_width=1, border_color=BORDE,
            font=("Segoe UI", 13), wrap="word",
        )
        self.entrada.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.entrada.bind("<Return>", self._al_enter)

        ctk.CTkButton(
            fila_pie, text="Enviar", width=76, height=40, corner_radius=10,
            fg_color=SOL, hover_color=SOL_HOVER, text_color=CABECERA,
            font=("Segoe UI", 13, "bold"), command=self._enviar,
        ).pack(side="right")

        # --- Lista de mensajes ---
        self.lista = ctk.CTkScrollableFrame(self, fg_color=FONDO, corner_radius=0)
        self.lista.pack(fill="both", expand=True, padx=4, pady=4)

        self.btn_anteriores = ctk.CTkButton(
            self.lista, text="Ver mensajes anteriores", height=28, corner_radius=10,
            fg_color="transparent", hover_color=ENTRADA, text_color=SECUNDARIO,
            border_width=1, border_color=BORDE, font=("Segoe UI", 11),
            command=self._cargar_anteriores,
        )

        self.contenedor_msgs = ctk.CTkFrame(self.lista, fg_color="transparent")
        self.contenedor_msgs.pack(fill="both", expand=True, padx=6, pady=4)

        self._cargar_inicial()

        if not demo:
            threading.Thread(target=self._leer_stdin, daemon=True).start()
            self.after(40, self._procesar_cola)
        else:
            self._mostrar_permiso("Ejecutar en terminal:\n\n    winget install VideoLAN.VLC")

        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.entrada.focus_set()
        self._decir_raw("listo")

    def _decir_raw(self, linea: str) -> None:
        try:
            sys.stdout.write(linea + "\n")
            sys.stdout.flush()
        except OSError:
            pass

    def _decir(self, obj: dict) -> None:
        self._decir_raw(json.dumps(obj, ensure_ascii=False))

    def _leer_stdin(self) -> None:
        for linea in sys.stdin:
            linea = linea.strip()
            if not linea:
                continue
            try:
                self.cola.put(json.loads(linea))
            except ValueError:
                pass
        self.cola.put(None)

    def _procesar_cola(self) -> None:
        while True:
            try:
                item = self.cola.get_nowait()
            except queue.Empty:
                break
            if item is None:
                self.destroy()
                return
            self._evento(item)
        self.after(40, self._procesar_cola)

    def _evento(self, m: dict) -> None:
        ev = m.get("evento")
        if ev == "nuevos":
            self._cargar_nuevos()
        elif ev == "estado":
            val = m.get("valor", "libre")
            etiquetas = {"pensando": "Pensando…", "escuchando": "Escuchando…", "libre": "En línea"}
            self.lbl_estado.configure(text=etiquetas.get(val, val))
        elif ev == "permiso":
            self._mostrar_permiso(str(m.get("texto", "")))
        elif ev == "permiso_fin":
            self._quitar_permiso()
        elif ev == "mostrar":
            self.deiconify()
            self.lift()
            self.focus_force()
            self.entrada.focus_set()

    def _al_enter(self, event) -> str | None:
        if event.state & 0x0001:  # Shift+Enter = nueva línea
            return None
        self._enviar()
        return "break"

    def _enviar(self) -> None:
        texto = self.entrada.get("1.0", "end").strip()
        if not texto:
            return
        self.entrada.delete("1.0", "end")
        if self.demo:
            self._agregar_globo({"rol": "usuario", "texto": texto,
                                 "cuando": time.strftime("%Y-%m-%d %H:%M:%S")})
            self._bajar()
            return
        self._decir({"tipo": "mensaje", "texto": texto})

    def _bajar(self) -> None:
        self.update_idletasks()
        try:
            self.lista._parent_canvas.yview_moveto(1.0)
        except Exception:
            pass

    def _copiar(self, texto: str, boton: ctk.CTkButton) -> None:
        self.clipboard_clear()
        self.clipboard_append(texto)
        boton.configure(text="Copiado")
        self.after(1200, lambda: boton.configure(text="Copiar") if boton.winfo_exists() else None)

    def _agregar_globo(self, msg: dict, arriba: bool = False) -> None:
        es_usr = msg.get("rol") == "usuario"
        fila = ctk.CTkFrame(self.contenedor_msgs, fg_color="transparent")
        if arriba and self.contenedor_msgs.winfo_children():
            primero = self.contenedor_msgs.winfo_children()[0]
            fila.pack(fill="x", pady=4, before=primero)
        else:
            fila.pack(fill="x", pady=4)

        globo = ctk.CTkFrame(
            fila,
            fg_color=GLOBO_USR if es_usr else GLOBO_AST,
            border_width=0 if es_usr else 1,
            border_color=BORDE,
            corner_radius=15,
        )
        globo.pack(side="right" if es_usr else "left", padx=(48, 2) if es_usr else (2, 48))

        contenido = ctk.CTkFrame(globo, fg_color="transparent")
        contenido.pack(padx=12, pady=8, fill="both")

        for tipo, trozo in partir(str(msg.get("texto", ""))):
            if tipo == "orden":
                caja = ctk.CTkFrame(contenido, fg_color=BLOQUE, corner_radius=9)
                caja.pack(fill="x", pady=3)
                ctk.CTkLabel(
                    caja, text=trozo, text_color=ORDEN, font=("Consolas", 12),
                    justify="left", anchor="w", wraplength=260,
                ).pack(side="left", padx=(10, 6), pady=6, fill="x", expand=True)
                btn = ctk.CTkButton(
                    caja, text="Copiar", width=54, height=24, corner_radius=8,
                    fg_color="transparent", hover_color=ENTRADA, text_color=SECUNDARIO,
                    border_width=1, border_color=BORDE, font=("Segoe UI", 10),
                )
                btn.configure(command=lambda t=trozo, b=btn: self._copiar(t, b))
                btn.pack(side="right", padx=(0, 6), pady=6)
            else:
                ctk.CTkLabel(
                    contenido, text=trozo, text_color=TEXTO, font=("Segoe UI", 13),
                    justify="left", anchor="w", wraplength=310,
                ).pack(anchor="w", pady=1)

        hora = cuando_legible(str(msg.get("cuando", "")))
        if hora:
            ctk.CTkLabel(
                contenido, text=hora, text_color=META, font=("Segoe UI", 10), anchor="e",
            ).pack(anchor="e", pady=(3, 0))

    def _cargar_inicial(self) -> None:
        msgs = self.historial.pagina(cuantos=PAGINA)
        if not msgs:
            return
        self.mas_viejo = msgs[0]["id"]
        self.mas_nuevo = msgs[-1]["id"]
        self.quedan_anteriores = len(msgs) == PAGINA
        if self.quedan_anteriores:
            self.btn_anteriores.pack(pady=(6, 4), before=self.contenedor_msgs)
        for m in msgs:
            self._agregar_globo(m)
        self.after(60, self._bajar)

    def _cargar_anteriores(self) -> None:
        if not self.mas_viejo:
            return
        msgs = self.historial.pagina(antes_de=self.mas_viejo, cuantos=PAGINA)
        if not msgs:
            self.btn_anteriores.pack_forget()
            return
        self.mas_viejo = msgs[0]["id"]
        if len(msgs) < PAGINA:
            self.btn_anteriores.pack_forget()
        for m in reversed(msgs):
            self._agregar_globo(m, arriba=True)

    def _cargar_nuevos(self) -> None:
        msgs = self.historial.desde(self.mas_nuevo or 0)
        if not msgs:
            return
        self.mas_nuevo = msgs[-1]["id"]
        if self.mas_viejo is None:
            self.mas_viejo = msgs[0]["id"]
        for m in msgs:
            self._agregar_globo(m)
        self._bajar()

    def _quitar_permiso(self) -> None:
        if self.tarjeta_permiso is not None:
            self.tarjeta_permiso.destroy()
            self.tarjeta_permiso = None

    def _responder_permiso(self, valor: bool) -> None:
        self._quitar_permiso()
        if not self.demo:
            self._decir({"tipo": "permiso", "valor": valor})

    def _mostrar_permiso(self, texto: str) -> None:
        self._quitar_permiso()
        tarjeta = ctk.CTkFrame(
            self.contenedor_msgs, fg_color=GLOBO_AST,
            border_width=2, border_color=SOL, corner_radius=14,
        )
        tarjeta.pack(fill="x", pady=8, padx=4)
        ctk.CTkLabel(
            tarjeta, text="¿Autorizas esta acción?", text_color=SOL,
            font=("Segoe UI", 12, "bold"), anchor="w",
        ).pack(anchor="w", padx=14, pady=(10, 4))
        ctk.CTkLabel(
            tarjeta, text=texto.strip(), text_color=TEXTO,
            font=("Segoe UI", 12), justify="left", anchor="w", wraplength=340,
        ).pack(anchor="w", padx=14, pady=(0, 10))
        botones = ctk.CTkFrame(tarjeta, fg_color="transparent")
        botones.pack(fill="x", padx=14, pady=(0, 12))
        ctk.CTkButton(
            botones, text="Autorizar", height=32, corner_radius=10,
            fg_color=SOL, hover_color=SOL_HOVER, text_color=CABECERA,
            font=("Segoe UI", 12, "bold"),
            command=lambda: self._responder_permiso(True),
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            botones, text="Cancelar", height=32, corner_radius=10,
            fg_color="transparent", hover_color=ENTRADA, text_color=SECUNDARIO,
            border_width=1, border_color=BORDE, font=("Segoe UI", 12),
            command=lambda: self._responder_permiso(False),
        ).pack(side="left")
        self.tarjeta_permiso = tarjeta
        self._bajar()


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--nombre", default="Apolo")
    p.add_argument("--db", default="")
    p.add_argument("--demo", action="store_true")
    args = p.parse_args()
    if args.demo or not args.db:
        tmp = Path(tempfile.gettempdir()) / "apolo-demo-chat.db"
        h = Historial(tmp)
        if not h.pagina(cuantos=1):
            h.agregar("usuario", "¿Cuánta memoria tengo libre?", "voz")
            h.agregar("asistente", "Tienes 8,4 GB libres de 16 GB.", "voz")
            h.agregar("usuario", "¿Cómo veo los procesos en PowerShell?", "chat")
            h.agregar("asistente", "Usa este comando:\n$ Get-Process | Sort-Object CPU -Descending | Select-Object -First 10", "chat")
    else:
        h = Historial(Path(args.db))
    app = ChatWin(args.nombre, h, demo=args.demo)
    app.mainloop()


if __name__ == "__main__":
    main()
