import shutil
from pathlib import Path

import pytest

EJEMPLOS = Path(__file__).resolve().parent.parent / "ejemplos"


@pytest.fixture(autouse=True)
def sin_ajustes(tmp_path, monkeypatch):
    """Los ajustes guardados en esta máquina no se cuelan en las pruebas."""
    ruta = tmp_path / "sin-ajustes" / "ajustes.json"
    monkeypatch.setenv("CAPATAZ_AJUSTES", str(ruta))
    return ruta


@pytest.fixture
def orquesta(tmp_path):
    """Copia editable de ejemplos/orquesta (ficha, reglas y lotes)."""
    destino = tmp_path / "orquesta"
    shutil.copytree(EJEMPLOS / "orquesta", destino)
    return destino
