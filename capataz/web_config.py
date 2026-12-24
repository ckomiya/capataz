"""Web de configuración: agentes (su nombre, común a todos) y, por proyecto, su orden y uso. Aparte del monitor, que solo lee.

Escucha en 127.0.0.1 (se publica con Tailscale) y pide contraseña. Sin JavaScript: formularios. Solo escribe el
archivo de ajustes y los `equipo-<proyecto>.json` que mira el monitor. No lanza lotes ni ejecuta nada.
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
    """Las filas que deben tener principal: (rol, máquina) para worker y el revisor en general."""
    return {(rol, a.get("maquina") if rol == "worker" else "") for a in datos["agente"]
            if a.get("estado") == "activo" and not a.get("a_pedido") for rol in a.get("roles", [])}


def comprobar(carpeta: Path, nuevos: dict) -> str:
    """'' si con estos ajustes todas las fichas siguen sirviendo; si no, el primer problema."""
    for nombre, datos in fichas(carpeta).items():
        faltan = _workers_y_revisor(datos) - _workers_y_revisor(ajustes.aplicar(datos, nombre, nuevos))
        if faltan:
            rol, maquina = sorted(faltan)[0]
            return f"{nombre}: quedaría sin principal el {rol}" + (f" de «{nombre_maquina(maquina)}»" if maquina else "")
        res = validar_ficha(Path(carpeta) / nombre, nuevos)
        sin_ajustes = validar_ficha(Path(carpeta) / nombre, {"alias": {}, "fichas": {}})
        nuevos_errores = [e for e in res.errores if e not in sin_ajustes.errores]
        if nuevos_errores:
            return nuevos_errores[0]
    return ""


def cambiar_nombres(actuales: dict, todas: dict[str, dict], formulario: dict[str, str]) -> dict:
    """Los ajustes que resultan de la página de nombres. ValueError si trae algo que no vale."""
    nuevos = {"alias": dict(actuales["alias"]), "fichas": dict(actuales["fichas"])}
    combinaciones = _combinaciones(todas)
    for campo, valor in formulario.items():
        if not campo.startswith("alias:"):
            continue
        clave, valor = campo.removeprefix("alias:"), valor.strip()
        if clave not in combinaciones:
            raise ValueError("ese agente no existe")
        if valor and not ajustes.ALIAS_VALIDO.fullmatch(valor):
            raise ValueError(f"nombre no válido: «{valor}» (hasta 20 letras, números, espacios o guiones)")
        previo = actuales["alias"].get(clave) or combinaciones[clave][0].get("alias") or ""
        if not valor:
            nuevos["alias"].pop(clave, None)
        elif valor != previo:
            nuevos["alias"][clave] = valor
    return nuevos


def cambiar(actuales: dict, todas: dict[str, dict], formulario: dict[str, str]) -> dict:
    """Los ajustes que resultan del formulario de un proyecto (orden y uso). ValueError si algo no vale."""
    nombre = formulario.get("ficha", "")
    if nombre not in todas:
        raise ValueError("esa ficha no existe")
    nuevos = {"alias": dict(actuales["alias"]), "fichas": dict(actuales["fichas"])}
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
    propios = {**({"uso": usos} if usos else {}), **({"orden": orden} if cambio_orden else {})}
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
    """Los agentes por (rol, máquina), en su orden."""
    filas: dict = {}
    for a in agentes:
        for rol in a.get("roles", []):
            if rol in NOMBRES_ROL:
                filas.setdefault((rol, a.get("maquina")), []).append(a)
    return [filas[k] for k in sorted(filas, key=lambda k: (k[0] != "worker", str(k[1])))]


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
.agente,.nombre,.entrada{background:var(--caja);border:1px solid var(--borde);border-radius:.8rem;padding:.7rem;margin:.5rem 0}
.agente{display:grid;grid-template-columns:auto 1fr auto;gap:.8rem;align-items:center}
.agente.principal{border-color:var(--azul);background:var(--azul-suave)}.agente.principal-revisor{border-color:var(--verde);background:var(--verde-suave)}
.agente.apagado>div:nth-child(2){opacity:.55}.datos{min-width:0;overflow-wrap:anywhere}
.orden{display:flex;flex-direction:column;border:1px solid var(--borde);border-radius:.6rem;overflow:hidden;background:var(--caja)}
.orden button{border:0;border-radius:0;width:2.6rem;height:2.2rem;padding:0;background:transparent;color:var(--azul);display:grid;place-items:center}
.orden button+button{border-top:1px solid var(--borde)}.orden button:disabled{color:var(--borde);cursor:default}
.orden svg{width:1.1rem;height:1.1rem;fill:none;stroke:currentColor;stroke-width:2.5;stroke-linecap:round;stroke-linejoin:round}
.marca{display:inline-block;border:1px solid var(--borde);border-radius:999px;padding:0 .55rem;font-size:.75rem;margin-left:.4rem;background:var(--caja)}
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


def _menu(todas: dict[str, dict], actual: str) -> str:
    """Dos secciones (Proyectos y Agentes); los proyectos cuelgan de la primera."""
    en_agentes = actual == "agentes"
    res = ("<div class=secciones>"
           f"<a href='/'{'' if en_agentes else ' aria-current=true'}>Proyectos</a>"
           f"<a href='/agentes'{' aria-current=true' if en_agentes else ''}>Agentes</a></div>")
    if en_agentes:
        return res
    return res + "<nav aria-label=Proyecto>" + "".join(
        f"<a href='/?ficha={quote(n)}'{' aria-current=page' if n == actual else ''}>"
        f"{escape(str(d['proyecto'].get('nombre')))}</a>" for n, d in todas.items()) + "</nav>"


def _salir(token: str) -> str:
    return (f"<form method=post action=/salir class=acciones><input type=hidden name=token value='{token}'>"
            "<button>Salir</button></form>")


def pagina_nombres(todas: dict[str, dict], actuales: dict, token: str, aviso: str = "", tema: str = "auto") -> bytes:
    partes = [_aviso(aviso), _menu(todas, "agentes"),
              "<p class=suave>Un nombre por máquina, rol y programa. Vale en todos los proyectos. "
              "Vacío: vuelve al original.</p>",
              f"<form method=post action=/agentes><input type=hidden name=token value='{token}'>"]
    maquina = None
    combinaciones = _combinaciones(todas)
    for clave in sorted(combinaciones, key=lambda c: (str(combinaciones[c][0].get("maquina")), c.split("|")[1] != "worker", c)):
        agentes = combinaciones[clave]
        a = agentes[0]
        if a.get("maquina") != maquina:
            maquina = a.get("maquina")
            partes.append(f"<h2>{escape(nombre_maquina(maquina))}</h2>")
        roles = ", ".join(NOMBRES_ROL.get(r, r) for r in a.get("roles", []))
        usan = ", ".join(sorted({str(x["proyecto"]) for x in agentes}))
        valor = actuales["alias"].get(clave) or a.get("alias") or ""
        partes.append(f"<label class=nombre><span><b>{escape(roles)}</b> con {escape(str(a.get('herramienta')))}<br>"
                      f"<span class=suave>{escape(usan)}</span></span>"
                      f"<input name='alias:{escape(clave)}' value='{escape(str(valor))}' maxlength=20></label>")
    partes.append("<p class=acciones><button class=primario>Guardar</button></p></form>" + _salir(token))
    return _documento("".join(partes), tema, "/agentes")


def _modelo_corto(modelo: str) -> str:
    return modelo.split("/")[-1].removesuffix("-free").removesuffix(":free")


def pagina(todas: dict[str, dict], actuales: dict, nombre: str, token: str, aviso: str = "",
           tema: str = "auto") -> bytes:
    if nombre not in todas:
        nombre = next(iter(todas), "")
    if not nombre:
        return _documento(_aviso(aviso) + "<p>No hay fichas.</p>", tema)
    partes = [_aviso(aviso), _menu(todas, nombre),
              f"<form method=post action=/guardar><input type=hidden name=token value='{token}'>"
              f"<input type=hidden name=ficha value='{escape(nombre)}'><button hidden>Guardar</button>"]
    for fila in _filas(ajustes.aplicar(todas[nombre], nombre, actuales)["agente"]):
        rol = fila[0]["roles"][0]
        partes.append(f"<h2>{NOMBRES_ROL[rol]} · {escape(nombre_maquina(fila[0].get('maquina')))}</h2>")
        puesto = 0
        for i, a in enumerate(fila):
            uso, ident = _uso(a), escape(a["nombre"])
            clase, etiqueta = "agente", NOMBRES_USO[uso]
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
                f"<b>{escape(str(a.get('alias') or a['nombre']))}</b><span class=marca>{etiqueta}</span><br>"
                f"{escape(_modelo_corto(str(a.get('modelo') or 'sin datos')))}<br>"
                f"<span class=suave>{escape(str(a.get('herramienta')))} · {ident}</span></div>"
                f"<select name='uso:{ident}' aria-label='Uso de {ident}'>"
                + "".join(f"<option value={u}{' selected' if u == uso else ''}>{NOMBRES_USO[u]}</option>" for u in opciones)
                + "</select></div>")
    partes.append("<p class=acciones><button class=primario>Guardar</button> "
                  "<button name=restablecer value=1>Volver a la ficha original</button></p>"
                  "<p class=suave>Los cambios valen desde el siguiente lote que lances. «Volver a la ficha original» "
                  "deshace el orden y el uso de este proyecto, no los nombres de los agentes.</p></form>" + _salir(token))
    return _documento("".join(partes), tema, f"/?ficha={quote(nombre)}")


# --- servidor ------------------------------------------------------------------------------------------
class Servidor(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, direccion, carpeta_fichas: Path, archivo_clave: Path, pizarras: Path | None,
                 hosts: list[str] = (), dormir=time.sleep):
        super().__init__(direccion, _Peticion)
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
            if not (vuelta == "/agentes" or vuelta.startswith("/?ficha=")) or not vuelta.isprintable():
                vuelta = "/"
            return self._enviar(303, cabeceras={"Location": quote(vuelta, safe="/?=%.-_"), "Set-Cookie":
                                f"tema={tema if tema in TEMAS else 'auto'}; SameSite=Lax; Path=/; Max-Age=31536000"})
        if url.path not in ("/", "/agentes"):
            return self._enviar(404, b"No encontrado")
        sesion, tema = self._sesion(), self._tema()
        if not sesion:
            return self._enviar(200, pagina_entrada(tema=tema))
        aviso = "Guardado. Vale desde el siguiente lote." if consulta.get("ok") else ""
        try:
            todas, actuales = fichas(self.server.fichas), ajustes.leer()
            if url.path == "/agentes":
                cuerpo = pagina_nombres(todas, actuales, sesion[1], aviso, tema)
            else:
                cuerpo = pagina(todas, actuales, consulta.get("ficha", [""])[0], sesion[1], aviso, tema)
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
        if self.path not in ("/guardar", "/agentes"):
            return self._enviar(404, b"No encontrado")
        self._guardar(formulario, sesion[1])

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

        def mostrar(actuales: dict, aviso: str) -> bytes:
            if de_nombres:
                return pagina_nombres(todas, actuales, token, aviso, tema)
            return pagina(todas, actuales, nombre, token, aviso, tema)

        with self.server.cerrojo:
            try:
                todas, actuales = fichas(self.server.fichas), ajustes.leer()
                nuevos = (cambiar_nombres if de_nombres else cambiar)(actuales, todas, formulario)
                problema = comprobar(self.server.fichas, nuevos)
                if problema:
                    raise ValueError(problema)
                ajustes.guardar(nuevos)
            except (OSError, ValueError) as e:
                try:
                    cuerpo = mostrar(ajustes.leer(), f"No se guardó: {e}")
                except (OSError, ValueError):
                    cuerpo = _documento(_aviso(f"No se guardó: {e}"), tema)
                return self._enviar(400, cuerpo)
            aviso = self.server.actualizar_equipos()
        if aviso:
            return self._enviar(200, mostrar(nuevos, "Guardado." + aviso))
        self._enviar(303, cabeceras={"Location": "/agentes?ok=1" if de_nombres else f"/?ficha={quote(nombre)}&ok=1"})
