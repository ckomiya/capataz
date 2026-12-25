"""Ajustes de Chris sobre las fichas, hechos desde la web de configuración. Las fichas del repositorio no se tocan.

El archivo (`~/.config/capataz/ajustes.json`, o el de CAPATAZ_AJUSTES) guarda:
  alias:  un nombre por combinación de máquina, rol y programa, para todos los proyectos;
  fichas: por cada ficha, el orden de sus agentes, el uso de cada uno (activo, a_pedido o apagado) y su modelo.
Solo cambia alias, orden, uso y modelo de agentes que la ficha ya declara: nunca direcciones, claves ni rutas.
Cada lote lleva una copia tomada al lanzarlo, así que un cambio vale desde el siguiente lote.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

USOS = ("activo", "a_pedido", "apagado")
ALIAS_VALIDO = re.compile(r"[\w \-]{1,20}")
MODELO_VALIDO = re.compile(r"[a-z0-9-]{1,30}/[A-Za-z0-9._:/-]{1,100}")


def gratuito(modelo: str) -> bool:
    """Los gratuitos se reconocen por el nombre; el modelo local de la Pi no cuesta."""
    return modelo.endswith(("-free", ":free")) or modelo.startswith("llamacpp/")


def proveedor(modelo: str) -> str:
    return modelo.split("/", 1)[0]


def ruta() -> Path:
    return Path(os.environ.get("CAPATAZ_AJUSTES") or "~/.config/capataz/ajustes.json").expanduser()


def leer(archivo: Path | None = None) -> dict:
    """Sin archivo no hay ajustes. Uno ilegible es un error: no se corre con otra configuración sin avisar."""
    try:
        datos = json.loads(Path(archivo or ruta()).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"alias": {}, "fichas": {}}
    if not isinstance(datos, dict) or not all(isinstance(datos.get(k, {}), dict) for k in ("alias", "fichas")):
        raise ValueError("el archivo de ajustes no tiene el formato esperado")
    return {"alias": datos.get("alias", {}), "fichas": datos.get("fichas", {})}


def guardar(datos: dict, archivo: Path | None = None) -> None:
    destino = Path(archivo or ruta())
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporal = destino.with_name(destino.name + ".tmp")
    temporal.write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temporal, destino)


def combinacion(agente: dict) -> str:
    """Máquina, rol y programa: los agentes que la comparten llevan el mismo alias."""
    roles = agente.get("roles")
    return "|".join((str(agente.get("maquina")), ",".join(map(str, roles)) if isinstance(roles, list) else "",
                     str(agente.get("herramienta"))))


def aplicar(datos: dict, nombre_ficha: str, ajustes: dict) -> dict:
    """La ficha con los ajustes encima. No modifica `datos`."""
    lista = datos.get("agente")
    if not isinstance(lista, list) or not all(isinstance(a, dict) for a in lista):
        return datos
    propios = ajustes["fichas"].get(nombre_ficha) or {}
    usos, orden = propios.get("uso") or {}, propios.get("orden") or []
    elegidos = propios.get("modelo") or {}
    modelos = [dict(m) for m in datos.get("modelo", []) if isinstance(m, dict)]
    proveedores: set = set()
    agentes = []
    for original in lista:
        a = dict(original)
        alias = ajustes["alias"].get(combinacion(a))
        if alias:
            a["alias"] = alias
        elegido = elegidos.get(a.get("nombre"))
        if elegido and elegido != a.get("modelo"):
            if not isinstance(elegido, str) or not MODELO_VALIDO.fullmatch(elegido):
                raise ValueError("modelo no válido en los ajustes")
            a["modelo"] = elegido
            proveedores.add(proveedor(elegido))
            entrada = next((m for m in modelos if m.get("id") == elegido), None)
            if entrada is None:   # elegido en la web: se declara para que la ficha siga siendo válida
                entrada = {"id": elegido, "grupo_cupo": f"elegido-{proveedor(elegido)}",
                           "gratuito": gratuito(elegido), "aprobado": True, "roles": []}
                modelos.append(entrada)
            entrada["aprobado"] = True
            entrada["roles"] = sorted({*(entrada.get("roles") or []), *(a.get("roles") or [])})
        uso = usos.get(a.get("nombre"))
        if uso == "apagado":
            a["estado"] = "retirado"
        elif uso in ("activo", "a_pedido"):
            a["estado"] = "activo"
            a.pop("a_pedido", None)
            if uso == "a_pedido":
                a["a_pedido"] = True
        agentes.append(a)
    if orden:  # los «a pedido» quedan al final: nunca son el primero de la fila
        puesto = {n: i for i, n in enumerate(orden)}
        agentes.sort(key=lambda a: (a.get("a_pedido") is True, puesto.get(a.get("nombre"), len(puesto))))
    res = {**datos, "agente": agentes}
    if proveedores:
        res["modelo"] = modelos
        proyecto = datos.get("proyecto")
        if isinstance(proyecto, dict):
            permitidos = list(proyecto.get("proveedores_permitidos") or [])
            res["proyecto"] = {**proyecto, "proveedores_permitidos": permitidos + sorted(proveedores - set(permitidos))}
    return res
