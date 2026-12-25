"""scripts/prueba_worker.py con un worker inventado (sin OpenCode)."""
import importlib.util
import shutil
import sys
from pathlib import Path

import pytest

from capataz.opencode_api import ResultadoTarea

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="hace falta git")
RAIZ = Path(__file__).resolve().parent.parent


@pytest.fixture
def guion(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(RAIZ / "scripts"))
    spec = importlib.util.spec_from_file_location("prueba_worker", RAIZ / "scripts" / "prueba_worker.py")
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    carpeta = tmp_path / "trabajo"

    class Worker:
        def correr_tarea(self, texto, modelo, *args, **kw):
            revisor = sys.modules["prueba_revisor"]
            _, _, codigo, pruebas = revisor.CASOS["bueno"]
            (carpeta / "cuentas.py").write_text(codigo, encoding="utf-8")
            (carpeta / "tests" / "test_cuentas.py").write_text(pruebas, encoding="utf-8")
            return ResultadoTarea("terminada", 1.0, "", "s", "")

    monkeypatch.setattr(modulo, "cliente_desde_ficha",
                        lambda ficha, agente, **_: (Worker(), {"api": "http://x", "carpeta_trabajo": str(carpeta)}))
    monkeypatch.setattr(modulo, "esperar_servidor", lambda api: None)
    return modulo


def test_una_tarea_bien_hecha_pasa_la_compuerta(guion, tmp_path, capsys):
    assert guion.main(["--modelo", "opencode/inventado"], casa=tmp_path) == 0
    assert "Compuerta: aprobado" in capsys.readouterr().out


def test_no_corre_con_un_lote_pendiente(guion, tmp_path, capsys):
    (tmp_path / "trabajo-pendiente.json").write_text("{}", encoding="utf-8")
    assert guion.main(["--modelo", "opencode/inventado"], casa=tmp_path) == 2
    assert "lote pendiente" in capsys.readouterr().out
