"""Las pantallas «Proyectos», «Workers» y «Revisores» de la web de configuración, y lo que cambian sus formularios.

Todo queda en la parte «equipos» de los ajustes. Se trabaja sobre `equipos.modelo_de`, así que la primera vez se parte
de lo que había en las fichas.
"""
from __future__ import annotations

import copy
from html import escape
import time
from pathlib import Path

from . import ajustes, equipos
from .ficha import validar_ficha
from .lote import mismo_modelo
from .web_config import (CATALOGO_VIEJO_S, SUBIR, _aviso, _documento, _etiqueta, _lotes_de, _menu, _modelo_corto, _salir,
                         fichas, nombre_maquina, opciones_de_modelo)

MODOS = {"solo": "Entra solo", "a_pedido": "Solo si lo pides"}
PROGRAMAS = {"opencode": "OpenCode", "kilo": "Kilo", "claude": "Claude Code"}
# Lo que contestó el puente de la máquina: (texto, clase de la marca)
CLAUDE = {"disponible": ("Disponible", "principal"), "apagado": ("Puente apagado", "caido"),
          "sin_claude": ("No hay Claude Code en esa máquina", "caido")}
MAX_WORKERS = MAX_REVISORES = 8
MAX_MIEMBROS = 8


# --- lo que se puede elegir ------------------------------------------------------------------------------
def opciones(todas: dict[str, dict], catalogo: dict, rol: str) -> dict[str, tuple[dict, str, str]]:
    """{«máquina|programa|modelo»: (miembro, texto, marca)} de lo que alguna ficha sabe lanzar en ese rol."""
    res: dict = {}
    for nombre, datos in todas.items():
        for a in datos["agente"]:
            if rol not in a.get("roles", []) or a.get("herramienta") not in equipos.PROGRAMAS:
                continue
            maquina, programa = str(a.get("maquina")), str(a["herramienta"])
            vivos = {} if programa == "claude" else opciones_de_modelo(datos, {**a, "roles": [rol]}, catalogo, nombre)
            # el de la ficha se ofrece aunque su servidor no responda ahora (si la ficha lo trae encendido)
            propio = ({a["modelo"]: ""} if a.get("modelo")
                      and (programa == "claude" or a.get("estado") == "activo") else {})
            for modelo, marca in {**propio, **vivos}.items():
                miembro = {"maquina": maquina, "programa": programa, "modelo": modelo}
                texto = (f"{nombre_maquina(maquina)} · {PROGRAMAS[programa]} — "
                         f"{_etiqueta(datos, modelo, marca, programa)}")
                if programa == "claude":
                    texto += f" · {_claude(catalogo, miembro)[0]}"
                res.setdefault(f"{maquina}|{programa}|{modelo}", (miembro, texto, marca))
    return dict(sorted(res.items(), key=lambda par: (par[1][0]["maquina"] != "pi", par[1][0]["maquina"], par[1][1])))


def no_disponible(todas: dict[str, dict], catalogo: dict, miembro: dict) -> bool:
    """El servidor de esa máquina respondió y ya no ofrece el modelo. Sin datos no se afirma nada."""
    vistos: set = set()
    for nombre, datos in todas.items():
        listas = (_lotes_de(catalogo, nombre) or {}).get("modelos") or {}
        for a in datos["agente"]:
            if (a.get("maquina"), a.get("herramienta")) == (miembro["maquina"], miembro["programa"]):
                vistos.update(listas.get(a["nombre"]) or [])
    return bool(vistos) and miembro["modelo"] not in vistos


# --- cambios ---------------------------------------------------------------------------------------------
def _nombre_nuevo(valor: str) -> str:
    valor = valor.strip()
    if not ajustes.ALIAS_VALIDO.fullmatch(valor):
        raise ValueError(f"nombre no válido: «{valor}» (hasta 20 letras, números, espacios o guiones)")
    return valor


def _libre(lista: list[dict], letra: str) -> str:
    n = 1
    while any(x["id"] == f"{letra}{n}" for x in lista):
        n += 1
    return f"{letra}{n}"


def _elegir(todas: dict, catalogo: dict, rol: str, clave: str, confirmo: bool) -> dict:
    elegida = opciones(todas, catalogo, rol).get(clave)
    if elegida is None:
        raise ValueError("elige una máquina, programa y modelo de la lista")
    miembro, _texto, marca = elegida
    if marca and not confirmo:
        raise ValueError(f"{miembro['modelo']} es {marca}: marca la casilla de confirmación y pulsa otra vez")
    return dict(miembro)


def _indice(valor: str, lista: list) -> int:
    if not valor.isdigit() or int(valor) >= len(lista):
        raise ValueError("eso ya no está: recarga la página")
    return int(valor)


def _por_id(lista: list[dict], ident: str) -> dict:
    encontrado = next((x for x in lista if x["id"] == ident), None)
    if encontrado is None:
        raise ValueError("eso ya no está: recarga la página")
    return encontrado


def _guardado(actuales: dict, todas: dict) -> tuple[dict, dict]:
    """(ajustes nuevos, su parte «equipos» para modificar)."""
    modelo = copy.deepcopy(equipos.modelo_de(todas, actuales))
    for proyecto in modelo["proyectos"].values():
        proyecto.pop("nombre", None)
    return {**actuales, "equipos": modelo}, modelo


def cambiar_workers(actuales: dict, todas: dict, formulario: dict, catalogo: dict) -> dict:
    nuevos, modelo = _guardado(actuales, todas)
    workers, confirmo = modelo["workers"], "confirmo" in formulario
    for w in workers:
        if f"nombre:{w['id']}" in formulario:
            w["nombre"] = _nombre_nuevo(formulario[f"nombre:{w['id']}"])
    for accion in ("subir", "quitar", "modo"):
        if accion in formulario:
            ident, _, i = formulario[accion].partition(":")
            miembros = _por_id(workers, ident)["miembros"]
            i = _indice(i, miembros)
            if accion == "subir" and i:
                miembros[i - 1], miembros[i] = miembros[i], miembros[i - 1]
                miembros[0]["modo"] = "solo"
            elif accion == "quitar":
                if len(miembros) == 1:
                    raise ValueError("un worker necesita al menos un principal: quita el worker entero")
                miembros.pop(i)
            elif accion == "modo":
                miembros[i]["modo"] = "solo" if miembros[i]["modo"] == "a_pedido" else "a_pedido"
    if "agregar" in formulario:
        ident = formulario["agregar"]
        miembros = _por_id(workers, ident)["miembros"]
        miembro = _elegir(todas, catalogo, "worker", formulario.get(f"miembro:{ident}", ""), confirmo)
        modo = "a_pedido" if miembro["programa"] == "claude" else formulario.get(f"modo_nuevo:{ident}", "solo")
        if modo not in MODOS:
            raise ValueError("modo no válido")
        if len(miembros) >= MAX_MIEMBROS:
            raise ValueError(f"un worker tiene como mucho {MAX_MIEMBROS}")
        if any(all(m[k] == miembro[k] for k in miembro) for m in miembros):
            raise ValueError("ese ya está en el worker")
        miembros.append({**miembro, "modo": modo})
    if "quitar_worker" in formulario:
        sale = _por_id(workers, formulario["quitar_worker"])
        workers.remove(sale)
        for p in modelo["proyectos"].values():
            p["workers"] = [i for i in p["workers"] if i != sale["id"]]
    if "crear" in formulario:
        if len(workers) >= MAX_WORKERS:
            raise ValueError(f"ya hay {MAX_WORKERS} workers")
        miembro = _elegir(todas, catalogo, "worker", formulario.get("nuevo_miembro", ""), confirmo)
        workers.append({"id": _libre(workers, "w"), "nombre": _nombre_nuevo(formulario.get("nuevo_nombre", "")),
                        "miembros": [{**miembro, "modo": "solo"}]})
    return nuevos


def cambiar_revisores(actuales: dict, todas: dict, formulario: dict, catalogo: dict) -> dict:
    nuevos, modelo = _guardado(actuales, todas)
    revisores = modelo["revisores"]
    for r in revisores:
        if f"nombre:{r['id']}" in formulario:
            r["nombre"] = _nombre_nuevo(formulario[f"nombre:{r['id']}"])
    if "subir" in formulario:
        i = revisores.index(_por_id(revisores, formulario["subir"]))
        if i:
            revisores[i - 1], revisores[i] = revisores[i], revisores[i - 1]
    if "quitar_revisor" in formulario:
        sale = _por_id(revisores, formulario["quitar_revisor"])
        revisores.remove(sale)
        for p in modelo["proyectos"].values():
            p["excluidos"] = [i for i in p["excluidos"] if i != sale["id"]]
    if "crear" in formulario:
        if len(revisores) >= MAX_REVISORES:
            raise ValueError(f"ya hay {MAX_REVISORES} revisores")
        miembro = _elegir(todas, catalogo, "revisor", formulario.get("nuevo_miembro", ""), "confirmo" in formulario)
        revisores.append({"id": _libre(revisores, "r"),
                          "nombre": _nombre_nuevo(formulario.get("nuevo_nombre", "")), **miembro})
    return nuevos


def cambiar_proyecto(actuales: dict, todas: dict, formulario: dict) -> dict:
    nuevos, modelo = _guardado(actuales, todas)
    proyecto = modelo["proyectos"].get(formulario.get("ficha", ""))
    if proyecto is None:
        raise ValueError("ese proyecto no existe")
    proyecto["excluidos"] = [r["id"] for r in modelo["revisores"] if f"excluir:{r['id']}" in formulario]
    if "quitar_worker" in formulario:
        proyecto["workers"].remove(_por_id([{"id": i} for i in proyecto["workers"]], formulario["quitar_worker"])["id"])
    if "sumar" in formulario:
        ident = _por_id(modelo["workers"], formulario.get("nuevo_worker", ""))["id"]
        if ident not in proyecto["workers"]:
            proyecto["workers"].append(ident)
    return nuevos


def comprobar(carpeta: Path, nuevos: dict) -> str:
    """'' si con estos equipos todos los proyectos se pueden lanzar; si no, el primer problema."""
    todas = fichas(carpeta)
    modelo = equipos.modelo_de(todas, nuevos)
    for lista, que in ((modelo["workers"], "workers"), (modelo["revisores"], "revisores")):
        nombres = [x["nombre"].lower() for x in lista]
        if len(set(nombres)) != len(nombres):
            return f"hay dos {que} con el mismo nombre"
    for w in modelo["workers"]:
        primero = w["miembros"][0]
        if primero["modo"] != "solo" or primero["programa"] == "claude":
            return f"{w['nombre']}: el principal no puede ser «solo si lo pides» ni Claude Code"
        if any(m["programa"] == "claude" and m["modo"] != "a_pedido" for m in w["miembros"]):
            return f"{w['nombre']}: Claude Code va siempre «solo si lo pides»"
    sin = {"alias": {}, "fichas": {}}
    for ficha, p in modelo["proyectos"].items():
        if not p["workers"]:
            return f"{p['nombre']}: quedaría sin workers"
        if not [r for r in modelo["revisores"] if r["id"] not in p["excluidos"]]:
            return f"{p['nombre']}: quedaría sin revisores"
        for w in equipos.workers_de(todas, nuevos, ficha):
            try:
                usada, _maquina, lote = equipos.para_lote(todas, nuevos, ficha, w["nombre"])
            except ValueError as e:
                return f"{w['nombre']}: {e}"
            antes = validar_ficha(Path(carpeta) / usada, sin).errores
            permitidos = [r for r in modelo["revisores"] if r["id"] not in p["excluidos"]]
            miembros = next(x for x in modelo["workers"] if x["nombre"] == w["nombre"])["miembros"]
            solo = next((m["modelo"] for m in miembros
                         if all(mismo_modelo(m["modelo"], r["modelo"]) for r in permitidos)), None)
            if solo:
                return (f"{p['nombre']}: ningún revisor con otro modelo puede revisar lo que programe {w['nombre']} "
                        f"con {solo}")
            errores = [e for e in validar_ficha(Path(carpeta) / usada, lote).errores if e not in antes]
            if errores:
                return f"{p['nombre']} con {w['nombre']}: {errores[0]}"
    return ""


# --- páginas ---------------------------------------------------------------------------------------------
def _formulario(ruta: str, token: str) -> str:
    return (f"<form method=post action={ruta}><input type=hidden name=token value='{token}'>"
            "<button hidden>Guardar</button>")   # Enter solo guarda: nunca quita nada


def _desplegable(campo: str, lista: dict, enviado: dict, texto: str) -> str:
    return (f"<select class=modelo name='{campo}' aria-label='{escape(texto)}'>" + "".join(
        f"<option value='{escape(c)}'{' selected' if enviado.get(campo) == c else ''}>{escape(t)}</option>"
        for c, (_m, t, _marca) in lista.items()) + "</select>")


def _confirmo(enviado: dict) -> str:
    return (f"<p><label><input type=checkbox name=confirmo value=1{' checked' if 'confirmo' in enviado else ''}> "
            "Confirmo usar un modelo de pago o sin probar (algunos gratuitos guardan lo que reciben)</label></p>")


def _texto_miembro(todas: dict, miembro: dict) -> tuple[str, str]:
    datos = next(iter(todas.values()), {})
    for d in todas.values():
        if any(m.get("id") == miembro["modelo"] for m in d.get("modelo", [])):
            datos = d
            break
    programa = miembro["programa"]
    modelo = _etiqueta(datos, str(miembro["modelo"]), programa=programa) if miembro["modelo"] else "sin datos"
    return f"{nombre_maquina(miembro['maquina'])} · {PROGRAMAS.get(programa, programa)}", modelo


def _claude(catalogo: dict, miembro: dict) -> tuple[str, str]:
    """(texto, clase) de Claude Code en esa máquina; sin datos recientes no se afirma que esté."""
    reciente = time.time() - float(catalogo.get("hora") or 0) <= CATALOGO_VIEJO_S
    estado = (catalogo.get("claude") or {}).get(miembro["maquina"]) if reciente else None
    return CLAUDE.get(estado, ("Disponibilidad: sin datos", "pedido"))


def _caido(todas: dict, catalogo: dict, miembro: dict) -> str:
    if miembro["programa"] == "claude":
        texto, clase = _claude(catalogo, miembro)
        return f"<span class='marca {clase}'>{texto}</span>"
    return "<span class='marca caido'>No disponible</span>" if no_disponible(todas, catalogo, miembro) else ""


def pagina_workers(todas: dict, actuales: dict, token: str, catalogo: dict, aviso: str = "", tema: str = "auto",
                   enviado: dict | None = None) -> bytes:
    enviado = enviado or {}
    modelo = equipos.modelo_de(todas, actuales)
    lista = opciones(todas, catalogo, "worker")
    partes = [_aviso(aviso), _menu(todas, "", "/workers"),
              "<p class=suave>Cada worker tiene nombre, un principal y sus respaldos. Atiende un lote a la vez.</p>",
              _formulario("/workers", token)]
    for w in modelo["workers"]:
        ident = escape(w["id"])
        partes.append(f"<div class=lote><div class=cabeza><label>Nombre <input type=text name='nombre:{ident}' "
                      f"value='{escape(enviado.get(f'nombre:{w['id']}', w['nombre']))}' maxlength=20></label>"
                      f"<button name=quitar_worker value='{ident}'>Quitar worker</button></div>")
        for i, m in enumerate(w["miembros"]):
            donde, cual = _texto_miembro(todas, m)
            if i == 0:
                marca = "<span class='marca principal'>Principal</span>"
            elif m["modo"] == "a_pedido":
                marca = "<span class='marca pedido'>Solo si lo pides</span>"
            else:
                marca = "<span class='marca principal'>Respaldo · entra solo</span>"
            botones = ""
            if i:
                botones += f"<button name=subir value='{ident}:{i}' title='Subir' aria-label='Subir'>{SUBIR}</button>"
                if m["programa"] != "claude":
                    botones += (f"<button name=modo value='{ident}:{i}'>"
                                f"{'Que entre solo' if m['modo'] == 'a_pedido' else 'Solo si lo pido'}</button>")
            if len(w["miembros"]) > 1:
                botones += f"<button name=quitar value='{ident}:{i}'>Quitar</button>"
            partes.append(f"<div class=miembro><div class=datos><b>{escape(donde)}</b>{marca}"
                          f"{_caido(todas, catalogo, m)}<br><span class=suave>{escape(cual)}</span></div>"
                          f"<div class=botones>{botones}</div></div>")
        abierto = " open" if enviado.get("agregar") == w["id"] else ""
        modos = "".join(f"<option value={k}{' selected' if enviado.get(f'modo_nuevo:{w['id']}') == k else ''}>{t}</option>"
                        for k, t in MODOS.items())
        partes.append(f"<details{abierto}><summary>Añadir respaldo</summary><p>"
                      + _desplegable(f"miembro:{ident}", lista, enviado, "Máquina, programa y modelo")
                      + f" <select name='modo_nuevo:{ident}' aria-label=Cuándo>{modos}</select> "
                        f"<button name=agregar value='{ident}'>Añadir</button></p></details></div>")
    abierto = " open" if "crear" in enviado else ""
    partes.append(f"<details class=entrada{abierto}><summary>Crear worker</summary><p><input type=text "
                  f"name=nuevo_nombre maxlength=20 placeholder=Nombre aria-label='Nombre del worker nuevo' "
                  f"value='{escape(enviado.get('nuevo_nombre', ''))}'></p><p>Principal: "
                  + _desplegable("nuevo_miembro", lista, enviado, "Principal del worker nuevo")
                  + " <button name=crear value=1>Crear</button></p></details>")
    partes.append(_confirmo(enviado))
    if enviado:
        partes.append(_aviso(aviso))
    partes.append("<p class=suave>Claude Code va siempre «solo si lo pides». Un worker nuevo se suma a un proyecto en "
                  "«Proyectos».</p><p class=acciones><button class=primario>Guardar</button></p></form>" + _salir(token))
    return _documento("".join(partes), tema, "/workers")


def pagina_revisores(todas: dict, actuales: dict, token: str, catalogo: dict, aviso: str = "", tema: str = "auto",
                     enviado: dict | None = None) -> bytes:
    enviado = enviado or {}
    revisores = equipos.modelo_de(todas, actuales)["revisores"]
    partes = [_aviso(aviso), _menu(todas, "", "/revisores"),
              "<p class=suave>Un solo equipo para todos los proyectos. Cada uno atiende un lote a la vez: se llama al primero libre de la lista.</p>",
              _formulario("/revisores", token), "<div class=lote>"]
    for i, r in enumerate(revisores):
        ident = escape(r["id"])
        donde, cual = _texto_miembro(todas, r)
        botones = (f"<button name=subir value='{ident}' title='Subir' aria-label='Subir'>{SUBIR}</button>" if i else "")
        botones += f"<button name=quitar_revisor value='{ident}'>Quitar</button>"
        partes.append(f"<div class=miembro><div class=datos><input type=text name='nombre:{ident}' "
                      f"value='{escape(enviado.get(f'nombre:{r['id']}', r['nombre']))}' maxlength=20 "
                      f"aria-label='Nombre del revisor {i + 1}'>{_caido(todas, catalogo, r)}<br>"
                      f"<span class=suave>{escape(donde)}<br>{escape(cual)}</span></div>"
                      f"<div class=botones>{botones}</div></div>")
    abierto = " open" if "crear" in enviado else ""
    partes.append(f"</div><details class=entrada{abierto}><summary>Añadir revisor</summary><p><input type=text "
                  f"name=nuevo_nombre maxlength=20 placeholder=Nombre aria-label='Nombre del revisor nuevo' "
                  f"value='{escape(enviado.get('nuevo_nombre', ''))}'></p><p>"
                  + _desplegable("nuevo_miembro", opciones(todas, catalogo, "revisor"), enviado,
                                 "Máquina, programa y modelo")
                  + " <button name=crear value=1>Añadir</button></p></details>")
    partes.append(_confirmo(enviado))
    if enviado:
        partes.append(_aviso(aviso))
    partes.append("<p class=acciones><button class=primario>Guardar</button></p></form>" + _salir(token))
    return _documento("".join(partes), tema, "/revisores")


def pagina_proyecto(todas: dict, actuales: dict, nombre: str, token: str, aviso: str = "",
                    tema: str = "auto") -> bytes:
    modelo = equipos.modelo_de(todas, actuales)
    if nombre not in modelo["proyectos"]:
        nombre = next(iter(modelo["proyectos"]), "")
    if not nombre:
        return _documento(_aviso(aviso) + "<p>No hay fichas.</p>", tema)
    proyecto = modelo["proyectos"][nombre]
    workers = {w["id"]: w for w in modelo["workers"]}
    propios = {n: todas[n] for n in modelo["proyectos"]}
    partes = [_aviso(aviso), _menu(propios, nombre, "/"), _formulario("/guardar", token),
              f"<input type=hidden name=ficha value='{escape(nombre)}'>",
              "<h2>Workers del proyecto</h2><div class=lote>"]
    for i in proyecto["workers"]:
        w = workers[i]
        respaldos = len(w["miembros"]) - 1
        detalle = "sin respaldo" if not respaldos else f"{respaldos} respaldo{'s' if respaldos > 1 else ''}"
        partes.append(f"<div class=miembro><div class=datos><b>{escape(w['nombre'])}</b><br><span class=suave>"
                      f"{escape(nombre_maquina(w['miembros'][0]['maquina']))} · {detalle}</span></div>"
                      f"<div class=botones><button name=quitar_worker value='{escape(i)}'>Quitar</button></div></div>")
    partes.append("</div>")
    fuera = [w for i, w in workers.items() if i not in proyecto["workers"]]
    if fuera:
        partes.append("<p><select name=nuevo_worker aria-label='Worker para añadir'>" + "".join(
            f"<option value='{escape(w['id'])}'>{escape(w['nombre'])}</option>" for w in fuera)
            + "</select> <button name=sumar value=1>Añadir worker</button></p>")
    partes.append("<h2>Revisores que no pueden ver este proyecto</h2><div class=lote>")
    for r in modelo["revisores"]:
        marcado = " checked" if r["id"] in proyecto["excluidos"] else ""
        partes.append(f"<p><label><input type=checkbox name='excluir:{escape(r['id'])}' value=1{marcado}> "
                      f"{escape(r['nombre'])} · {escape(_modelo_corto(str(r['modelo'])))}</label></p>")
    partes.append("<span class=suave>Para proyectos delicados, por ejemplo de un cliente.</span></div>"
                  "<p class=acciones><button class=primario>Guardar</button></p>"
                  "<p class=suave>Los cambios valen desde el siguiente lote que lances.</p></form>" + _salir(token))
    return _documento("".join(partes), tema, f"/?ficha={nombre}")
