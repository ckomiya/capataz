"""Workers y equipo de revisores, sacados de las fichas y los ajustes de hoy (etapa 1 del diseño).

Un worker tiene nombre y una fila de miembros (principal y respaldos, de cualquier máquina). Los revisores son un solo
equipo para todo el capataz; cada proyecto dice qué workers lo atienden y qué revisores no pueden verlo.

Aquí solo se convierte lo que hay: todavía no se guarda nada ni cambia cómo se lanza un lote.
"""
from __future__ import annotations

from . import ajustes
from .lanzador import fichas_por_maquina

PROGRAMAS = ("opencode", "kilo", "claude")


def _activos(datos: dict, rol: str) -> list[dict]:
    return [a for a in datos["agente"]
            if a.get("estado") == "activo" and a.get("herramienta") in PROGRAMAS and rol in a.get("roles", [])]


def _miembro(a: dict) -> dict:
    return {"maquina": a.get("maquina"), "programa": a.get("herramienta"), "modelo": a.get("modelo"),
            "modo": "a_pedido" if a.get("a_pedido") else "solo"}


def _clave(a: dict) -> tuple:
    return a.get("maquina"), a.get("herramienta"), a.get("modelo")


def _nombre(agente: dict, usados: set[str]) -> str:
    """El alias de hoy; si ya lo tiene otro, con un número detrás."""
    base = str(agente.get("alias") or agente.get("nombre"))
    nombre, n = base, 1
    while nombre in usados:
        n += 1
        nombre = f"{base} {n}"
    usados.add(nombre)
    return nombre


def _proyectos(todas: dict[str, dict]) -> list[str]:
    """Una ficha por repositorio: la principal es la de nombre más corto (`ficha.toml` antes que sus variantes)."""
    principales: dict[str, str] = {}
    for nombre, datos in sorted(todas.items(), key=lambda par: (len(par[0]), par[0])):
        principales.setdefault(str(datos["proyecto"].get("remoto") or nombre), nombre)
    return sorted(principales.values(), key=lambda n: (len(n), n))


def convertir(fichas: dict[str, dict], actuales: dict) -> dict:
    """{workers, revisores, proyectos}. Cada worker repite la fila con la que hoy se lanza un lote en su máquina."""
    todas = {n: ajustes.aplicar(d, n, actuales) for n, d in fichas.items()}
    workers: dict[tuple, dict] = {}
    revisores: dict[tuple, dict] = {}
    proyectos: dict[str, dict] = {}
    suyos: dict[str, set[tuple]] = {}   # revisores que hoy ven cada proyecto
    nombres_w: set[str] = set()
    nombres_r: set[str] = set()
    for principal in _proyectos(todas):
        proyecto = str(todas[principal]["proyecto"].get("nombre"))
        propios, vistos = [], set()
        for maquina, ficha in fichas_por_maquina(todas, principal).items():
            # el mismo orden que scripts/pi/lanzar.sh: primero los de su máquina, detrás los demás
            fila = sorted(_activos(todas[ficha], "worker"), key=lambda a: a.get("maquina") != maquina)
            miembros = [_miembro(a) for a in fila]
            clave = tuple(tuple(m.values()) for m in miembros)
            if clave not in workers:
                workers[clave] = {"id": f"w{len(workers) + 1}", "nombre": _nombre(fila[0], nombres_w),
                                  "miembros": miembros}
            if workers[clave]["id"] not in propios:
                propios.append(workers[clave]["id"])
            for a in _activos(todas[ficha], "revisor"):
                if a.get("a_pedido"):
                    continue
                vistos.add(_clave(a))
                if _clave(a) not in revisores:
                    revisores[_clave(a)] = {"id": f"r{len(revisores) + 1}", "nombre": _nombre(a, nombres_r),
                                            "maquina": a.get("maquina"), "programa": a.get("herramienta"),
                                            "modelo": a.get("modelo")}
        proyectos[principal] = {"nombre": proyecto, "workers": propios}
        suyos[principal] = vistos
    for ficha, datos in proyectos.items():   # quien hoy no ve un proyecto, tampoco lo verá con el equipo común
        datos["excluidos"] = [r["id"] for clave, r in revisores.items() if clave not in suyos[ficha]]
    return {"workers": list(workers.values()), "revisores": list(revisores.values()), "proyectos": proyectos}


def texto(modelo: dict, nombre_maquina=str) -> str:
    """Para leerlo en la terminal."""
    def donde(x):
        return f"{nombre_maquina(x['maquina'])} · {x['programa']} · {x['modelo'] or 'sin modelo propio'}"
    workers = {w["id"]: w["nombre"] for w in modelo["workers"]}
    revisores = {r["id"]: r["nombre"] for r in modelo["revisores"]}
    res = ["WORKERS"]
    for w in modelo["workers"]:
        res.append(f"  {w['nombre']}")
        for i, m in enumerate(w["miembros"], 1):
            res.append(f"    {i}. {donde(m)}" + ("  (solo si lo pides)" if m["modo"] == "a_pedido" else ""))
    res.append("REVISORES (un equipo para todos)")
    res += [f"  {r['nombre']}: {donde(r)}" for r in modelo["revisores"]]
    res.append("PROYECTOS")
    for p in modelo["proyectos"].values():
        res.append(f"  {p['nombre']}: " + ", ".join(workers[i] for i in p["workers"]))
        if p["excluidos"]:
            res.append("    no lo ven: " + ", ".join(revisores[i] for i in p["excluidos"]))
    return "\n".join(res)
