import shutil
from pathlib import Path

import pytest

EJEMPLOS = Path(__file__).resolve().parent.parent / "ejemplos"


@pytest.fixture
def orquesta(tmp_path):
    """Copia editable de ejemplos/orquesta (ficha, reglas y lotes)."""
    destino = tmp_path / "orquesta"
    shutil.copytree(EJEMPLOS / "orquesta", destino)
    return destino
