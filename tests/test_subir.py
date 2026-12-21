import json
import subprocess

import pytest

from capataz.repo import ErrorGit, commit_pizarra, git, resolver, subir

from test_compuerta import _commit, _git, repo  # noqa: F401
from test_lote import accion_buena, montar, paquete, revisar_con  # noqa: F401


@pytest.fixture
def remoto(tmp_path):
    r = tmp_path / "remoto.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(r)], check=True)
    return str(r)


def ramas_remotas(remoto):
    salida = subprocess.run(["git", "-C", remoto, "for-each-ref", "--format=%(refname:short)"], capture_output=True,
                            text=True, check=True).stdout.split()
    return set(salida)


def test_sube_lote_y_pizarra_pero_nunca_main(repo, remoto):
    _git(repo, "branch", "lote-L-9", "base")
    _git(repo, "branch", "capataz/pizarra", "base")
    assert subir(repo, "lote-L-9", remoto) == resolver(repo, "base")
    subir(repo, "capataz/pizarra", remoto)
    assert ramas_remotas(remoto) == {"lote-L-9", "capataz/pizarra"}
    for malo in ("main", "base", "lote-", "../main", "-f", "lote-x y", "refs/heads/main"):
        with pytest.raises(ErrorGit, match="no sube"):
            subir(repo, malo, remoto)
    with pytest.raises(ErrorGit, match="no sube"):
        subir(repo, "lote-L-9", remoto, principal="lote-L-9")
    assert "main" not in ramas_remotas(remoto)


def test_remoto_raro_se_rechaza(repo, remoto):
    _git(repo, "branch", "lote-L-9", "base")
    for malo in ("", "--upload-pack=x", "a b"):
        with pytest.raises(ErrorGit, match="remoto"):
            subir(repo, "lote-L-9", malo)


def test_no_fuerza_si_el_remoto_ya_tiene_otra_historia(repo, remoto):
    _git(repo, "checkout", "-q", "-B", "a", "base")
    _commit(repo, {"calc.py": "x = 1\n"}, "historia A")
    _git(repo, "branch", "lote-L-9", "a")
    subir(repo, "lote-L-9", remoto)
    _git(repo, "checkout", "-q", "-B", "b", "base")
    _commit(repo, {"calc.py": "x = 2\n"}, "historia B")
    _git(repo, "branch", "-f", "lote-L-9", "b")
    with pytest.raises(ErrorGit, match="falló"):
        subir(repo, "lote-L-9", remoto)
    assert git_remoto(remoto, "lote-L-9") == resolver(repo, "a")  # el remoto no se tocó


def git_remoto(remoto, rama):
    return subprocess.run(["git", "-C", remoto, "rev-parse", rama], capture_output=True, text=True, check=True).stdout.strip()


def test_la_clave_ssh_va_por_ruta_y_no_se_lee(repo, tmp_path, monkeypatch):
    visto = {}

    real = subprocess.run

    def falso(cmd, **kw):
        if "push" not in cmd:
            return real(cmd, **kw)
        visto["ssh"] = kw["env"]["GIT_SSH_COMMAND"]
        return subprocess.CompletedProcess(cmd, 0, b"", b"")
    monkeypatch.setattr("capataz.repo.subprocess.run", falso)
    _git(repo, "branch", "lote-L-9", "base")
    clave = tmp_path / "clave con espacio"
    subir(repo, "lote-L-9", "git@github.com:x/y.git", clave)
    assert "IdentitiesOnly=yes" in visto["ssh"] and "StrictHostKeyChecking=yes" in visto["ssh"]
    assert "'" + str(clave) + "'" in visto["ssh"] and not clave.exists()


def test_commit_pizarra_solo_lleva_los_archivos_de_la_pizarra(repo, tmp_path):
    carpeta = tmp_path / "piz"
    carpeta.mkdir()
    (carpeta / "estado.json").write_text("{}", encoding="utf-8")
    (carpeta / "registro.jsonl").write_text("{}\n", encoding="utf-8")
    (carpeta / "estado.json.tmp").write_text("basura", encoding="utf-8")
    (carpeta / "otro.txt").write_text("no", encoding="utf-8")
    c1 = commit_pizarra(repo, carpeta)
    assert git(repo, "ls-tree", "--name-only", c1).split() == ["estado.json", "registro.jsonl"]
    assert git(repo, "rev-list", "--parents", "-n1", c1).split() == [c1]  # sin padre: no mezcla historia del código
    assert commit_pizarra(repo, carpeta) is None  # nada cambió
    (carpeta / "registro.jsonl").write_text("{}\n{}\n", encoding="utf-8")
    c2 = commit_pizarra(repo, carpeta)
    assert c2 != c1 and git(repo, "rev-parse", f"{c2}^").strip() == c1
    assert commit_pizarra(repo, tmp_path / "vacia") is None


def test_el_lote_publica_su_rama_y_la_pizarra(tmp_path, repo, paquete, remoto):
    lote, cfg = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3"), "T2": accion_buena("sumar4")},
                       revisar_con("aprobado"), remoto=remoto)
    assert lote.correr() == "terminado"
    assert ramas_remotas(remoto) == set()  # correr() no sube; publicar() lo hace al final
    lote.publicar()
    assert ramas_remotas(remoto) == {"lote-L-9", "capataz/pizarra"}
    assert git_remoto(remoto, "lote-L-9") == resolver(repo, "lote-L-9")
    nombres = git(repo, "ls-tree", "--name-only", "capataz/pizarra").split()
    assert "estado.json" in nombres and "registro.jsonl" in nombres
    eventos = [json.loads(x) for x in (tmp_path / "pizarra" / "registro.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [e["rama"] for e in eventos if e["evento"] == "rama_subida"] == ["lote-L-9", "capataz/pizarra"]


def test_si_la_subida_falla_solo_se_anota(tmp_path, repo, paquete):
    lote, cfg = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3"), "T2": accion_buena("sumar4")},
                       revisar_con("aprobado"), remoto=str(tmp_path / "no-existe.git"))
    assert lote.correr() == "terminado"
    lote.publicar()  # no lanza
    eventos = [json.loads(x) for x in (tmp_path / "pizarra" / "registro.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [e["evento"] for e in eventos].count("subida_fallida") == 2


def test_sin_remoto_no_se_sube_nada(tmp_path, repo, paquete):
    lote, _ = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3"), "T2": accion_buena("sumar4")}, revisar_con("aprobado"))
    lote.correr()
    lote.publicar()
    assert "subida" not in (tmp_path / "pizarra" / "registro.jsonl").read_text(encoding="utf-8")
