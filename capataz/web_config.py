"""Web de configuración: workers, equipo de revisores, qué workers atienden cada proyecto (pantallas en web_equipos.py)
y los lotes para ejecutar. Aparte del monitor, que solo lee.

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
TEMAS = {"auto": "Auto", "claro": "Claro", "oscuro": "Oscuro"}


# --- contraseña ----------------------------------------------------------------------------------------
# Nombre visible de cada máquina; las fichas y los ajustes conservan el corto.
NOMBRES_MAQUINA = {"pi": "Raspberry PI 5", "laptop": "Laptop"}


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


# --- página --------------------------------------------------------------------------------------------
_CLARO = "--fondo:#f5f5f7;--caja:#fff;--texto:#1d1d1f;--suave:#63636b;--borde:#d9d9de;--azul:#1a62c5;--azul-suave:#e8f0fc;--verde:#1d7a44;--verde-suave:#e6f4ec;--sobre:#fff;color-scheme:light"
_OSCURO = "--fondo:#141417;--caja:#1f1f24;--texto:#ececf0;--suave:#a2a2ad;--borde:#35353d;--azul:#86aef5;--azul-suave:#22304a;--verde:#7fd0a0;--verde-suave:#1f3529;--sobre:#111;color-scheme:dark"
ESTILO = (f":root{{{_CLARO}}}@media(prefers-color-scheme:dark){{:root{{{_OSCURO}}}}}"
          f":root[data-tema=claro]{{{_CLARO}}}:root[data-tema=oscuro]{{{_OSCURO}}}" + """
*{box-sizing:border-box}body{font-family:system-ui,sans-serif;margin:0 auto;max-width:46rem;padding:1rem;color:var(--texto);background:var(--fondo);line-height:1.4}
a{color:var(--azul);text-decoration:none}header{display:flex;flex-wrap:wrap;gap:.6rem;justify-content:space-between;align-items:center}
h1{font-size:1.25rem;margin:0}h2{font-size:.8rem;margin:1.5rem 0 .5rem;color:var(--suave)}
.secciones{display:flex;flex-wrap:wrap;gap:0 .8rem;font-size:.92rem;margin:1.2rem 0 0;border-bottom:1px solid var(--borde)}
.secciones a{padding:.4rem .1rem .6rem;color:var(--suave);font-weight:600;border-bottom:3px solid transparent;margin-bottom:-1px}
.secciones a[aria-current]{color:var(--texto);border-bottom-color:var(--azul)}
.temas{display:flex;border:1px solid var(--borde);border-radius:999px;overflow:hidden;background:var(--caja);font-size:.85rem}
.temas a{padding:.35rem .75rem;color:var(--suave)}.temas a[aria-current]{background:var(--azul);color:var(--sobre)}
nav{display:flex;flex-wrap:wrap;gap:.4rem;margin:1rem 0 .5rem}nav a{border:1px solid var(--borde);background:var(--caja);border-radius:999px;padding:.45rem .9rem}
nav a[aria-current]{background:var(--azul);border-color:var(--azul);color:var(--sobre);font-weight:600}
.lote ul{margin:.5rem 0;padding-left:1.1rem;overflow-wrap:anywhere}
.entrada,.lote{background:var(--caja);border:1px solid var(--borde);border-radius:.8rem;padding:.7rem;margin:.5rem 0}
.cabeza,.miembro{display:flex;flex-wrap:wrap;gap:.6rem;justify-content:space-between;align-items:center}
.miembro{border-top:1px solid var(--borde);padding:.6rem 0}.miembro:first-child{border-top:0}.cabeza{margin-bottom:.6rem}
.datos{flex:1 1 14rem;min-width:0;overflow-wrap:anywhere}.botones{display:flex;flex-wrap:wrap;gap:.4rem}
.botones button{padding:.3rem .6rem}.botones svg{width:1.1rem;height:1.1rem;vertical-align:middle;fill:none;stroke:currentColor;stroke-width:2.5;stroke-linecap:round;stroke-linejoin:round}
summary{cursor:pointer;color:var(--azul);padding:.3rem 0}
.marca{display:inline-block;border:1px solid var(--borde);border-radius:999px;padding:0 .55rem;font-size:.75rem;margin-left:.4rem;background:var(--caja)}
.modelo{margin:.3rem 0;width:100%}
.marca.caido{border-color:#c77700;color:#c77700;font-weight:600}
.marca.principal{border-color:var(--azul);color:var(--azul)}.marca.pedido{border-color:#c77700;color:#c77700}
.suave{color:var(--suave);font-size:.85rem}input,select,button{font:inherit;color:var(--texto);background:var(--caja);border:1px solid var(--borde);border-radius:.6rem;padding:.45rem .7rem;max-width:100%}
button{cursor:pointer}button:focus-visible,a:focus-visible,input:focus-visible,select:focus-visible{outline:2px solid var(--azul);outline-offset:2px}
.primario{background:var(--azul);border-color:var(--azul);color:var(--sobre);font-weight:600}.acciones{display:flex;flex-wrap:wrap;gap:.6rem;margin-top:1.2rem}
.nombre{display:grid;grid-template-columns:1fr minmax(8rem,14rem);gap:.6rem;align-items:center}.nombre input{width:100%}
.aviso{border:1px solid #c77700;border-radius:.8rem;padding:.7rem}""")

_FLECHA = "<svg viewBox='0 0 24 24' aria-hidden=true><path d='{}'/></svg>"
SUBIR = _FLECHA.format("M5 15l7-7 7 7")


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


def _menu(todas: dict[str, dict], actual: str, seccion: str) -> str:
    """Cinco secciones; de «Proyectos» y «Lotes» cuelgan los proyectos."""
    res = "<div class=secciones>" + "".join(
        f"<a href='{ruta}'{' aria-current=true' if ruta == seccion else ''}>{texto}</a>"
        for ruta, texto in (("/", "Proyectos"), ("/lotes", "Lotes"), ("/workers", "Workers"),
                            ("/revisores", "Revisores"), ("/modelos", "Modelos"))) + "</div>"
    if seccion in ("/workers", "/revisores", "/modelos"):
        return res
    return res + "<nav aria-label=Proyecto>" + "".join(
        f"<a href='{seccion}?ficha={quote(n)}'{' aria-current=page' if n == actual else ''}>"
        f"{escape(str(d['proyecto'].get('nombre')))}</a>" for n, d in todas.items()) + "</nav>"


def _salir(token: str) -> str:
    return (f"<form method=post action=/salir class=acciones><input type=hidden name=token value='{token}'>"
            "<button>Salir</button></form>")


def _modelo_corto(modelo: str) -> str:
    return modelo.split("/")[-1].removesuffix("-free").removesuffix(":free")


ORIGENES = {"opencode": "OpenCode", "kilo": "Kilo", "openrouter": "OpenRouter", "google": "Google", "nvidia": "Nvidia",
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


# --- lotes ---------------------------------------------------------------------------------------------
CATALOGO_VIEJO_S = 300
NOMBRES_ACCION = {"ejecutar": "Ejecutar", "descartar": "No lo voy a fusionar", "detener": "Detener", "reanudar": "Reanudar"}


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
            elif estado in ("corriendo", "en pausa"):
                if estado == "en pausa":
                    partes.append(f"<form action=/confirmar>{ocultos}<input type=hidden name=accion value=reanudar>"
                                  f"<button class=primario>{NOMBRES_ACCION['reanudar']}</button></form>")
                partes.append(f"<form action=/confirmar>{ocultos}<input type=hidden name=accion value=detener>"
                              f"<button>{NOMBRES_ACCION['detener']}</button></form>")
            elif estado in ("sin fusionar", "detenido"):
                if estado == "detenido":
                    partes.append(f"<form action=/confirmar>{ocultos}<input type=hidden name=accion value=reanudar>"
                                  f"<button class=primario>{NOMBRES_ACCION['reanudar']}</button></form>")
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
    elif accion == "detener":
        detalle.append("<p>Se corta la tarea en curso; las ya aprobadas se conservan. Si lo reanudas, "
                       "la tarea cortada empieza de nuevo.</p>")
    elif accion == "reanudar":
        detalle.append("<p>Continúa con el mismo worker. Las tareas ya aprobadas no se repiten.</p>")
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
        from . import equipos  # aquí: equipos usa este módulo
        if self.pizarras is None:
            return ""
        try:
            todas, actuales = fichas(self.fichas), ajustes.leer()
            equipos.publicar(todas, actuales, self.pizarras)
            for ficha in equipos.modelo_de(todas, actuales)["proyectos"]:
                # el equipo del primer worker del proyecto, con los revisores que lo ven
                primero = equipos.workers_de(todas, actuales, ficha)[0]["nombre"]
                usada, _maquina, lote = equipos.para_lote(todas, actuales, ficha, primero)
                equipo.guardar(self.fichas / usada, self.pizarras, lote)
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
            if not (vuelta in ("/workers", "/revisores", "/modelos") or vuelta.startswith(("/?ficha=", "/lotes?ficha="))) or not vuelta.isprintable():
                vuelta = "/"
            return self._enviar(303, cabeceras={"Location": quote(vuelta, safe="/?=%.-_"), "Set-Cookie":
                                f"tema={tema if tema in TEMAS else 'auto'}; SameSite=Lax; Path=/; Max-Age=31536000"})
        if url.path not in ("/", "/workers", "/revisores", "/modelos", "/lotes", "/confirmar"):
            return self._enviar(404, b"No encontrado")
        sesion, tema = self._sesion(), self._tema()
        if not sesion:
            return self._enviar(200, pagina_entrada(tema=tema))
        aviso = "Guardado. Vale desde el siguiente lote." if consulta.get("ok") else ""
        try:
            todas, actuales = fichas(self.server.fichas), ajustes.leer()
            if url.path in ("/lotes", "/confirmar"):
                cuerpo = self._lotes(url.path, {k: v[0] for k, v in consulta.items()}, todas, sesion[1], tema)
            else:
                cuerpo = self._pagina(url.path, consulta.get("ficha", [""])[0], todas, actuales, sesion[1], aviso, tema)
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
        if self.path == "/examinar":
            return self._examinar(formulario, sesion[1])
        if self.path not in ("/guardar", "/workers", "/revisores"):
            return self._enviar(404, b"No encontrado")
        self._guardar(formulario, sesion[1])

    def _catalogo(self) -> dict:
        from . import lanzador  # aquí: lanzador usa este módulo
        return lanzador._leer_json(lanzador.carpeta(self.server.casa) / "catalogo.json", {})

    def _pagina(self, ruta: str, ficha: str, todas: dict, actuales: dict, token: str, aviso: str, tema: str,
                enviado: dict | None = None) -> bytes:
        from . import web_equipos, web_modelos  # aquí: ambos usan este módulo
        if ruta == "/modelos":
            return web_modelos.pagina(self.server.fichas, todas, actuales, self._catalogo(), tema,
                                      casa=self.server.casa, token=token)
        if ruta == "/workers":
            return web_equipos.pagina_workers(todas, actuales, token, self._catalogo(), aviso, tema, enviado)
        if ruta == "/revisores":
            return web_equipos.pagina_revisores(todas, actuales, token, self._catalogo(), aviso, tema, enviado)
        return web_equipos.pagina_proyecto(todas, actuales, ficha, token, aviso, tema)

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

    def _examinar(self, formulario: dict, token: str):
        from . import examen, web_modelos
        try:
            todas, catalogo = fichas(self.server.fichas), self._catalogo()
            ofrecidos = examen.candidatos(todas, catalogo)
            bolsas = web_modelos.leer_bolsas(self.server.fichas)
            todo = "todo" in formulario
            pedidos = sorted(ofrecidos) if todo else [k[2:] for k in formulario if k.startswith("m:")]
            marcados = [m for m in pedidos if m in ofrecidos
                        and web_modelos.es_gratuito(m, bolsas)]   # desde aquí nunca se examina uno de pago
            aviso = examen.pedir(self.server.casa, marcados, [t for t in examen.TIPOS if f"tipo_{t}" in formulario],
                                 todo)
            if aviso:
                return self._enviar(200, web_modelos.pagina(self.server.fichas, todas, ajustes.leer(), catalogo,
                                                            self._tema(), casa=self.server.casa, token=token,
                                                            aviso=aviso))
        except (OSError, ValueError) as e:
            return self._enviar(500, _documento(_aviso(f"No se pudo enviar: {e}"), self._tema()))
        self._enviar(303, cabeceras={"Location": "/modelos"})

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
        from . import web_equipos  # aquí: web_equipos usa este módulo
        ruta = "/" if self.path == "/guardar" else self.path
        nombre, tema = formulario.get("ficha", ""), self._tema()
        with self.server.cerrojo:
            try:
                todas, actuales = fichas(self.server.fichas), ajustes.leer()
                if ruta == "/workers":
                    nuevos = web_equipos.cambiar_workers(actuales, todas, formulario, self._catalogo())
                elif ruta == "/revisores":
                    nuevos = web_equipos.cambiar_revisores(actuales, todas, formulario, self._catalogo())
                else:
                    nuevos = web_equipos.cambiar_proyecto(actuales, todas, formulario)
                problema = web_equipos.comprobar(self.server.fichas, nuevos)
                if problema:
                    raise ValueError(problema)
                ajustes.guardar(nuevos)
            except (OSError, ValueError) as e:
                try:
                    cuerpo = self._pagina(ruta, nombre, fichas(self.server.fichas), ajustes.leer(), token,
                                          f"No se guardó: {e}", tema, formulario)
                except (OSError, ValueError):
                    cuerpo = _documento(_aviso(f"No se guardó: {e}"), tema)
                return self._enviar(400, cuerpo)
            aviso = self.server.actualizar_equipos()
        if aviso:
            return self._enviar(200, self._pagina(ruta, nombre, todas, nuevos, token, "Guardado." + aviso, tema))
        self._enviar(303, cabeceras={"Location": f"/?ficha={quote(nombre)}&ok=1" if ruta == "/" else f"{ruta}?ok=1"})
