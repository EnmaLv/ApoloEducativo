"""Registro de herramientas.

Una herramienta es una función normal de Python decorada con @herramienta.
El decorador guarda la función y la descripción que se le envía al modelo.
Para añadir una capacidad nueva: escribir la función, decorarla y listo.

Toda herramienta recibe `ctx` (el contexto, con `ctx.confirmar(texto)` para
pedir permiso al humano) y devuelve un texto que leerá el modelo.
"""
from dataclasses import dataclass
from typing import Callable

REGISTRO: dict[str, "Herramienta"] = {}


@dataclass
class Herramienta:
    nombre: str
    descripcion: str
    parametros: dict
    funcion: Callable

    def esquema(self) -> dict:
        return {"type": "function", "function": {
            "name": self.nombre, "description": self.descripcion,
            "parameters": {"type": "object", "properties": self.parametros.get("props", {}),
                           "required": self.parametros.get("req", [])}}}


def herramienta(nombre: str, descripcion: str, props: dict | None = None, req: list | None = None):
    def decorar(f):
        REGISTRO[nombre] = Herramienta(nombre, descripcion, {"props": props or {}, "req": req or []}, f)
        return f
    return decorar


@dataclass
class Contexto:
    confirmar: Callable[[str], bool]


def cargar() -> None:
    """Importa los módulos para que sus herramientas se registren."""
    from . import archivos, pantalla, seguimiento, sistema  # noqa: F401
    from . import hyprland
    hyprland.registrar_si_aplica()


def esquemas() -> list[dict]:
    return [h.esquema() for h in REGISTRO.values()]
