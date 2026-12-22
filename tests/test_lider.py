import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from capataz import lider
from capataz.cli import main
from capataz.paquete import validar_lote

RAIZ = Path(__file__).resolve().parent.parent
FICHA = RAIZ / "ejemplos" / "pi" / "ficha.toml"
REGLAS = RAIZ / "ejemplos" / "pi" / "reglas.toml"


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


@pytest.fixture
def proyecto(tmp_path):
    origen = tmp_path / "origen.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origen)], check=True)
    repo = tmp_path / "gastos-exp"
    subprocess.run(["git", "clone", "-q", str(origen), str(repo)], check=True, capture_output=True)
    git(repo, "config", "user.name", "prueba")
    git(repo, "config", "user.email", "prueba@localhost")
    git(repo, "checkout", "-q", "-B", "main")
    (repo / "README").write_text("x", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "push", "-q", "origin", "main")
    return repo


def funciones(tmp_path, texto="exportar a CSV", encoding="utf-8"):
    f = tmp_path / "funciones.txt"
    f.write_text(texto, encoding=encoding)
    return f


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16", "cp1252"])
def test_pedido_lee_lo_que_escribe_windows(tmp_path, proyecto, encoding):
    f = funciones(tmp_path, "añadir categorías", encoding)
    texto = lider.pedido(f, proyecto, FICHA, REGLAS, "L-001", RAIZ)
    assert "añadir categorías" in texto
    assert "paquete-L-001" in texto and "no delegar" in texto


def test_pedido_no_incluye_rutas_de_claves(tmp_path, proyecto):
    texto = lider.pedido(funciones(tmp_path), proyecto, FICHA, REGLAS, "L-001", RAIZ)
    assert "opencode_clave" not in texto and "telegram" not in texto


def test_la_plantilla_del_pedido_pasa_el_validador(tmp_path):
    """Si el validador cambia, el formato que se le pide a Claude tiene que cambiar con él."""
    bloques = re.findall(r"```\n(.*?)\n```", lider._plantilla("L-001"), re.S)
    lote, tarea = bloques
    carpeta = tmp_path / "L-001"
    carpeta.mkdir()
    (carpeta / "lote.md").write_text(lote, encoding="utf-8")
    llenos = {"Riesgo": "bajo", "Archivos": "gastos/cli.py", "Depende de": "ninguna", "Pruebas nuevas mínimas": "2",
              "Pruebas existentes que puede cambiar": "ninguna", "Pruebas pesadas": "no"}
    for n in (1, 2, 3):
        t = tarea.replace("# T1 <título>", f"# T{n} algo")
        for campo, valor in llenos.items():
            t = re.sub(rf"^{campo}: <.*>$", f"{campo}: {valor}", t, flags=re.M)
        (carpeta / f"T{n}.md").write_text(t, encoding="utf-8")
    res = validar_lote(carpeta)
    assert res.errores == [] and res.avisos == []


@pytest.mark.parametrize("ident", ["001", "L-", "L-../x", "L-1 2", ""])
def test_identificador_no_valido(tmp_path, proyecto, ident):
    with pytest.raises(lider.ErrorLider):
        lider.pedido(funciones(tmp_path), proyecto, FICHA, REGLAS, ident, RAIZ)


def test_pedido_rechaza_vacio_y_lote_repetido(tmp_path, proyecto):
    with pytest.raises(lider.ErrorLider, match="vacío"):
        lider.pedido(funciones(tmp_path, "  \n"), proyecto, FICHA, REGLAS, "L-001", RAIZ)
    (proyecto / "lotes" / "L-001").mkdir(parents=True)
    with pytest.raises(lider.ErrorLider, match="ya existe"):
        lider.pedido(funciones(tmp_path), proyecto, FICHA, REGLAS, "L-001", RAIZ)


def test_cli_pedido_a_archivo(tmp_path, proyecto, capsys):
    salida = tmp_path / "pedido.md"
    codigo = main(["lider", "pedido", "--funciones", str(funciones(tmp_path)), "--proyecto", str(proyecto),
                   "--lote", "L-001", "--salida", str(salida)])
    assert codigo == 0, capsys.readouterr().out
    assert "exportar a CSV" in salida.read_text(encoding="utf-8-sig")


def sesion(base, proyecto, nombre, salida):
    carpeta = base / re.sub(r"[\\/:_]", "-", str(proyecto.resolve()))
    carpeta.mkdir(parents=True, exist_ok=True)
    linea = {"timestamp": "2026-12-22T12:00:00Z", "requestId": nombre,
             "message": {"id": nombre, "model": "claude", "usage": {"input_tokens": 10, "output_tokens": salida}}}
    (carpeta / f"{nombre}.jsonl").write_text(json.dumps(linea) + "\n", encoding="utf-8")


def paquete(proyecto, rama="paquete-L-001"):
    git(proyecto, "checkout", "-q", "-b", rama)
    carpeta = proyecto / "lotes" / "L-001"
    carpeta.mkdir(parents=True)
    (carpeta / "lote.md").write_text("# Lote L-001\n", encoding="utf-8")
    git(proyecto, "add", "-A")
    git(proyecto, "commit", "-qm", "paquete")
    return carpeta


def test_anotar_guarda_y_sube_solo_la_cuota(tmp_path, proyecto):
    carpeta = paquete(proyecto)
    sesion(tmp_path / "base", proyecto, "s1", 100)
    (proyecto / "suelto.txt").write_text("no va", encoding="utf-8")
    git(proyecto, "add", "suelto.txt")
    ruta, nota = lider.anotar(proyecto, "L-001", base=tmp_path / "base")
    assert nota["ponderado"] == 510
    assert json.loads(ruta.read_text(encoding="utf-8"))["anotaciones"][0]["sesiones"] == ["s1"]
    assert ruta.parent == carpeta.resolve()
    origen = tmp_path / "origen.git"
    assert git(origen, "show", "--name-only", "--format=", "paquete-L-001").split() == ["lotes/L-001/cuota.json"]
    assert "suelto.txt" not in git(origen, "ls-tree", "-r", "--name-only", "paquete-L-001")
    with pytest.raises(lider.ErrorLider, match="ya está anotada"):
        lider.anotar(proyecto, "L-001", base=tmp_path / "base")


def test_anotar_nunca_escribe_en_main(tmp_path, proyecto):
    (proyecto / "lotes" / "L-001").mkdir(parents=True)
    sesion(tmp_path / "base", proyecto, "s1", 100)
    antes = git(tmp_path / "origen.git", "rev-parse", "main")
    with pytest.raises(lider.ErrorLider, match="main"):
        lider.anotar(proyecto, "L-001", base=tmp_path / "base")
    assert not (proyecto / "lotes" / "L-001" / "cuota.json").exists()
    assert git(tmp_path / "origen.git", "rev-parse", "main") == antes


def estado(carpeta, tareas, lote="L-001"):
    carpeta.mkdir(parents=True, exist_ok=True)
    (carpeta / "estado.json").write_text(json.dumps({"lote": lote, "rama": f"lote-{lote}", "tareas": tareas}),
                                         encoding="utf-8")
    return carpeta


def test_cierre_lista_solo_lo_no_aprobado(tmp_path, proyecto):
    p = estado(tmp_path / "pz", [{"id": "T1", "estado": "aprobada", "fallos": []},
                                 {"id": "T2", "estado": "escalada", "fallos": ["viejo", "falla la prueba x"]},
                                 {"id": "T3", "estado": "bloqueada", "fallos": []}])
    texto = lider.cierre(proyecto, "L-001", p)
    assert "T2 (escalada)" in texto and "falla la prueba x" in texto and "T3 (bloqueada)" in texto
    assert "T1" not in texto and "viejo" not in texto


def test_cierre_sin_pendientes_o_de_otro_lote(tmp_path, proyecto):
    with pytest.raises(lider.ErrorLider, match="no hace falta"):
        lider.cierre(proyecto, "L-001", estado(tmp_path / "a", [{"id": "T1", "estado": "aprobada"}]))
    with pytest.raises(lider.ErrorLider, match="L-009"):
        lider.cierre(proyecto, "L-001", estado(tmp_path / "b", [], "L-009"))


def test_cierre_lee_la_pizarra_de_github(tmp_path, proyecto):
    git(proyecto, "checkout", "-q", "--orphan", "pz")
    git(proyecto, "rm", "-rqf", ".")
    estado(proyecto, [{"id": "T1", "estado": "escalada", "fallos": ["x"]}])
    git(proyecto, "add", "estado.json")
    git(proyecto, "commit", "-qm", "pizarra")
    git(proyecto, "push", "-q", "origin", "HEAD:refs/heads/capataz/pizarra")
    git(proyecto, "checkout", "-q", "main")
    assert "T1 (escalada)" in lider.cierre(proyecto, "L-001")
