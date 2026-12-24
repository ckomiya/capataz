"""La skill /capataz-planificar: manual, y la orden que indica funciona con cada ficha."""
import tomllib
from pathlib import Path

import pytest

from capataz.cli import main

RAIZ = Path(__file__).resolve().parent.parent
TEXTO = (RAIZ / "skills" / "capataz-planificar" / "SKILL.md").read_text(encoding="utf-8")


def test_solo_se_usa_cuando_la_persona_la_llama():
    cabecera = TEXTO.split("---")[1]
    assert "name: capataz-planificar" in cabecera
    assert "disable-model-invocation: true" in cabecera
    assert "opencode/autoinvoke: false" in cabecera


@pytest.mark.parametrize("ficha", sorted(p.name for p in (RAIZ / "ejemplos" / "pi").glob("ficha*.toml")))
def test_la_orden_de_la_skill_funciona_con_cada_ficha(ficha, tmp_path):
    for opcion in ("analista pedido", "--funciones", "--proyecto", "--lote", "--ficha", "--reglas", "--salida"):
        assert opcion in TEXTO
    pedido, salida = tmp_path / "pedido.txt", tmp_path / "instrucciones.md"
    pedido.write_text("Añadir una orden que cuente los gastos.", encoding="utf-8")
    (tmp_path / "proyecto").mkdir()
    ruta = RAIZ / "ejemplos" / "pi" / ficha
    assert main(["analista", "pedido", "--funciones", str(pedido), "--proyecto", str(tmp_path / "proyecto"),
                 "--lote", "L-009", "--ficha", str(ruta), "--reglas", str(ruta.parent / "reglas.toml"),
                 "--salida", str(salida)]) == 0
    texto = salida.read_text(encoding="utf-8-sig")
    nombre = tomllib.loads(ruta.read_text(encoding="utf-8"))["proyecto"]["nombre"]
    assert nombre in texto and "paquete-L-009" in texto and "cuente los gastos" in texto


def test_el_pr_no_queda_sin_descripcion():
    assert "gh pr create" in TEXTO and "listos para pegar" in TEXTO
    assert "sin fusionarlo" in TEXTO
