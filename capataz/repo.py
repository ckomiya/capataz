"""Lo que el capataz necesita de git: leer, sacar copias, crear commits y ramas locales y (paso 6d) subir ramas.

Sin shell. La única función que usa la red es `subir`, y es la única pieza del capataz que sube a GitHub.
"""
from __future__ import annotations

import io
import os
import re
import shlex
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


def git(repo: Path, *args: str, binario: bool = False, env: dict | None = None):
    r = subprocess.run(["git", "-C", str(repo), "-c", "core.quotepath=off", *args],
                       capture_output=True, env=_entorno_limpio(env), check=False)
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


def extraer(repo: Path, ref: str, destino: Path) -> None:
    """Saca una versión (sin .git) en una carpeta que ya existe."""
    commit = resolver(repo, ref)
    datos = git(repo, "archive", "--format=tar", commit, binario=True)
    try:
        with tarfile.open(fileobj=io.BytesIO(datos)) as tar:
            tar.extractall(destino, filter="data")
    except (tarfile.TarError, OSError) as e:
        raise ErrorGit(f"no se pudo extraer {ref}: {e.__class__.__name__}")


def mover_rama(repo: Path, rama: str, ref: str) -> str:
    """Hace que la rama local apunte a ref (la crea si no existe). Devuelve el commit."""
    if rama.startswith("-") or " " in rama:
        raise ErrorGit(f"nombre de rama no válido: {rama}")
    commit = resolver(repo, ref)
    git(repo, "update-ref", f"refs/heads/{rama}", commit)
    return commit


def commit_desde_carpeta(repo: Path, base: str, carpeta: Path, rama: str, mensaje: str,
                         autor: str = "capataz", correo: str = "capataz@localhost") -> str:
    """Commit hijo de `base` cuyo contenido es exactamente `carpeta`; deja `rama` apuntando a él.

    No toca la carpeta de trabajo del repositorio: usa un índice temporal. No corre hooks.
    """
    commit_base = resolver(repo, base)
    with tempfile.TemporaryDirectory(prefix="capataz-idx-") as d:
        env = {"GIT_INDEX_FILE": str(Path(d) / "indice"), "GIT_WORK_TREE": str(carpeta),
               "GIT_AUTHOR_NAME": autor, "GIT_AUTHOR_EMAIL": correo,
               "GIT_COMMITTER_NAME": autor, "GIT_COMMITTER_EMAIL": correo}
        git(repo, "read-tree", commit_base, env=env)
        git(repo, "add", "-A", env=env)
        arbol = git(repo, "write-tree", env=env).strip()
        nuevo = git(repo, "commit-tree", arbol, "-p", commit_base, "-m", mensaje, env=env).strip()
    mover_rama(repo, rama, nuevo)
    return nuevo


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


# --- subir a GitHub (paso 6d) ---------------------------------------------------------------------------------
RAMAS_SUBIBLES = re.compile(r"^(lote-[A-Za-z0-9._-]+|capataz/pizarra(-[a-z0-9]+)?)$")
ARCHIVOS_PIZARRA = ("estado.json", "registro.jsonl", "plan.md", "informe.md")


def commit_pizarra(repo: Path, carpeta: Path, rama: str = "capataz/pizarra", mensaje: str = "pizarra",
                   autor: str = "capataz", correo: str = "capataz@localhost") -> str | None:
    """Commit con solo los archivos de la pizarra, hijo del anterior de `rama` (historia propia, sin tocar el código).

    Devuelve None si no hay archivos o no cambió nada desde el último commit.
    """
    presentes = [a for a in ARCHIVOS_PIZARRA if (carpeta / a).is_file() and not (carpeta / a).is_symlink()]
    if not presentes:
        return None
    previo = resolver(repo, f"refs/heads/{rama}") if _existe(repo, rama) else None
    with tempfile.TemporaryDirectory(prefix="capataz-idx-") as d:
        env = {"GIT_INDEX_FILE": str(Path(d) / "indice"), "GIT_WORK_TREE": str(carpeta),
               "GIT_AUTHOR_NAME": autor, "GIT_AUTHOR_EMAIL": correo,
               "GIT_COMMITTER_NAME": autor, "GIT_COMMITTER_EMAIL": correo}
        git(repo, "add", "--", *presentes, env=env)
        arbol = git(repo, "write-tree", env=env).strip()
        if previo and git(repo, "rev-parse", f"{previo}^{{tree}}").strip() == arbol:
            return None
        args = ["commit-tree", arbol, "-m", mensaje] + (["-p", previo] if previo else [])
        nuevo = git(repo, *args, env=env).strip()
    mover_rama(repo, rama, nuevo)
    return nuevo


def _existe(repo: Path, rama: str) -> bool:
    try:
        git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{rama}^{{commit}}")
        return True
    except ErrorGit:
        return False


def subir(repo: Path, rama: str, remoto: str, clave_ssh: Path | None = None, principal: str = "main") -> str:
    """Sube una rama local a `remoto` con una orden explícita y sin forzar. Devuelve el commit subido.

    Solo `lote-<id>` y `capataz/pizarra`; nunca la rama principal. Si el remoto tiene algo que esta rama no
    tiene, GitHub lo rechaza (no se usa --force). La clave SSH se pasa por ruta; su contenido no se lee ni se imprime.
    """
    if rama == principal or not RAMAS_SUBIBLES.match(rama):
        raise ErrorGit(f"el capataz no sube la rama «{rama}» (solo lote-<id> y capataz/pizarra, nunca {principal})")
    if not remoto or remoto.startswith("-") or any(c.isspace() for c in remoto):
        raise ErrorGit("la dirección del remoto no es válida")
    commit = resolver(repo, f"refs/heads/{rama}")
    env = {"HOME": os.environ.get("HOME", "")}
    ssh = "ssh -o BatchMode=yes -o StrictHostKeyChecking=yes"
    if clave_ssh:
        ssh += f" -i {shlex.quote(str(clave_ssh))} -o IdentitiesOnly=yes"
    env["GIT_SSH_COMMAND"] = ssh
    r = subprocess.run(["git", "-C", str(repo), "-c", "core.hooksPath=/dev/null", "push", "--no-verify", remoto,
                        f"refs/heads/{rama}:refs/heads/{rama}"],
                       capture_output=True, env=_entorno_limpio(env), check=False, timeout=120)
    if r.returncode != 0:
        ultima = [x for x in r.stderr.decode("utf-8", "replace").strip().splitlines() if x.strip()][-1:] or [""]
        raise ErrorGit(f"git push de {rama} falló: {ultima[0][:300]}")
    return commit
