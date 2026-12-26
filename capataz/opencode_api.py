"""Cliente de la API local de OpenCode (`opencode serve`): modelos, sesión, tarea con dos relojes y abort.

Solo biblioteca estándar. Llamadas ya vistas en V3 y V5 contra el OpenCode real de la Pi (1.19.6).
Lo que no se vio ahí (otras versiones, otras formas de respuesta) se trata como "no entiendo":
la tarea sigue vigilada por los relojes en vez de darse por buena.
"""
from __future__ import annotations

import base64
import hashlib
import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from urllib.parse import urlsplit

HOSTS_LOCALES = ("127.0.0.1", "localhost", "::1")
INACTIVA = ("idle", "done", "completed")
# Motivos de reintento de OpenCode que son un límite de cupo (session/retry.ts de OpenCode 1.19.6)
REINTENTO_POR_CUPO = ("free_tier_limit", "account_rate_limit")


class ErrorApi(Exception):
    """No se pudo hablar con OpenCode (dirección no permitida, clave mala, servidor caído…)."""


@dataclass
class Limites:
    total_s: float = 1800.0       # worker 30 min, revisor 20 min (reglas.toml)
    inactividad_s: float = 300.0  # sin ninguna novedad de OpenCode
    sondeo_s: float = 3.0
    sin_conexion_s: float = 90.0  # sin ninguna respuesta del servidor (apagado, suspendido, túnel caído)


@dataclass
class ResultadoTarea:
    estado: str  # terminada | tiempo_agotado | sin_actividad | sin_conexion | error | limite_cupo
    segundos: float = 0.0
    motivo: str = ""
    sesion: str | None = None
    texto: str = ""
    mensajes: str = ""
    quieta_tras_abort: bool | None = None  # None si no hubo abort
    renueva: float | None = None           # con límite de cupo: hora (epoch) en que OpenCode piensa reintentar

    @property
    def es_fallo(self) -> bool:
        """El límite de cupo no cuenta como fallo del worker (decisión 4)."""
        return self.estado not in ("terminada", "limite_cupo")


def hora_de_reintento(entrada: dict) -> float | None:
    """`next` (ms) de un reintento, en segundos. Solo sirve si está lejos: sin `retry-after` del servicio,
    OpenCode reintenta a los pocos segundos y eso no dice cuándo se renueva el cupo."""
    n = entrada.get("next")
    if isinstance(n, bool) or not isinstance(n, (int, float)):
        return None
    falta = n / 1000 - time.time()
    return n / 1000 if 300 <= falta <= 2 * 86400 else None


def a_json(texto):
    try:
        return json.loads(texto)
    except (ValueError, TypeError):
        return None


def texto_asistente(crudo: str) -> str:
    d = a_json(crudo)
    trozos = []
    if isinstance(d, list):
        for m in d:
            info = m.get("info", {}) if isinstance(m, dict) else {}
            if info.get("role") == "assistant":
                for p in m.get("parts", []) or []:
                    if isinstance(p, dict) and p.get("type") == "text":
                        trozos.append(p.get("text", ""))
    return "\n".join(trozos)


# Herramienta de OpenCode -> lo que se le dice a quien mira el monitor
ACCIONES = {"read": "leyendo", "edit": "editando", "multiedit": "editando", "write": "escribiendo",
            "patch": "editando", "apply_patch": "editando", "bash": "ejecutando un comando",
            "grep": "buscando en el código", "glob": "buscando archivos", "list": "mirando carpetas"}
LARGO_RUTA = 120


def _ruta_visible(ruta, raiz: str | None) -> str | None:
    """La ruta dentro de la carpeta de trabajo; si cae fuera, solo el nombre del archivo."""
    if not isinstance(ruta, str) or not ruta:
        return None
    limpia = "".join(c for c in ruta if c.isprintable()).replace("\\", "/")
    base = str(raiz).replace("\\", "/").rstrip("/") + "/" if raiz else None
    if base and limpia.startswith(base):
        limpia = limpia[len(base):]
    elif limpia.startswith(("/", "~")) or ":" in limpia or ".." in limpia.split("/"):
        limpia = limpia.rstrip("/").rsplit("/", 1)[-1]
    return limpia[-LARGO_RUTA:] or None


def paso_actual(crudo: str, raiz: str | None = None) -> dict | None:
    """Qué está haciendo el agente: acción, archivo y cuántas herramientas usó.

    Solo metadatos: nunca el texto del agente, el contenido de archivos ni los comandos.
    """
    d = a_json(crudo)
    if not isinstance(d, list):
        return None
    accion, archivo, pasos = "pensando", None, 0
    for m in d:
        info = m.get("info") if isinstance(m, dict) else None
        if not isinstance(info, dict) or info.get("role") != "assistant":
            continue
        for p in m.get("parts") or []:
            tipo = p.get("type") if isinstance(p, dict) else None
            if tipo == "tool":
                pasos += 1
                nombre = p.get("tool")
                accion = ACCIONES.get(nombre, "usando una herramienta") if isinstance(nombre, str) \
                    else "usando una herramienta"
                estado = p.get("state")
                entrada = estado.get("input") if isinstance(estado, dict) else None
                entrada = entrada if isinstance(entrada, dict) else {}
                archivo = _ruta_visible(entrada.get("filePath") or entrada.get("path"), raiz)
            elif tipo == "reasoning":
                accion, archivo = "pensando", None
            elif tipo == "text":
                accion, archivo = "respondiendo", None
    return {"accion": accion, "archivo": archivo, "pasos": pasos}


def error_del_asistente(crudo: str) -> str:
    """Texto del error que OpenCode anota en un mensaje del asistente, o ''."""
    d = a_json(crudo)
    if isinstance(d, list):
        for m in reversed(d):
            info = m.get("info", {}) if isinstance(m, dict) else {}
            if info.get("role") == "assistant" and info.get("error"):
                return json.dumps(info["error"], ensure_ascii=False)[:400]
    return ""


# Campo de OpenCode (info.tokens) -> nombre en la pizarra
CAMPOS_TOKENS = {("input",): "entrada", ("output",): "salida", ("reasoning",): "razonamiento",
                 ("cache", "read"): "cache_lectura", ("cache", "write"): "cache_escritura"}


def tokens_de(crudo: str) -> dict | None:
    """Tokens de la sesión, sumados entre los mensajes del asistente. None si OpenCode no los informa.

    Todo en cero también es None: un modelo que contestó no pudo gastar cero, así que es un dato que falta.
    """
    d = a_json(crudo)
    total: dict = {}
    for m in d if isinstance(d, list) else []:
        info = m.get("info") if isinstance(m, dict) else None
        if not isinstance(info, dict) or info.get("role") != "assistant":
            continue
        for camino, nombre in CAMPOS_TOKENS.items():
            v = info.get("tokens")
            for paso in camino:
                v = v.get(paso) if isinstance(v, dict) else None
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
                total[nombre] = total.get(nombre, 0) + int(v)
    return total if any(total.values()) else None


def sumar_tokens(a: dict | None, b: dict | None) -> dict | None:
    """Suma lo conocido; None solo si no se conoce ninguno."""
    if not a or not b:
        return dict(a or b or {}) or None
    return {k: a.get(k, 0) + b.get(k, 0) for k in CAMPOS_TOKENS.values() if k in a or k in b}


def modelos_de(datos) -> list[str]:
    """'proveedor/modelo' de las formas de respuesta conocidas (V3)."""
    encontrados = []
    if isinstance(datos, dict):
        for clave in ("providers", "all"):
            for p in datos.get(clave) or []:
                if not isinstance(p, dict):
                    continue
                mods = p.get("models", {})
                ids = mods.keys() if isinstance(mods, dict) else [m.get("id", "?") for m in mods if isinstance(m, dict)]
                encontrados += [f"{p.get('id', '?')}/{m}" for m in ids]
    return sorted(set(encontrados))


@dataclass
class ClienteOpenCode:
    url: str
    clave: str = field(default="", repr=False)  # nunca aparece en repr ni en errores
    usuario: str = "opencode"
    vpn: bool = False
    reloj: object = time.monotonic
    dormir: object = time.sleep
    arranque_s: float = 60.0  # systemd da por arrancado `opencode serve` antes de que escuche
    sin_red: bool = field(default=False, init=False, repr=False)  # la última llamada no tuvo respuesta

    def __post_init__(self):
        self.url = self.url.rstrip("/")
        try:
            host = urlsplit(self.url).hostname
        except ValueError:
            host = None
        if not host:
            raise ErrorApi("la dirección de OpenCode no es válida")
        if host not in HOSTS_LOCALES and not self.vpn:
            raise ErrorApi(f"la API de OpenCode apunta a {host}: solo se admite 127.0.0.1 (T7)")

    # --- HTTP -----------------------------------------------------------
    def pedir(self, metodo: str, ruta: str, cuerpo=None, espera: float = 30):
        """(código, texto). Código None si no hubo respuesta (red, tiempo)."""
        datos = None if cuerpo is None else json.dumps(cuerpo).encode()
        req = urllib.request.Request(self.url + ruta, data=datos, method=metodo)
        req.add_header("Accept", "application/json")
        if datos is not None:
            req.add_header("Content-Type", "application/json")
        if self.clave:
            token = base64.b64encode(f"{self.usuario}:{self.clave}".encode()).decode()
            req.add_header("Authorization", "Basic " + token)
        try:
            with urllib.request.urlopen(req, timeout=espera) as r:
                self.sin_red = False
                return r.status, r.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            self.sin_red = False
            return e.code, e.read().decode("utf-8", errors="replace")
        except Exception as e:  # red, tiempo, conexión rechazada
            self.sin_red = True
            return None, e.__class__.__name__

    # --- Llamadas ----------------------------------------------------------
    def listar_modelos(self) -> list[str]:
        for ruta in ("/config/providers", "/provider"):
            codigo, texto = self.pedir("GET", ruta)
            if codigo == 401:
                raise ErrorApi("OpenCode rechazó la clave (401)")
            if codigo is None:
                raise ErrorApi(f"no se pudo hablar con OpenCode en {self.url}: {texto}")
            if codigo == 200:
                modelos = modelos_de(a_json(texto))
                if modelos:
                    return modelos
        raise ErrorApi("OpenCode respondió, pero sin una lista de modelos reconocible")

    def version(self) -> str | None:
        """Versión que dice el servidor (GET /global/health), o None si no la da.

        Sin verificar en el OpenCode real: si la ruta o la forma no existen, devuelve None y no pasa nada.
        """
        codigo, texto = self.pedir("GET", "/global/health", espera=10)
        d = a_json(texto)
        v = d.get("version") if codigo == 200 and isinstance(d, dict) else None
        return v if isinstance(v, str) and v else None

    def abrir_sesion(self, titulo: str) -> str:
        limite = self.reloj() + self.arranque_s
        while True:
            codigo, texto = self.pedir("POST", "/session", {"title": titulo})
            if codigo is not None or self.reloj() >= limite:  # solo se espera si no contestó nadie
                break
            self.dormir(5)
        sid = (a_json(texto) or {}).get("id") if codigo == 200 and isinstance(a_json(texto), dict) else None
        if not sid:
            raise ErrorApi(f"no se pudo abrir la sesión (código {codigo})")
        return sid

    def enviar(self, sid: str, modelo: str, texto: str):
        prov, mod = modelo.split("/", 1)
        cuerpo = {"model": {"providerID": prov, "modelID": mod}, "parts": [{"type": "text", "text": texto}]}
        return self.pedir("POST", f"/session/{sid}/prompt_async", cuerpo)

    def estado_de(self, sid: str):
        """(ocupada, entrada de /session/status). `ocupada` es None si no se entiende la respuesta."""
        codigo, texto = self.pedir("GET", "/session/status", espera=10)
        d = a_json(texto)
        if codigo != 200 or not isinstance(d, dict):
            return None, None
        v = d.get(sid)
        if v is None:
            return False, None
        tipo = v.get("type") if isinstance(v, dict) else v
        return str(tipo).lower() not in INACTIVA, v

    def ocupada(self, sid: str):
        """True si trabaja, False si está quieta, None si no se entiende la respuesta."""
        return self.estado_de(sid)[0]

    def mensajes(self, sid: str) -> str:
        codigo, texto = self.pedir("GET", f"/session/{sid}/message", espera=15)
        return texto if codigo == 200 else ""

    def abortar(self, sid: str, intentos: int = 10) -> bool:
        """Cancela y comprueba que la sesión quedó quieta. False si sigue ocupada o no se sabe."""
        self.pedir("POST", f"/session/{sid}/abort")
        for _ in range(intentos):
            self.dormir(1)
            if self.ocupada(sid) is False:
                return True
        return False

    # --- Una tarea con dos relojes ------------------------------------------
    def correr_tarea(self, texto: str, modelo: str, limites: Limites | None = None,
                     frases_cupo: list[str] | None = None, titulo: str = "capataz",
                     al_abrir=None) -> ResultadoTarea:
        """`al_abrir(sid)` se llama con el id de la sesión recién abierta, antes de mandar la tarea."""
        lim = limites or Limites()
        frases = [f.lower() for f in (frases_cupo or [])]

        def hay_cupo(t: str) -> bool:
            bajo = t.lower()
            return any(f in bajo for f in frases)

        sid = self.abrir_sesion(titulo)
        if al_abrir:
            al_abrir(sid)
        codigo, cuerpo = self.enviar(sid, modelo, texto)
        if codigo is None:
            return ResultadoTarea("sin_conexion", 0.0, "no se pudo enviar la tarea: el servidor no responde", sid,
                                  quieta_tras_abort=False)
        if codigo not in (200, 202, 204):
            estado = "limite_cupo" if hay_cupo(cuerpo or "") else "error"
            return ResultadoTarea(estado, 0.0, f"no se pudo enviar la tarea (código {codigo})", sid)

        inicio = ultimo_cambio = self.reloj()
        huella, vio_ocupada, caido_desde = "", False, None

        def cierre(estado, motivo, crudo, abortar=False) -> ResultadoTarea:
            quieta = self.abortar(sid) if abortar else None
            if quieta is False:
                motivo += " (la sesión sigue ocupada tras cancelar)"
            return ResultadoTarea(estado, round(self.reloj() - inicio, 1), motivo, sid,
                                  texto_asistente(crudo), crudo, quieta)

        try:
            while True:
                self.dormir(lim.sondeo_s)
                ahora = self.reloj()
                crudo = self.mensajes(sid)
                h = hashlib.sha256(crudo.encode()).hexdigest()
                if h != huella:
                    huella, ultimo_cambio = h, ahora
                    observador = getattr(self, "observador", None)
                    if observador:  # para el monitor; nunca decide nada
                        observador(crudo)
                oc, entrada = self.estado_de(sid)
                if self.sin_red:
                    caido_desde = ahora if caido_desde is None else caido_desde
                    if ahora - caido_desde >= lim.sin_conexion_s:  # no se aborta: no hay con quién hablar
                        return ResultadoTarea("sin_conexion", round(ahora - inicio, 1),
                                              f"{round(lim.sin_conexion_s)} s sin respuesta del servidor", sid,
                                              quieta_tras_abort=False)
                    continue
                caido_desde = None
                # Sin cupo, OpenCode no escribe ningún mensaje: reintenta callado y solo lo dice en el estado.
                if isinstance(entrada, dict) and entrada.get("type") == "retry":
                    accion = entrada.get("action")
                    accion = accion if isinstance(accion, dict) else {}
                    if accion.get("reason") in REINTENTO_POR_CUPO or hay_cupo(json.dumps(entrada, ensure_ascii=False)):
                        res = cierre("limite_cupo", "OpenCode avisó de un límite de cupo: "
                                     f"{str(entrada.get('message'))[:200]}", crudo, abortar=True)
                        res.renueva = hora_de_reintento(entrada)
                        return res
                vio_ocupada = vio_ocupada or bool(oc)
                if oc is False:  # volver a leer: el último mensaje pudo llegar justo después de la lectura anterior
                    crudo = self.mensajes(sid)
                    if hashlib.sha256(crudo.encode()).hexdigest() != huella:
                        huella, ultimo_cambio = hashlib.sha256(crudo.encode()).hexdigest(), ahora

                if hay_cupo(crudo):
                    return cierre("limite_cupo", "OpenCode avisó de un límite de cupo", crudo, abortar=oc is not False)
                error = error_del_asistente(crudo)
                if error:
                    return cierre("error", f"OpenCode informó un error: {error}", crudo, abortar=oc is not False)
                estable = ahora - ultimo_cambio >= 2 * lim.sondeo_s
                if oc is False and (vio_ocupada or ahora - inicio > 15) and (texto_asistente(crudo) or estable and vio_ocupada):
                    return cierre("terminada", "", crudo)
                if ahora - inicio >= lim.total_s:
                    return cierre("tiempo_agotado", f"pasaron {round(lim.total_s)} s", crudo, abortar=True)
                if ahora - ultimo_cambio >= lim.inactividad_s:
                    return cierre("sin_actividad", f"{round(lim.inactividad_s)} s sin novedades: ¿permiso pendiente?",
                                  crudo, abortar=True)
        except BaseException as e:
            if not isinstance(e, Exception):   # detenido desde fuera: la sesión no debe seguir trabajando
                self.abortar(sid)
            raise


def cliente_desde_ficha(ruta_ficha, nombre: str | None = None, cualquiera: bool = False, **extra):
    """Arma el cliente con el agente opencode activo de la ficha. Devuelve (cliente, agente).

    Lee la clave del archivo que dice la ficha; en Linux exige que solo la pueda leer su dueño (T7).
    """
    import os
    import stat
    from pathlib import Path

    from .ficha import A_PEDIDO, HERRAMIENTAS, leer_toml, validar_ficha
    from .comun import Resultado

    ruta = Path(ruta_ficha)
    chequeo = validar_ficha(ruta)
    if chequeo.errores:
        raise ErrorApi("la ficha tiene errores (corre `validar`): " + chequeo.errores[0])
    # `cualquiera`: también apagado o quitado del proyecto; solo para preguntar qué modelos ofrece su servidor
    datos = leer_toml(ruta, Resultado(), {"alias": {}, "fichas": {}} if cualquiera else None)
    candidatos = [a for a in datos["agente"] if (cualquiera or a["estado"] == "activo") and a["herramienta"] in (*HERRAMIENTAS, *([A_PEDIDO] if nombre else []))
                  and (nombre is None or a["nombre"] == nombre)]
    if not candidatos:
        raise ErrorApi("no hay un agente opencode activo" + (f" llamado «{nombre}»" if nombre else "") + " en la ficha")
    agente = candidatos[0]
    archivo = Path(os.path.expanduser(agente["clave_api_archivo"]))
    try:
        modo = archivo.stat().st_mode
        clave = archivo.read_text(encoding="utf-8").strip()
    except OSError as e:
        raise ErrorApi(f"no se pudo leer el archivo de la clave ({e.__class__.__name__})")
    if os.name == "posix" and modo & (stat.S_IRWXG | stat.S_IRWXO):
        raise ErrorApi("el archivo de la clave debe tener permisos 600 (solo su dueño)")
    if agente["herramienta"] == A_PEDIDO:
        from .claude_code import ClienteClaude
        return ClienteClaude(agente["api"], clave), agente
    return ClienteOpenCode(agente["api"], clave, vpn=agente.get("vpn") is True, **extra), agente
