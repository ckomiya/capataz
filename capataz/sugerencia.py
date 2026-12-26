"""Qué conviene de worker y de revisor, con reglas fijas y sin IA. Solo sugiere: no cambia la configuración.

Entran los modelos gratuitos ofrecidos hoy que aprobaron su examen. «Bolsa» es la cuota que comparten varios
modelos: la de su proveedor, salvo que `bolsas.toml` diga que un modelo tiene la suya.
"""
from __future__ import annotations

import datetime
import re
import tomllib
from pathlib import Path

from . import ajustes
from .lote import mismo_modelo

MAX_REVISORES = 3
SIN_CUOTA = "llamacpp"   # corre en la Pi: no se agota


def _texto(valor) -> str:
    return valor if isinstance(valor, str) else ""


def leer_bolsas(carpeta: Path) -> dict:
    """{revisado, bolsas: {proveedor: datos}, modelos: {id: datos}}. Sin archivo o roto: vacío, con su aviso."""
    res = {"revisado": None, "bolsas": {}, "modelos": {}, "aviso": ""}
    try:
        datos = tomllib.loads((Path(carpeta) / "bolsas.toml").read_text(encoding="utf-8"))
        res["bolsas"] = {b["proveedor"]: b for b in datos.get("bolsa", []) if _texto(b.get("proveedor"))}
        res["modelos"] = {m["id"]: m for m in datos.get("modelo", []) if _texto(m.get("id"))}
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        res["aviso"] = "No se pudo leer bolsas.toml: las cuotas y la privacidad salen «sin datos»."
        return res
    if isinstance(datos.get("revisado"), datetime.date):
        res["revisado"] = datos["revisado"]
    return res


def bolsa_de(modelo: str, bolsas: dict) -> str:
    propia = bolsas["modelos"].get(modelo, {}).get("bolsa")
    return propia if isinstance(propia, str) and propia else ajustes.proveedor(modelo)


def _texto_de(hechos: dict, modelo: str, tipo: str) -> str:
    r = (hechos.get(modelo) or {}).get(tipo)
    return str(r.get("texto") or "") if isinstance(r, dict) else ""


def segundos_worker(hechos: dict, modelo: str) -> int | None:
    """Cuánto tardó en aprobar el examen de worker; None si no lo aprobó."""
    nota = re.fullmatch(r"aprobó \((\d+) s\)", _texto_de(hechos, modelo, "worker"))
    return int(nota.group(1)) if nota else None


def aprobo_revisor(hechos: dict, modelo: str) -> bool:
    """Todos los casos bien y ninguno sin juicio."""
    nota = re.fullmatch(r"(\d+) de (\d+)", _texto_de(hechos, modelo, "revisor"))
    return bool(nota) and nota.group(1) == nota.group(2) != "0"


def sugerir(modelos: list[str], hechos: dict, bolsas: dict) -> dict:
    """{worker, respaldo, revisores}: el worker más rápido, un respaldo de otra bolsa y hasta tres revisores.

    Los revisores son modelos distintos entre sí y del worker, aunque vengan de otro proveedor; el modelo del respaldo
    va al final.
    """
    workers = sorted((s, m) for m in modelos if (s := segundos_worker(hechos, m)) is not None)
    worker = workers[0][1] if workers else None
    respaldo = next((m for _, m in workers[1:] if bolsa_de(m, bolsas) != bolsa_de(worker, bolsas)), None)
    orden = sorted((m for m in modelos if not mismo_modelo(m, worker) and aprobo_revisor(hechos, m)),
                   key=lambda m: (mismo_modelo(m, respaldo), worker is not None and bolsa_de(m, bolsas) == bolsa_de(worker, bolsas), m))
    revisores: list[str] = []
    for m in orden:
        if not any(mismo_modelo(m, r) for r in revisores):
            revisores.append(m)
    return {"worker": worker, "respaldo": respaldo, "revisores": revisores[:MAX_REVISORES]}


def por_bolsa(modelos: list[str], hechos: dict, bolsas: dict) -> dict[str, dict]:
    """{bolsa: {worker: el que aprobó más rápido, revisores: todos los que acertaron todo (empatan)}}."""
    grupos: dict[str, list[str]] = {}
    for m in sorted(modelos):
        grupos.setdefault(bolsa_de(m, bolsas), []).append(m)
    res = {}
    for bolsa, suyos in grupos.items():
        workers = sorted((s, m) for m in suyos if (s := segundos_worker(hechos, m)) is not None)
        res[bolsa] = {"worker": workers[0][1] if workers else None,
                      "revisores": [m for m in suyos if aprobo_revisor(hechos, m)]}
    return res


def misma_bolsa(worker: str | None, revisores: list[str], bolsas: dict) -> str:
    """La bolsa que comparten el worker y todos los revisores que pueden juzgarlo; '' si no es así."""
    otros = [r for r in revisores if not mismo_modelo(r, worker)]   # nadie revisa lo que programó con su mismo modelo
    if not worker or not otros:
        return ""
    bolsa = bolsa_de(worker, bolsas)
    if bolsa == SIN_CUOTA or any(bolsa_de(r, bolsas) != bolsa for r in otros):
        return ""
    return bolsa
