"""¿Un modelo sirve de worker? Le da una tarea chica inventada y la pasa por la compuerta, como en un lote.

No toca ningún repositorio real ni la pizarra. Gasta un poco de cupo. No corre si hay un lote pendiente en la Pi,
porque usa la misma carpeta de trabajo que el worker.

En la Pi, como ckomiya:
  sudo systemd-run --uid=capataz --gid=capataz --wait --pipe --collect -p WorkingDirectory=/home/capataz/capataz \
    -E HOME=/home/capataz /usr/bin/python3 -u scripts/prueba_worker.py --python /srv/venv-worker/bin/python \
    --modelo opencode/mimo-v2.6-flash-free
"""
import argparse
import os
import sys
import tempfile
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent))
sys.path.insert(0, str(AQUI))

from prueba_revisor import TAREA, armar, esperar_servidor  # noqa: E402

from capataz import trabajo  # noqa: E402
from capataz.comun import Resultado  # noqa: E402
from capataz.compuerta import evaluar, informe  # noqa: E402
from capataz.ficha import leer_toml  # noqa: E402
from capataz.lote import prompt_worker  # noqa: E402
from capataz.opencode_api import ErrorApi, Limites, cliente_desde_ficha  # noqa: E402
from capataz.paquete import TareaLote, leer_tarea  # noqa: E402

LOTE = "# Lote L-PRUEBA\nProyecto Python mínimo: `cuentas.py` y sus pruebas en `tests/`."


def main(argv=None, casa: Path | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--ficha", type=Path, default=AQUI.parent / "ejemplos" / "pi" / "ficha.toml")
    p.add_argument("--agente", default="pi-opencode-worker-deepseek", help="de quién se usa el servidor y la carpeta")
    p.add_argument("--modelo", required=True)
    p.add_argument("--python")
    p.add_argument("--cualquiera", action="store_true", help="usar el agente aunque esté apagado en la ficha")
    a = p.parse_args(argv)
    if ((casa or Path.home()) / "trabajo-pendiente.json").exists():
        print("ERROR  hay un lote pendiente en la Pi: espera a que termine (usa la misma carpeta de trabajo)")
        return 2
    reglas = leer_toml(a.ficha.parent / "reglas.toml", Resultado())
    usuario = reglas.get("worker", {}).get("usuario_pruebas") if a.python else None
    try:
        cliente, agente = cliente_desde_ficha(a.ficha, a.agente, cualquiera=a.cualquiera)
        esperar_servidor(agente["api"])
    except ErrorApi as e:
        print(f"ERROR  {e}")
        return 2
    carpeta = Path(os.path.expanduser(agente["carpeta_trabajo"]))
    with tempfile.TemporaryDirectory() as d:
        repo, archivo = armar(Path(d))
        tarea = TareaLote("T1", "Total por categoría", [], archivo, TAREA)
        lim = Limites(total_s=reglas["tiempos"]["worker_max_min"] * 60,
                      inactividad_s=reglas["tiempos"]["inactividad_max_min"] * 60)
        print(f"Worker: {a.agente} con {a.modelo}", flush=True)
        trabajo.preparar(carpeta, repo, "base")
        try:
            r = cliente.correr_tarea(prompt_worker(LOTE, tarea, 1, ""), a.modelo, lim, reglas["cupo"]["frases"],
                                     titulo="capataz-prueba-worker")
            print(f"Terminó: {r.estado} en {r.segundos:.0f} s. {r.motivo[:200]}", flush=True)
            if r.estado != "terminada":
                return 1
            trabajo.liberar(carpeta, usuario, a.python)
            cambios, sha = trabajo.confirmar(repo, "base", carpeta, "intento", "prueba")
            if cambios.rechazos or sha is None:
                print("MAL   " + ("; ".join(cambios.rechazos) or "no cambió ningún archivo"))
                return 1
            v = evaluar(repo, "base", sha, leer_tarea(archivo), a.python, 600, usuario)
        except ErrorApi as e:
            print(f"ERROR  {e}")
            return 2
        finally:
            trabajo.liberar(carpeta, usuario, a.python)
            trabajo.vaciar(carpeta)
    print(f"Compuerta: {v.resultado}")
    if v.resultado != "aprobado":
        print(informe(v))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
