"""Servicio (paso 6f): corre el lote que Chris dejó pendiente y no lo suelta hasta resolverlo.

El trabajo pendiente es un archivo JSON {"args": [...]} con los argumentos de `capataz lote`. systemd (capataz-lote.path)
arranca este programa cuando el archivo existe, también después de un reinicio. Según el código de salida del lote:
0 o 1 (terminado) -> hecho; 3 (pausado) -> otra vez en 6 horas, salvo que Chris lo haya parado; 4 (un servidor no
responde o no hay red) -> se reintenta pronto; cualquier otro, o demasiados 4 seguidos -> se abandona y se avisa.
El archivo se renombra (.hecho, .parado, .fallido) para no repetir ni reenviar avisos.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

ESPERA_CUPO_S = 6 * 3600                        # F3
ESPERAS_ARRANQUE = [5, 10, 30] + [60] * 17      # unos 18 minutos sin servidor o sin red
UNA_CORRIDA_LARGA_S = 600                       # si el lote avanzó este rato, los fallos anteriores no cuentan


def _apartar(ruta: Path, como: str) -> None:
    os.replace(ruta, ruta.with_name(f"{ruta.name}.{como}"))


def _parado(pizarra: Path) -> bool:
    try:
        return bool(json.loads((pizarra / "estado.json").read_text(encoding="utf-8")).get("parado"))
    except (OSError, ValueError):
        return False


def leer_trabajo(ruta: Path) -> tuple[list[str], Path]:
    """(argumentos de `lote`, carpeta de la pizarra). ValueError si el archivo no sirve."""
    try:
        args = json.loads(Path(ruta).read_text(encoding="utf-8"))["args"]
        if not (isinstance(args, list) and all(isinstance(x, str) for x in args)):
            raise ValueError("«args» debe ser una lista de textos")
        return args, Path(args[args.index("--pizarra") + 1])
    except (OSError, KeyError, IndexError, TypeError, ValueError) as e:
        raise ValueError(f"el trabajo pendiente no sirve ({ruta}): {e}") from None


def correr(ruta: Path, lanzar, avisar, dormir=time.sleep, reloj=time.monotonic) -> int:
    """lanzar(args) -> código de salida de `lote`; avisar(args, texto). 0 si quedó resuelto, 1 si se abandonó."""
    ruta = Path(ruta)
    try:
        args, pizarra = leer_trabajo(ruta)
    except ValueError as e:
        print(f"ERROR  {e}", flush=True)
        if ruta.exists():
            _apartar(ruta, "fallido")
        return 1
    fallos = 0
    while True:
        inicio = reloj()
        try:
            codigo = lanzar(args)
        except SystemExit as e:  # error de uso: los argumentos están mal
            codigo = e.code
        except Exception as e:  # nada debe dejar el archivo pendiente: systemd lo relanzaría sin parar
            print(f"ERROR  {type(e).__name__}: {e}", flush=True)
            codigo = 5
        if reloj() - inicio >= UNA_CORRIDA_LARGA_S:
            fallos = 0
        if codigo in (0, 1):
            _apartar(ruta, "hecho")
            return 0
        if codigo == 3:
            if _parado(pizarra):
                _apartar(ruta, "parado")
                return 0
            fallos = 0
            print(f"Lote pausado: se vuelve a intentar en {ESPERA_CUPO_S // 3600} horas.", flush=True)
            dormir(ESPERA_CUPO_S)
        elif codigo == 4 and fallos < len(ESPERAS_ARRANQUE):
            print(f"Un servidor no responde: se reintenta en {ESPERAS_ARRANQUE[fallos]} s.", flush=True)
            dormir(ESPERAS_ARRANQUE[fallos])
            fallos += 1
        else:
            _apartar(ruta, "fallido")
            avisar(args, "El capataz no pudo correr el lote y lo dejó. Mira en la Pi: journalctl -u capataz-lote")
            return 1
