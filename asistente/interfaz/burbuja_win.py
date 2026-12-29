#!/usr/bin/env python3
"""Burbuja flotante de Apolo para Windows (CustomTkinter).

Habla exactamente el mismo protocolo JSON por stdin/stdout que burbuja.py (GTK),
así puente.py la maneja de forma idéntica sin tocar la versión de Linux.
"""
import argparse
import json
import math
import queue
import sys
import threading
import tkinter as tk

import customtkinter as ctk

# Paleta idéntica a burbuja.py (sol sobre cielo de noche)
TRANSPARENTE = "#010101"
SOL = "#FFC93C"
NOCHE_CLARA = "#352E6B"
NOCHE = "#1B1834"
BORDE = "#2E2954"
TEXTO = "#F4F1FF"
DICHO = "#A8A2D0"
AVISO = "#FF9C8A"

MARGEN = 18
LADO = 78
RADIO = 28
MAX_TEXTO = 420
CADUCA_MS = 90_000


class BurbujaWin(ctk.CTk):
    def __init__(self, nombre: str, demo: bool = False):
        ctk.set_appearance_mode("dark")
        super().__init__()
        self.inicial = (nombre.strip() or "A")[0].upper()
        self.estado = "oculto"
        self.fase = 0.0
        self.cola: queue.Queue = queue.Queue()
        self._id_espera = None
        self._id_caduca = None

        self.title(nombre)
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.configure(fg_color=TRANSPARENTE)
        try:
            self.wm_attributes("-transparentcolor", TRANSPARENTE)
        except tk.TclError:
            pass

        # Contenedor horizontal: [ globo de texto ][ círculo ]
        self.fila = tk.Frame(self, bg=TRANSPARENTE)
        self.fila.pack(fill="both", expand=True)

        self.globo = ctk.CTkFrame(
            self.fila,
            fg_color=NOCHE,
            border_color=BORDE,
            border_width=1,
            corner_radius=18,
            bg_color=TRANSPARENTE,
        )
        self.globo_interior = tk.Frame(self.globo, bg=NOCHE)
        self.globo_interior.pack(padx=16, pady=11, fill="both", expand=True)

        self.lbl_dicho = tk.Label(
            self.globo_interior, text="", fg=DICHO, bg=NOCHE,
            font=("Segoe UI", 9), justify="left", anchor="w", wraplength=320,
        )
        self.lbl_texto = tk.Label(
            self.globo_interior, text="", fg=TEXTO, bg=NOCHE,
            font=("Segoe UI", 11), justify="left", anchor="w", wraplength=320,
        )
        self.lbl_pista = tk.Label(
            self.globo_interior, text="", fg=SOL, bg=NOCHE,
            font=("Segoe UI", 9, "bold"), justify="left", anchor="w", wraplength=320,
        )

        for w in (self.globo, self.globo_interior, self.lbl_dicho, self.lbl_texto, self.lbl_pista):
            w.bind("<Button-1>", lambda _e: self._decir("chat"))

        self.canvas = tk.Canvas(
            self.fila, width=LADO, height=LADO,
            bg=TRANSPARENTE, highlightthickness=0, bd=0, cursor="hand2",
        )
        self.canvas.pack(side="right", anchor="s")
        self.canvas.bind("<Button-1>", lambda _e: self._decir("clic"))

        self._dibujar_circulo()
        self.withdraw()

        if demo:
            self._demo()
        else:
            threading.Thread(target=self._leer_stdin, daemon=True).start()
            self.after(30, self._procesar_cola)

        self.after(40, self._animar)
        self._decir("listo win")

    def _decir(self, linea: str) -> None:
        try:
            sys.stdout.write(linea + "\n")
            sys.stdout.flush()
        except OSError:
            pass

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
            self._aplicar(item)
        self.after(30, self._procesar_cola)

    def _cancelar_temporizadores(self) -> None:
        for attr in ("_id_espera", "_id_caduca"):
            tid = getattr(self, attr)
            if tid is not None:
                try:
                    self.after_cancel(tid)
                except tk.TclError:
                    pass
                setattr(self, attr, None)

    def _aplicar(self, datos: dict) -> None:
        self._cancelar_temporizadores()
        estado = datos.get("estado", "oculto")
        if estado == "oculto":
            espera = float(datos.get("espera", 0) or 0)
            if espera > 0:
                self._id_espera = self.after(int(espera * 1000), self._ocultar_ahora)
            else:
                self._ocultar_ahora()
            return

        self.estado = estado
        usuario = str(datos.get("usuario", "") or "").strip()
        texto = str(datos.get("texto", "") or "").strip()
        pista = str(datos.get("pista", "") or "").strip()

        if len(texto) > MAX_TEXTO:
            texto = texto[:MAX_TEXTO - 1].rstrip() + "…"

        if estado == "escuchando" and not texto:
            texto = "Escuchando…"
        elif estado == "pensando" and not texto:
            texto = "Pensando…"

        self.lbl_dicho.pack_forget()
        self.lbl_texto.pack_forget()
        self.lbl_pista.pack_forget()

        if usuario:
            self.lbl_dicho.configure(text=f"«{usuario}»")
            self.lbl_dicho.pack(anchor="w", pady=(0, 2))
        if texto:
            self.lbl_texto.configure(text=texto, fg=AVISO if estado == "aviso" else TEXTO)
            self.lbl_texto.pack(anchor="w")
        if pista:
            self.lbl_pista.configure(text=pista)
            self.lbl_pista.pack(anchor="w", pady=(4, 0))

        es_permiso = estado == "permiso"
        self.globo.configure(border_color=SOL if es_permiso else BORDE, border_width=2 if es_permiso else 1)

        if usuario or texto or pista:
            self.globo.pack(side="left", anchor="s", padx=(0, 8), pady=(0, (LADO - 2 * RADIO) // 2))
        else:
            self.globo.pack_forget()

        self._posicionar()
        self.deiconify()
        self.attributes("-topmost", True)
        self._id_caduca = self.after(CADUCA_MS, self._ocultar_ahora)

    def _ocultar_ahora(self) -> None:
        self._cancelar_temporizadores()
        self.estado = "oculto"
        self.withdraw()

    def _posicionar(self) -> None:
        self.update_idletasks()
        ancho = self.winfo_reqwidth()
        alto = self.winfo_reqheight()
        pant_w = self.winfo_screenwidth()
        pant_h = self.winfo_screenheight()
        x = max(MARGEN, pant_w - ancho - MARGEN)
        y = max(MARGEN, pant_h - alto - 56)
        self.geometry(f"{ancho}x{alto}+{x}+{y}")

    def _dibujar_circulo(self) -> None:
        c = self.canvas
        c.delete("all")
        cx = cy = LADO / 2
        # Anillo animado cuando escucha o piensa
        if self.estado in ("escuchando", "pensando", "permiso"):
            pulso = 4 + 4 * (0.5 + 0.5 * math.sin(self.fase))
            r_ext = RADIO + pulso
            c.create_oval(
                cx - r_ext, cy - r_ext, cx + r_ext, cy + r_ext,
                outline=SOL, width=2.5,
            )
        # Base del círculo (noche) + halo superior (noche clara)
        c.create_oval(
            cx - RADIO, cy - RADIO, cx + RADIO, cy + RADIO,
            fill=NOCHE, outline=NOCHE_CLARA, width=2,
        )
        c.create_oval(
            cx - RADIO + 4, cy - RADIO + 3, cx + RADIO - 4, cy + 4,
            fill=NOCHE_CLARA, outline="",
        )
        c.create_text(
            cx, cy + 1, text=self.inicial, fill=SOL,
            font=("Segoe UI", 22, "bold"),
        )

    def _animar(self) -> None:
        if self.estado in ("escuchando", "pensando", "permiso"):
            self.fase += 0.28 if self.estado == "escuchando" else 0.16
            self._dibujar_circulo()
        self.after(45, self._animar)

    def _demo(self) -> None:
        pasos = [
            (200, {"estado": "escuchando"}),
            (2200, {"estado": "pensando", "usuario": "abre mi carpeta de descargas"}),
            (4200, {"estado": "respuesta", "usuario": "abre mi carpeta de descargas",
                    "texto": "Listo, ya abrí tu carpeta de descargas.", "pista": "Clic para abrir el chat"}),
            (7200, {"estado": "permiso", "texto": "Ejecutar: winget install VideoLAN.VLC",
                    "pista": "Di «sí» o «no»"}),
            (10500, {"estado": "oculto", "espera": 0.5}),
        ]
        for ms, datos in pasos:
            self.after(ms, lambda d=datos: self._aplicar(d))
        self.after(11500, self.destroy)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--nombre", default="Apolo")
    p.add_argument("--demo", action="store_true")
    args = p.parse_args()
    app = BurbujaWin(args.nombre, demo=args.demo)
    app.mainloop()


if __name__ == "__main__":
    main()
