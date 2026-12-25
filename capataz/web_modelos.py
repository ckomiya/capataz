"""Sección «Modelos»: los gratuitos que hoy ofrecen los servidores, agrupados por la cuota que comparten.

La lista sale del catálogo que deja el servicio capataz-lanzador; las cuotas y la privacidad, de
`bolsas.toml` (junto a las fichas). Lo que no está anotado se muestra como «sin datos». «Examinar» deja la solicitud
que cumple el servicio capataz-examen (ver examen.py).
"""
from __future__ import annotations

import datetime
import json
import time
import tomllib
from html import escape
from pathlib import Path

from . import ajustes, consumo, equipos, examen, sugerencia
from .web_config import ORIGENES, _aviso, _documento, _lotes_de, _menu, _modelo_corto, _salir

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


def _notas(modelo: str, posibles: dict, hechos: dict) -> str:
    partes = []
    for tipo in examen.TIPOS:
        r = (hechos.get(modelo) or {}).get(tipo)
        if isinstance(r, dict):
            texto = f"{r.get('texto', SIN_DATOS)} · {r.get('fecha', SIN_DATOS)}"
        else:
            texto = "sin examen" if tipo in posibles.get(modelo, {}) else "no se puede examinar aquí"
        partes.append(f"<div class=suave>{tipo.capitalize()}: {escape(texto)}</div>")
    return "".join(partes)


def _datos_bolsa(clave: str, modelos: list[str], bolsas: dict) -> tuple[str, dict]:
    """(título, datos) de una bolsa: la de un proveedor, o la propia de un modelo anotada en su entrada."""
    proveedor = ajustes.proveedor(modelos[0])
    datos = bolsas["bolsas"].get(proveedor, {})
    nombre = _texto(datos.get("nombre")) or ORIGENES.get(proveedor, proveedor)
    if clave == proveedor:
        return nombre, datos
    propios = bolsas["modelos"].get(modelos[0], {})
    return (f"{nombre}, cupo aparte: {', '.join(_modelo_corto(m) for m in modelos)}",
            {"privacidad": datos.get("privacidad"), **{k: propios.get(k) for k in ("cuota", "seguridad", "fuente")}})


def _nombre_bolsa(clave: str, bolsas: dict) -> str:
    datos = bolsas["bolsas"].get(clave, {})
    return _texto(datos.get("nombre")) or ORIGENES.get(clave, clave)


def _sugerencia(modelos: list[str], hechos: dict, bolsas: dict) -> str:
    s = sugerencia.sugerir(modelos, hechos, bolsas)
    corto = lambda m: escape(_modelo_corto(m))

    def privacidad(m: str) -> str:
        texto = (_texto(bolsas["modelos"].get(m, {}).get("privacidad"))
                 or _texto(bolsas["bolsas"].get(ajustes.proveedor(m), {}).get("privacidad")))
        return f"<div class=suave>Privacidad de {corto(m)}: {escape(texto or SIN_DATOS)}</div>"

    res = ["<div class=entrada><div class=cabeza><b>Sugerencia: lo mejor de cada bolsa</b></div>"]
    for clave, mejor in sugerencia.por_bolsa(modelos, hechos, bolsas).items():
        suyos = [m for m in modelos if sugerencia.bolsa_de(m, bolsas) == clave]
        titulo, _ = _datos_bolsa(clave, suyos, bolsas)
        w, jueces = mejor["worker"], mejor["revisores"]
        lineas = [f"<b>{escape(titulo)}</b>",
                  f"<div>Worker: {corto(w)} (aprobó en {sugerencia.segundos_worker(hechos, w)} s)</div>" if w
                  else "<div class=suave>Worker: ninguno ha aprobado todavía.</div>",
                  "<div>Revisor: " + ", ".join(f"{corto(m)} ({escape(hechos[m]['revisor']['texto'])})" for m in jueces)
                  + "</div>" if jueces else "<div class=suave>Revisor: ninguno con todos los casos bien todavía.</div>"]
        lineas += [privacidad(m) for m in dict.fromkeys(([w] if w else []) + jueces)]
        res.append(f"<div class=miembro><div class=datos>{''.join(lineas)}</div></div>")
    if s["worker"]:
        uso = [f"worker <b>{corto(s['worker'])}</b>"]
        if s["respaldo"]:
            uso.append(f"respaldo <b>{corto(s['respaldo'])}</b>")
        if s["revisores"]:
            uso.append("revisores <b>" + ", ".join(corto(m) for m in s["revisores"]) + "</b>")
        res.append(f"<p>Para usar: {'; '.join(uso)}.</p>")
        if not s["respaldo"]:
            res.append("<p class=suave>Sin respaldo: ningún otro aprobado en otra bolsa.</p>")
    comun = sugerencia.misma_bolsa(s["worker"], s["revisores"], bolsas)
    if comun:
        res.append(_aviso(f"El worker y los revisores sugeridos gastan la misma bolsa ({_nombre_bolsa(comun, bolsas)}). "
                          "Examina un modelo de otra."))
    res.append("<p class=suave>Sale de los exámenes, que son cortos: dicen quién sirve, no quién programa mejor. "
               "No cambia nada: se elige en «Workers» y «Revisores».</p></div>")
    return "".join(res)


def avisos_en_uso(todas: dict, actuales: dict, bolsas: dict) -> list[str]:
    """Un aviso por worker configurado que comparte bolsa con todos los revisores."""
    modelo = equipos.modelo_de(todas, actuales)
    revisores = [r["modelo"] for r in modelo["revisores"] if r.get("modelo")]
    res = []
    for w in modelo["workers"]:
        comun = sugerencia.misma_bolsa(w["miembros"][0].get("modelo"), revisores, bolsas)
        if comun:
            res.append(f"El worker {w['nombre']} y todos los revisores gastan la misma bolsa "
                       f"({_nombre_bolsa(comun, bolsas)}): si se agota, se paran a la vez.")
    return res


def _consumo(archivo: Path) -> str:
    """Los pedidos gratuitos de hoy en OpenRouter; el día cambia a medianoche UTC (19:00 en Lima)."""
    try:
        datos = json.loads(Path(archivo).read_text(encoding="utf-8"))
        usados, limite, hora = int(datos["usados"]), int(datos["limite"]), float(datos["hora"])
    except (OSError, ValueError, KeyError, TypeError):
        return f"Consumo de hoy: {SIN_DATOS}."
    if int(hora // 86400) != int(time.time() // 86400):
        return f"Consumo de hoy: {SIN_DATOS}."
    return f"Hoy: {usados} de {limite} pedidos gratuitos (dato de las {time.strftime('%H:%M', time.localtime(hora))})."


def _marcha(casa: Path) -> str:
    texto = examen.en_curso(casa)
    if not texto:
        return ""
    res = [f"<meta http-equiv=refresh content=10>{_aviso(texto)}"]
    a = examen.avance(casa)
    if a:
        falta = f", quedan unos {a['quedan_min']} min" if a["quedan_min"] else ""
        res.append(f"<progress max={a['total']} value={a['hechas']} style='width:100%'></progress>"
                   f"<p class=suave>{a['hechas']} de {a['total']} pruebas hechas{falta}.</p>")
    return "".join(res)


def _bolsa(clave: str, modelos: list[str], bolsas: dict, usos: dict, posibles: dict,
           hechos: dict, cuenta: Path) -> str:
    nombre, datos = _datos_bolsa(clave, modelos, bolsas)
    seguridad = SEGURIDAD.get(_texto(datos.get("seguridad")), SIN_DATOS)
    fuente = _texto(datos.get("fuente"))
    enlace = (f" <a href='{escape(fuente)}' rel=noreferrer>Fuente</a>" if fuente.startswith("https://") else "")
    res = [f"<div class=entrada><div class=cabeza><b>Bolsa {escape(nombre)}</b><span class=marca>{seguridad}</span></div>",
           f"<div class=suave>{escape(_texto(datos.get('cuota')) or 'Cuota: ' + SIN_DATOS)}{enlace}</div>"]
    if clave == "openrouter":
        res.append(f"<div><b>{escape(_consumo(cuenta))}</b></div>")
    for m in modelos:
        privacidad = (_texto(bolsas["modelos"].get(m, {}).get("privacidad")) or _texto(datos.get("privacidad")))
        uso = f"<div class=suave>En uso: {escape(', '.join(usos[m]))}</div>" if m in usos else ""
        casilla = f"<input type=checkbox name='m:{escape(m)}'> " if m in posibles else ""
        res.append(f"<div class=miembro><label class=datos>{casilla}<b>{escape(_modelo_corto(m))}</b>"
                   f"{_notas(m, posibles, hechos)}"
                   f"<div class=suave>Privacidad: {escape(privacidad or SIN_DATOS)}</div>{uso}</label></div>")
    return "".join(res) + "</div>"


def pagina(carpeta: Path, todas: dict, actuales: dict, catalogo: dict, tema: str = "auto",
           hoy: datetime.date | None = None, casa: Path | None = None, token: str = "", aviso: str = "",
           cuenta: Path = consumo.ARCHIVO) -> bytes:
    bolsas = leer_bolsas(carpeta)
    casa = Path(casa) if casa else Path.home()
    marcha = examen.en_curso(casa)
    estado = _marcha(casa) if marcha else _aviso(examen.mensaje(casa))
    partes = [_menu(todas, "", "/modelos"), _aviso(aviso), estado, _aviso(bolsas["aviso"]),
              f"<p class=suave>{escape(_revisado(bolsas['revisado'], hoy or datetime.date.today()))}</p>"]
    lista = ofrecidos(todas, catalogo)
    if lista is None:
        partes.append(_aviso("Todavía no hay datos de los servidores. Recarga en un minuto."))
    else:
        grupos: dict[str, list[str]] = {}
        for m in sorted(x for x in lista if es_gratuito(x, bolsas)):
            grupos.setdefault(sugerencia.bolsa_de(m, bolsas), []).append(m)
        usos = en_uso(todas, actuales)
        posibles, hechos = examen.candidatos(todas, catalogo), examen.resultados(casa)
        partes += [_aviso(a) for a in avisos_en_uso(todas, actuales, bolsas)]
        if grupos:
            partes.append(_sugerencia(sorted(m for ms in grupos.values() for m in ms), hechos, bolsas))
        partes.append(f"<form method=post action=/examinar><input type=hidden name=token value='{escape(token)}'>")
        partes += [_bolsa(p, ms, bolsas, usos, posibles, hechos, cuenta) for p, ms in grupos.items()]
        partes.append("<p class=acciones>" + "".join(
            f"<label><input type=checkbox name=tipo_{t} checked> Examen de {t}</label>" for t in examen.TIPOS)
            + "</p><p class=acciones>"
            f"<button class=primario{' disabled' if marcha else ''}>Examinar marcados</button> "
            f"<button name=todo value=1{' disabled' if marcha else ''}>Examinar todo</button></p>"
            f"<p class=suave>«Examinar marcados» admite hasta {examen.MAX_MODELOS} modelos. «Examinar todo» salta lo que "
            "hoy ya tiene resultado. Cuenta unos minutos por modelo; gasta cupo y no corre si hay un lote en marcha."
            "</p></form>")
        if not grupos:
            partes.append("<p>Los servidores no ofrecen hoy ningún modelo gratuito.</p>")
        partes.append("<p class=suave>Si la cuota de una bolsa se agota, caen todos sus modelos a la vez. "
                      "Conviene que el worker y algún revisor estén en bolsas distintas.</p>")
    return _documento("".join(partes) + (_salir(token) if token else ""), tema, "/modelos")
