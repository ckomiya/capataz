"""Turnos entre lotes que corren a la vez, uno por dev.

Cada dev es un proceso aparte. Lo que comparten (el revisor y el bot de Telegram) se usa de a uno, con un
cerrojo de archivo. La carpeta de turnos es privada de `capataz`.
"""
from __future__ import annotations

import hashlib
import json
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

    @contextmanager
    def intentar(self, nombre: str):
        """Como `cerrojo`, sin esperar: entrega False si otro tiene el turno."""
        with open(self.carpeta / f"{nombre}.lock", "a") as f:
            libre = True
            if fcntl:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    libre = False
            yield libre

    def anotar_pedido(self, pedido: dict) -> None:
        with self.cerrojo("pedidos"):
            with open(self.carpeta / "pedidos.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(pedido, ensure_ascii=False) + "\n")

    def tomar_pedidos(self) -> list[dict]:
        """Los pedidos anotados, que quedan quitados de la cola."""
        ruta = self.carpeta / "pedidos.jsonl"
        with self.cerrojo("pedidos"):
            try:
                lineas = ruta.read_text(encoding="utf-8").splitlines()
                ruta.unlink()
            except FileNotFoundError:
                return []
        pedidos = []
        for linea in lineas:
            try:
                pedidos.append(json.loads(linea))
            except ValueError:
                pass
        return pedidos

    @contextmanager
    def usando(self, nombre: str, agente: str, pizarra: Path):
        """Anota quién tiene el turno de `nombre` y con qué agente. Llamar con el cerrojo ya tomado."""
        ruta = self.carpeta / f"{nombre}.uso"
        ruta.write_text(f"{Path(pizarra).resolve()}\n{agente}", encoding="utf-8")
        try:
            yield
        finally:
            ruta.unlink(missing_ok=True)

    def en_uso_por_otro(self, nombre: str, pizarra: Path) -> str | None:
        """El agente que otro lote está usando ahora en `nombre`, o None."""
        if not fcntl:
            return None
        with open(self.carpeta / f"{nombre}.lock", "a") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return None  # nadie tiene el turno: lo anotado, si queda, es de un proceso cortado
            except BlockingIOError:
                pass
        try:
            otra, agente = (self.carpeta / f"{nombre}.uso").read_text(encoding="utf-8").split("\n", 1)
        except (OSError, ValueError):
            return None
        return agente if otra != str(Path(pizarra).resolve()) else None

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
