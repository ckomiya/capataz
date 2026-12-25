"""`capataz puente`: presta el OpenCode de esta máquina (la laptop) al capataz de la Pi.

Arranca dos `opencode serve` (worker que solo edita, revisor que no toca nada) y el servicio de carpeta, todos en
127.0.0.1 y con una clave propia, y abre un túnel SSH hacia la Pi. La conexión la inicia esta máquina: la Pi no
recibe ningún acceso a ella. Ctrl+C lo cierra todo. La clave se guarda en un archivo y nunca se imprime.
"""
from __future__ import annotations

import base64
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from . import carpeta as _carpeta
from .claude_code import MAX_PEDIDO, Corredor
from .opencode_api import ClienteOpenCode, a_json, INACTIVA
from .permisos import como_variable, revisor_como_variable
from .trabajo import vaciar

# (puerto en esta máquina, puerto en la Pi). Los de la Pi son los de la ficha.
PUERTOS = {"worker": (4196, 4098), "revisor": (4197, 4099), "carpeta": (4198, 4100)}
SECRETA = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|OPENCODE", re.IGNORECASE)


class ErrorPuente(Exception):
    pass


def leer_o_crear_clave(base: Path) -> str:
    ruta = base / "clave"
    if not ruta.exists():
        base.mkdir(parents=True, exist_ok=True)
        with open(ruta, "x", encoding="ascii") as f:
            os.chmod(ruta, 0o600)
            f.write(secrets.token_urlsafe(32))
    return ruta.read_text(encoding="ascii").strip()


def entorno_opencode(base: Path, clave: str, permiso: str) -> dict:
    """Sin las claves que haya en la sesión de Windows y con datos de OpenCode aparte de los tuyos."""
    env = {k: v for k, v in os.environ.items() if not SECRETA.search(k)}
    env.update({"OPENCODE_SERVER_PASSWORD": clave, "OPENCODE_PERMISSION": permiso,
                "OPENCODE_DISABLE_PROJECT_CONFIG": "1"})   # sin plugins ni configuración que traiga el proyecto
    for nombre, carpeta in (("XDG_DATA_HOME", "datos"), ("XDG_CONFIG_HOME", "config"),
                            ("XDG_STATE_HOME", "estado"), ("XDG_CACHE_HOME", "cache")):
        env[nombre] = str(base / "opencode" / carpeta)
    return env


def abortar_ocupadas(cliente: ClienteOpenCode) -> None:
    """Antes de cambiar la carpeta: una sesión de un intento cortado no debe seguir escribiendo en ella."""
    codigo, texto = cliente.pedir("GET", "/session/status", espera=10)
    d = a_json(texto)
    if codigo != 200 or not isinstance(d, dict):
        return
    for sid, v in d.items():
        tipo = v.get("type") if isinstance(v, dict) else v
        if str(tipo).lower() not in INACTIVA and re.fullmatch(r"[A-Za-z0-9_-]+", sid):
            cliente.abortar(sid)


def servidor_carpeta(puerto: int, trabajo: Path, clave: str, antes_de_cambiar=lambda: None,
                     claude: Corredor | None = None) -> HTTPServer:
    esperado = "Basic " + base64.b64encode(f"opencode:{clave}".encode()).decode()

    recibida = False  # hasta que la Pi mande una carpeta, la de aquí no sirve: el puente la vacía al arrancar

    class Manejador(BaseHTTPRequestHandler):
        timeout = 60

        def log_message(self, *args):  # sin ruido en la ventana
            pass

        def _responder(self, codigo: int, cuerpo: bytes = b"") -> None:
            self.send_response(codigo)
            self.send_header("Content-Length", str(len(cuerpo)))
            self.end_headers()
            self.wfile.write(cuerpo)

        def _permitido(self) -> bool:
            if not hmac.compare_digest(self.headers.get("Authorization", "").encode(), esperado.encode()):
                self._responder(401)
                return False
            return True

        def _json(self, datos: dict) -> None:
            self._responder(200, json.dumps(datos).encode("utf-8"))

        def _tarea_claude(self) -> str | None:
            """El id de /claude/<id>, o None si la ruta no es esa."""
            m = re.fullmatch(r"/claude/([0-9a-f]{1,32})", self.path)
            return m.group(1) if m and claude is not None else None

        def do_POST(self):
            if not self._permitido():
                return
            if self.path != "/claude":
                return self._responder(404)
            if claude is None:
                return self._responder(501)
            try:
                largo = int(self.headers.get("Content-Length", ""))
                if not 0 < largo <= MAX_PEDIDO:
                    return self._responder(413)
                pedido = json.loads(self.rfile.read(largo))["pedido"]
                if not recibida or not isinstance(pedido, str):
                    return self._responder(409)
                ident = claude.empezar(pedido)
            except (ValueError, KeyError, TypeError, OSError):
                return self._responder(400)
            if ident is None:
                return self._responder(409)
            self._json({"id": ident})

        def do_DELETE(self):
            if not self._permitido():
                return
            ident = self._tarea_claude()
            if ident is None:
                return self._responder(404)
            if ident == claude.ident and not claude.abortar():
                return self._responder(500)
            self._json({})

        def do_GET(self):
            if not self._permitido():
                return
            if self.path == "/claude":  # la Pi pregunta si aquí hay Claude Code
                return self._json({"disponible": claude is not None})
            ident = self._tarea_claude()
            if ident is not None:
                estado = claude.estado(ident)
                return self._json(estado) if estado else self._responder(404)
            if self.path != "/carpeta":
                return self._responder(404)
            if not recibida:  # el puente se reinició a media tarea: devolver esto borraría el proyecto
                return self._responder(409)
            try:
                datos, _ = _carpeta.empaquetar(trabajo)
            except (_carpeta.ErrorCarpeta, OSError):
                return self._responder(500)
            self._responder(200, datos)

        def do_PUT(self):
            nonlocal recibida
            if not self._permitido():
                return
            if self.path != "/carpeta":
                return self._responder(404)
            try:
                largo = int(self.headers.get("Content-Length", ""))
                if not 0 < largo <= _carpeta.MAX_PAQUETE:
                    return self._responder(413)
                archivos = _carpeta.leer_paquete(self.rfile.read(largo))
                antes_de_cambiar()
                recibida = False
                vaciar(trabajo)
                _carpeta.aplicar(archivos, trabajo)
                recibida = True
            except (ValueError, _carpeta.ErrorCarpeta, OSError):
                return self._responder(400)
            self._responder(200)

    return HTTPServer(("127.0.0.1", puerto), Manejador)


def orden_ssh(destino: str, llave: Path) -> list[str]:
    if destino.startswith("-") or any(c.isspace() for c in destino) or "@" not in destino:
        raise ErrorPuente("--pi debe ser usuario@direccion, por ejemplo puente@192.168.1.50")
    orden = ["ssh", "-N", "-i", str(llave), "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
             "-o", "StrictHostKeyChecking=yes", "-o", "ExitOnForwardFailure=yes",
             "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3"]
    for local, remoto in PUERTOS.values():
        orden += ["-R", f"127.0.0.1:{remoto}:127.0.0.1:{local}"]
    return orden + [destino]


def preparar(base: Path, llave: Path) -> str:
    """Crea la clave del puente y la llave SSH si faltan. Devuelve los pasos que siguen."""
    leer_o_crear_clave(base)
    if not llave.exists():
        llave.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "capataz-puente", "-f", str(llave)],
                           check=False)
        if r.returncode != 0:
            raise ErrorPuente("ssh-keygen no pudo crear la llave")
    return (f"Listo. Copia a la Pi la llave pública y la clave del puente (cambia la dirección):\n"
            f'  scp "{llave}.pub" ckomiya@DIRECCION_PI:puente.pub\n'
            f'  scp "{base / "clave"}" ckomiya@DIRECCION_PI:puente_clave\n'
            f"Y en la Pi:  sudo sh /home/capataz/capataz/scripts/pi/alta_puente.sh puente.pub puente_clave")


def _matar(proceso: subprocess.Popen) -> None:
    """Solo procesos que arrancó el puente. En Windows opencode.cmd deja hijos: se cierra el árbol."""
    if proceso.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proceso.pid)], capture_output=True, check=False)
    else:
        proceso.terminate()
    try:
        proceso.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proceso.kill()


def correr(base: Path, llave: Path, destino: str, opencode: str) -> int:
    ssh = orden_ssh(destino, llave)
    if not llave.exists():
        raise ErrorPuente(f"no existe la llave {llave}: corre primero `capataz puente preparar`")
    programa = shutil.which(opencode)
    if not programa:
        raise ErrorPuente(f"no encuentro OpenCode en {opencode}: indícalo con --opencode")
    clave = leer_o_crear_clave(base)
    version = subprocess.run([programa, "--version"], capture_output=True, text=True, check=False,
                             env=entorno_opencode(base / "version", clave, revisor_como_variable())).stdout.strip()
    if not version.startswith("1.19."):
        raise ErrorPuente(f"este OpenCode es «{version or '?'}» y el capataz necesita 1.19.x (usa --opencode)")

    registros = base / "registros"
    registros.mkdir(parents=True, exist_ok=True)
    procesos, archivos = [], []
    servidor = claude = None
    try:
        for rol, permiso in (("worker", como_variable([])), ("revisor", revisor_como_variable())):
            carpeta = base / f"carpeta-{rol}"
            vaciar(carpeta)
            registro = open(registros / f"{rol}.log", "ab")
            archivos.append(registro)
            procesos.append(subprocess.Popen(
                [programa, "serve", "--hostname", "127.0.0.1", "--port", str(PUERTOS[rol][0])], cwd=carpeta,
                env=entorno_opencode(base / rol, clave, permiso),  # datos aparte: juntos chocan
                stdout=registro, stderr=subprocess.STDOUT))
        for rol, p in zip(("worker", "revisor"), procesos):
            cliente = ClienteOpenCode(f"http://127.0.0.1:{PUERTOS[rol][0]}", clave)
            for _ in range(60):
                if p.poll() is not None:
                    raise ErrorPuente(f"OpenCode ({rol}) se cerró: mira {registros / (rol + '.log')}")
                if cliente.pedir("GET", "/session/status", espera=5)[0] == 200:
                    break
                time.sleep(1)
            else:
                raise ErrorPuente(f"OpenCode ({rol}) no responde: mira {registros / (rol + '.log')}")
        worker = ClienteOpenCode(f"http://127.0.0.1:{PUERTOS['worker'][0]}", clave)
        programa_claude = shutil.which("claude")
        if programa_claude:
            claude = Corredor(programa_claude, base / "carpeta-worker", _matar)
            print("Claude Code encontrado: disponible a pedido (usa tu sesión y tu plan).")
        else:
            print("Sin Claude Code en esta máquina: no estará disponible a pedido.")

        def antes_de_cambiar():
            if claude is not None:
                claude.abortar()
            abortar_ocupadas(worker)

        servidor = servidor_carpeta(PUERTOS["carpeta"][0], base / "carpeta-worker", clave, antes_de_cambiar, claude)
        threading.Thread(target=servidor.serve_forever, daemon=True).start()

        print(f"OpenCode {version} listo. Abriendo el túnel a {destino}. Déjalo abierto; Ctrl+C para cerrar.")
        tunel = None
        while True:
            if any(p.poll() is not None for p in procesos[:2]):
                raise ErrorPuente(f"OpenCode se cerró: mira {registros}")
            if tunel is None or tunel.poll() is not None:
                if tunel is not None:
                    print("El túnel se cortó; reintento en 10 s. Si arriba dice «remote port forwarding failed», la Pi "
                          "aún guarda la conexión anterior: no hagas nada, se libera sola en un minuto.")
                    time.sleep(10)
                    procesos.remove(tunel)
                tunel = subprocess.Popen(ssh)
                procesos.append(tunel)
            time.sleep(2)
    except KeyboardInterrupt:
        print("\nPuente cerrado.")
        return 0
    finally:
        if servidor is not None:
            servidor.shutdown()
            servidor.server_close()
        if claude is not None:
            claude.abortar()
        for p in procesos:
            _matar(p)
        for f in archivos:
            f.close()
