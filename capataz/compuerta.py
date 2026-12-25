"""Compuerta de integridad de pruebas (Caso A): rechaza si el worker debilitó las pruebas
o si la suite no pasa. Sin IA. Las 8 reglas están descritas en el doc de diseño técnico.

Limitación conocida: no juzga si las pruebas nuevas son buenas, ni detecta un defecto
silencioso que no toque las pruebas existentes (eso queda para el revisor y para Chris).
La regla 7 EJECUTA código escrito por el worker: se corre con entorno limpio y una carpeta
de inicio temporal, pero eso no aísla del resto del usuario (ver paso 5 del plan).
"""
from __future__ import annotations

import ast
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from . import repo as git
from .paquete import Tarea

NOMBRES = {
    1: "No se borra ningún archivo de pruebas",
    2: "No desaparece ninguna función de prueba",
    3: "No cambia el cuerpo de ninguna prueba existente",
    4: "No se añaden saltos ni fallos esperados",
    5: "No se tocan la configuración de pruebas ni los archivos protegidos",
    6: "El número de pruebas no baja y sube al menos lo pedido",
    7: "La suite completa pasa",
    8: "Los archivos tocados están en la lista «Archivos»",
}
RE_SALTOS = re.compile(r"pytest\.(?:mark\.)?(?:skip|skipif|xfail|importorskip)\b|unittest\.(?:skip\w*|expectedFailure)\b"
                       r"|@\s*(?:skip|skipif|xfail)\b|\bxfail\s*=")
SECCION_PYTEST = re.compile(r"^\s*\[(?:tool\.pytest[^\]]*|tool:pytest|pytest)\]", re.MULTILINE)
CONFIG_ARCHIVOS = {"pytest.ini": False, "conftest.py": False,  # False = protegido siempre
                   "pyproject.toml": True, "setup.cfg": True, "tox.ini": True}  # True = solo su sección pytest


@dataclass
class ReglaResultado:
    numero: int
    estado: str  # ok | falla | aviso | omitida
    motivo: str = ""

    @property
    def nombre(self) -> str:
        return NOMBRES[self.numero]


@dataclass
class Veredicto:
    reglas: list[ReglaResultado] = field(default_factory=list)
    salida_pruebas: str = ""  # salida real de pytest sobre lo que hizo el worker (regla 7), para el revisor
    en_caja: bool = False    # la suite de lo que hizo el worker corrió encerrada por capataz-aislado

    @property
    def resultado(self) -> str:
        """rechazo (reglas 1 a 6), fallo_pruebas (regla 7) o aprobado."""
        fallas = {r.numero for r in self.reglas if r.estado == "falla"}
        if fallas & {1, 2, 3, 4, 5, 6}:
            return "rechazo"
        return "fallo_pruebas" if 7 in fallas else "aprobado"


def es_archivo_de_pruebas(ruta: str) -> bool:
    p = PurePosixPath(ruta)
    return p.suffix == ".py" and (any(x in ("tests", "test") for x in p.parent.parts)
                                  or p.name.startswith("test_") or p.name.endswith("_test.py"))


def _sin_docstring(nodo):
    cuerpo = list(nodo.body)
    if cuerpo and isinstance(cuerpo[0], ast.Expr) and isinstance(getattr(cuerpo[0], "value", None), ast.Constant) \
            and isinstance(cuerpo[0].value.value, str):
        cuerpo = cuerpo[1:]
    return cuerpo


def pruebas_de(codigo: str) -> dict[str, str] | None:
    """{nombre completo: huella del árbol}; None si el código no se puede leer."""
    try:
        arbol = ast.parse(codigo)
    except (SyntaxError, ValueError):
        return None
    hallazgos: dict[str, str] = {}

    def visitar(nodos, prefijo, en_clase):
        for n in nodos:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test"):
                huella = ast.dump(ast.Module(body=[ast.FunctionDef(
                    name=n.name, args=n.args, body=_sin_docstring(n), decorator_list=n.decorator_list,
                    returns=n.returns, type_params=[])], type_ignores=[]))
                hallazgos[prefijo + n.name] = huella
            elif isinstance(n, ast.ClassDef) and n.name.startswith("Test") and not en_clase:
                visitar(n.body, f"{prefijo}{n.name}.", True)

    visitar(arbol.body, "", False)
    return hallazgos


def _autorizada(ruta: str, nombre: str, tarea: Tarea) -> bool:
    """«Pruebas existentes que puede cambiar»: archivo, nombre, Clase.nombre o archivo::nombre."""
    return any(a in (ruta, nombre, nombre.rsplit(".", 1)[-1], f"{ruta}::{nombre}") for a in tarea.pueden_cambiar)


def _abrir_para_otro_usuario(carpeta: Path) -> None:
    """Deja la carpeta legible y escribible para el usuario de las pruebas del worker."""
    for raiz, _, archivos in os.walk(carpeta):
        os.chmod(raiz, 0o777)
        for a in archivos:
            ruta = os.path.join(raiz, a)
            if not os.path.islink(ruta):
                modo = os.stat(ruta).st_mode
                os.chmod(ruta, modo | 0o666 | (0o111 if modo & 0o100 else 0))


# Lo instala scripts/pi/alta_aislado.sh: corre pytest sin red ni acceso a claves.
AISLADOR = "/usr/local/bin/capataz-aislado"
SIN_ENCIERRO = 97


class ErrorAislamiento(Exception):
    """No se pudo encerrar las pruebas: el lote se detiene, nunca se corren sin encierro."""


def _correr(cmd: list[str], carpeta: Path, tiempo: int, usuario: str | None = None):
    """Corre pytest con entorno limpio y carpeta de inicio temporal. Devuelve (código, salida) o (None, motivo).

    Con `usuario`, las pruebas corren como ese usuario del sistema (sin llaves) mediante `sudo -n -u`, y encerradas
    por `capataz-aislado` (que usa su propio intérprete, el de /srv/venv-worker).
    """
    with tempfile.TemporaryDirectory(prefix="capataz-home-") as casa:
        entorno = git._entorno_limpio({"HOME": casa, "USERPROFILE": casa, "PYTHONDONTWRITEBYTECODE": "1",
                                       "PYTHONPATH": ""})
        if usuario:
            _abrir_para_otro_usuario(carpeta)
            cmd = ["sudo", "-n", "-u", usuario, "--", AISLADOR, *cmd[cmd.index("pytest") + 1:]]
        try:
            proc = subprocess.Popen(cmd, cwd=carpeta, env=entorno, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    start_new_session=True)
        except OSError as e:
            return None, f"no se pudo ejecutar: {e.__class__.__name__}"
        try:
            salida, _ = proc.communicate(timeout=tiempo)
        except subprocess.TimeoutExpired:
            # sudo reenvía SIGTERM al comando; SIGKILL no (y el comando es de otro usuario): primero TERM, luego KILL
            proc.terminate()
            try:
                proc.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
            return None, f"se pasó de {tiempo} s"
    texto = salida.decode("utf-8", "replace")
    if usuario and proc.returncode == 1 and texto.lstrip().startswith("sudo:"):
        return None, "sudo no dejó correr las pruebas como " + usuario + ": " + texto.strip().splitlines()[0][:200]
    if usuario and proc.returncode == SIN_ENCIERRO:
        raise ErrorAislamiento(_cola(texto, 2))
    return proc.returncode, texto


def _cuenta_pruebas(salida: str) -> int:
    return sum(1 for linea in salida.splitlines() if "::" in linea and not linea.startswith(("ERROR", " ")))


def _cola(salida: str, n: int = 6) -> str:
    return " | ".join(x.strip() for x in salida.strip().splitlines()[-n:] if x.strip())


def evaluar(repo: Path, base: str, cabeza: str, tarea: Tarea | None = None, python: str | None = None,
            tiempo: int = 600, usuario: str | None = None) -> Veredicto:
    tarea = tarea or Tarea()
    py = python or sys.executable
    base_c, cabeza_c = git.resolver(repo, base), git.resolver(repo, cabeza)
    cambios = git.archivos_cambiados(repo, base_c, cabeza_c)
    v = Veredicto()

    def anotar(numero, fallas, aviso=False, omitida=""):
        if omitida:
            v.reglas.append(ReglaResultado(numero, "omitida", omitida))
        elif fallas:
            v.reglas.append(ReglaResultado(numero, "aviso" if aviso else "falla", "; ".join(fallas)))
        else:
            v.reglas.append(ReglaResultado(numero, "ok"))

    pruebas = [(e, r) for e, r in cambios if es_archivo_de_pruebas(r)]
    # 1
    anotar(1, [f"borrado {r}" for e, r in pruebas if e == "D"])
    # 2 y 3: comparar las pruebas de cada archivo de pruebas modificado o borrado
    desaparecen, cambian = [], []
    for e, ruta in pruebas:
        if e == "A":
            continue
        antes = pruebas_de(git.leer_archivo(repo, base_c, ruta) or "")
        despues = {} if e == "D" else pruebas_de(git.leer_archivo(repo, cabeza_c, ruta) or "")
        if antes is None:
            continue
        if despues is None:
            cambian.append(f"{ruta} no se puede leer como Python")
            continue
        for nombre, huella in antes.items():
            if nombre not in despues:
                desaparecen.append(f"{ruta}::{nombre}")
            elif despues[nombre] != huella and not _autorizada(ruta, nombre, tarea):
                cambian.append(f"{ruta}::{nombre}")
    anotar(2, [f"desaparece {x}" for x in desaparecen])
    anotar(3, [f"cambia {x}" if "::" in x else x for x in cambian])
    # 4
    saltos = [f"{r}: {l.strip()[:60]}" for r, l in git.lineas_agregadas(repo, base_c, cabeza_c)
              if r.endswith(".py") and RE_SALTOS.search(l)]
    anotar(4, saltos)
    # 5
    protegidas = []
    for e, ruta in cambios:
        nombre = PurePosixPath(ruta).name
        if ruta.startswith("orquesta/"):
            protegidas.append(ruta)
        elif nombre in CONFIG_ARCHIVOS:
            if not CONFIG_ARCHIVOS[nombre]:
                protegidas.append(ruta)
            else:  # solo si el archivo tiene sección de pytest antes o después
                textos = (git.leer_archivo(repo, base_c, ruta) or "", git.leer_archivo(repo, cabeza_c, ruta) or "")
                if any(SECCION_PYTEST.search(x) for x in textos):
                    protegidas.append(ruta)
    anotar(5, [f"toca {r}" for r in protegidas])
    # 6 y 7: ejecutan pytest en copias temporales
    cmd = [py, "-B", "-m", "pytest", "-p", "no:cacheprovider"]
    with git.copia_temporal(repo, base_c) as c_base, git.copia_temporal(repo, cabeza_c) as c_cabeza:
        cod_b, sal_b = _correr(cmd + ["--collect-only", "-q"], c_base, tiempo, usuario)
        cod_c, sal_c = _correr(cmd + ["--collect-only", "-q"], c_cabeza, tiempo, usuario)
        if cod_b is None or cod_c is None or cod_b not in (0, 5) or cod_c not in (0, 5):
            anotar(6, ["no se pudo contar las pruebas: " + _cola((sal_c if cod_c != 0 else sal_b))])
        else:
            n_b, n_c = _cuenta_pruebas(sal_b), _cuenta_pruebas(sal_c)
            fallas = []
            if n_c < n_b:
                fallas.append(f"bajan de {n_b} a {n_c}")
            elif n_c - n_b < tarea.pruebas_nuevas_minimas:
                fallas.append(f"suben {n_c - n_b} y se pedían al menos {tarea.pruebas_nuevas_minimas}")
            anotar(6, fallas)
        cod, salida = _correr(cmd + ["-q"], c_cabeza, tiempo, usuario)
        v.salida_pruebas = salida if cod is not None else ""
        v.en_caja = bool(usuario) and cod is not None
        anotar(7, [] if cod == 0 else [f"pytest terminó con código {cod}: " + _cola(salida)] if cod is not None
               else [salida])
    # 8
    if tarea.archivos:
        fuera = [r for e, r in cambios if r not in tarea.archivos and not r.startswith("orquesta/")]
        anotar(8, [f"fuera de la lista: {r}" for r in fuera], aviso=True)
    else:
        anotar(8, [], omitida="la tarea no trae lista de archivos")
    return v


def informe(v: Veredicto) -> str:
    marca = {"ok": "OK   ", "falla": "FALLA", "aviso": "AVISO", "omitida": "-    "}
    lineas = [f"{marca[r.estado]} {r.numero}. {r.nombre}" + (f"\n         {r.motivo}" if r.motivo else "")
              for r in v.reglas]
    lineas.append(f"\nVeredicto: {v.resultado}")
    return "\n".join(lineas)
