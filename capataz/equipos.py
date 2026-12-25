"""Workers y equipo de revisores, sacados de las fichas y los ajustes de hoy (etapa 1 del diseño).

Un worker tiene nombre y una fila de miembros (principal y respaldos, de cualquier máquina). Los revisores son un solo
equipo para todo el capataz; cada proyecto dice qué workers lo atienden y qué revisores no pueden verlo.

Mientras no se guarde nada en la web, el modelo sale de las fichas y ajustes (`convertir`); una vez guardado, manda lo
guardado (`modelo_de`). Un lote se lanza con un worker (`para_lote`): se traduce a los mismos ajustes por lote que ya
usa el capataz.
"""
from __future__ import annotations

import copy
from pathlib import Path

from . import ajustes, equipo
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
    _unir(list(workers.values()), proyectos)
    for ficha, datos in proyectos.items():   # quien hoy no ve un proyecto, tampoco lo verá con el equipo común
        datos["excluidos"] = [r["id"] for clave, r in revisores.items() if clave not in suyos[ficha]]
    usados = {i for p in proyectos.values() for i in p["workers"]}
    return {"workers": [w for w in workers.values() if w["id"] in usados], "revisores": list(revisores.values()), "proyectos": proyectos}


def _unir(workers: list[dict], proyectos: dict) -> None:
    """Un worker que es otro con menos respaldos (mismo principal) no es otro worker: se usa el completo."""
    for chico in workers:
        for grande in workers:
            if (len(grande["miembros"]) > len(chico["miembros"]) and grande["miembros"][0] == chico["miembros"][0]
                    and all(m in grande["miembros"] for m in chico["miembros"])):
                for p in proyectos.values():
                    cambiada = [grande["id"] if i == chico["id"] else i for i in p["workers"]]
                    p["workers"] = list(dict.fromkeys(cambiada))
                break


def principal_de(todas: dict[str, dict], ficha: str) -> str:
    """La ficha con que se conoce el proyecto de `ficha` (la de su repositorio)."""
    remoto = todas[ficha]["proyecto"].get("remoto")
    return next((n for n in _proyectos(todas) if todas[n]["proyecto"].get("remoto") == remoto), ficha)


def modelo_de(fichas: dict[str, dict], actuales: dict) -> dict:
    """El modelo que vale: el guardado desde la web o, si no hay, el que sale de las fichas."""
    guardado = actuales.get("equipos")
    if not guardado:
        return convertir(fichas, actuales)
    workers, revisores = guardado.get("workers") or [], guardado.get("revisores") or []
    ids_w, ids_r = [w["id"] for w in workers], {r["id"] for r in revisores}
    proyectos = {}
    for ficha in _proyectos(fichas):
        suyo = (guardado.get("proyectos") or {}).get(ficha) or {"workers": ids_w}   # ficha nueva: todos
        proyectos[ficha] = {"nombre": str(fichas[ficha]["proyecto"].get("nombre")),
                            "workers": [i for i in suyo.get("workers") or [] if i in ids_w],
                            "excluidos": [i for i in suyo.get("excluidos") or [] if i in ids_r]}
    return {"workers": workers, "revisores": revisores, "proyectos": proyectos}


def workers_de(fichas: dict[str, dict], actuales: dict, ficha: str) -> list[dict]:
    """Los workers que atienden el proyecto de `ficha`: [{nombre, maquina (la del principal), miembros}]."""
    modelo = modelo_de(fichas, actuales)
    propios = modelo["proyectos"].get(principal_de(fichas, ficha), {}).get("workers", [])
    por_id = {w["id"]: w for w in modelo["workers"]}
    return [{"nombre": por_id[i]["nombre"], "maquina": por_id[i]["miembros"][0]["maquina"],
             "miembros": por_id[i]["miembros"]} for i in propios]


def por_defecto(fichas: dict[str, dict], actuales: dict, ficha: str, maquina: str) -> str:
    """Con equipos guardados, el worker de un lote lanzado sin elegirlo: el primero del proyecto en esa máquina."""
    if not actuales.get("equipos"):
        return ""
    return next((w["nombre"] for w in workers_de(fichas, actuales, ficha) if w["maquina"] == maquina), "")


def _llega(datos: dict, rol: str, miembro: dict) -> bool:
    return any(rol in a.get("roles", []) and (a.get("maquina"), a.get("herramienta"))
               == (miembro["maquina"], miembro["programa"]) for a in datos["agente"])


def _asignar(datos: dict, rol: str, pedidos: list[dict], propios: dict, usados: set[str]) -> list[str]:
    """Para cada miembro, el agente de la ficha que lo hace (o una copia de uno de su máquina con su modelo)."""
    agentes = [a for a in datos["agente"] if rol in a.get("roles", []) and a.get("herramienta") in PROGRAMAS]
    nombres = []
    for n, m in enumerate(pedidos, 1):
        suyos = [a for a in agentes if (a.get("maquina"), a.get("herramienta")) == (m["maquina"], m["programa"])]
        if not suyos:
            raise ValueError(f"la ficha no tiene cómo llegar a {m['maquina']} con {m['programa']}")
        libres = [a for a in suyos if a["nombre"] not in usados]
        agente = next((a for a in libres if a.get("modelo") == m["modelo"]), None) or (libres[0] if libres else None)
        if agente is None:
            nombre = f"{m['maquina']}-{rol}-lote{n}"
            propios.setdefault("nuevos", []).append({"nombre": nombre, "base": suyos[0]["nombre"], "rol": rol})
        else:
            nombre = agente["nombre"]
        usados.add(nombre)
        if m["modelo"]:
            propios.setdefault("modelo", {})[nombre] = m["modelo"]
        nombres.append(nombre)
    return nombres


def para_lote(fichas: dict[str, dict], actuales: dict, ficha: str, worker: str) -> tuple[str, str, dict]:
    """(ficha, máquina, ajustes) con que se lanza un lote del proyecto de `ficha` usando ese worker."""
    elegido = next((w for w in workers_de(fichas, actuales, ficha) if w["nombre"] == worker), None)
    if elegido is None:
        raise ValueError(f"el proyecto no tiene un worker que se llame «{worker}»")
    principal = principal_de(fichas, ficha)
    modelo = modelo_de(fichas, actuales)
    excluidos = set(modelo["proyectos"][principal]["excluidos"])
    equipo = [r for r in modelo["revisores"] if r["id"] not in excluidos]
    remoto = fichas[principal]["proyecto"].get("remoto")
    # la ficha del proyecto; si no tiene cómo llegar a alguno, una variante del mismo repositorio que sí
    candidatas = [principal, *sorted(n for n, d in fichas.items()
                                     if n != principal and d["proyecto"].get("remoto") == remoto)]
    pedidos = [("worker", m) for m in elegido["miembros"]] + [("revisor", r) for r in equipo]
    faltan = {n: [f"{m['maquina']} con {m['programa']}" for rol, m in pedidos if not _llega(fichas[n], rol, m)]
              for n in candidatas}
    usada = next((n for n in candidatas if not faltan[n]), None)
    if usada is None:
        raise ValueError(f"{fichas[principal]['proyecto'].get('nombre')} no tiene cómo llegar a {faltan[principal][0]}")
    datos = fichas[usada]   # sin ajustes: el worker y los revisores dicen todo lo que se usa
    lote = copy.deepcopy(actuales)
    propios = lote["fichas"][usada] = {}
    usados: set[str] = set()
    obreros = _asignar(datos, "worker", elegido["miembros"], propios, usados)
    jueces = _asignar(datos, "revisor", equipo, propios, usados)
    todos = [a["nombre"] for a in datos["agente"]] + [n["nombre"] for n in propios.get("nuevos") or []]
    uso = {n: "apagado" for n in todos}
    uso.update({n: "a_pedido" if m["modo"] == "a_pedido" else "activo" for n, m in zip(obreros, elegido["miembros"])})
    uso.update({n: "activo" for n in jueces})
    propios.update(uso=uso, orden=obreros + jueces,
                   nombres={**{n: worker for n in obreros}, **{n: r["nombre"] for n, r in zip(jueces, equipo)}})
    return usada, str(elegido["maquina"]), lote


def para_monitor(modelo: dict) -> dict:
    """El modelo con nombres en vez de identificadores (lo que el monitor muestra: equipos.json)."""
    workers = {w["id"]: w["nombre"] for w in modelo["workers"]}
    revisores = {r["id"]: r["nombre"] for r in modelo["revisores"]}
    miembro = ("maquina", "programa", "modelo", "modo")
    return {"workers": [{"nombre": w["nombre"], "miembros": [{k: m.get(k) for k in miembro} for m in w["miembros"]]}
                        for w in modelo["workers"]],
            "revisores": [{k: r.get(k) for k in ("nombre", "maquina", "programa", "modelo")}
                          for r in modelo["revisores"]],
            "proyectos": [{"proyecto": p["nombre"], "workers": [workers[i] for i in p["workers"]],
                           "excluidos": [revisores[i] for i in p["excluidos"]]}
                          for p in modelo["proyectos"].values()]}


def publicar(fichas: dict[str, dict], actuales: dict, destino: Path) -> Path:
    """Escribe <destino>/equipos.json: workers, revisores y qué atiende cada proyecto."""
    return equipo.escribir(para_monitor(modelo_de(fichas, actuales)), Path(destino) / "equipos.json")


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
