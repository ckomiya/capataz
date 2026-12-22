"""Comprobación mínima antes de cada lote (decisión 4 del diseño): ¿responde cada agente y hay modelos aprobados?

Solo lee: pregunta a cada `opencode serve` de la ficha por sus modelos y su versión. No manda tareas ni gasta cupo.
"""
from __future__ import annotations

import os
from pathlib import Path

from .comun import Resultado
from .ficha import HERRAMIENTAS
from .opencode_api import ErrorApi


def comprobar_agentes(datos_ficha: dict, crear_cliente, nombres: list[str] | None = None) -> Resultado:
    """`crear_cliente(nombre)` devuelve un cliente con `listar_modelos()` y `version()` (o lanza ErrorApi)."""
    res = Resultado()
    agentes = [a for a in datos_ficha.get("agente", []) if a.get("estado") == "activo"
               and a.get("herramienta") in HERRAMIENTAS and (not nombres or a["nombre"] in nombres)]
    if not agentes:
        res.error("agentes", "no hay agentes opencode activos en la ficha" + (f" con los nombres {nombres}" if nombres else ""))
        return res
    aprobados = [m for m in datos_ficha.get("modelo", []) if m.get("aprobado") is True]
    propios = {a["modelo"] for a in datos_ficha.get("agente", []) if a.get("modelo")}
    for a in agentes:
        nombre = a["nombre"]
        try:
            cliente = crear_cliente(nombre)
            disponibles = set(cliente.listar_modelos())
            version = cliente.version()
        except ErrorApi as e:
            res.error(nombre, f"no responde o no deja entrar: {e}")
            continue
        esperada = a.get("version_opencode")
        if version and esperada and version != esperada:
            res.aviso(nombre, f"OpenCode dice versión {version} y la ficha {esperada}: actualiza la ficha o el agente")
        elif not version:
            res.aviso(nombre, "OpenCode no dijo su versión (no se pudo comparar con la ficha)")
        for rol in a.get("roles", []):
            # Un agente con modelo propio solo necesita ese; los demás no ven los modelos propios de otros.
            del_rol = [m for m in aprobados if rol in m.get("roles", [])
                       and (m["id"] == a["modelo"] if a.get("modelo") else m["id"] not in propios)]
            utiles = [m["id"] for m in del_rol if m["id"] in disponibles]
            for m in del_rol:
                if m["id"] not in disponibles:
                    res.aviso(nombre, f"el modelo aprobado {m['id']} no está disponible ahora")
            if not utiles:
                res.error(nombre, f"ningún modelo aprobado para el rol {rol} está disponible ahora")
        carpeta = a.get("carpeta_trabajo")
        if carpeta and "worker" in a.get("roles", []) and not a.get("api_archivos"):
            ruta = Path(os.path.expanduser(carpeta))
            if not ruta.is_dir() or not os.access(ruta, os.W_OK | os.X_OK):
                res.error(nombre, f"la carpeta de trabajo {carpeta} no existe o este usuario no puede escribir en ella")
    return res
