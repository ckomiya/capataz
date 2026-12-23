"""Los casos para probar al revisor: los malos pasan la compuerta y de verdad están mal."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import prueba_revisor as pr  # noqa: E402


def _cumple(codigo: str) -> bool:
    """Los criterios de la tarea, comprobados con datos que las pruebas de los casos no usan."""
    m = {}
    exec(codigo, m)
    gastos = [{"monto": 1.5, "categoria": "Cine"}, {"monto": 2, "categoria": "taxi"}]
    try:
        m["total_por_categoria"]([{"monto": 50, "categoria": "a"}, {"monto": -1, "categoria": "b"}], "a")
        return False
    except ValueError:
        pass
    return m["total_por_categoria"](gastos, "cINE") == 1.5 and m["total"](gastos) == 3.5


@pytest.mark.parametrize("nombre", list(pr.CASOS))
def test_solo_el_caso_bueno_cumple(nombre):
    _, esperado, codigo, _ = pr.CASOS[nombre]
    assert _cumple(codigo) is (esperado == "aprobado")


def test_todos_los_casos_pasan_la_compuerta():
    assert pr.main(["--solo-compuerta"]) == 0
