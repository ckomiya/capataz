"""Respaldo entre máquinas: cambio de agente, envío de la carpeta y puente."""
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import io
import threading
import time
from pathlib import Path

import pytest

from capataz import carpeta as cp
from capataz import puente
from capataz.lote import Agente
from capataz.opencode_api import ClienteOpenCode, ErrorApi, Limites, ResultadoTarea
from capataz.revisor import Revision
from capataz.turnos import Turnos

from test_lote import (Revisor, Worker, accion_buena, estados, montar, paquete, repo,  # noqa: F401
                       revisar_con)

enlaces = pytest.mark.skipif(os.name == "nt", reason="crear enlaces pide permisos en Windows")


class Apagado(Worker):
    def correr_tarea(self, *a, **k):
        raise ErrorApi("no se pudo abrir la sesión (código None)")


class SinCupo(Worker):
    def correr_tarea(self, *a, **k):
        return ResultadoTarea("limite_cupo", motivo="cupo agotado", sesion="s", mensajes="")


class PuenteFalso:
    """Como el puente, pero la «laptop» es otra carpeta de este equipo, pasando por el mismo empaquetado."""

    def __init__(self, remota: Path):
        self.remota, self.envios = remota, 0

    def enviar(self, carpeta):
        datos, rutas = cp.empaquetar(carpeta, sin_permisos=True)
        shutil.rmtree(self.remota, ignore_errors=True)
        self.remota.mkdir()
        cp.aplicar(cp.leer_paquete(datos), self.remota)
        self.envios += 1
        return rutas

    def recibir(self, carpeta, enviados):
        datos, _ = cp.empaquetar(self.remota)
        cp.aplicar(cp.leer_paquete(datos), carpeta, enviados)


ACCIONES = {"T1": accion_buena("sumar3"), "T2": accion_buena("sumar4"), "T3": accion_buena("sumar5")}


def remoto(tmp_path):
    puente_falso = PuenteFalso(tmp_path / "laptop")
    trabajador = Worker(puente_falso.remota, ACCIONES)
    return Agente("laptop-worker", trabajador, puente_falso), trabajador


def registro(lote, evento):
    lineas = lote.p.ruta_registro.read_text(encoding="utf-8").splitlines()
    return [x for x in map(json.loads, lineas) if x["evento"] == evento]


@pytest.mark.parametrize("principal", [Apagado, SinCupo])
def test_si_el_principal_no_responde_o_no_tiene_cupo_sigue_en_la_otra_maquina(tmp_path, repo, paquete, principal):
    laptop, trabajador = remoto(tmp_path)
    lote, _ = montar(tmp_path, repo, paquete, {}, revisar=revisar_con("aprobado"))
    lote.agentes["worker"] = [Agente("pi-worker", principal(tmp_path / "trabajo")), laptop]
    assert lote.ejecutar() == "terminado"
    assert set(estados(lote).values()) == {"aprobada"}
    assert laptop.transporte.envios == 2, "el resto del lote sigue en la laptop"
    assert [x["a"] for x in registro(lote, "agente_cambiado")] == ["laptop-worker"]
    assert all(not t["fallos"] and t["agente_worker"] == "laptop-worker" for t in lote.p.estado["tareas"])


def test_sin_cupo_y_laptop_apagada_queda_pausado_por_cupo(tmp_path, repo, paquete):
    lote, _ = montar(tmp_path, repo, paquete, {})
    lote.agentes["worker"] = [Agente("pi-worker", SinCupo(tmp_path / "trabajo")),
                              Agente("laptop-worker", Apagado(tmp_path / "trabajo"), PuenteFalso(tmp_path / "l"))]
    assert lote.correr() == "pausado"
    assert lote.p.estado["pausa"]["evento"] == "pausa_por_cupo"
    assert not lote.p.estado["tareas"][0]["fallos"]


class ConError(Worker):
    def correr_tarea(self, *a, **k):
        return ResultadoTarea("error", motivo="el proveedor devolvió un error", sesion="s")


def test_si_el_ultimo_respaldo_falla_y_el_principal_no_tiene_cupo_se_pausa_sin_contar_fallo(tmp_path, repo, paquete):
    lote, _ = montar(tmp_path, repo, paquete, {})
    lote.agentes["worker"] = [Agente("a", SinCupo(tmp_path / "trabajo"), modelo="opencode/w"),
                              Agente("b", ConError(tmp_path / "trabajo"), modelo="opencode/w2")]
    assert lote.correr() == "pausado"
    pausa = lote.p.estado["pausa"]
    assert pausa["evento"] == "pausa_por_cupo" and pausa["respaldo_fallo"] is True
    assert not lote.p.estado["tareas"][0]["fallos"] and not registro(lote, "tarea_escalada")


def test_si_todos_fallan_sin_problema_de_cupo_la_tarea_escala_como_antes(tmp_path, repo, paquete):
    lote, _ = montar(tmp_path, repo, paquete, {})
    lote.agentes["worker"] = [Agente("a", ConError(tmp_path / "trabajo"), modelo="opencode/w"),
                              Agente("b", ConError(tmp_path / "trabajo"), modelo="opencode/w2")]
    assert lote.correr() == "terminado"
    assert estados(lote)["T1"] == "escalada"


def _revisor_mudo(intentos_vistos):
    def f(cliente, modelo, repo, base, cabeza, tarea, *a, intentos=3, **k):
        intentos_vistos.append((cliente.nombre, intentos))
        if cliente.nombre == "mudo":
            return Revision("escalar", "300 s sin novedades", estado_tarea="sin_actividad")
        if cliente.nombre == "sin_cupo":
            return Revision("pausa_cupo", "cupo", estado_tarea="limite_cupo")
        return Revision("aprobado", "", estado_tarea="terminada")
    return f


def _revisor_llamado(nombre):
    r = Revisor()
    r.nombre = nombre
    return r


def test_a_un_revisor_mudo_no_se_le_insiste_si_queda_otro(tmp_path, repo, paquete):
    vistos = []
    lote, _ = montar(tmp_path, repo, paquete, ACCIONES, revisar=_revisor_mudo(vistos))
    lote.agentes["revisor"] = [Agente("a", _revisor_llamado("mudo"), modelo="opencode/r1"),
                               Agente("b", _revisor_llamado("bueno"), modelo="opencode/r2")]
    assert lote.correr() == "terminado"
    assert vistos[:2] == [("mudo", 1), ("bueno", 3)]  # el último sí tiene sus 3 intentos


def test_revisor_mudo_con_el_otro_sin_cupo_pausa_y_no_cuenta_contra_el_worker(tmp_path, repo, paquete):
    lote, _ = montar(tmp_path, repo, paquete, ACCIONES, revisar=_revisor_mudo([]))
    lote.agentes["revisor"] = [Agente("a", _revisor_llamado("sin_cupo"), modelo="opencode/r1"),
                               Agente("b", _revisor_llamado("mudo"), modelo="opencode/r2")]
    assert lote.correr() == "pausado"
    assert lote.p.estado["pausa"]["quien"] == "revisor" and not lote.p.estado["tareas"][0]["fallos"]


class CanalDeToques:
    """Telegram sin red: contesta cada pregunta con la siguiente respuesta puesta."""

    def __init__(self, *respuestas):
        self.respuestas, self.enviados, self.visto = list(respuestas), [], 0

    def enviar(self, texto, botones=None):
        self.enviados.append((texto, botones))
        return len(self.enviados)

    def actualizaciones(self, offset, espera_s):
        preguntas = [b for _, b in self.enviados if b]
        if len(preguntas) <= self.visto or not self.respuestas:
            return []
        self.visto = len(preguntas)
        n = preguntas[-1][0][0].split(":")[0]
        dato = f"{n}:{self.respuestas.pop(0)}"
        return [{"update_id": offset, "callback_query": {"id": "c", "data": dato}}]

    def es_mi_chat(self, u):
        return True

    def confirmar_toque(self, i, t):
        pass


def test_elegir_agente_muestra_la_lista_y_el_elegido_va_primero(tmp_path, repo, paquete):
    class SinCupoUnaVez(Worker):
        veces = 0

        def correr_tarea(self, *a, **k):
            SinCupoUnaVez.veces += 1
            if SinCupoUnaVez.veces == 1:
                return ResultadoTarea("limite_cupo", motivo="cupo agotado", sesion="s", renueva=time.time() + 3600)
            return super().correr_tarea(*a, **k)

    canal = CanalDeToques("elegir", "volver", "elegir", "agente1")
    lote, cfg = montar(tmp_path, repo, paquete, {}, revisar=revisar_con("aprobado"), avisos=canal, sondeo_s=1.0,
                       espera_respuesta_s=60.0, dormir=lambda s: None)
    primero = SinCupo(tmp_path / "trabajo")
    segundo = SinCupoUnaVez(tmp_path / "trabajo", ACCIONES)
    lote.agentes["worker"] = [Agente("a", primero, modelo="opencode/uno-free", etiqueta="ATENEA, OpenCode de la Pi"),
                              Agente("b", segundo, modelo="opencode/dos-free")]
    assert lote.ejecutar() == "terminado"
    assert lote.p.estado["elegido"] == {"worker": "b"}
    assert all(t["agente_worker"] == "b" and not t["fallos"] for t in lote.p.estado["tareas"])
    preguntas = [(t, b) for t, b in canal.enviados if b]
    assert [x[0].split(":")[1] for x in preguntas[0][1]] == ["esperar", "reintentar", "elegir", "parar"]
    texto, botones = preguntas[1]
    assert "ATENEA · uno: sin cupo" in texto and "b · dos: sin cupo hasta " in texto
    assert [x[1] for x in botones] == ["ATENEA · uno", "b · dos", "Volver"]


def test_el_aviso_dice_cuando_se_renueva_el_cupo(tmp_path, repo, paquete, monkeypatch):
    hora = time.time() + 3600

    class SinCupoHasta(Worker):
        def correr_tarea(self, *a, **k):
            return ResultadoTarea("limite_cupo", motivo="cupo agotado", renueva=hora)

    preguntas = []
    monkeypatch.setattr("capataz.avisos.decidir", lambda p, canal, t, q, texto, ops, espera, *a:
                        preguntas.append((texto, espera)) or ("esperar", "sin_respuesta"))
    lote, cfg = montar(tmp_path, repo, paquete, {})
    cfg.avisos = type("Canal", (), {"enviar": lambda self, texto: preguntas.append((texto, None))})()
    lote.agentes["worker"] = [Agente("pi-worker", SinCupoHasta(tmp_path / "trabajo"))]
    assert lote.ejecutar() == "pausado"
    assert lote.p.estado["pausa"]["renueva"] == hora
    modelo = lote.p.estado["pausa"]["modelo"]
    assert modelo and f"(modelo {modelo})" in preguntas[0][0]
    texto, espera = preguntas[0]
    assert time.strftime("%H:%M", time.localtime(hora)) in texto and 3600 < espera < 3800
    assert len(preguntas) == 1, "sin el aviso de «12 horas sin respuesta»"


def test_si_ninguno_responde_es_un_error_reintentable(tmp_path, repo, paquete):
    lote, _ = montar(tmp_path, repo, paquete, {})
    lote.agentes["worker"] = [Agente("a", Apagado(tmp_path)), Agente("b", Apagado(tmp_path), PuenteFalso(tmp_path / "l"))]
    with pytest.raises(ErrorApi):
        lote.correr()
    assert not lote.p.estado["tareas"][0]["fallos"]


@pytest.mark.parametrize("fallo", [Revision("pausa_cupo", "sin cupo", estado_tarea="limite_cupo"),
                                   Revision("escalar", "sin respuesta", estado_tarea="sin_conexion"),
                                   Revision("escalar", "el proveedor devolvió un error", estado_tarea="error"),
                                   ErrorApi("no se pudo abrir la sesión")])
def test_el_revisor_tambien_tiene_respaldo(tmp_path, repo, paquete, fallo):
    """Ningún fallo del revisor cuenta contra el worker: lo revisa el siguiente."""
    pi, laptop = Revisor(), Revisor()
    usados = []

    def revisar(cliente, *a, **k):
        usados.append(cliente)
        if cliente is pi:
            if isinstance(fallo, Exception):
                raise fallo
            return Revision(fallo.decision, fallo.motivo, estado_tarea=fallo.estado_tarea)
        return Revision("aprobado", estado_tarea="terminada")

    lote, _ = montar(tmp_path, repo, paquete, ACCIONES, revisar=revisar)
    lote.agentes["revisor"] = [Agente("pi-revisor", pi, modelo="a/uno"), Agente("laptop-revisor", laptop, modelo="b/dos")]
    assert lote.ejecutar() == "terminado"
    assert set(estados(lote).values()) == {"aprobada"}
    assert all(not t["fallos"] for t in lote.p.estado["tareas"])
    assert usados == [pi, laptop, laptop]


def test_sin_conexion_con_el_servidor_no_cuenta_como_sin_actividad():
    reloj = [0.0]
    c = ClienteOpenCode("http://127.0.0.1:1", reloj=lambda: reloj[0],
                        dormir=lambda s: reloj.__setitem__(0, reloj[0] + s))
    c.abrir_sesion = lambda titulo: "s1"
    c.enviar = lambda *a: (204, "")
    r = c.correr_tarea("x", "p/m", Limites(sondeo_s=10, sin_conexion_s=30, inactividad_s=300))
    assert r.estado == "sin_conexion" and r.segundos < 100 and r.quieta_tras_abort is False


@pytest.mark.parametrize("tarda,abre", [(3, True), (999, False)])
def test_espera_a_que_opencode_termine_de_arrancar(tarda, abre):
    reloj, intentos = [0.0], []
    c = ClienteOpenCode("http://127.0.0.1:1", reloj=lambda: reloj[0],
                        dormir=lambda s: reloj.__setitem__(0, reloj[0] + s))

    def pedir(*a, **k):
        intentos.append(1)
        return (200, '{"id": "s1"}') if len(intentos) > tarda else (None, "URLError")

    c.pedir = pedir
    if abre:
        assert c.abrir_sesion("t") == "s1"
    else:
        with pytest.raises(ErrorApi):
            c.abrir_sesion("t")
        assert 60 <= reloj[0] < 70


# --- la carpeta -------------------------------------------------------------
def test_ida_y_vuelta_conserva_lo_que_no_viaja(tmp_path):
    pi, laptop = tmp_path / "pi", tmp_path / "laptop"
    (pi / "sub").mkdir(parents=True)
    laptop.mkdir()
    (pi / "a.py").write_bytes(b"uno\n")
    (pi / "sub" / "borrar.py").write_bytes(b"x")
    (pi / "opencode.json").write_text("{}")
    datos, enviados = cp.empaquetar(pi, sin_permisos=True)
    assert "opencode.json" not in enviados
    cp.aplicar(cp.leer_paquete(datos), laptop)
    (laptop / "a.py").write_bytes(b"dos\n")
    (laptop / "sub" / "borrar.py").unlink()
    (laptop / "nuevo.py").write_bytes(b"n")
    cp.aplicar(cp.leer_paquete(cp.empaquetar(laptop)[0]), pi, enviados)
    assert (pi / "a.py").read_bytes() == b"dos\n" and (pi / "nuevo.py").exists()
    assert not (pi / "sub" / "borrar.py").exists() and (pi / "opencode.json").exists()


def paquete_con(nombre, tipo=tarfile.REGTYPE):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        info = tarfile.TarInfo(nombre)
        info.type, info.linkname = tipo, "/etc/passwd" if tipo == tarfile.SYMTYPE else ""
        tar.addfile(info, io.BytesIO(b""))
    return buf.getvalue()


@pytest.mark.parametrize("nombre,tipo", [("../fuera", tarfile.REGTYPE), ("/abs", tarfile.REGTYPE),
                                         ("C:/x", tarfile.REGTYPE), ("a\\..\\b", tarfile.REGTYPE),
                                         (".git/hooks/pre-commit", tarfile.REGTYPE), ("enlace", tarfile.SYMTYPE)])
def test_un_paquete_raro_se_rechaza_entero(nombre, tipo):
    with pytest.raises(cp.ErrorCarpeta):
        cp.leer_paquete(paquete_con(nombre, tipo))


@enlaces
def test_no_se_escribe_a_traves_de_un_enlace(tmp_path):
    fuera = tmp_path / "fuera"
    fuera.mkdir()
    (tmp_path / "c").mkdir()
    (tmp_path / "c" / "d").symlink_to(fuera)
    with pytest.raises(cp.ErrorCarpeta):
        cp.aplicar({"d/x": b"1"}, tmp_path / "c")
    assert not list(fuera.iterdir())


def test_servicio_de_carpeta_con_clave(tmp_path):
    origen, remota, vuelta = tmp_path / "o", tmp_path / "r", tmp_path / "v"
    for d in (origen, remota, vuelta):
        d.mkdir()
    (origen / "a.txt").write_bytes(b"hola")
    (remota / "resto.txt").write_bytes(b"de la tarea anterior")
    llamadas = []
    servidor = puente.servidor_carpeta(0, remota, "secreta", lambda: llamadas.append(1))
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{servidor.server_address[1]}"
        with pytest.raises(cp.ErrorCarpeta, match="401"):
            cp.Transporte(url, "otra").enviar(origen)
        t = cp.Transporte(url, "secreta")
        enviados = t.enviar(origen)
        assert llamadas == [1] and sorted(os.listdir(remota)) == ["a.txt"]
        (remota / "b.txt").write_bytes(b"nuevo")
        shutil.copy(origen / "a.txt", vuelta / "a.txt")
        t.recibir(vuelta, enviados)
        assert (vuelta / "b.txt").read_bytes() == b"nuevo"
    finally:
        servidor.shutdown()
        servidor.server_close()


def test_un_puente_recien_abierto_no_devuelve_su_carpeta_vacia(tmp_path):
    # Reiniciado a media tarea, su carpeta está vacía: recibirla borraría los archivos enviados.
    vuelta = tmp_path / "v"
    vuelta.mkdir()
    (vuelta / "a.txt").write_bytes(b"hola")
    servidor = puente.servidor_carpeta(0, tmp_path / "r", "secreta")
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    try:
        t = cp.Transporte(f"http://127.0.0.1:{servidor.server_address[1]}", "secreta")
        with pytest.raises(cp.ErrorCarpeta, match="409"):
            t.recibir(vuelta, ["a.txt"])
        assert (vuelta / "a.txt").read_bytes() == b"hola"
    finally:
        servidor.shutdown()
        servidor.server_close()


# --- el puente --------------------------------------------------------------
def test_opencode_del_puente_no_hereda_claves_y_el_worker_no_ejecuta_nada(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setenv("MI_TOKEN", "x")
    env = puente.entorno_opencode(tmp_path, "c", puente.como_variable([]))
    assert "OPENAI_API_KEY" not in env and "MI_TOKEN" not in env
    permiso = json.loads(env["OPENCODE_PERMISSION"])
    assert permiso["bash"] == {"*": "deny"} and permiso["external_directory"] == "deny"
    assert env["XDG_DATA_HOME"].startswith(str(tmp_path))


def test_el_tunel_solo_escucha_en_127_y_rechaza_destinos_raros(tmp_path):
    orden = puente.orden_ssh("puente@10.0.0.2", tmp_path / "llave")
    assert [x for x in orden if x.startswith("127.0.0.1:")] == [
        "127.0.0.1:4098:127.0.0.1:4196", "127.0.0.1:4099:127.0.0.1:4197", "127.0.0.1:4100:127.0.0.1:4198"]
    for malo in ("-oProxyCommand=x@y", "sin-usuario", "a @b"):
        with pytest.raises(puente.ErrorPuente):
            puente.orden_ssh(malo, tmp_path / "llave")


@pytest.mark.skipif(os.name == "nt", reason="usa programas falsos de shell")
def test_puente_de_punta_a_punta_con_programas_falsos(tmp_path, monkeypatch, capsys):
    """Arranca los dos «OpenCode», el servicio de carpeta y el «túnel»; lo cierra un Ctrl+C simulado."""
    falso = tmp_path / "opencode"
    falso.write_text(f"""#!{sys.executable}
import sys
if "--version" in sys.argv:
    print("1.19.6"); sys.exit()
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        self.send_response(200); self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"{{}}")
HTTPServer(("127.0.0.1", int(sys.argv[-1])), H).serve_forever()
""")
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "ssh").write_text("#!/bin/sh\nexec sleep 30\n")
    for f in (falso, bin_ / "ssh"):
        f.chmod(f.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bin_}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(puente, "PUERTOS", {"worker": (47196, 4098), "revisor": (47197, 4099), "carpeta": (47198, 4100)})
    lanzados, datos = [], []
    real = subprocess.Popen

    def anotar(*a, **k):
        if "serve" in a[0]:
            datos.append(k["env"]["XDG_DATA_HOME"])
        lanzados.append(real(*a, **k))
        return lanzados[-1]

    monkeypatch.setattr(puente.subprocess, "Popen", anotar)
    dormir = puente.time.sleep

    def cortar(s):
        if s == 2:
            raise KeyboardInterrupt
        dormir(s)

    monkeypatch.setattr(puente.time, "sleep", cortar)
    llave = tmp_path / "llave"
    llave.write_text("x")
    assert puente.correr(tmp_path / "base", llave, "puente@10.0.0.2", str(falso)) == 0
    assert all(p.poll() is not None for p in lanzados), "no queda nada encendido"
    assert len(set(datos)) == 2, "cada OpenCode con su base de datos: compartida da «database is locked»"
    clave = (tmp_path / "base" / "clave").read_text()
    assert len(clave) > 20 and clave not in capsys.readouterr().out


# --- agentes con modelo propio (Kilo) ---------------------------------------
def test_un_agente_con_modelo_propio_lo_usa_y_el_siguiente_vuelve_a_los_del_lote(tmp_path, repo, paquete):
    class Mudo(Worker):
        def correr_tarea(self, texto, modelo, *a, **k):
            self.llamadas.append(modelo)
            return ResultadoTarea("sin_actividad", motivo="nada", quieta_tras_abort=True)

    kilo = Worker(tmp_path / "trabajo", ACCIONES)
    lote, _ = montar(tmp_path, repo, paquete, {}, revisar=revisar_con("aprobado"))
    lote.agentes["worker"] = [Agente("pi-worker", SinCupo(tmp_path / "trabajo")),
                              Agente("kilo-worker", kilo, modelo="kilo/x:free")]
    assert lote.ejecutar() == "terminado"
    assert [x[3] for x in kilo.llamadas] == ["kilo/x:free"] * 2
    assert lote.p.estado["tareas"][0]["modelo_worker"] == "kilo/x:free"

    mudo = Mudo(tmp_path / "trabajo")
    lote, _ = montar(tmp_path / "b", repo, paquete, {}, revisar=revisar_con("aprobado"))
    lote.agentes["worker"] = [Agente("kilo-worker", mudo, modelo="kilo/x:free"),
                              Agente("pi-worker", Worker(tmp_path / "b" / "trabajo", ACCIONES))]
    assert lote.ejecutar() == "terminado"
    assert mudo.llamadas == ["kilo/x:free"], "mudo sin más modelos: pasa al siguiente agente"


def test_el_revisor_con_modelo_propio(tmp_path, repo, paquete):
    pedidos = []

    def revisar(cliente, modelo, *a, **k):
        pedidos.append(modelo)
        if modelo.startswith("kilo/"):
            return Revision("aprobado", estado_tarea="terminada")
        return Revision("pausa_cupo", "sin cupo", estado_tarea="limite_cupo")

    lote, _ = montar(tmp_path, repo, paquete, ACCIONES, revisar=revisar)
    lote.agentes["revisor"] = [Agente("pi-revisor", Revisor()), Agente("kilo-revisor", Revisor(), modelo="kilo/x:free")]
    assert lote.ejecutar() == "terminado"
    assert pedidos == ["opencode/r1", "kilo/x:free", "kilo/x:free"]


def test_si_el_servidor_no_responde_caen_todas_sus_entradas(tmp_path, repo, paquete):
    lote, _ = montar(tmp_path, repo, paquete, {})
    lote.agentes["worker"] = [Agente("pi-worker", None, servidor="a"), Agente("pi-worker-deepseek", None, servidor="a"),
                              Agente("laptop-worker", None, servidor="b")]
    lote.iniciar()
    assert lote._cambiar("worker", lote.tareas[0], "no responde", caido=True)
    assert lote._agente("worker").nombre == "laptop-worker"


def test_un_error_del_worker_pasa_al_siguiente_sin_contar_fallo(tmp_path, repo, paquete):
    class ConError(Worker):
        def correr_tarea(self, *a, **k):
            return ResultadoTarea("error", 1.0, "el proveedor devolvió un error", "s1", mensajes="")

    lote, _ = montar(tmp_path, repo, paquete, ACCIONES, revisar=revisar_con("aprobado"))
    malo, bueno = ConError(tmp_path / "trabajo"), lote.cfg.worker
    lote.agentes["worker"] = [Agente("kilo-worker", malo, modelo="kilo/x:free"),
                              Agente("pi-worker", bueno, modelo="opencode/w1")]
    assert lote.ejecutar() == "terminado"
    assert all(t["estado"] == "aprobada" and not t["fallos"] for t in lote.p.estado["tareas"])


def test_si_el_ultimo_suplente_falla_y_otro_esta_sin_cupo_se_pausa(tmp_path, repo, paquete):
    def revisar(cliente, modelo, *a, **k):
        if modelo == "openrouter/p":
            return Revision("escalar", "saturado", estado_tarea="error")
        return Revision("pausa_cupo", "sin cupo", estado_tarea="limite_cupo")

    lote, _ = montar(tmp_path, repo, paquete, ACCIONES, revisar=revisar)
    lote.agentes["revisor"] = [Agente("pi-revisor", Revisor()), Agente("suplente", Revisor(), modelo="openrouter/p")]
    assert lote.ejecutar() == "pausado"
    assert all(not t["fallos"] for t in lote.p.estado["tareas"])


def test_un_error_en_una_entrada_sin_modelo_propio_tambien_pasa_al_suplente(tmp_path, repo, paquete):
    def revisar(cliente, modelo, *a, **k):
        if modelo == "openrouter/p":
            return Revision("aprobado", estado_tarea="terminada")
        return Revision("escalar", "proveedor caído", estado_tarea="error")

    lote, _ = montar(tmp_path, repo, paquete, ACCIONES, revisar=revisar)
    lote.agentes["revisor"] = [Agente("pi-revisor", Revisor()), Agente("suplente", Revisor(), modelo="openrouter/p")]
    assert lote.ejecutar() == "terminado"
    assert all(not t["fallos"] for t in lote.p.estado["tareas"])


@pytest.mark.skipif(os.name == "nt", reason="los cerrojos entre lotes son de Linux")
def test_un_respaldo_en_una_maquina_con_otro_lote_se_salta(tmp_path, repo, paquete):
    laptop, trabajador = remoto(tmp_path)
    laptop.maquina = "laptop"
    turnos = Turnos(tmp_path / "turnos")
    lote, _ = montar(tmp_path, repo, paquete, {}, revisar=revisar_con("aprobado"), turnos=turnos, dev="pi")
    lote.agentes["worker"] = [Agente("pi-worker", SinCupo(tmp_path / "trabajo"), maquina="pi"), laptop]
    with turnos.cerrojo("maquina-laptop"):   # la laptop está con su propio lote
        assert lote.correr() == "pausado"
    assert laptop.transporte.envios == 0 and not lote.p.estado["tareas"][0]["fallos"]
    assert lote.correr() == "terminado"      # ya libre: sigue allí
    assert laptop.transporte.envios == 2
    with turnos.intentar("maquina-laptop") as libre:
        assert libre, "al terminar no la retiene"
