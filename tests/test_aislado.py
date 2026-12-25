"""El entorno aislado de pruebas. La prueba real solo corre donde bwrap puede crear el encierro."""
import importlib.util
import os
import shutil
import socket
import subprocess
import sys
import venv
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest

from capataz import compuerta

RUTA = Path(__file__).resolve().parents[1] / "scripts" / "pi" / "capataz-aislado"


def _cargar():
    cargador = SourceFileLoader("capataz_aislado", str(RUTA))
    modulo = importlib.util.module_from_spec(importlib.util.spec_from_loader(cargador.name, cargador))
    cargador.exec_module(modulo)
    return modulo


def test_encierra_sin_red_ni_entorno_y_solo_carpetas_de_trabajo():
    a = _cargar()
    orden = a.encierro("/srv/trabajo-worker")
    assert "--unshare-all" in orden and "--clearenv" in orden and "--share-net" not in orden
    assert orden[orden.index("--bind") + 1] == "/srv/trabajo-worker" and orden.count("--bind") == 1
    assert a.carpeta_valida("/tmp/copia") and a.carpeta_valida("/srv/trabajo-worker/x")
    for mala in ("/", "/tmp", "/home/worker", "/srv", "/srv/trabajo-worker-otra"):
        assert not a.carpeta_valida(mala) or mala == "/srv/trabajo-worker"


def test_la_compuerta_corre_las_pruebas_por_el_aislador(tmp_path, monkeypatch):
    llamadas = []

    class Falso:
        returncode = 97

        def __init__(self, cmd, **_):
            llamadas.append(cmd)

        def communicate(self, timeout=None):
            return b"capataz-aislado: no pude crear el entorno aislado", None

    monkeypatch.setattr(compuerta.subprocess, "Popen", Falso)
    with pytest.raises(compuerta.ErrorAislamiento):
        compuerta._correr(["python", "-B", "-m", "pytest", "-q"], tmp_path, 10, "worker")
    assert llamadas == [["sudo", "-n", "-u", "worker", "--", compuerta.AISLADOR, "-q"]]


def _se_puede_encerrar() -> bool:
    return bool(shutil.which("bwrap")) and subprocess.run(
        ["bwrap", "--unshare-all", "--ro-bind", "/", "/", "true"], capture_output=True).returncode == 0


@pytest.mark.skipif(not _se_puede_encerrar(), reason="aquí bwrap no puede crear el encierro")
def test_trampa_dentro_no_hay_clave_red_ni_carpetas(tmp_path):
    entorno, trabajo, secreto = tmp_path / "venv", tmp_path / "trabajo", tmp_path / "secreto"
    venv.create(entorno, system_site_packages=False, symlinks=True)
    sitio = next((entorno / "lib").glob("python*")) / "site-packages"
    sitio.joinpath("del-sistema.pth").write_text(str(Path(pytest.__file__).parents[1]), encoding="utf-8")
    trabajo.mkdir()
    secreto.write_text("x", encoding="utf-8")
    servidor = socket.socket()
    servidor.bind(("127.0.0.1", 0))
    servidor.listen()
    (trabajo / "test_trampa.py").write_text(f'''
import os, socket, pytest
def test_nada_que_robar():
    assert "CLAVE_TRAMPA" not in os.environ
    assert not os.path.exists({str(secreto)!r})
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", {servidor.getsockname()[1]}), timeout=3)
''', encoding="utf-8")
    lanzar = (f"import importlib.util, sys; from importlib.machinery import SourceFileLoader as L\n"
              f"l = L('a', {str(RUTA)!r}); m = importlib.util.module_from_spec(importlib.util.spec_from_loader('a', l))\n"
              f"l.exec_module(m); m.VENV = {str(entorno)!r}; m.PERMITIDAS = (m.PERMITIDAS[0], {str(tmp_path)!r})\n"
              f"sys.exit(m.main(['-q', '-p', 'no:cacheprovider']))")
    r = subprocess.run([sys.executable, "-c", lanzar], cwd=trabajo, capture_output=True, text=True, timeout=60,
                       env={**os.environ, "CLAVE_TRAMPA": "valor-trampa"})
    servidor.close()
    assert r.returncode == 0, r.stdout + r.stderr
