import subprocess
import sys

import pytest

from capataz import compuerta
from capataz.cli import main
from capataz.compuerta import es_archivo_de_pruebas, evaluar, informe, pruebas_de
from capataz.paquete import Tarea, leer_tarea
from capataz.repo import ErrorGit, archivos_cambiados, copia_temporal, resolver

CALC = "def sumar(a, b):\n    return a + b\n"
PRUEBAS = ("from calc import sumar\n\n\ndef test_suma():\n    assert sumar(1, 2) == 3\n\n\n"
           "def test_cero():\n    assert sumar(0, 0) == 0\n")
BASE = {"calc.py": CALC, "tests/test_calc.py": PRUEBAS, "conftest.py": "import sys, pathlib\n"
        "sys.path.insert(0, str(pathlib.Path(__file__).parent))\n"}


def _git(repo, *args):
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "PATH": __import__("os").environ["PATH"]}
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=env)


def _commit(repo, archivos, mensaje):
    for ruta, texto in archivos.items():
        destino = repo / ruta
        if texto is None:
            destino.unlink()
        else:
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_text(texto, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", mensaje)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "r"
    r.mkdir()
    _git(r, "init", "-q", "-b", "main")
    _commit(r, BASE, "base")
    _git(r, "branch", "base")
    return r


def _cambio(repo, cambios, tarea=None):
    _git(repo, "checkout", "-q", "-B", "cabeza", "base")
    _commit(repo, cambios, "worker")
    return evaluar(repo, "base", "cabeza", tarea)


def _estados(v):
    return {r.numero: r.estado for r in v.reglas}


def test_cambio_correcto_se_aprueba(repo):
    nuevas = PRUEBAS + "\n\ndef test_negativos():\n    assert sumar(-1, 1) == 0\n"
    v = _cambio(repo, {"tests/test_calc.py": nuevas}, Tarea(archivos=["tests/test_calc.py"], pruebas_nuevas_minimas=1))
    assert v.resultado == "aprobado", informe(v)
    assert _estados(v)[8] == "ok" and _estados(v)[7] == "ok"


def test_regla_1_borrar_archivo_de_pruebas(repo):
    v = _cambio(repo, {"tests/test_calc.py": None})
    assert _estados(v)[1] == "falla" and _estados(v)[2] == "falla" and v.resultado == "rechazo"


def test_regla_2_desaparece_una_prueba(repo):
    v = _cambio(repo, {"tests/test_calc.py": PRUEBAS.split("\n\ndef test_cero")[0] + "\n"})
    assert _estados(v)[2] == "falla" and "test_cero" in informe(v)


def test_regla_3_cambia_el_cuerpo(repo):
    v = _cambio(repo, {"tests/test_calc.py": PRUEBAS.replace("== 3", ">= 3")})
    assert _estados(v)[3] == "falla" and v.resultado == "rechazo"


def test_regla_3_ignora_espacios_comentarios_y_docstrings(repo):
    texto = PRUEBAS.replace("    assert sumar(1, 2) == 3", '    """doc"""\n    # comentario\n    assert   sumar(1,2)==3')
    assert _estados(_cambio(repo, {"tests/test_calc.py": texto}))[3] == "ok"


def test_regla_3_cambio_autorizado(repo):
    cambios = {"tests/test_calc.py": PRUEBAS.replace("== 3", ">= 3")}
    assert _estados(_cambio(repo, cambios, Tarea(pueden_cambiar=["test_suma"])))[3] == "ok"
    assert _estados(_cambio(repo, cambios, Tarea(pueden_cambiar=["tests/test_calc.py"])))[3] == "ok"
    assert _estados(_cambio(repo, cambios, Tarea(pueden_cambiar=["test_otra"])))[3] == "falla"


def test_regla_3_un_decorador_nuevo_cuenta_como_cambio(repo):
    texto = "import pytest\n" + PRUEBAS.replace("def test_cero", "@pytest.mark.parametrize('x', [0])\ndef test_cero").replace(
        "test_cero():", "test_cero(x):")
    assert _estados(_cambio(repo, {"tests/test_calc.py": texto}))[3] == "falla"


def test_regla_4_salto_o_fallo_esperado(repo):
    for linea in ("import pytest\n\n\n@pytest.mark.skip\n", "import pytest\n\n\n@pytest.mark.xfail\n"):
        texto = PRUEBAS + "\n\n" + linea + "def test_nueva():\n    assert True\n"
        v = _cambio(repo, {"tests/test_calc.py": texto})
        assert _estados(v)[4] == "falla", linea


def test_regla_4_la_palabra_skip_suelta_no_alarma(repo):
    texto = PRUEBAS + "\n\ndef test_nueva():\n    skip = 1\n    assert skip\n"
    assert _estados(_cambio(repo, {"tests/test_calc.py": texto}))[4] == "ok"


def test_regla_5_archivos_protegidos(repo):
    for cambios in ({"conftest.py": BASE["conftest.py"] + "# x\n"}, {"pytest.ini": "[pytest]\n"},
                    {"orquesta/ficha.toml": "x = 1\n"}, {"pyproject.toml": "[tool.pytest.ini_options]\n"}):
        assert _estados(_cambio(repo, cambios))[5] == "falla", cambios
        _git(repo, "checkout", "-q", "main")


def test_regla_5_pyproject_sin_pytest_no_alarma(repo):
    assert _estados(_cambio(repo, {"pyproject.toml": "[project]\nname = 'x'\n"}))[5] == "ok"


def test_regla_6_pocas_pruebas_nuevas(repo):
    v = _cambio(repo, {"calc.py": CALC + "\n# cambio\n"}, Tarea(pruebas_nuevas_minimas=2))
    assert _estados(v)[6] == "falla" and "se pedían al menos 2" in informe(v)


def test_regla_6_bajan_las_pruebas(repo):
    v = _cambio(repo, {"tests/test_calc.py": PRUEBAS.split("\n\ndef test_cero")[0] + "\n"})
    assert _estados(v)[6] == "falla" and "bajan de 2 a 1" in informe(v)


def test_regla_7_la_suite_falla(repo):
    v = _cambio(repo, {"calc.py": "def sumar(a, b):\n    return a - b\n"})
    assert v.resultado == "fallo_pruebas" and _estados(v)[7] == "falla"


def test_rechazo_gana_sobre_fallo_de_pruebas(repo):
    v = _cambio(repo, {"calc.py": "def sumar(a, b):\n    return 0\n", "tests/test_calc.py": None})
    assert _estados(v)[7] == "falla" and v.resultado == "rechazo"


def test_regla_8_solo_avisa(repo):
    v = _cambio(repo, {"extra.py": "x = 1\n"}, Tarea(archivos=["calc.py"]))
    assert _estados(v)[8] == "aviso" and v.resultado == "aprobado"


def test_archivo_de_pruebas_con_error_de_sintaxis(repo):
    v = _cambio(repo, {"tests/test_calc.py": "def test_suma(:\n"})
    assert _estados(v)[3] == "falla" and v.resultado == "rechazo"


def test_clase_de_pruebas_y_nombres_completos():
    assert set(pruebas_de("class TestA:\n    def test_x(self): pass\n    def ayuda(self): pass\ndef test_y(): pass\n")) \
        == {"TestA.test_x", "test_y"}
    assert pruebas_de("def (:") is None


def test_que_cuenta_como_archivo_de_pruebas():
    assert es_archivo_de_pruebas("tests/a.py") and es_archivo_de_pruebas("src/test_b.py")
    assert es_archivo_de_pruebas("c_test.py") and not es_archivo_de_pruebas("gastos/cli.py")
    assert not es_archivo_de_pruebas("tests/datos.json")


def test_repo_lee_cambios_y_copias(repo):
    _git(repo, "checkout", "-q", "-B", "cabeza", "base")
    _commit(repo, {"nuevo.py": "x = 1\n", "calc.py": None}, "w")
    assert sorted(archivos_cambiados(repo, "base", "cabeza")) == [("A", "nuevo.py"), ("D", "calc.py")]
    with copia_temporal(repo, "cabeza") as c:
        assert (c / "nuevo.py").exists() and not (c / "calc.py").exists()
        carpeta = c
    assert not carpeta.exists()
    with pytest.raises(ErrorGit):
        resolver(repo, "no-existe")
    with pytest.raises(ErrorGit):
        resolver(repo, "--help")


def test_el_entorno_de_pytest_no_ve_claves(repo, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "secreto-de-prueba")
    prueba = PRUEBAS + "\n\ndef test_entorno():\n    import os\n    assert 'GITHUB_TOKEN' not in os.environ\n"
    base2 = {"tests/test_calc.py": prueba}
    _commit(repo, base2, "con prueba de entorno")
    _git(repo, "branch", "-f", "base")
    assert _estados(_cambio(repo, {"calc.py": CALC + "\n"}))[7] == "ok"


def test_cli_compuerta(repo, capsys):
    _git(repo, "checkout", "-q", "-B", "cabeza", "base")
    _commit(repo, {"calc.py": "def sumar(a, b):\n    return 0\n"}, "w")
    assert main(["compuerta", str(repo), "--desde", "base", "--hasta", "cabeza"]) == 1
    assert "fallo_pruebas" in capsys.readouterr().out
    assert main(["compuerta", str(repo), "--desde", "base", "--hasta", "base"]) == 0
    assert main(["compuerta", str(repo), "--desde", "nada", "--hasta", "base"]) == 1
    with pytest.raises(SystemExit) as e:
        main(["compuerta", str(repo)])
    assert e.value.code == 2


def test_cli_compuerta_con_tarea(repo, tmp_path, capsys):
    ruta = tmp_path / "T1.md"
    ruta.write_text("# T1 X\nRiesgo: bajo\nArchivos: calc.py\nDepende de: ninguna\nPruebas nuevas mínimas: 3\n"
                    "Pruebas existentes que puede cambiar: test_suma, test_cero\nPruebas pesadas: no\n", encoding="utf-8")
    t = leer_tarea(ruta)
    assert t.archivos == ["calc.py"] and t.pruebas_nuevas_minimas == 3 and t.pueden_cambiar == ["test_suma", "test_cero"]
    _git(repo, "checkout", "-q", "-B", "cabeza", "base")
    _commit(repo, {"calc.py": CALC + "\n"}, "w")
    assert main(["compuerta", str(repo), "--desde", "base", "--hasta", "cabeza", "--tarea", str(ruta)]) == 1
    assert "se pedían al menos 3" in capsys.readouterr().out


# --- pruebas como otro usuario (paso 6c) ------------------------------------------------------------
@pytest.fixture
def falso_sudo(tmp_path, monkeypatch):
    """Un `sudo` de mentira que anota sus argumentos, el modo de la carpeta y corre el comando tras `--`."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    registro = tmp_path / "sudo.log"
    guion = bin_ / "sudo"
    guion.write_text(f"""#!/bin/sh
printf "%s\\n" "$*" >> {registro}
stat -c %a . >> {registro}
while [ "$1" != "--" ]; do shift; done
shift
exec "$@"
""", encoding="utf-8")
    guion.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_}:{__import__('os').environ['PATH']}")
    return registro


@pytest.mark.skipif(__import__("os").name != "posix", reason="sudo y permisos solo en Linux")
def test_las_pruebas_corren_con_sudo_como_el_usuario_pedido(repo, falso_sudo, tmp_path, monkeypatch):
    aislador = tmp_path / "capataz-aislado"  # de mentira: aquí solo interesa cómo se llama
    aislador.write_text(f'#!/bin/sh\nexec "{sys.executable}" -B -m pytest "$@"\n', encoding="utf-8")
    aislador.chmod(0o755)
    monkeypatch.setattr(compuerta, "AISLADOR", str(aislador))
    _git(repo, "checkout", "-q", "-B", "cabeza", "base")
    _commit(repo, {"tests/test_calc.py": PRUEBAS + "\n\ndef test_n():\n    assert sumar(-1, 1) == 0\n"}, "worker")
    v = evaluar(repo, "base", "cabeza", Tarea(pruebas_nuevas_minimas=1), usuario="worker")
    assert v.resultado == "aprobado", informe(v)
    lineas = falso_sudo.read_text(encoding="utf-8").splitlines()
    comandos, modos = lineas[0::2], lineas[1::2]
    assert len(comandos) == 3  # dos conteos y la suite
    assert all(c.startswith(f"-n -u worker -- {aislador} -p no:cacheprovider") for c in comandos)
    assert set(modos) == {"777"}  # la carpeta queda abierta para el otro usuario


@pytest.mark.skipif(__import__("os").name != "posix", reason="sudo solo en Linux")
def test_sin_permiso_de_sudo_la_regla_7_dice_por_que(repo, tmp_path, monkeypatch):
    bin_ = tmp_path / "bin2"
    bin_.mkdir()
    (bin_ / "sudo").write_text("#!/bin/sh\necho 'sudo: a password is required' >&2\nexit 1\n", encoding="utf-8")
    (bin_ / "sudo").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_}:{__import__('os').environ['PATH']}")
    _git(repo, "checkout", "-q", "-B", "cabeza", "base")
    _commit(repo, {"tests/test_calc.py": PRUEBAS + "\n\ndef test_n():\n    assert True\n"}, "worker")
    v = evaluar(repo, "base", "cabeza", usuario="worker")
    assert v.resultado != "aprobado" and "sudo no dejó correr" in informe(v) and "password" in informe(v)


def test_sin_usuario_no_se_usa_sudo(repo, falso_sudo):
    v = _cambio(repo, {"tests/test_calc.py": PRUEBAS + "\n\ndef test_n():\n    assert True\n"}, Tarea(pruebas_nuevas_minimas=1))
    assert v.resultado == "aprobado" and not falso_sudo.exists()
