"""Lo que la compuerta necesita de git: solo lectura y una copia temporal. Sin shell, sin red.

Subir a GitHub (commit y push) llega en el paso 5.
"""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import tarfile
import tempfile
from contextlib import contextmanager
from pathlib import Path


class ErrorGit(Exception):
    """Un comando de git falló o el repositorio no es el esperado."""


def _entorno_limpio(extra: dict | None = None) -> dict:
    """Entorno sin claves: solo lo mínimo para que git y python funcionen."""
    base = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL") if k in os.environ}
    base.update({"GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1"})
    base.update(extra or {})
    return base


def git(repo: Path, *args: str, binario: bool = False):
    r = subprocess.run(["git", "-C", str(repo), "-c", "core.quotepath=off", *args],
                       capture_output=True, env=_entorno_limpio(), check=False)
    if r.returncode != 0:
        raise ErrorGit(f"git {' '.join(args[:2])} falló: {r.stderr.decode('utf-8', 'replace').strip()}")
    return r.stdout if binario else r.stdout.decode("utf-8", "replace")


def resolver(repo: Path, ref: str) -> str:
    """Devuelve el commit al que apunta ref (rama, etiqueta o commit)."""
    if ref.startswith("-"):
        raise ErrorGit(f"referencia no válida: {ref}")
    return git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").strip()


def archivos_cambiados(repo: Path, base: str, cabeza: str) -> list[tuple[str, str]]:
    """Lista de (estado, ruta): A añadido, M modificado, D borrado. Un renombrado cuenta como D + A."""
    salida = git(repo, "diff", "--name-status", "--no-renames", "-z", base, cabeza)
    partes = [p for p in salida.split("\0") if p]
    return [(partes[i], partes[i + 1]) for i in range(0, len(partes) - 1, 2)]


def leer_archivo(repo: Path, ref: str, ruta: str) -> str | None:
    """Contenido de un archivo en esa versión, o None si no existe."""
    r = subprocess.run(["git", "-C", str(repo), "show", f"{ref}:{ruta}"], capture_output=True,
                       env=_entorno_limpio(), check=False)
    return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None


def lineas_agregadas(repo: Path, base: str, cabeza: str) -> list[tuple[str, str]]:
    """(ruta, línea) de cada línea añadida en el diff."""
    salida = git(repo, "diff", "--no-renames", "-U0", base, cabeza)
    ruta, res = "", []
    for linea in salida.splitlines():
        if linea.startswith("+++ "):
            ruta = linea[6:] if linea.startswith("+++ b/") else ""
        elif linea.startswith("+") and not linea.startswith("+++"):
            res.append((ruta, linea[1:]))
    return res


@contextmanager
def copia_temporal(repo: Path, ref: str):
    """Saca una copia de una versión en una carpeta temporal y la borra al terminar."""
    commit = resolver(repo, ref)
    carpeta = Path(tempfile.mkdtemp(prefix="capataz-"))
    try:
        datos = git(repo, "archive", "--format=tar", commit, binario=True)
        with tarfile.open(fileobj=io.BytesIO(datos)) as tar:
            tar.extractall(carpeta, filter="data")  # "data": sin rutas absolutas ni enlaces fuera de la carpeta
        yield carpeta
    except (tarfile.TarError, OSError) as e:
        raise ErrorGit(f"no se pudo extraer la copia temporal: {e.__class__.__name__}")
    finally:
        shutil.rmtree(carpeta, ignore_errors=True)
