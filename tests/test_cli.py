import shutil
import subprocess
import sys
from pathlib import Path

from capataz.cli import main

EJEMPLOS = Path(__file__).resolve().parent.parent / "ejemplos"
LOTES = EJEMPLOS / "orquesta" / "lotes"


def test_lote_bueno_sale_0(capsys):
    assert main(["validar", str(LOTES / "L-004")]) == 0
    assert "0 errores" in capsys.readouterr().out


def test_lotes_rotos_salen_1(capsys):
    for r in ("ROTO-falta-campo", "ROTO-ciclo", "ROTO-riesgo-invalido"):
        assert main(["validar", str(LOTES / r)]) == 1
    assert "ERROR" in capsys.readouterr().out


def test_ficha_con_token_de_la_plantilla(tmp_path, capsys):
    texto = (EJEMPLOS / "rotos" / "ficha_con_token.plantilla.toml").read_text(encoding="utf-8")
    ficha = tmp_path / "ficha.toml"
    token = "123456789:" + "B" * 35
    ficha.write_text(texto.replace("PEGAR_TOKEN_FALSO", token), encoding="utf-8")
    assert main(["validar", str(LOTES / "L-004"), "--ficha", str(ficha)]) == 1
    salida = capsys.readouterr().out
    assert "parece una clave o un token" in salida and token not in salida


def test_mal_uso_sale_2(capsys):
    for argv in ([], ["validar"], ["otra", "x"]):
        try:
            main(argv)
        except SystemExit as e:
            assert e.code == 2
        else:
            raise AssertionError(argv)
    assert "Uso:" in capsys.readouterr().err


def test_sin_ficha_ni_reglas_da_error_claro(tmp_path, capsys):
    lote = tmp_path / "orquesta" / "lotes" / "L-1"
    shutil.copytree(LOTES / "L-004", lote)
    assert main(["validar", str(lote)]) == 1
    assert "ficha.toml: no existe" in capsys.readouterr().out


def test_se_puede_ejecutar_como_modulo():
    r = subprocess.run([sys.executable, "-m", "capataz", "validar", str(LOTES / "L-004")],
                       cwd=EJEMPLOS.parent, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_validar_no_escribe_nada(tmp_path):
    copia = tmp_path / "orquesta"
    shutil.copytree(EJEMPLOS / "orquesta", copia)
    antes = sorted((p.name, p.stat().st_mtime_ns) for p in copia.rglob("*"))
    main(["validar", str(copia / "lotes" / "L-004")])
    assert antes == sorted((p.name, p.stat().st_mtime_ns) for p in copia.rglob("*"))
