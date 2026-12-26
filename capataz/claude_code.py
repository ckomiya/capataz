"""Claude Code «a pedido»: un worker que corre en la laptop y solo se usa cuando Chris lo elige por Telegram.

En la laptop, `Corredor` lanza `claude -p` sobre la carpeta del worker, con la sesión de Claude Code de ese usuario
(su plan, nunca una API key) y sin más herramientas que leer y editar. En la Pi, `ClienteClaude` le pide la tarea
por el servicio de carpeta del puente y habla como un `ClienteOpenCode`. La Pi no ve ni guarda ese login.
"""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from .opencode_api import ErrorApi, Limites, ResultadoTarea

MODELO = "sonnet"
HERRAMIENTAS_CLAUDE = "Read,Edit,Write,Glob,Grep"
MAX_PEDIDO = 1_000_000
AJENAS = (".claude", ".mcp.json")  # configuración del proyecto que Claude Code no debe ver
CUPO = re.compile(r"usage limit|rate.?limit|hit your .{0,30}limit|limit reached|limit will reset", re.IGNORECASE)
NOTA = ("\n\nNo puedes ejecutar comandos: no intentes correr las pruebas, las corre el capataz después. "
        "Solo lee y edita archivos de la carpeta actual.")


def entorno_claude(entorno: dict | None = None) -> dict:
    """Sin claves ni nada que mande la cuenta a otro lado: solo vale el login del plan."""
    from .puente import SECRETA
    origen = os.environ if entorno is None else entorno
    return {k: v for k, v in origen.items()
            if not SECRETA.search(k) and not k.upper().startswith(("ANTHROPIC_", "CLAUDE_CODE_USE_"))}


def orden_claude(programa: str) -> list[str]:
    return [programa, "-p", "--model", MODELO, "--tools", HERRAMIENTAS_CLAUDE, "--permission-mode", "acceptEdits",
            "--safe-mode", "--strict-mcp-config", "--no-session-persistence", "--output-format", "json"]


def leer_salida(salida: str, codigo: int) -> dict:
    """La respuesta de `claude -p --output-format json`, reducida a lo que la Pi necesita."""
    try:
        d = json.loads(salida)
    except ValueError:
        d = None
    if not isinstance(d, dict):
        estado = "limite_cupo" if CUPO.search(salida) else "error"
        return {"estado": estado, "texto": "", "motivo": f"Claude Code terminó con código {codigo} sin respuesta",
                "tokens": None}
    uso = d.get("usage") if isinstance(d.get("usage"), dict) else {}
    tokens = {"input": uso.get("input_tokens"), "output": uso.get("output_tokens"),
              "cache": {"read": uso.get("cache_read_input_tokens"), "write": uso.get("cache_creation_input_tokens")}}
    texto = str(d.get("result") or "")
    if codigo == 0 and not d.get("is_error"):
        return {"estado": "terminada", "texto": texto, "motivo": "", "tokens": tokens}
    cupo = d.get("api_error_status") == 429 or CUPO.search(texto)
    return {"estado": "limite_cupo" if cupo else "error", "texto": "",
            "motivo": f"Claude Code: {texto[:200] or d.get('subtype') or codigo}", "tokens": tokens}


class Corredor:
    """Una tarea de Claude Code a la vez, sobre `carpeta`."""

    def __init__(self, programa: str, carpeta: Path, matar):
        self.programa, self.carpeta, self.matar = programa, Path(carpeta), matar
        self.ident: str | None = None
        self.resultado: dict | None = None
        self.proceso = None
        self.hilo: threading.Thread | None = None

    def ocupado(self) -> bool:
        return self.hilo is not None and self.hilo.is_alive()

    def empezar(self, pedido: str) -> str | None:
        """Id de la tarea, o None si ya hay una corriendo."""
        if self.ocupado():
            return None
        aparte = Path(tempfile.mkdtemp(prefix="capataz-aparte-"))
        for nombre in AJENAS:
            if (self.carpeta / nombre).exists():
                shutil.move(str(self.carpeta / nombre), str(aparte / nombre))
        try:
            self.proceso = subprocess.Popen(
                orden_claude(self.programa), cwd=self.carpeta, env=entorno_claude(), stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError:
            self._devolver(aparte)
            raise
        self.ident, self.resultado = secrets.token_hex(8), None
        self.hilo = threading.Thread(target=self._esperar, args=(self.proceso, pedido, aparte), daemon=True)
        self.hilo.start()
        return self.ident

    def _devolver(self, aparte: Path) -> None:
        for nombre in AJENAS:
            if (aparte / nombre).exists():
                destino = self.carpeta / nombre
                if destino.is_dir():
                    shutil.rmtree(destino, ignore_errors=True)
                elif destino.exists():
                    destino.unlink()
                shutil.move(str(aparte / nombre), str(destino))
        shutil.rmtree(aparte, ignore_errors=True)

    def _esperar(self, proceso, pedido: str, aparte: Path) -> None:
        try:
            salida, _ = proceso.communicate(pedido.encode("utf-8"))
            resultado = leer_salida((salida or b"").decode("utf-8", "replace"), proceso.returncode)
        except (OSError, ValueError) as e:
            resultado = {"estado": "error", "texto": "", "motivo": e.__class__.__name__, "tokens": None}
        try:
            self._devolver(aparte)
        finally:
            self.resultado = resultado

    def estado(self, ident: str) -> dict | None:
        if ident != self.ident:
            return None
        return self.resultado or {"estado": "ocupado"}

    def abortar(self) -> bool:
        """Mata la tarea en curso, si la hay. True si ya no queda nada escribiendo."""
        if not self.ocupado():
            return True
        self.matar(self.proceso)
        self.hilo.join(timeout=30)
        return not self.ocupado()


class ClienteClaude:
    """Lo que el lote usa de un worker (`correr_tarea` y `abortar`), contra el Corredor del puente."""

    def __init__(self, url: str, clave: str, reloj=time.monotonic, dormir=time.sleep):
        self.url, self.clave, self.reloj, self.dormir = url.rstrip("/"), clave, reloj, dormir
        self._auth = "Basic " + base64.b64encode(f"opencode:{clave}".encode()).decode()

    def pedir(self, metodo: str, ruta: str, cuerpo: dict | None = None, espera: float = 60):
        """(código, diccionario). Código None si nadie contesta."""
        datos = None if cuerpo is None else json.dumps(cuerpo).encode("utf-8")
        req = urllib.request.Request(self.url + ruta, data=datos, method=metodo)
        req.add_header("Authorization", self._auth)
        try:
            with urllib.request.urlopen(req, timeout=espera) as r:
                d = json.loads(r.read() or b"{}")
                return r.status, d if isinstance(d, dict) else {}
        except urllib.error.HTTPError as e:
            return e.code, {}
        except Exception:  # red, tiempo, respuesta cortada
            return None, {}

    def disponibilidad(self) -> str:
        """«disponible», «sin_claude», «apagado» (el puente no contesta) o «» (puente viejo u otra respuesta)."""
        codigo, d = self.pedir("GET", "/claude", espera=5)
        if codigo is None:
            return "apagado"
        if codigo != 200 or not isinstance(d.get("disponible"), bool):
            return ""
        return "disponible" if d["disponible"] else "sin_claude"

    def abortar(self, sid: str) -> bool:
        return self.pedir("DELETE", f"/claude/{sid}")[0] == 200

    def correr_tarea(self, texto: str, modelo: str, limites: Limites | None = None,
                     frases_cupo: list[str] | None = None, titulo: str = "capataz",
                     al_abrir=None) -> ResultadoTarea:
        lim = limites or Limites()
        codigo, d = self.pedir("POST", "/claude", {"pedido": texto + NOTA})
        sid = d.get("id")
        if codigo != 200 or not sid:
            raise ErrorApi(f"el puente no pudo arrancar Claude Code (código {codigo})")
        if al_abrir:
            al_abrir(sid)
        inicio, caido_desde = self.reloj(), None
        try:
            return self._seguir(sid, lim, inicio, caido_desde)
        except BaseException as e:
            if not isinstance(e, Exception):   # detenido desde fuera: que no siga escribiendo
                self.abortar(sid)
            raise

    def _seguir(self, sid: str, lim: Limites, inicio: float, caido_desde) -> ResultadoTarea:
        while True:
            self.dormir(lim.sondeo_s)
            ahora = self.reloj()
            codigo, d = self.pedir("GET", f"/claude/{sid}")
            segundos = round(ahora - inicio, 1)
            if codigo is None:
                caido_desde = ahora if caido_desde is None else caido_desde
                if ahora - caido_desde >= lim.sin_conexion_s:
                    return ResultadoTarea("sin_conexion", segundos, "el puente no responde", sid,
                                          quieta_tras_abort=False)
                continue
            caido_desde = None
            if codigo != 200:  # el puente se reinició: la tarea se perdió
                return ResultadoTarea("error", segundos, f"el puente ya no tiene la tarea (código {codigo})", sid)
            if d.get("estado") != "ocupado":
                tokens = d.get("tokens")
                mensajes = json.dumps([{"info": {"role": "assistant", "tokens": tokens}}]) if tokens else ""
                return ResultadoTarea(str(d.get("estado") or "error"), segundos, str(d.get("motivo") or ""), sid,
                                      str(d.get("texto") or ""), mensajes)
            if ahora - inicio >= lim.total_s:
                return ResultadoTarea("tiempo_agotado", segundos, f"pasaron {round(lim.total_s)} s", sid,
                                      quieta_tras_abort=self.abortar(sid))
