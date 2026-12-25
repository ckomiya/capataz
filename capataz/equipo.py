"""El equipo configurado en una ficha, para quien mira (el monitor). El capataz no lee este archivo."""
from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .comun import Resultado
from .ficha import leer_toml, validar_ficha


def equipo(ficha: Path, ajustes: dict | None = None) -> dict:
    """Agentes por rol, en su orden de preferencia. Campos sueltos a propósito: ni direcciones ni claves."""
    res = validar_ficha(ficha, ajustes)
    if res.errores:
        raise ValueError(res.errores[0])
    datos = leer_toml(ficha, Resultado(), ajustes)
    sistemas = {m.get("nombre"): m.get("sistema") for m in datos.get("maquina", [])}
    en_uso = {a.get("maquina") for a in datos.get("agente", []) if a.get("estado") == "activo"}
    roles = {}
    for rol in ("worker", "revisor"):
        roles[rol] = [{"nombre": a.get("nombre"), "alias": a.get("alias"), "herramienta": a.get("herramienta"),
                       "version": a.get("version_opencode"), "modelo": a.get("modelo"), "maquina": a.get("maquina"),
                       "sistema": sistemas.get(a.get("maquina")), "estado": a.get("estado"),
                       **({"a_pedido": True} if a.get("a_pedido") else {})}
                      for a in datos.get("agente", []) if rol in a.get("roles", [])
                      # no son parte del equipo: un «a pedido» apagado (el de pago sin dar de alta) ni los de
                      # una máquina que tiene todos sus agentes apagados
                      and not (a.get("estado") != "activo" and (a.get("a_pedido") or a.get("maquina") not in en_uso))]
    return {"proyecto": datos["proyecto"]["nombre"],
            "actualizado": datetime.now(timezone.utc).isoformat(timespec="seconds"), "roles": roles}


def guardar(ficha: Path, destino: Path, ajustes: dict | None = None) -> Path:
    """Escribe <destino>/equipo-<proyecto>.json de una vez, legible por el grupo (el del monitor)."""
    datos = equipo(ficha, ajustes)
    return escribir(datos, Path(destino) / f"equipo-{re.sub(r'[^A-Za-z0-9._-]', '-', datos['proyecto'])}.json")


def escribir(datos: dict, ruta: Path) -> Path:
    fd, tmp = tempfile.mkstemp(prefix=".equipo-", dir=ruta.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False, indent=1)
        os.chmod(tmp, 0o640)
        os.replace(tmp, ruta)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return ruta
