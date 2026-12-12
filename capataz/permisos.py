"""Permisos del worker para OpenCode (modo A de V5, que dio 5 de 5 en la Pi): variable OPENCODE_PERMISSION.

Editar solo dentro de su carpeta, bash solo con los patrones de reglas.toml, todo lo demás negado.
Nunca "ask": una pregunta sin respuesta cuelga la tarea (V3b). Los patrones con ; & | > ` $ etc. ya
los rechaza `validar` (reglas.toml); aquí se comprueba otra vez por si llegan de otro sitio.
"""
from __future__ import annotations

import json

from .ficha import PROHIBIDO_EN_PATRON


def construir_permiso(comandos_permitidos: list[str]) -> dict:
    for patron in comandos_permitidos:
        if not patron.strip() or patron.strip() == "*" or PROHIBIDO_EN_PATRON.search(patron):
            raise ValueError("patrón de comando no permitido")
    bash = {"*": "deny"}  # primero se niega todo; después se abre lo permitido (como en V5)
    bash.update({p: "allow" for p in comandos_permitidos})
    return {"edit": "allow", "bash": bash, "webfetch": "deny", "external_directory": "deny"}


def como_variable(comandos_permitidos: list[str]) -> str:
    """Valor para OPENCODE_PERMISSION, en una sola línea."""
    return json.dumps(construir_permiso(comandos_permitidos), separators=(",", ":"), ensure_ascii=False)


def permiso_revisor() -> dict:
    """El revisor solo lee lo que se le manda en el pedido: no edita, no ejecuta, no sale de su carpeta."""
    return {"edit": "deny", "bash": "deny", "webfetch": "deny", "external_directory": "deny"}


def revisor_como_variable() -> str:
    return json.dumps(permiso_revisor(), separators=(",", ":"))
