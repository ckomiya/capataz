"""Web de configuración: alias, orden y uso de los agentes de cada ficha. Aparte del monitor, que solo lee.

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
NOMBRES_ROL = {"worker": "worker", "revisor": "revisor"}


# --- contraseña ----------------------------------------------------------------------------------------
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
            return f"{nombre}: quedaría sin principal el {rol}" + (f" de «{maquina}»" if maquina else "")
        res = validar_ficha(Path(carpeta) / nombre, nuevos)
        sin_ajustes = validar_ficha(Path(carpeta) / nombre, {"alias": {}, "fichas": {}})
        nuevos_errores = [e for e in res.errores if e not in sin_ajustes.errores]
        if nuevos_errores:
            return nuevos_errores[0]
    return ""


def cambiar(actuales: dict, todas: dict[str, dict], formulario: dict[str, str]) -> dict:
    """Los ajustes que resultan del formulario de una ficha. ValueError si trae algo que no vale."""
    nombre = formulario.get("ficha", "")
    if nombre not in todas:
        raise ValueError("esa ficha no existe")
    nuevos = {"alias": dict(actuales["alias"]), "fichas": dict(actuales["fichas"])}
    if "restablecer" in formulario:
        nuevos["fichas"].pop(nombre, None)
        return nuevos
    combinaciones = {ajustes.combinacion(a): a for datos in todas.values() for a in datos["agente"]}
    for campo, valor in formulario.items():
        if not campo.startswith("alias:"):
            continue
        clave, valor = campo.removeprefix("alias:"), valor.strip()
        if clave not in combinaciones:
            raise ValueError("ese agente no existe")
        if valor and not ajustes.ALIAS_VALIDO.fullmatch(valor):
            raise ValueError(f"nombre no válido: «{valor}» (hasta 20 letras, números, espacios o guiones)")
        previo = actuales["alias"].get(clave) or combinaciones[clave].get("alias") or ""
        if not valor:
            nuevos["alias"].pop(clave, None)
        elif valor != previo:
            nuevos["alias"][clave] = valor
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
ESTILO = """body{font-family:system-ui,sans-serif;margin:0 auto;max-width:52rem;padding:1rem;color:#1d1d1f;background:#fff}
h1{font-size:1.3rem}h2{font-size:1.05rem;margin-top:1.6rem}a{color:#1558b0}nav a{margin-right:1rem;display:inline-block}
.agente{border:1px solid #ccc;border-radius:.5rem;padding:.6rem;margin:.4rem 0;display:flex;flex-wrap:wrap;gap:.5rem;align-items:center}
.agente b{min-width:7rem}.suave{color:#666;font-size:.9rem}input,select,button{font:inherit;padding:.35rem .5rem}
.aviso{border:1px solid #b35c00;border-radius:.5rem;padding:.6rem}
@media(prefers-color-scheme:dark){body{color:#eee;background:#17171a}a{color:#8ab4f8}.agente{border-color:#444}.suave{color:#aaa}}"""


def _documento(cuerpo: str) -> bytes:
    return ("<!doctype html><html lang=es><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>Configuración del capataz</title><style>{ESTILO}</style><h1>Configuración del capataz</h1>{cuerpo}"
            ).encode("utf-8")


def pagina_entrada(aviso: str = "") -> bytes:
    return _documento((f"<p class=aviso>{escape(aviso)}</p>" if aviso else "")
                      + "<form method=post action=/entrar><label>Contraseña <input type=password name=clave required "
                        "autocomplete=current-password></label> <button>Entrar</button></form>")


def pagina(todas: dict[str, dict], actuales: dict, nombre: str, token: str, aviso: str = "") -> bytes:
    if nombre not in todas:
        nombre = next(iter(todas), "")
    partes = [f"<p class=aviso>{escape(aviso)}</p>" if aviso else ""]
    if not nombre:
        return _documento("".join(partes) + "<p>No hay fichas.</p>")
    partes.append("<nav>" + "".join(
        f"<a href='/?ficha={quote(n)}'{' aria-current=page' if n == nombre else ''}>"
        f"{'▸ ' if n == nombre else ''}{escape(str(d['proyecto'].get('nombre')))}</a>" for n, d in todas.items()) + "</nav>")
    vista = ajustes.aplicar(todas[nombre], nombre, actuales)["agente"]
    partes.append(f"<form method=post action=/guardar><input type=hidden name=token value='{token}'>"
                  f"<input type=hidden name=ficha value='{escape(nombre)}'>"
                  "<button hidden>Guardar</button><h2>Nombres</h2><p class=suave>Valen en todos los proyectos. "
                  "Vacío: vuelve al nombre de la ficha.</p>")
    vistas = set()
    for a in vista:
        clave = ajustes.combinacion(a)
        if clave in vistas:
            continue
        vistas.add(clave)
        roles = ", ".join(a.get("roles", []))
        partes.append(f"<div class=agente><b>{escape(roles)} · {escape(str(a.get('maquina')))}</b>"
                      f"<span class=suave>{escape(str(a.get('herramienta')))}</span>"
                      f"<input name='alias:{escape(clave)}' value='{escape(str(a.get('alias') or ''))}' maxlength=20></div>")
    for fila in _filas(vista):
        rol = fila[0]["roles"][0]
        partes.append(f"<h2>{escape(rol)} · {escape(str(fila[0].get('maquina')))}</h2>")
        puesto = 0
        for a in fila:
            uso, ident = _uso(a), escape(a["nombre"])
            if uso == "activo":
                etiqueta = "Principal" if puesto == 0 else f"Respaldo {puesto}"
                puesto += 1
            else:
                etiqueta = NOMBRES_USO[uso]
            opciones = [u for u in ajustes.USOS if not (u == "a_pedido" and a.get("roles") != ["worker"])
                        and not (u == "activo" and a.get("herramienta") == "claude")]
            partes.append(
                f"<div class=agente><button name=mover value='{ident}:-1' aria-label='Subir {ident}'>↑</button>"
                f"<button name=mover value='{ident}:1' aria-label='Bajar {ident}'>↓</button>"
                f"<b>{escape(str(a.get('alias') or a['nombre']))}</b><span>{escape(str(a.get('modelo') or 'sin datos'))}"
                f"</span><span class=suave>{etiqueta} · {ident}</span><select name='uso:{ident}'>"
                + "".join(f"<option value={u}{' selected' if u == uso else ''}>{NOMBRES_USO[u]}</option>" for u in opciones)
                + "</select></div>")
    partes.append("<p><button>Guardar</button> <button name=restablecer value=1>Volver a la ficha original</button></p>"
                  "<p class=suave>Los cambios valen desde el siguiente lote que lances. «Volver a la ficha original» "
                  "deshace el orden y el uso de este proyecto, no los nombres.</p></form>"
                  f"<form method=post action=/salir><input type=hidden name=token value='{token}'>"
                  "<button>Salir</button></form>")
    return _documento("".join(partes))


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

    def _sesion(self) -> tuple[str, str] | None:
        """(cookie, token) de una sesión vigente."""
        try:
            galleta = SimpleCookie(self.headers.get("Cookie", "")).get("sesion")
        except CookieError:
            return None
        if galleta is None:
            return None
        vence, token = self.server.sesiones.get(galleta.value, (0, ""))
        return (galleta.value, token) if vence > time.time() else None

    def do_GET(self):
        if not self._host_valido():
            return self._enviar(403, b"Prohibido")
        url = urlsplit(self.path)
        if url.path != "/":
            return self._enviar(404, b"No encontrado")
        sesion = self._sesion()
        if not sesion:
            return self._enviar(200, pagina_entrada())
        consulta = parse_qs(url.query)
        aviso = "Guardado. Vale desde el siguiente lote." if consulta.get("ok") else ""
        try:
            cuerpo = pagina(fichas(self.server.fichas), ajustes.leer(), consulta.get("ficha", [""])[0], sesion[1], aviso)
        except (OSError, ValueError) as e:
            return self._enviar(500, _documento(f"<p class=aviso>{escape(str(e))}</p>"))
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
            return self._enviar(403, pagina_entrada("Tu sesión venció. Vuelve a entrar."))
        if self.path == "/salir":
            self.server.sesiones.pop(sesion[0], None)
            return self._enviar(303, cabeceras={"Location": "/"})
        if self.path != "/guardar":
            return self._enviar(404, b"No encontrado")
        self._guardar(formulario, sesion[1])

    def _entrar(self, clave: str):
        with self.server.cerrojo:  # de a un intento: frena a quien prueba contraseñas
            if not clave_correcta(clave, self.server.clave):
                self.server.dormir(2)
                return self._enviar(403, pagina_entrada("Contraseña incorrecta."))
        cookie = secrets.token_urlsafe(32)
        self.server.sesiones[cookie] = (time.time() + SESION_S, secrets.token_urlsafe(32))
        self._enviar(303, cabeceras={"Location": "/", "Set-Cookie":
                                     f"sesion={cookie}; HttpOnly; SameSite=Strict; Path=/; Max-Age={SESION_S}"})

    def _guardar(self, formulario: dict, token: str):
        nombre, todas = formulario.get("ficha", ""), {}
        with self.server.cerrojo:
            try:
                todas, actuales = fichas(self.server.fichas), ajustes.leer()
                nuevos = cambiar(actuales, todas, formulario)
                problema = comprobar(self.server.fichas, nuevos)
                if problema:
                    raise ValueError(problema)
                ajustes.guardar(nuevos)
            except (OSError, ValueError) as e:
                try:
                    cuerpo = pagina(todas, ajustes.leer(), nombre, token, f"No se guardó: {e}")
                except (OSError, ValueError):
                    cuerpo = _documento(f"<p class=aviso>No se guardó: {escape(str(e))}</p>")
                return self._enviar(400, cuerpo)
            aviso = self.server.actualizar_equipos()
        if aviso:
            return self._enviar(200, pagina(todas, nuevos, nombre, token, "Guardado." + aviso))
        self._enviar(303, cabeceras={"Location": f"/?ficha={quote(nombre)}&ok=1"})
