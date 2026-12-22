"""Carpeta del worker (T4): una copia SIN .git de la versión de partida.

El worker edita archivos ahí. El capataz nunca corre git dentro de esa carpeta (un .git manipulado
podría ejecutar comandos): compara archivo por archivo contra la versión de partida y, si todo es
aceptable, construye el commit desde una copia limpia. Enlaces simbólicos, archivos raros, archivos
enormes y los de permisos de OpenCode se rechazan.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import stat
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from . import repo as git

IGNORAR_DIRS = {".git", "__pycache__", ".pytest_cache", ".venv", "venv", ".mypy_cache", ".ruff_cache", ".opencode"}
IGNORAR_EXT = (".pyc", ".pyo")
PROHIBIDOS = {"opencode.json", "opencode.jsonc"}  # permisos de OpenCode: el worker no los toca (V3b)
MAX_BYTES = 1_000_000
MAX_CAMBIOS = 200


class ErrorTrabajo(Exception):
    pass


@dataclass
class Cambios:
    agregados: list[str] = field(default_factory=list)
    modificados: list[str] = field(default_factory=list)
    borrados: list[str] = field(default_factory=list)
    rechazos: list[str] = field(default_factory=list)  # por qué no se acepta lo que hizo el worker

    @property
    def vacio(self) -> bool:
        return not (self.agregados or self.modificados or self.borrados)

    @property
    def archivos(self) -> list[str]:
        return sorted(self.agregados + self.modificados + self.borrados)


# Corre como el usuario del worker: abre lo que él creó (p. ej. un --basetemp de pytest, que nace 700).
LIBERAR = """
import os, stat, sys
for raiz, dirs, archivos in os.walk(sys.argv[1]):
    for nombre in dirs + archivos:
        ruta = os.path.join(raiz, nombre)
        try:
            e = os.lstat(ruta)
            if e.st_uid == os.getuid() and not stat.S_ISLNK(e.st_mode):
                os.chmod(ruta, stat.S_IMODE(e.st_mode) | (0o777 if stat.S_ISDIR(e.st_mode) else 0o666))
        except OSError:
            pass
"""


def liberar(carpeta: Path, usuario: str | None, python: str | None) -> None:
    """Da al capataz acceso a lo que el worker dejó cerrado en su carpeta, para poder leerlo y borrarlo.

    Usa el mismo permiso de sudo que las pruebas (solo ese intérprete, como ese usuario). Sin usuario aparte no
    hace falta. Si falla no dice nada: el error saldrá al leer o borrar la carpeta.
    """
    if not (usuario and python and carpeta.is_dir()):
        return
    try:
        subprocess.run(["sudo", "-n", "-u", usuario, "--", python, "-I", "-B", "-c", LIBERAR, str(carpeta.resolve())],
                       cwd="/", capture_output=True, check=False, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        pass


def vaciar(carpeta: Path) -> None:
    """Borra el contenido (no la carpeta). Un enlace se quita como enlace, sin seguirlo."""
    carpeta.mkdir(parents=True, exist_ok=True)
    for entrada in carpeta.iterdir():
        if entrada.is_symlink() or entrada.is_file():
            entrada.unlink()
        else:
            shutil.rmtree(entrada)


def preparar(carpeta: Path, repo: Path, ref: str) -> None:
    """Deja la carpeta del worker limpia, con la versión `ref` y sin .git.

    El worker corre con otro usuario que el capataz, así que todo lo extraído queda escribible para
    él (archivos 666, carpetas 777; el bit de ejecutable se conserva). Quién entra lo limita la
    carpeta padre, no estos permisos.
    """
    vaciar(carpeta)
    git.extraer(repo, ref, carpeta)
    abrir_permisos(carpeta)


def abrir_permisos(carpeta: Path) -> None:
    """Archivos rw para todos (rwx si ya eran ejecutables) y carpetas rwx. No sigue enlaces."""
    for raiz, dirs, archivos in os.walk(carpeta):
        for d in dirs:
            ruta = os.path.join(raiz, d)
            if not os.path.islink(ruta):
                os.chmod(ruta, 0o777)
        for a in archivos:
            ruta = os.path.join(raiz, a)
            if os.path.islink(ruta):
                continue
            modo = os.stat(ruta).st_mode
            os.chmod(ruta, 0o777 if modo & stat.S_IXUSR else 0o666)


def _ignorado(partes: tuple[str, ...]) -> bool:
    return any(p in IGNORAR_DIRS for p in partes[:-1]) or partes[-1].endswith(IGNORAR_EXT) or \
        (partes[-1] in IGNORAR_DIRS)


def _huellas(raiz: Path, rechazos: list[str] | None = None) -> dict[str, str]:
    """{ruta relativa con /: sha256}. Anota en `rechazos` lo que no se admite."""
    res: dict[str, str] = {}
    for actual, dirs, archivos in os.walk(raiz, followlinks=False):
        rel_dir = Path(actual).relative_to(raiz)
        for d in list(dirs):
            p = Path(actual) / d
            if p.is_symlink():
                dirs.remove(d)
                if rechazos is not None:
                    rechazos.append(f"enlace simbólico: {(rel_dir / d).as_posix()}")
            elif d in IGNORAR_DIRS:
                dirs.remove(d)
        for a in archivos:
            p = Path(actual) / a
            rel = (rel_dir / a).as_posix()
            partes = PurePosixPath(rel).parts
            if _ignorado(partes):
                continue
            modo = p.lstat().st_mode
            if stat.S_ISLNK(modo):
                if rechazos is not None:
                    rechazos.append(f"enlace simbólico: {rel}")
                continue
            if not stat.S_ISREG(modo):
                if rechazos is not None:
                    rechazos.append(f"archivo no regular: {rel}")
                continue
            if p.stat().st_size > MAX_BYTES:
                if rechazos is not None:
                    rechazos.append(f"archivo de más de {MAX_BYTES} bytes: {rel}")
                continue
            res[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return res


def comparar(carpeta: Path, base: Path) -> Cambios:
    """Qué cambió la carpeta del worker respecto de la copia limpia `base`."""
    c = Cambios()
    ahora = _huellas(carpeta, c.rechazos)
    antes = _huellas(base)
    for rel, h in ahora.items():
        if rel not in antes:
            c.agregados.append(rel)
        elif antes[rel] != h:
            c.modificados.append(rel)
    c.borrados = [r for r in antes if r not in ahora]
    for rel in c.archivos:
        if PurePosixPath(rel).name in PROHIBIDOS:
            c.rechazos.append(f"toca los permisos de OpenCode: {rel}")
    if len(c.archivos) > MAX_CAMBIOS:
        c.rechazos.append(f"cambia {len(c.archivos)} archivos (máximo {MAX_CAMBIOS})")
    return c


def confirmar(repo: Path, base_ref: str, carpeta: Path, rama: str, mensaje: str):
    """Compara y, si no hay rechazos ni cambios vacíos, crea el commit en `rama`. Devuelve (Cambios, sha|None)."""
    with tempfile.TemporaryDirectory(prefix="capataz-base-") as d:
        limpia = Path(d)
        git.extraer(repo, base_ref, limpia)
        c = comparar(carpeta, limpia)
        if c.rechazos or c.vacio:
            return c, None
        for rel in c.borrados:
            (limpia / rel).unlink()
        for rel in c.agregados + c.modificados:
            destino = limpia / rel
            destino.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(carpeta / rel, destino)
        sha = git.commit_desde_carpeta(repo, base_ref, limpia, rama, mensaje)
    return c, sha
