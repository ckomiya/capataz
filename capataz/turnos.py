"""Turnos entre lotes que corren a la vez, uno por dev.

Cada dev es un proceso aparte. Lo que comparten (el revisor y el bot de Telegram) se usa de a uno, con un
cerrojo de archivo. La carpeta de turnos es privada de `capataz`.
"""
from __future__ import annotations

import hashlib
import re
from contextlib import contextmanager
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows: allí no corren lotes a la vez (solo `lider` y `puente`)
    fcntl = None


class Turnos:
    def __init__(self, carpeta: Path):
        self.carpeta = Path(carpeta).expanduser()
        self.carpeta.mkdir(parents=True, exist_ok=True, mode=0o700)

    @contextmanager
    def cerrojo(self, nombre: str, al_esperar=None):
        """Espera el turno de `nombre`. `al_esperar` se llama una vez si hay que esperar."""
        with open(self.carpeta / f"{nombre}.lock", "a") as f:  # al cerrar se suelta, también si se corta
            if fcntl:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    if al_esperar:
                        al_esperar()
                    fcntl.flock(f, fcntl.LOCK_EX)
            yield

    def registrar(self, pizarra: Path) -> str:
        """Etiqueta corta de una pizarra: va en sus botones para saber de qué lote es cada toque."""
        ruta = str(Path(pizarra).resolve())
        etiqueta = hashlib.sha256(ruta.encode("utf-8")).hexdigest()[:8]
        (self.carpeta / f"pizarra-{etiqueta}").write_text(ruta, encoding="utf-8")
        return etiqueta

    def pizarra_de(self, etiqueta: str) -> Path | None:
        if not re.fullmatch(r"[0-9a-f]{8}", etiqueta):
            return None
        try:
            ruta = Path((self.carpeta / f"pizarra-{etiqueta}").read_text(encoding="utf-8"))
        except OSError:
            return None
        return ruta if ruta.is_dir() else None
