"""Web de configuración: agentes (su nombre, común a todos) y, por proyecto, su orden y uso, y los lotes para ejecutar.
Aparte del monitor, que solo lee.

Escucha en 127.0.0.1 (se publica con Tailscale) y pide contraseña. Sin JavaScript: formularios. Solo escribe el
archivo de ajustes, los `equipo-<proyecto>.json` que mira el monitor y las solicitudes de «Ejecutar». No ejecuta nada:
las solicitudes las cumple `capataz lanzador` (ver lanzador.py).
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from html import escape
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from . import ajustes, equipo
from .comun import Resultado
from .ficha import leer_toml, validar_ficha

SESION_S = 12 * 3600
MAX_CUERPO = 100_000
NOMBRES_USO = {"activo": "Activo", "a_pedido": "A pedido", "apagado": "Apagado"}
NOMBRES_ROL = {"worker": "Worker", "revisor": "Revisor"}
TEMAS = {"auto": "Auto", "claro": "Claro", "oscuro": "Oscuro"}


# --- contraseña ----------------------------------------------------------------------------------------
# Nombre visible de cada máquina; las fichas y los ajustes conservan el corto.
NOMBRES_MAQUINA = {"pi": "Raspberry PI 5", "laptop": "Laptop valtian"}


def nombre_maquina(maquina: object) -> str:
    return NOMBRES_MAQUINA.get(str(maquina), str(maquina))


def _resumen(clave: str, sal: bytes) -> bytes:
    return hashlib.scrypt(clave.encode("utf-8"), salt=sal, n=2**14, r=8, p=1)


def guardar_clave(clave: str, archivo: Path) -> None:
    if len(clave) < 8:
        raise ValueError("la contraseña necesita al menos 8 caracteres")
    archivo.parent.mkdir(parents=True, exist_ok=True)
    archivo.touch(mode=0o600)
    archivo.chmod(0o600)
    sal = secrets.token_bytes(16)
    archivo.write_text(f"{sal.hex()}${_resumen(clave, sal).hex()}\n", encoding="utf-8")


def clave_correcta(clave: str, archivo: Path) -> bool:
    try:
        sal, resumen = (bytes.fromhex(x) for x in archivo.read_text(encoding="utf-8").strip().split("$"))
    except (OSError, ValueError):
        return False
    return hmac.compare_digest(_resumen(clave, sal), resumen)


# --- datos ---------------------------------------------------------------------------------------------
def fichas(carpeta: Path) -> dict[str, dict]:
    """{nombre de archivo: datos sin ajustes} de las fichas válidas de la carpeta."""
    res = {}
    for ruta in sorted(Path(carpeta).glob("ficha*.toml")):
        datos = leer_toml(ruta, Resultado(), {"alias": {}, "fichas": {}})
        if datos and isinstance(datos.get("agente"), list) and isinstance(datos.get("proyecto"), dict):
            res[ruta.name] = datos
    return res


def _workers_y_revisor(datos: dict) -> set:
    """Los roles que tienen principal (en cualquier máquina)."""
    return {rol for a in datos["agente"]
            if a.get("estado") == "activo" and not a.get("a_pedido") for rol in a.get("roles", [])}


def comprobar(carpeta: Path, nuevos: dict) -> str:
    """'' si con estos ajustes todas las fichas siguen sirviendo; si no, el primer problema."""
    for nombre, datos in fichas(carpeta).items():
        faltan = _workers_y_revisor(datos) - _workers_y_revisor(ajustes.aplicar(datos, nombre, nuevos))
        if faltan:
            return f"{nombre}: quedaría sin principal el {sorted(faltan)[0]}"
        res = validar_ficha(Path(carpeta) / nombre, nuevos)
        sin_ajustes = validar_ficha(Path(carpeta) / nombre, {"alias": {}, "fichas": {}})
        nuevos_errores = [e for e in res.errores if e not in sin_ajustes.errores]
        if nuevos_errores:
            return nuevos_errores[0]
    return ""


MAX_MAESTRO = 10


def _programas(todas: dict[str, dict]) -> list[str]:
    """Las combinaciones máquina|rol|programa que de verdad se pueden añadir: alguna ficha trae su servidor."""
    return sorted({ajustes.combinacion(a) for d in todas.values() for a in d["agente"]
                   if a.get("herramienta") in ("opencode", "kilo")})


def _maestro_de(agente: dict, anadidos: list[dict]) -> str:
    """De qué agente del maestro es uno de un proyecto."""
    propio = next((n.get("maestro") for n in anadidos if n["nombre"] == agente["nombre"]), None)
    return propio or ajustes.combinacion(agente)


def maestro(todas: dict[str, dict], actuales: dict) -> dict[str, dict]:
    """{id: {combinacion, nombre, proyectos, usan}}: los agentes que existen. Los de las fichas tienen como id su
    combinación máquina|rol|programa; los creados en la web, el suyo."""
    res: dict = {}
    for clave, agentes in _combinaciones(todas).items():
        res[clave] = {"combinacion": clave, "nombre": actuales["alias"].get(clave) or agentes[0].get("alias") or "",
                      "proyectos": sorted({str(a["proyecto"]) for a in agentes}), "usan": set()}
    for m in actuales.get("maestro") or []:
        res[m["id"]] = {"combinacion": m["combinacion"], "nombre": m["nombre"], "proyectos": [], "usan": set()}
    for nombre, datos in todas.items():
        anadidos = _nuevos_de(actuales, nombre)
        for a in ajustes.aplicar(datos, nombre, actuales)["agente"]:
            entrada = res.get(_maestro_de(a, anadidos))
            if entrada is not None:
                entrada["usan"].add(str(datos["proyecto"].get("nombre")))
    for clave in actuales.get("quitados") or []:
        if clave in res and not res[clave]["usan"]:
            del res[clave]
    return res


def cambiar_nombres(actuales: dict, todas: dict[str, dict], formulario: dict[str, str]) -> dict:
    """Los ajustes que resultan de la página Agentes (nombres, crear y quitar). ValueError si algo no vale."""
    nuevos = {**actuales, "alias": dict(actuales["alias"]), "fichas": dict(actuales["fichas"])}
    lista = maestro(todas, actuales)
    propios = [dict(m) for m in actuales.get("maestro") or []]
    quitados = list(actuales.get("quitados") or [])

    def valido(valor: str) -> str:
        if not ajustes.ALIAS_VALIDO.fullmatch(valor):
            raise ValueError(f"nombre no válido: «{valor}» (hasta 20 letras, números, espacios o guiones)")
        return valor

    for campo, valor in formulario.items():
        if not campo.startswith("alias:"):
            continue
        clave, valor = campo.removeprefix("alias:"), valor.strip()
        if clave not in lista:
            raise ValueError("ese agente no existe")
        creado = next((m for m in propios if m["id"] == clave), None)
        if creado is not None:
            creado["nombre"] = valido(valor) if valor else creado["nombre"]
        elif not valor:
            nuevos["alias"].pop(clave, None)
        elif valido(valor) != lista[clave]["nombre"]:
            nuevos["alias"][clave] = valor
    if "quitar" in formulario:
        clave = formulario["quitar"]
        if clave not in lista:
            raise ValueError("ese agente no existe")
        if lista[clave]["usan"]:
            raise ValueError("no se puede quitar: lo usa " + ", ".join(sorted(lista[clave]["usan"])))
        if any(m["id"] == clave for m in propios):
            propios = [m for m in propios if m["id"] != clave]
        else:
            quitados.append(clave)
            nuevos["alias"].pop(clave, None)
    if "crear" in formulario:
        nombre, donde = formulario.get("nuevo_nombre", "").strip(), formulario.get("nuevo_programa", "")
        if not nombre:
            raise ValueError("ponle un nombre al agente nuevo")
        if donde not in _programas(todas):
            raise ValueError("elige una máquina, programa y rol de la lista")
        if len(propios) >= MAX_MAESTRO:
            raise ValueError(f"ya hay {MAX_MAESTRO} agentes creados: quita alguno")
        if any(m["nombre"].lower() == nombre.lower() and m["combinacion"] == donde for m in lista.values()):
            raise ValueError("ya existe un agente igual con ese nombre")
        n = 1
        while any(m["id"] == f"m{n}" for m in propios):
            n += 1
        propios.append({"id": f"m{n}", "nombre": valido(nombre), "combinacion": donde})
    for clave, valor in (("maestro", propios), ("quitados", quitados)):
        if valor:
            nuevos[clave] = valor
        else:
            nuevos.pop(clave, None)
    return nuevos


MAX_ANADIDOS = 6


def _nuevos_de(ajustes_: dict, nombre: str) -> list[dict]:
    return list((ajustes_["fichas"].get(nombre) or {}).get("nuevos") or [])


def opciones_de_modelo(datos: dict, agente: dict, catalogo: dict, nombre: str,
                       base: str | None = None) -> dict[str, str]:
    """{modelo: marca} de lo que se puede elegir para un agente: gratuitos, los de pago dados de alta y los de la
    ficha, siempre entre lo que ofrece hoy su servidor. Vacío si no hay datos del servidor."""
    listas = (_lotes_de(catalogo, nombre) or {}).get("modelos") or {}
    ofrecidos = listas.get(agente["nombre"]) or listas.get(base) or []   # recién añadido: la lista de su base
    pagados = set(catalogo.get("de_pago") or [])
    probados = {m.get("id") for m in datos.get("modelo", [])
                if m.get("aprobado") is True and set(agente.get("roles", [])) <= set(m.get("roles") or [])}
    res = {}
    for m in ofrecidos:
        pago = ajustes.proveedor(m) in pagados and not ajustes.gratuito(m)
        if ajustes.MODELO_VALIDO.fullmatch(m) and (pago or ajustes.gratuito(m) or m in probados):
            marcas = (["de pago"] if pago else []) + ([] if m in probados else ["sin probar"])
            res[m] = ", ".join(marcas)
    return res


def cambiar(actuales: dict, todas: dict[str, dict], formulario: dict[str, str], catalogo: dict | None = None) -> dict:
    """Los ajustes que resultan del formulario de un proyecto (orden, uso y modelo). ValueError si algo no vale."""
    nombre = formulario.get("ficha", "")
    if nombre not in todas:
        raise ValueError("esa ficha no existe")
    nuevos = {**actuales, "alias": dict(actuales["alias"]), "fichas": dict(actuales["fichas"])}
    if "restablecer" in formulario:
        nuevos["fichas"].pop(nombre, None)
        return nuevos
    vista = ajustes.aplicar(todas[nombre], nombre, actuales)["agente"]
    orden, usos = [a["nombre"] for a in vista], dict((actuales["fichas"].get(nombre) or {}).get("uso") or {})
    for a in vista:
        uso = formulario.get(f"uso:{a['nombre']}")
        if uso is not None:
            if uso not in ajustes.USOS:
                raise ValueError("uso no válido")
            if uso != _uso(a):
                usos[a["nombre"]] = uso
    elegidos = dict((actuales["fichas"].get(nombre) or {}).get("modelo") or {})
    anadidos = _nuevos_de(actuales, nombre)
    bases = {n["nombre"]: n["base"] for n in anadidos}
    originales = {a["nombre"]: a.get("modelo") for a in todas[nombre]["agente"]}
    originales.update({n: originales.get(b) for n, b in bases.items()})
    for a in vista:
        modelo = formulario.get(f"modelo:{a['nombre']}")
        if modelo is None or modelo == a.get("modelo"):
            continue
        if modelo == originales.get(a["nombre"]):
            elegidos.pop(a["nombre"], None)
            continue
        opciones = opciones_de_modelo(todas[nombre], a, catalogo or {}, nombre, bases.get(a["nombre"]))
        if modelo not in opciones:
            raise ValueError("ese modelo no se puede elegir ahora")
        if opciones[modelo] and "confirmo" not in formulario:
            raise ValueError(f"{modelo} es {opciones[modelo]}: marca la casilla de confirmación y guarda otra vez")
        elegidos[a["nombre"]] = modelo
    if "mover" in formulario:
        agente, _, paso = formulario["mover"].rpartition(":")
        fila = next((f for f in _filas(vista) if agente in [a["nombre"] for a in f]), None)
        if fila is None or paso not in ("-1", "1"):
            raise ValueError("no se puede mover ese agente")
        nombres = [a["nombre"] for a in fila]
        i, j = nombres.index(agente), nombres.index(agente) + int(paso)
        if 0 <= j < len(nombres):
            x, y = orden.index(nombres[i]), orden.index(nombres[j])
            orden[x], orden[y] = orden[y], orden[x]
    cambio_orden = orden != [a["nombre"] for a in vista] or (actuales["fichas"].get(nombre) or {}).get("orden")
    quitados = list((actuales["fichas"].get(nombre) or {}).get("quitados") or [])
    if "agregar" in formulario:
        rol = formulario["agregar"]
        if rol not in NOMBRES_ROL:
            raise ValueError("no se puede añadir un agente ahí")
        ident, _, modelo = formulario.get(f"nuevo_agente:{rol}", "").partition("#")
        grupos, _sin = opciones_para_anadir(todas, actuales, nombre, rol, catalogo or {})
        opciones = next((o for i, _t, o in grupos if i == ident), {})
        if modelo not in opciones:
            raise ValueError("elige un agente y modelo de la lista")
        uso = formulario.get(f"nuevo_uso:{rol}", "activo")
        if uso not in (("activo", "a_pedido") if rol == "worker" else ("activo",)):
            raise ValueError("uso no válido")
        entrada = maestro(todas, actuales)[ident]
        antes = next((a for a in todas[nombre]["agente"] if a["nombre"] in quitados and a.get("modelo") == modelo
                      and ajustes.combinacion(a) == ident), None)
        if antes is not None:   # volver a ponerlo tal como estaba en la ficha
            quitados.remove(antes["nombre"])
            usos[antes["nombre"]] = uso
        else:
            if opciones[modelo] and "confirmo" not in formulario:
                raise ValueError(f"{modelo} es {opciones[modelo]}: marca la casilla de confirmación y pulsa otra vez")
            if len(anadidos) >= MAX_ANADIDOS:
                raise ValueError(f"ya hay {MAX_ANADIDOS} agentes añadidos: quita alguno")
            base = _base_de(todas[nombre], entrada["combinacion"])
            ocupados, n = {a["nombre"] for a in vista} | {a["nombre"] for a in todas[nombre]["agente"]}, 1
            while (nuevo := f"{base.get('maquina')}-{rol}-extra{n}") in ocupados:
                n += 1
            anadidos.append({"nombre": nuevo, "base": base["nombre"], "rol": rol,
                             **({"maestro": ident} if ident != entrada["combinacion"] else {})})
            usos[nuevo] = uso
            if modelo != base.get("modelo"):
                elegidos[nuevo] = modelo
            else:
                elegidos.pop(nuevo, None)
    if "quitar" in formulario:
        sale = formulario["quitar"]
        if sale not in {a["nombre"] for a in vista}:
            raise ValueError("ese agente no está en el proyecto")
        if sale in bases:
            anadidos = [n for n in anadidos if n["nombre"] != sale]
        else:
            quitados.append(sale)
        usos.pop(sale, None)
        elegidos.pop(sale, None)
        orden = [n for n in orden if n != sale]
        cambio_orden = (actuales["fichas"].get(nombre) or {}).get("orden")
        if cambio_orden:
            cambio_orden = orden
    propios = {**({"uso": usos} if usos else {}), **({"orden": orden} if cambio_orden else {}),
               **({"modelo": elegidos} if elegidos else {}), **({"nuevos": anadidos} if anadidos else {}),
               **({"quitados": quitados} if quitados else {})}
    if propios:
        nuevos["fichas"][nombre] = propios
    else:
        nuevos["fichas"].pop(nombre, None)
    return nuevos


def _combinaciones(todas: dict[str, dict]) -> dict[str, list[dict]]:
    """{máquina|rol|programa: los agentes de cualquier ficha que la comparten}, con el proyecto de cada uno."""
    res: dict = {}
    for datos in todas.values():
        for a in datos["agente"]:
            res.setdefault(ajustes.combinacion(a), []).append({**a, "proyecto": datos["proyecto"].get("nombre")})
    return res


def _uso(agente: dict) -> str:
    if agente.get("estado") != "activo":
        return "apagado"
    return "a_pedido" if agente.get("a_pedido") else "activo"


def _filas(agentes: list[dict]) -> list[list[dict]]:
    """Los agentes por rol, en su orden: cada lista puede mezclar máquinas."""
    filas: dict = {}
    for a in agentes:
        for rol in a.get("roles", []):
            if rol in NOMBRES_ROL:
                filas.setdefault(rol, []).append(a)
    return [filas[k] for k in sorted(filas, key=lambda k: k != "worker")]


# --- página --------------------------------------------------------------------------------------------
_CLARO = "--fondo:#f5f5f7;--caja:#fff;--texto:#1d1d1f;--suave:#63636b;--borde:#d9d9de;--azul:#1a62c5;--azul-suave:#e8f0fc;--verde:#1d7a44;--verde-suave:#e6f4ec;--sobre:#fff;color-scheme:light"
_OSCURO = "--fondo:#141417;--caja:#1f1f24;--texto:#ececf0;--suave:#a2a2ad;--borde:#35353d;--azul:#86aef5;--azul-suave:#22304a;--verde:#7fd0a0;--verde-suave:#1f3529;--sobre:#111;color-scheme:dark"
ESTILO = (f":root{{{_CLARO}}}@media(prefers-color-scheme:dark){{:root{{{_OSCURO}}}}}"
          f":root[data-tema=claro]{{{_CLARO}}}:root[data-tema=oscuro]{{{_OSCURO}}}" + """
*{box-sizing:border-box}body{font-family:system-ui,sans-serif;margin:0 auto;max-width:46rem;padding:1rem;color:var(--texto);background:var(--fondo);line-height:1.4}
a{color:var(--azul);text-decoration:none}header{display:flex;flex-wrap:wrap;gap:.6rem;justify-content:space-between;align-items:center}
h1{font-size:1.25rem;margin:0}h2{font-size:.8rem;margin:1.5rem 0 .5rem;color:var(--suave)}
.secciones{display:flex;gap:1.4rem;margin:1.2rem 0 0;border-bottom:1px solid var(--borde)}
.secciones a{padding:.4rem .1rem .6rem;color:var(--suave);font-weight:600;border-bottom:3px solid transparent;margin-bottom:-1px}
.secciones a[aria-current]{color:var(--texto);border-bottom-color:var(--azul)}
.temas{display:flex;border:1px solid var(--borde);border-radius:999px;overflow:hidden;background:var(--caja);font-size:.85rem}
.temas a{padding:.35rem .75rem;color:var(--suave)}.temas a[aria-current]{background:var(--azul);color:var(--sobre)}
nav{display:flex;flex-wrap:wrap;gap:.4rem;margin:1rem 0 .5rem}nav a{border:1px solid var(--borde);background:var(--caja);border-radius:999px;padding:.45rem .9rem}
nav a[aria-current]{background:var(--azul);border-color:var(--azul);color:var(--sobre);font-weight:600}
.lote ul{margin:.5rem 0;padding-left:1.1rem;overflow-wrap:anywhere}
.agente,.nombre,.entrada,.lote{background:var(--caja);border:1px solid var(--borde);border-radius:.8rem;padding:.7rem;margin:.5rem 0}
.agente{display:grid;grid-template-columns:auto 1fr auto;gap:.8rem;align-items:center}
.agente.principal{border-color:var(--azul);background:var(--azul-suave)}.agente.principal-revisor{border-color:var(--verde);background:var(--verde-suave)}
.agente.uso-activo,.agente.uso-a_pedido{border-left-width:.4rem}.uso-activo{border-left-color:var(--azul)}.uso-activo.rev{border-left-color:var(--verde)}
.uso-activo .marca:first-of-type{border-color:var(--azul);color:var(--azul)}.uso-activo.rev .marca:first-of-type{border-color:var(--verde);color:var(--verde)}
.agente.uso-a_pedido{border-color:#c77700;background:rgba(199,119,0,.09)}.uso-a_pedido .marca:first-of-type{background:#c77700;border-color:#c77700;color:#fff;font-weight:600}
.agente.apagado{border-style:dashed;background:transparent}.agente.apagado>div:nth-child(2){opacity:.55}.datos{min-width:0;overflow-wrap:anywhere}
.orden{display:flex;flex-direction:column;border:1px solid var(--borde);border-radius:.6rem;overflow:hidden;background:var(--caja)}
.orden button{border:0;border-radius:0;width:2.6rem;height:2.2rem;padding:0;background:transparent;color:var(--azul);display:grid;place-items:center}
.orden button+button{border-top:1px solid var(--borde)}.orden button:disabled{color:var(--borde);cursor:default}
.orden svg{width:1.1rem;height:1.1rem;fill:none;stroke:currentColor;stroke-width:2.5;stroke-linecap:round;stroke-linejoin:round}
.marca{display:inline-block;border:1px solid var(--borde);border-radius:999px;padding:0 .55rem;font-size:.75rem;margin-left:.4rem;background:var(--caja)}
.modelo{margin:.3rem 0;width:100%}
.marca.caido{border-color:#c77700;color:#c77700;font-weight:600}
.suave{color:var(--suave);font-size:.85rem}input,select,button{font:inherit;color:var(--texto);background:var(--caja);border:1px solid var(--borde);border-radius:.6rem;padding:.45rem .7rem;max-width:100%}
button{cursor:pointer}button:focus-visible,a:focus-visible,input:focus-visible,select:focus-visible{outline:2px solid var(--azul);outline-offset:2px}
.primario{background:var(--azul);border-color:var(--azul);color:var(--sobre);font-weight:600}.acciones{display:flex;flex-wrap:wrap;gap:.6rem;margin-top:1.2rem}
.nombre{display:grid;grid-template-columns:1fr minmax(8rem,14rem);gap:.6rem;align-items:center}.nombre input{width:100%}
.aviso{border:1px solid #c77700;border-radius:.8rem;padding:.7rem}
@media(max-width:30rem){.agente{grid-template-columns:auto 1fr}.agente select{grid-column:2;justify-self:start}}""")

_FLECHA = "<svg viewBox='0 0 24 24' aria-hidden=true><path d='{}'/></svg>"
SUBIR, BAJAR = _FLECHA.format("M5 15l7-7 7 7"), _FLECHA.format("M5 9l7 7 7-7")


def _documento(cuerpo: str, tema: str = "auto", vuelta: str = "") -> bytes:
    selector = "".join(f"<a href='/tema?t={t}&amp;v={quote(vuelta)}'{' aria-current=true' if t == tema else ''}>{n}</a>"
                       for t, n in TEMAS.items())
    return (f"<!doctype html><html lang=es data-tema={tema if tema in TEMAS else 'auto'}><meta charset=utf-8>"
            "<meta name=viewport content='width=device-width,initial-scale=1'><title>Configuración del capataz</title>"
            f"<style>{ESTILO}</style><header><h1>Configuración del capataz</h1><div class=temas aria-label=Tema>{selector}"
            f"</div></header>{cuerpo}").encode("utf-8")


def _aviso(texto: str) -> str:
    return f"<p class=aviso>{escape(texto)}</p>" if texto else ""


def pagina_entrada(aviso: str = "", tema: str = "auto") -> bytes:
    return _documento(_aviso(aviso) + "<form method=post action=/entrar class=entrada><label>Contraseña "
                      "<input type=password name=clave required autocomplete=current-password></label> "
                      "<button class=primario>Entrar</button></form>", tema)


def _menu(todas: dict[str, dict], actual: str, seccion: str = "") -> str:
    """Tres secciones (Proyectos, Lotes y Agentes); de las dos primeras cuelgan los proyectos."""
    seccion = seccion or ("/agentes" if actual == "agentes" else "/")
    res = "<div class=secciones>" + "".join(
        f"<a href='{ruta}'{' aria-current=true' if ruta == seccion else ''}>{texto}</a>"
        for ruta, texto in (("/", "Proyectos"), ("/lotes", "Lotes"), ("/agentes", "Agentes"))) + "</div>"
    if seccion == "/agentes":
        return res
    return res + "<nav aria-label=Proyecto>" + "".join(
        f"<a href='{seccion}?ficha={quote(n)}'{' aria-current=page' if n == actual else ''}>"
        f"{escape(str(d['proyecto'].get('nombre')))}</a>" for n, d in todas.items()) + "</nav>"


def _salir(token: str) -> str:
    return (f"<form method=post action=/salir class=acciones><input type=hidden name=token value='{token}'>"
            "<button>Salir</button></form>")


def _donde(combinacion: str) -> str:
    """«Raspberry PI 5 · OpenCode · worker»."""
    maquina, rol, programa = combinacion.split("|")
    programas = {"opencode": "OpenCode", "kilo": "Kilo", "claude": "Claude Code"}
    return f"{nombre_maquina(maquina)} · {programas.get(programa, programa)} · {NOMBRES_ROL.get(rol, rol).lower()}"


def pagina_nombres(todas: dict[str, dict], actuales: dict, token: str, aviso: str = "", tema: str = "auto") -> bytes:
    partes = [_aviso(aviso), _menu(todas, "agentes"),
              "<p class=suave>Los agentes que existen. En «Proyectos» eliges cuáles usa cada uno y con qué modelo.</p>",
              f"<form method=post action=/agentes><input type=hidden name=token value='{token}'>"
              "<button hidden>Guardar</button>"]
    lista = maestro(todas, actuales)
    maquina = None
    for clave, m in sorted(lista.items(), key=lambda par: (par[1]["combinacion"].split("|")[0] != "pi",
                                                         par[1]["combinacion"].split("|")[1] != "worker",
                                                         par[1]["combinacion"], par[0])):
        suya = m["combinacion"].split("|")[0]
        if suya != maquina:
            maquina = suya
            partes.append(f"<h2>{escape(nombre_maquina(maquina))}</h2>")
        uso = (f"<span class=suave>En uso en: {escape(', '.join(sorted(m['usan'])))}</span>" if m["usan"]
               else f"<button name=quitar value='{escape(clave)}'>Quitar agente</button>")
        partes.append(f"<div class=nombre><span><b>{escape(_donde(m['combinacion']))}</b><br>{uso}</span>"
                      f"<input name='alias:{escape(clave)}' value='{escape(str(m['nombre']))}' maxlength=20 "
                      f"aria-label='Nombre de {escape(clave)}'></div>")
    partes.append("<details class=entrada><summary>Crear agente</summary>"
                  "<p><input type=text name=nuevo_nombre maxlength=20 placeholder=Nombre aria-label='Nombre del agente nuevo'> "
                  "<select name=nuevo_programa aria-label='Máquina, programa y rol'>"
                  + "".join(f"<option value='{escape(c)}'>{escape(_donde(c))}</option>" for c in _programas(todas))
                  + "</select> <button name=crear value=1>Crear</button></p></details>")
    partes.append("<p class=acciones><button class=primario>Guardar</button></p></form>" + _salir(token))
    return _documento("".join(partes), tema, "/agentes")


def _modelo_corto(modelo: str) -> str:
    return modelo.split("/")[-1].removesuffix("-free").removesuffix(":free")


ORIGENES = {"opencode": "OpenCode", "kilo": "Kilo", "openrouter": "OpenRouter", "nvidia": "Nvidia",
            "deepseek": "DeepSeek", "anthropic": "Anthropic", "llamacpp": "en la máquina"}


def _etiqueta(datos: dict, modelo: str, marca: str = "", programa: str = "") -> str:
    """«nombre · de dónde viene · gratis, de pago o local», y entre paréntesis lo que falte saber."""
    if programa == "claude":
        partes = [_modelo_corto(modelo), "Claude", "tu suscripción"]
    else:
        origen = ajustes.proveedor(modelo)
        gratis = ajustes.gratuito(modelo) or any(m.get("id") == modelo and m.get("gratuito") is True
                                                 for m in datos.get("modelo", []))
        costo = "local" if origen == "llamacpp" else "gratis" if gratis else "de pago"
        partes = [_modelo_corto(modelo), ORIGENES.get(origen, origen), costo]
    resto = ", ".join(x for x in marca.split(", ") if x and x != "de pago")
    return " · ".join(partes) + (f" ({resto})" if resto else "")


def _marcar(selector: str, valor: str | None) -> str:
    """El mismo desplegable con `valor` elegido (si es una de sus opciones)."""
    buscada = f"<option value='{escape(valor or '')}'"
    if not valor or buscada not in selector:
        return selector
    return selector.replace(" selected", "").replace(buscada, buscada + " selected")


def _base_de(datos: dict, combinacion: str) -> dict | None:
    """El agente de la ficha (sin ajustes) cuyo servidor usará el que se añada: mejor uno encendido."""
    sirven = [a for a in datos["agente"] if ajustes.combinacion(a) == combinacion]
    return min(sirven, key=lambda a: ("activo", "a_pedido", "apagado").index(_uso(a)), default=None)


def opciones_para_anadir(todas: dict[str, dict], actuales: dict, nombre: str, rol: str,
                         catalogo: dict) -> tuple[list[tuple[str, str, dict[str, str]]], set[str]]:
    """([(id del maestro, título, {modelo: marca})], máquinas sin datos) para «Añadir agente» de un proyecto."""
    datos = todas[nombre]
    vista = ajustes.aplicar(datos, nombre, actuales)["agente"]
    anadidos = _nuevos_de(actuales, nombre)
    quitados = set((actuales["fichas"].get(nombre) or {}).get("quitados") or [])
    listas = (_lotes_de(catalogo, nombre) or {}).get("modelos") or {}
    res, sin_datos = [], set()
    for ident, m in maestro(todas, actuales).items():
        maquina, suyo, programa = m["combinacion"].split("|")
        base = _base_de(datos, m["combinacion"])
        if suyo != rol or base is None:
            continue
        puestos = {a.get("modelo") for a in vista if rol in a.get("roles", []) and _maestro_de(a, anadidos) == ident}
        opciones = {}
        if programa in ("opencode", "kilo"):
            if not listas.get(base["nombre"]):
                sin_datos.add(maquina)
            opciones = opciones_de_modelo(datos, {**base, "roles": [rol]}, catalogo, nombre)
        if ident == m["combinacion"]:   # los de la ficha que se quitaron se pueden volver a poner, haya datos o no
            opciones = {**{a["modelo"]: "" for a in datos["agente"] if a["nombre"] in quitados and a.get("modelo")
                           and ajustes.combinacion(a) == ident}, **opciones}
        opciones = {x: v for x, v in opciones.items() if x not in puestos}
        if opciones:
            res.append((ident, f"{m['nombre'] or programa} · {nombre_maquina(maquina)}", opciones))
    res.sort(key=lambda x: x[1])
    return res, sin_datos


def _alta(todas: dict[str, dict], actuales: dict, nombre: str, rol: str, catalogo: dict,
          enviado: dict[str, str]) -> str:
    """El desplegable «Añadir agente» de un rol: un agente del maestro con un modelo."""
    grupos, sin_datos = opciones_para_anadir(todas, actuales, nombre, rol, catalogo)
    cuerpo = ""
    if grupos:
        usos = ("activo", "a_pedido") if rol == "worker" else ("activo",)
        elegido, uso = enviado.get(f"nuevo_agente:{rol}"), enviado.get(f"nuevo_uso:{rol}")
        cuerpo = (f"<p><select class=modelo name='nuevo_agente:{rol}' aria-label='Agente y modelo'>"
                  + "".join(f"<optgroup label='{escape(titulo)}'>" + "".join(
                      f"<option value='{escape(f'{ident}#{m}')}'{' selected' if f'{ident}#{m}' == elegido else ''}>"
                      f"{escape(titulo.split(' · ')[0])} — {escape(_etiqueta(todas[nombre], m, v))}</option>"
                      for m, v in opciones.items()) + "</optgroup>" for ident, titulo, opciones in grupos)
                  + f"</select> <select name='nuevo_uso:{rol}' aria-label='Uso del agente nuevo'>"
                  + "".join(f"<option value={u}{' selected' if u == uso else ''}>{NOMBRES_USO[u]}</option>" for u in usos)
                  + f"</select> <button name=agregar value='{rol}'>Añadir</button></p>")
    for maquina in sorted(sin_datos):
        ayuda = " Enciende el puente en la laptop y recarga en un minuto." if maquina == "laptop" else ""
        cuerpo += f"<p class=suave>Sin datos de modelos: {escape(nombre_maquina(maquina))} no responde.{ayuda}</p>"
    cuerpo = cuerpo or "<p class=suave>Ya están todos puestos. Para otro agente, créalo en «Agentes».</p>"
    abierto = " open" if enviado.get("agregar") == rol else ""
    return (f"<details class=entrada{abierto}><summary>Añadir {NOMBRES_ROL[rol].lower()}</summary>"
            f"{cuerpo}</details>")


def _selector_de_modelo(datos: dict, agente: dict, catalogo: dict, nombre: str, base: str | None = None) -> str:
    actual = str(agente.get("modelo") or "")
    opciones = opciones_de_modelo(datos, agente, catalogo, nombre, base)
    if not opciones:
        return escape(_etiqueta(datos, actual, programa=str(agente.get("herramienta"))) if actual else "sin datos")
    if actual not in opciones:
        opciones = {actual: "no disponible", **opciones}
    return (f"<select class=modelo name='modelo:{escape(agente['nombre'])}' aria-label='Modelo de {escape(agente['nombre'])}'>"
            + "".join(f"<option value='{escape(m)}'{' selected' if m == actual else ''}>"
                      f"{escape(_etiqueta(datos, m, marca))}</option>"
                      for m, marca in opciones.items()) + "</select>")


def pagina(todas: dict[str, dict], actuales: dict, nombre: str, token: str, aviso: str = "",
           tema: str = "auto", catalogo: dict | None = None, enviado: dict[str, str] | None = None) -> bytes:
    if nombre not in todas:
        nombre = next(iter(todas), "")
    if not nombre:
        return _documento(_aviso(aviso) + "<p>No hay fichas.</p>", tema)
    enviado = enviado or {}   # lo que venía en un formulario que no se pudo guardar: no se pierde
    partes = [_aviso(aviso), _menu(todas, nombre),
              f"<form method=post action=/guardar><input type=hidden name=token value='{token}'>"
              f"<input type=hidden name=ficha value='{escape(nombre)}'><button hidden>Guardar</button>"]
    faltan = set((_lotes_de(catalogo or {}, nombre) or {}).get("sin_modelo", []))
    agentes = ajustes.aplicar(todas[nombre], nombre, actuales)["agente"]
    caidos = [a for a in agentes if a["nombre"] in faltan and _uso(a) != "apagado"]
    if caidos:
        partes.append(_aviso("Modelo ya no disponible: " + ", ".join(
            f"{_modelo_corto(str(a.get('modelo')))} ({a['nombre']})" for a in caidos)
            + ". Ponlo en «Apagado» o cambia el modelo en la ficha."))
    bases = {n["nombre"]: n["base"] for n in _nuevos_de(actuales, nombre)}
    for fila in _filas(agentes):
        rol = fila[0]["roles"][0]
        partes.append(f"<h2>{NOMBRES_ROL[rol]}</h2>")
        puesto = 0
        for i, a in enumerate(fila):
            uso, ident = _uso(a), escape(a["nombre"])
            clase, etiqueta = f"agente uso-{uso}" + (" rev" if rol == "revisor" else ""), NOMBRES_USO[uso]
            if uso == "activo":
                etiqueta = "Principal" if puesto == 0 else f"Respaldo {puesto}"
                if puesto == 0:
                    clase += " principal-revisor" if rol == "revisor" else " principal"
                puesto += 1
            elif uso == "apagado":
                clase += " apagado"
            opciones = [u for u in ajustes.USOS if not (u == "a_pedido" and a.get("roles") != ["worker"])
                        and not (u == "activo" and a.get("herramienta") == "claude")]
            flechas = "".join(
                f"<button name=mover value='{ident}:{paso}' aria-label='{texto} {ident}' title='{texto}'"
                f"{' disabled' if tope else ''}>{dibujo}</button>"
                for paso, texto, dibujo, tope in (("-1", "Subir", SUBIR, i == 0), ("1", "Bajar", BAJAR, i == len(fila) - 1)))
            partes.append(
                f"<div class='{clase}'><div class=orden>{flechas}</div><div class=datos>"
                f"<b>{escape(str(a.get('alias') or a['nombre']))}</b><span class=marca>{etiqueta}</span>"
                + ("<span class='marca caido'>No disponible</span>" if a["nombre"] in faltan else "") + "<br>"
                + _marcar(_selector_de_modelo(todas[nombre], a, catalogo or {}, nombre, bases.get(a["nombre"])),
                          enviado.get(f"modelo:{a['nombre']}")) + "<br>"
                f"<span class=suave>{escape(nombre_maquina(a.get('maquina')))} · {escape(str(a.get('herramienta')))} · {ident}</span>"
                + f" <button name=quitar value='{ident}' aria-label='Quitar {ident}'>Quitar</button></div>"
                f"<select name='uso:{ident}' aria-label='Uso de {ident}'>"
                + "".join(f"<option value={u}{' selected' if u == enviado.get(f"uso:{a['nombre']}", uso) else ''}>{NOMBRES_USO[u]}</option>" for u in opciones)
                + "</select></div>")
        partes.append(_alta(todas, actuales, nombre, rol, catalogo or {}, enviado))
    if "<select class=modelo" in "".join(partes):
        marcada = " checked" if "confirmo" in enviado else ""
        partes.append(f"<p><label><input type=checkbox name=confirmo value=1{marcada}> Confirmo usar un modelo de pago "
                      "o sin probar (algunos gratuitos guardan lo que reciben)</label></p>")
    if enviado:
        partes.append(_aviso(aviso))   # repetido junto a los botones, donde se pulsó
    partes.append("<p class=acciones><button class=primario>Guardar</button> "
                  "<button name=restablecer value=1>Volver a la ficha original</button></p>"
                  "<p class=suave>Los cambios valen desde el siguiente lote que lances. «Volver a la ficha original» "
                  "deshace el orden, el uso, los modelos y los agentes añadidos o quitados de este proyecto, no los nombres.</p></form>" + _salir(token))
    return _documento("".join(partes), tema, f"/?ficha={quote(nombre)}")


# --- lotes ---------------------------------------------------------------------------------------------
CATALOGO_VIEJO_S = 300
NOMBRES_ACCION = {"ejecutar": "Ejecutar", "descartar": "No lo voy a fusionar"}


def _lotes_de(catalogo: dict, nombre: str) -> dict | None:
    """Lo que dejó el servicio para esa ficha; None si no hay datos o son viejos."""
    if time.time() - float(catalogo.get("hora") or 0) > CATALOGO_VIEJO_S:
        return None
    return (catalogo.get("proyectos") or {}).get(nombre)


def _tareas(lote: dict) -> str:
    return "<ul>" + "".join(f"<li>{escape(str(t))}</li>" for t in lote["tareas"]) + "</ul>"


def pagina_lotes(todas: dict[str, dict], nombre: str, catalogo: dict, esperando: bool, token: str,
                 aviso: str = "", tema: str = "auto") -> bytes:
    if nombre not in todas:
        nombre = next(iter(todas), "")
    partes = [_aviso(aviso), _menu(todas, nombre, "/lotes")]
    if esperando:
        partes.append("<meta http-equiv=refresh content=5><p class=aviso>Solicitud enviada, esperando…</p>")
    elif catalogo.get("mensaje"):
        partes.append(_aviso(str(catalogo["mensaje"])))
    datos = _lotes_de(catalogo, nombre)
    if datos is None:
        partes.append("<p>Sin datos de los lotes: el servicio capataz-lanzador no está respondiendo.</p>")
    else:
        partes.append(_aviso(datos.get("aviso", "")))
        if not datos["lotes"]:
            partes.append("<p>No hay lotes en la rama principal.</p>")
        for lote in reversed(datos["lotes"]):
            estado, ident = lote["estado"], escape(lote["id"])
            partes.append(f"<div class=lote><div><b>{ident}</b><span class=marca>{escape(estado.capitalize())}</span>"
                          f"</div>{_tareas(lote)}")
            if lote["bloqueo"]:
                partes.append(f"<p class=aviso>{escape(lote['bloqueo'])}</p>")
            ocultos = (f"<input type=hidden name=ficha value='{escape(nombre)}'>"
                       f"<input type=hidden name=lote value='{ident}'>")
            if estado == "pendiente" and not lote["bloqueo"]:
                workers = datos.get("workers") or []
                libre = next((w["nombre"] for w in workers if w["maquina"] not in datos.get("ocupadas", {})), "")
                opciones = "".join(
                    f"<option value='{escape(w['nombre'])}'{' selected' if w['nombre'] == libre else ''}>"
                    f"{escape(w['nombre'])}{' · ocupado' if w['maquina'] in datos.get('ocupadas', {}) else ''}</option>"
                    for w in workers)
                partes.append(f"<form action=/confirmar>{ocultos}<input type=hidden name=accion value=ejecutar>"
                              f"<select name=worker aria-label='Worker para {ident}'>{opciones}</select> "
                              "<button class=primario>Ejecutar</button></form>")
            elif estado in ("sin fusionar", "detenido"):
                partes.append(f"<form action=/confirmar>{ocultos}<input type=hidden name=accion value=descartar>"
                              f"<button>{NOMBRES_ACCION['descartar']}</button></form>")
            partes.append("</div>")
    return _documento("".join(partes) + _salir(token), tema, f"/lotes?ficha={quote(nombre)}")


def pagina_confirmar(todas: dict[str, dict], catalogo: dict, pedido: dict, token: str, tema: str = "auto") -> bytes:
    nombre, accion = pedido.get("ficha", ""), pedido.get("accion", "")
    datos = _lotes_de(catalogo, nombre) if nombre in todas else None
    lote = next((x for x in (datos or {}).get("lotes", []) if x["id"] == pedido.get("lote")), None)
    worker = pedido.get("worker", "")
    nombres = [w["nombre"] for w in (datos or {}).get("workers") or []]
    if lote is None or accion not in NOMBRES_ACCION or (accion == "ejecutar" and worker not in nombres):
        return pagina_lotes(todas, nombre, catalogo, False, token, "Ese lote ya no se puede elegir.", tema)
    detalle = [f"<h2>{NOMBRES_ACCION[accion]}: {escape(lote['id'])}</h2>",
               f"<p>Proyecto <b>{escape(datos['proyecto'])}</b></p>"]
    if accion == "ejecutar":
        detalle.append(f"<p>Worker <b>{escape(worker)}</b></p>")
    else:
        detalle.append("<p>Sus archivos dejan de retener a otros lotes. La rama no se borra.</p>")
    ocultos = "".join(f"<input type=hidden name={k} value='{escape(v)}'>" for k, v in
                      (("token", token), ("ficha", nombre), ("lote", lote["id"]), ("accion", accion), ("worker", worker)))
    return _documento(
        _menu(todas, nombre, "/lotes") + "".join(detalle) + _tareas(lote)
        + f"<form method=post action=/lanzar>{ocultos}<p class=acciones><button class=primario>Confirmar</button> "
        f"<a href='/lotes?ficha={quote(nombre)}'>Cancelar</a></p></form>", tema, f"/lotes?ficha={quote(nombre)}")


# --- servidor ------------------------------------------------------------------------------------------
class Servidor(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, direccion, carpeta_fichas: Path, archivo_clave: Path, pizarras: Path | None,
                 hosts: list[str] = (), dormir=time.sleep, casa: Path | None = None):
        super().__init__(direccion, _Peticion)
        self.casa = Path(casa) if casa else Path.home()
        self.fichas, self.clave, self.pizarras = Path(carpeta_fichas), Path(archivo_clave), pizarras
        self.permitidos = {"127.0.0.1", "localhost", *(h.lower() for h in hosts)}
        self.sesiones: dict[str, tuple[float, str]] = {}  # cookie -> (vence, token del formulario)
        self.cerrojo, self.dormir = threading.Lock(), dormir

    def actualizar_equipos(self) -> str:
        """Vuelve a escribir lo que mira el monitor. Devuelve un aviso si no se pudo."""
        if self.pizarras is None:
            return ""
        try:
            for nombre in fichas(self.fichas):
                equipo.guardar(self.fichas / nombre, self.pizarras)
        except (OSError, ValueError) as e:
            return f" El monitor no se pudo actualizar ({e.__class__.__name__})."
        return ""


class _Peticion(BaseHTTPRequestHandler):
    server: Servidor
    timeout = 20

    def log_message(self, formato, *args):  # sin direcciones ni consultas en el registro
        pass

    def _enviar(self, codigo: int, cuerpo: bytes = b"", cabeceras: dict | None = None):
        self.send_response(codigo)
        base = {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store", "X-Frame-Options": "DENY",
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'",
                "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Content-Length": str(len(cuerpo))}
        for k, v in {**base, **(cabeceras or {})}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(cuerpo)

    def _host_valido(self) -> bool:
        host = (self.headers.get("Host") or "").lower()
        nombre = host.rsplit(":", 1)[0] if host.rsplit(":", 1)[-1].isdigit() else host
        return nombre in self.server.permitidos

    def _galleta(self, nombre: str) -> str:
        try:
            galleta = SimpleCookie(self.headers.get("Cookie", "")).get(nombre)
        except CookieError:
            return ""
        return galleta.value if galleta else ""

    def _tema(self) -> str:
        tema = self._galleta("tema")
        return tema if tema in TEMAS else "auto"

    def _sesion(self) -> tuple[str, str] | None:
        """(cookie, token) de una sesión vigente."""
        cookie = self._galleta("sesion")
        vence, token = self.server.sesiones.get(cookie, (0, ""))
        return (cookie, token) if vence > time.time() else None

    def do_GET(self):
        if not self._host_valido():
            return self._enviar(403, b"Prohibido")
        url = urlsplit(self.path)
        consulta = parse_qs(url.query)
        if url.path == "/tema":
            tema = consulta.get("t", ["auto"])[0]
            vuelta = consulta.get("v", [""])[0]
            if not (vuelta == "/agentes" or vuelta.startswith(("/?ficha=", "/lotes?ficha="))) or not vuelta.isprintable():
                vuelta = "/"
            return self._enviar(303, cabeceras={"Location": quote(vuelta, safe="/?=%.-_"), "Set-Cookie":
                                f"tema={tema if tema in TEMAS else 'auto'}; SameSite=Lax; Path=/; Max-Age=31536000"})
        if url.path not in ("/", "/agentes", "/lotes", "/confirmar"):
            return self._enviar(404, b"No encontrado")
        sesion, tema = self._sesion(), self._tema()
        if not sesion:
            return self._enviar(200, pagina_entrada(tema=tema))
        aviso = "Guardado. Vale desde el siguiente lote." if consulta.get("ok") else ""
        try:
            todas, actuales = fichas(self.server.fichas), ajustes.leer()
            if url.path in ("/lotes", "/confirmar"):
                cuerpo = self._lotes(url.path, {k: v[0] for k, v in consulta.items()}, todas, sesion[1], tema)
            elif url.path == "/agentes":
                cuerpo = pagina_nombres(todas, actuales, sesion[1], aviso, tema)
            else:
                cuerpo = pagina(todas, actuales, consulta.get("ficha", [""])[0], sesion[1], aviso, tema,
                                self._catalogo())
        except (OSError, ValueError) as e:
            return self._enviar(500, _documento(_aviso(str(e)), tema))
        self._enviar(200, cuerpo)

    def do_POST(self):
        if not self._host_valido():
            return self._enviar(403, b"Prohibido")
        try:
            largo = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self._enviar(400, b"Falta el largo")
        if not 0 <= largo <= MAX_CUERPO:
            return self._enviar(413, b"Demasiado grande")
        formulario = {k: v[-1] for k, v in parse_qs(self.rfile.read(largo).decode("utf-8", "replace"),
                                                    keep_blank_values=True).items()}
        if self.path == "/entrar":
            return self._entrar(formulario.get("clave", ""))
        sesion = self._sesion()
        if not sesion or not hmac.compare_digest(formulario.get("token", "").encode(), sesion[1].encode()):
            return self._enviar(403, pagina_entrada("Tu sesión venció. Vuelve a entrar.", self._tema()))
        if self.path == "/salir":
            self.server.sesiones.pop(sesion[0], None)
            return self._enviar(303, cabeceras={"Location": "/"})
        if self.path == "/lanzar":
            return self._lanzar(formulario)
        if self.path not in ("/guardar", "/agentes"):
            return self._enviar(404, b"No encontrado")
        self._guardar(formulario, sesion[1])

    def _catalogo(self) -> dict:
        from . import lanzador  # aquí: lanzador usa este módulo
        return lanzador._leer_json(lanzador.carpeta(self.server.casa) / "catalogo.json", {})

    def _lotes(self, ruta: str, consulta: dict, todas: dict, token: str, tema: str) -> bytes:
        from . import lanzador  # aquí: lanzador usa este módulo
        archivo = lanzador.carpeta(self.server.casa) / "catalogo.json"
        catalogo = lanzador._leer_json(archivo, {})
        if ruta == "/confirmar":
            return pagina_confirmar(todas, catalogo, consulta, token, tema)
        return pagina_lotes(todas, consulta.get("ficha", ""), catalogo, lanzador.en_curso(self.server.casa),
                            token, "", tema)

    def _lanzar(self, formulario: dict):
        from . import lanzador
        nombre = formulario.get("ficha", "")
        accion, lote = formulario.get("accion", ""), formulario.get("lote", "")
        try:
            if (accion not in NOMBRES_ACCION or nombre not in fichas(self.server.fichas)
                    or not lanzador.RE_LOTE.fullmatch(lote)):
                return self._enviar(400, b"Solicitud no valida")
            lanzador.pedir(self.server.casa, accion, nombre, lote, formulario.get("worker", ""))
        except (OSError, ValueError) as e:
            return self._enviar(500, _documento(_aviso(f"No se pudo enviar: {e}"), self._tema()))
        self._enviar(303, cabeceras={"Location": f"/lotes?ficha={quote(nombre)}"})

    def _entrar(self, clave: str):
        with self.server.cerrojo:  # de a un intento: frena a quien prueba contraseñas
            if not clave_correcta(clave, self.server.clave):
                self.server.dormir(2)
                return self._enviar(403, pagina_entrada("Contraseña incorrecta.", self._tema()))
        cookie = secrets.token_urlsafe(32)
        self.server.sesiones[cookie] = (time.time() + SESION_S, secrets.token_urlsafe(32))
        self._enviar(303, cabeceras={"Location": "/", "Set-Cookie":
                                     f"sesion={cookie}; HttpOnly; SameSite=Strict; Path=/; Max-Age={SESION_S}"})

    def _guardar(self, formulario: dict, token: str):
        de_nombres = self.path == "/agentes"
        nombre, todas, tema = formulario.get("ficha", ""), {}, self._tema()

        def mostrar(actuales: dict, aviso: str, enviado: dict | None = None) -> bytes:
            if de_nombres:
                return pagina_nombres(todas, actuales, token, aviso, tema)
            return pagina(todas, actuales, nombre, token, aviso, tema, self._catalogo(), enviado)

        with self.server.cerrojo:
            try:
                todas, actuales = fichas(self.server.fichas), ajustes.leer()
                nuevos = (cambiar_nombres(actuales, todas, formulario) if de_nombres
                          else cambiar(actuales, todas, formulario, self._catalogo()))
                problema = comprobar(self.server.fichas, nuevos)
                if problema:
                    raise ValueError(problema)
                ajustes.guardar(nuevos)
            except (OSError, ValueError) as e:
                try:
                    cuerpo = mostrar(ajustes.leer(), f"No se guardó: {e}", formulario)
                except (OSError, ValueError):
                    cuerpo = _documento(_aviso(f"No se guardó: {e}"), tema)
                return self._enviar(400, cuerpo)
            aviso = self.server.actualizar_equipos()
        if aviso:
            return self._enviar(200, mostrar(nuevos, "Guardado." + aviso))
        self._enviar(303, cabeceras={"Location": "/agentes?ok=1" if de_nombres else f"/?ficha={quote(nombre)}&ok=1"})
