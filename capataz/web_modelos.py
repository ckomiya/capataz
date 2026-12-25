"""Sección «Modelos»: los gratuitos que hoy ofrecen los servidores, agrupados por la cuota que comparten.

Solo lectura. La lista sale del catálogo que deja el servicio capataz-lanzador; las cuotas y la privacidad, de
`bolsas.toml` (junto a las fichas). Lo que no está anotado se muestra como «sin datos».
"""
from __future__ import annotations

import datetime
import tomllib
from html import escape
from pathlib import Path

from . import ajustes, equipos
from .web_config import ORIGENES, _aviso, _documento, _lotes_de, _menu, _modelo_corto

SIN_DATOS = "sin datos"
SEGURIDAD = {"confirmado": "Confirmado", "documentado": "Según su documentación", "dudoso": "Dudoso"}
DIAS_VIEJO = 30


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


def ofrecidos(todas: dict, catalogo: dict) -> set[str] | None:
    """Todo lo que ofrecen hoy los servidores; None si el servicio no ha dejado datos recientes."""
    datos = [d for d in (_lotes_de(catalogo, n) for n in todas) if d]
    if not datos:
        return None
    return {m for d in datos for lista in (d.get("modelos") or {}).values() for m in lista
            if ajustes.MODELO_VALIDO.fullmatch(str(m))}


def es_gratuito(modelo: str, bolsas: dict) -> bool:
    return (ajustes.gratuito(modelo) or bolsas["modelos"].get(modelo, {}).get("gratuito") is True
            or bolsas["bolsas"].get(ajustes.proveedor(modelo), {}).get("gratis") is True)


def en_uso(todas: dict, actuales: dict) -> dict[str, list[str]]:
    """{modelo: ["worker NOMBRE", "revisor NOMBRE"]}."""
    modelo = equipos.modelo_de(todas, actuales)
    res: dict[str, list[str]] = {}
    for w in modelo["workers"]:
        for m in dict.fromkeys(x.get("modelo") for x in w["miembros"]):
            if m:
                res.setdefault(m, []).append(f"worker {w['nombre']}")
    for r in modelo["revisores"]:
        if r.get("modelo"):
            res.setdefault(r["modelo"], []).append(f"revisor {r['nombre']}")
    return res


def _revisado(fecha, hoy: datetime.date) -> str:
    if fecha is None:
        return f"Cuotas revisadas: {SIN_DATOS}."
    dias = (hoy - fecha).days
    cuando = "hoy" if dias <= 0 else "ayer" if dias == 1 else f"hace {dias} días"
    viejo = " Pueden estar desactualizadas: usa /capataz-modelos." if dias > DIAS_VIEJO else ""
    return f"Cuotas revisadas el {fecha.isoformat()} ({cuando}).{viejo}"


def _bolsa(proveedor: str, datos: dict, modelos: list[str], bolsas: dict, usos: dict) -> str:
    nombre = _texto(datos.get("nombre")) or ORIGENES.get(proveedor, proveedor)
    seguridad = SEGURIDAD.get(_texto(datos.get("seguridad")), SIN_DATOS)
    fuente = _texto(datos.get("fuente"))
    enlace = (f" <a href='{escape(fuente)}' rel=noreferrer>Fuente</a>" if fuente.startswith("https://") else "")
    res = [f"<div class=entrada><div class=cabeza><b>Bolsa {escape(nombre)}</b><span class=marca>{seguridad}</span></div>",
           f"<div class=suave>{escape(_texto(datos.get('cuota')) or 'Cuota: ' + SIN_DATOS)}{enlace}</div>"]
    for m in modelos:
        privacidad = (_texto(bolsas["modelos"].get(m, {}).get("privacidad")) or _texto(datos.get("privacidad")))
        uso = f"<div class=suave>En uso: {escape(', '.join(usos[m]))}</div>" if m in usos else ""
        res.append(f"<div class=miembro><div class=datos><b>{escape(_modelo_corto(m))}</b>"
                   f"<div class=suave>Privacidad: {escape(privacidad or SIN_DATOS)}</div>{uso}</div></div>")
    return "".join(res) + "</div>"


def pagina(carpeta: Path, todas: dict, actuales: dict, catalogo: dict, tema: str = "auto",
           hoy: datetime.date | None = None) -> bytes:
    bolsas = leer_bolsas(carpeta)
    partes = [_menu(todas, "", "/modelos"), _aviso(bolsas["aviso"]),
              f"<p class=suave>{escape(_revisado(bolsas['revisado'], hoy or datetime.date.today()))}</p>"]
    lista = ofrecidos(todas, catalogo)
    if lista is None:
        partes.append(_aviso("Todavía no hay datos de los servidores. Recarga en un minuto."))
    else:
        grupos: dict[str, list[str]] = {}
        for m in sorted(x for x in lista if es_gratuito(x, bolsas)):
            grupos.setdefault(ajustes.proveedor(m), []).append(m)
        usos = en_uso(todas, actuales)
        partes += [_bolsa(p, bolsas["bolsas"].get(p, {}), ms, bolsas, usos) for p, ms in grupos.items()]
        if not grupos:
            partes.append("<p>Los servidores no ofrecen hoy ningún modelo gratuito.</p>")
        partes.append("<p class=suave>Si la cuota de una bolsa se agota, caen todos sus modelos a la vez. "
                      "Conviene que el worker y algún revisor estén en bolsas distintas.</p>")
    return _documento("".join(partes), tema, "/modelos")
