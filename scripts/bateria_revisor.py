"""Corre el revisor (paso 4b) sobre las ramas rev/NN de gastos-exp y guarda lo que contestó.

Cada rama es un commit de tarea encima de su punto de partida (primer padre). La tarea se lee del
propio repositorio (tareas/L1-T<n>.md). NO abre la clave de respuestas: puntuar es un paso aparte,
con permiso de Chris, después de correr.
Uso:
  python3 scripts/bateria_revisor.py REPO MAPA.csv --ficha F --modelo M [--python PY] [--salida res.json]
"""
import argparse
import csv
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from capataz.ficha import leer_toml  # noqa: E402
from capataz.comun import Resultado  # noqa: E402
from capataz.opencode_api import Limites, cliente_desde_ficha  # noqa: E402
from capataz.revisor import revisar  # noqa: E402


def main():
    p = argparse.ArgumentParser()
    p.add_argument("repo", type=Path)
    p.add_argument("mapa", type=Path)
    p.add_argument("--ficha", type=Path, required=True)
    p.add_argument("--reglas", type=Path)
    p.add_argument("--modelo", required=True)
    p.add_argument("--python")
    p.add_argument("--prefijo", default="origin/")
    p.add_argument("--salida", type=Path, default=Path("resultados_revisor.json"))
    a = p.parse_args()
    reglas = leer_toml(a.reglas or a.ficha.parent / "reglas.toml", Resultado())
    cliente, _ = cliente_desde_ficha(a.ficha)
    lim = Limites(total_s=reglas["tiempos"]["revisor_max_min"] * 60,
                  inactividad_s=reglas["tiempos"]["inactividad_max_min"] * 60)
    resultados = []
    if a.salida.exists():  # se puede reanudar si el cupo diario se agota a la mitad
        resultados = json.loads(a.salida.read_text(encoding="utf-8"))
        # un fallo del revisor (red, tiempo, error) no es un juicio sobre el código: se vuelve a correr
        resultados = [r for r in resultados if r["estado"] in ("", "terminada")]
    hechas = {r["rama"] for r in resultados}
    seguidos = 0
    for fila in csv.DictReader(a.mapa.read_text(encoding="utf-8").splitlines()):
        rama = fila["rama"]
        if rama in hechas:
            continue
        ref = a.prefijo + rama
        tarea = subprocess.run(["git", "-C", str(a.repo), "show", f"{ref}:tareas/L1-T{fila['tarea']}.md"],
                               capture_output=True, text=True, check=True).stdout
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "tarea.md"
            ruta.write_text(tarea, encoding="utf-8")
            r = revisar(cliente, a.modelo, a.repo, f"{ref}~1", ref, ruta, a.python, 600, lim, reglas["cupo"]["frases"])
        print(f"{rama}  tarea {fila['tarea']}  {r.decision}  ({r.intentos} intento(s))  {r.motivo[:100]}", flush=True)
        if r.decision == "pausa_cupo":
            print("Cupo agotado: se detiene. Vuelve a correr cuando se reinicie; sigue donde quedó.")
            break
        if r.estado_tarea not in ("", "terminada"):
            seguidos += 1
            print("  (fallo del revisor, no se guarda: se repite en la próxima corrida)", flush=True)
            if seguidos >= 2:
                print("Dos fallos seguidos: se detiene. Revisa la red o el servidor y vuelve a correr.")
                break
            continue
        seguidos = 0
        resultados.append({"rama": rama, "decision": r.decision, "motivo": r.motivo, "segundos": r.segundos,
                           "estado": r.estado_tarea, "intentos": r.intentos, "respuesta": r.respuesta})
        a.salida.write_text(json.dumps(resultados, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n{len(resultados)} de 12 válidas -> {a.salida}")


if __name__ == "__main__":
    main()
