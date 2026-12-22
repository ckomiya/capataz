"""Lleva la carpeta del worker a otra máquina y la trae de vuelta, por el túnel del puente.

Viaja un .tar.gz por HTTP, con la misma clave que OpenCode. Lo que llega se trata como no confiable:
solo archivos normales, rutas relativas, tamaño limitado, y nunca se escribe a través de un enlace.
Lo que no viaja (enlaces, .git, opencode.json) queda en la Pi tal como estaba.
"""
from __future__ import annotations

import base64
import io
import os
import tarfile
import urllib.error
import urllib.request
from pathlib import Path, PurePosixPath

from .opencode_api import ErrorApi
from .trabajo import IGNORAR_DIRS, PROHIBIDOS, _ignorado

MAX_PAQUETE = 30_000_000   # bytes, comprimido y sin comprimir
MAX_ARCHIVOS = 5_000


class ErrorCarpeta(ErrorApi):
    """No se pudo llevar o traer la carpeta."""


def empaquetar(carpeta: Path, sin_permisos: bool = False) -> tuple[bytes, list[str]]:
    """(tar.gz, rutas incluidas). `sin_permisos` deja fuera opencode.json: no debe mandar en la otra máquina."""
    buf, rutas, total = io.BytesIO(), [], 0
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for actual, dirs, archivos in os.walk(carpeta, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d not in IGNORAR_DIRS and not (Path(actual) / d).is_symlink())
            for nombre in sorted(archivos):
                p = Path(actual) / nombre
                rel = p.relative_to(carpeta).as_posix()
                if p.is_symlink() or not p.is_file() or _ignorado(PurePosixPath(rel).parts):
                    continue
                if sin_permisos and nombre.lower() in PROHIBIDOS:
                    continue
                datos = p.read_bytes()
                total += len(datos)
                if total > MAX_PAQUETE or len(rutas) >= MAX_ARCHIVOS:
                    raise ErrorCarpeta("la carpeta es demasiado grande para mandarla por el puente")
                info = tarfile.TarInfo(rel)
                info.size = len(datos)
                tar.addfile(info, io.BytesIO(datos))
                rutas.append(rel)
    return buf.getvalue(), rutas


def _segura(rel: str) -> bool:
    partes = rel.split("/")
    return all(p not in ("", ".", "..") and "\\" not in p and ":" not in p and "\0" not in p for p in partes) \
        and not any(p.lower() in IGNORAR_DIRS for p in partes)


def leer_paquete(datos: bytes) -> dict[str, bytes]:
    """{ruta: contenido}. Rechaza el paquete entero si trae algo raro."""
    res: dict[str, bytes] = {}
    total = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(datos), mode="r:gz") as tar:
            for m in tar:
                if not m.isreg() or not _segura(m.name):
                    raise ErrorCarpeta("el paquete trae una entrada que no se admite")
                total += m.size
                if total > MAX_PAQUETE or len(res) >= MAX_ARCHIVOS:
                    raise ErrorCarpeta("el paquete es demasiado grande")
                res[m.name] = tar.extractfile(m).read()
    except (tarfile.TarError, OSError, EOFError) as e:
        raise ErrorCarpeta(f"paquete ilegible ({e.__class__.__name__})") from None
    return res


def aplicar(archivos: dict[str, bytes], carpeta: Path, enviados: list[str] = ()) -> None:
    """Borra los `enviados` y escribe `archivos`. Nunca atraviesa un enlace simbólico."""
    def destino(rel: str) -> Path:
        p = carpeta
        for parte in rel.split("/"):
            p = p / parte
            if p.is_symlink():
                raise ErrorCarpeta("el paquete intenta escribir sobre un enlace")
        return p

    try:
        for rel in enviados:
            destino(rel).unlink(missing_ok=True)
        for rel, contenido in archivos.items():
            p = destino(rel)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(contenido)
    except OSError as e:
        raise ErrorCarpeta(f"no se pudo escribir la carpeta ({e.__class__.__name__})") from None


class Transporte:
    """Cliente del servicio de carpeta del puente."""

    def __init__(self, url: str, clave: str, usuario: str = "opencode", espera: float = 60):
        self.url, self.espera = url.rstrip("/") + "/carpeta", espera
        self._auth = "Basic " + base64.b64encode(f"{usuario}:{clave}".encode()).decode()

    def _pedir(self, metodo: str, datos: bytes | None = None) -> bytes:
        req = urllib.request.Request(self.url, data=datos, method=metodo)
        req.add_header("Authorization", self._auth)
        try:
            with urllib.request.urlopen(req, timeout=self.espera) as r:
                cuerpo = r.read(MAX_PAQUETE + 1)
        except urllib.error.HTTPError as e:
            raise ErrorCarpeta(f"el puente rechazó la carpeta (código {e.code})") from None
        except Exception as e:  # red, tiempo, conexión rechazada
            raise ErrorCarpeta(f"no se pudo hablar con el puente ({e.__class__.__name__})") from None
        if len(cuerpo) > MAX_PAQUETE:
            raise ErrorCarpeta("el paquete es demasiado grande")
        return cuerpo

    def enviar(self, carpeta: Path) -> list[str]:
        datos, rutas = empaquetar(carpeta, sin_permisos=True)
        self._pedir("PUT", datos)
        return rutas

    def recibir(self, carpeta: Path, enviados: list[str]) -> None:
        aplicar(leer_paquete(self._pedir("GET")), carpeta, enviados)
