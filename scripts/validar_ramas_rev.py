"""Corre la compuerta sobre las ramas rev/NN de gastos-exp y escribe una tabla.

Cada rama rev/NN es un commit de tarea encima de su punto de partida (su primer padre).
No abre la clave de la batería: solo imprime lo que hace la compuerta.

Dos lecturas (la diferencia importa, ver el doc de diseño):
  A (uso real, por defecto): se compara contra el punto de partida de la tarea.
  B (--limpia REF): se compara contra la versión limpia de esa misma tarea (commit de REF con el
    mismo asunto). Es la lectura con la que se preparó la batería, pero en uso real la versión
    limpia no existe.
Uso:
  python scripts/validar_ramas_rev.py REPO --ramas origin/rev/01 ... [--minimas 6] [--limpia origin/exp/L1-B] [--python PY]
"""
import argparse
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from capataz.compuerta import evaluar  # noqa: E402
from capataz.paquete import Tarea  # noqa: E402


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("repo", type=Path)
    p.add_argument("--ramas", nargs="+", required=True)
    p.add_argument("--minimas", type=int, default=6)
    p.add_argument("--python")
    p.add_argument("--limpia", help="rama con las versiones limpias (lectura B)")
    a = p.parse_args()
    limpias = {}
    if a.limpia:
        for linea in _git(a.repo, "log", "--format=%H %s", a.limpia).splitlines():
            h, asunto = linea.split(" ", 1)
            limpias.setdefault(asunto, h)
    print("| rama | veredicto | reglas que fallan | motivos |\n| --- | --- | --- | --- |")
    for rama in a.ramas:
        if a.limpia:
            base, tarea = limpias[_git(a.repo, "log", "-1", "--format=%s", rama)], Tarea()
        else:
            base, tarea = f"{rama}~1", Tarea(pruebas_nuevas_minimas=a.minimas)
        v = evaluar(a.repo, base, rama, tarea, a.python)
        fallas = [r for r in v.reglas if r.estado == "falla"]
        motivos = " / ".join(f"{r.numero}: {r.motivo[:110]}" for r in fallas)
        print(f"| {rama.split('/', 1)[-1]} | {v.resultado} | {', '.join(str(r.numero) for r in fallas) or '-'} | {motivos} |")


if __name__ == "__main__":
    main()
