"""Servicio (paso 6f): corre el lote que Chris dejó pendiente y no lo suelta hasta resolverlo.

El trabajo pendiente es un archivo JSON {"args": [...]} con los argumentos de `capataz lote`. systemd (capataz-lote.path)
arranca este programa cuando el archivo existe, también después de un reinicio. Según el código de salida del lote:
0 o 1 (terminado) -> hecho; 3 (pausado) -> otra vez en 6 horas, salvo que Chris lo haya parado; 4 (un servidor no
responde o no hay red) -> se reintenta pronto; cualquier otro, o demasiados 4 seguidos -> se abandona y se avisa.
El archivo se renombra (.hecho, .parado, .fallido) para no repetir ni reenviar avisos.
"""
from __future__ import annotations

import contextlib
import json
import os
import signal
import time
from pathlib import Path

ESPERA_CUPO_S = 6 * 3600                        # F3
ESPERAS_ARRANQUE = [5, 10, 30] + [60] * 17      # unos 18 minutos sin servidor o sin red
ESPERA_DEV_S = 300                              # después, con un dev que puede estar apagado
UNA_CORRIDA_LARGA_S = 600                       # si el lote avanzó este rato, los fallos anteriores no cuentan
MIRAR_DETENER_S = 2
TERMINALES = ("aprobada", "escalada", "bloqueada")


class Detenido(BaseException):
    """Chris pulsó «Detener». No es un Exception: ningún manejo de errores del lote debe tragárselo."""


def marca_detener(ruta: Path) -> Path:
    """El archivo que, junto al pendiente, pide detener ese lote (lo deja el lanzador)."""
    return ruta.with_name(ruta.name + ".detener")


@contextlib.contextmanager
def _atento(marca: Path):
    """Mientras dura, si aparece la marca se interrumpe lo que se esté haciendo (solo en la Pi: usa SIGALRM)."""
    if not hasattr(signal, "SIGALRM"):
        yield
        return

    def mirar(*_):
        if marca.exists():
            signal.setitimer(signal.ITIMER_REAL, 0)
            raise Detenido

    antes = signal.signal(signal.SIGALRM, mirar)
    signal.setitimer(signal.ITIMER_REAL, MIRAR_DETENER_S, MIRAR_DETENER_S)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, antes)


def _detener(ruta: Path) -> None:
    """Deja el lote como parado por Chris, para /reanudar. Si aún no había empezado, vuelve a estar pendiente."""
    from .lote import Pizarra
    try:
        _, carpeta = leer_trabajo(ruta)
    except ValueError:
        return
    if not (carpeta / "estado.json").exists():
        ruta.unlink(missing_ok=True)
        return
    pizarra = Pizarra(carpeta)
    pizarra.cargar()
    pizarra.estado["parado"] = True
    pizarra.guardar()
    tarea = next((t["id"] for t in pizarra.estado.get("tareas", []) if t.get("estado") not in TERMINALES), None)
    pizarra.anotar("lote_parado", tarea=tarea)
    pizarra.actividad(None)
    _apartar(ruta, "parado")


def _apartar(ruta: Path, como: str) -> None:
    os.replace(ruta, ruta.with_name(f"{ruta.name}.{como}"))


def _parado(pizarra: Path) -> bool:
    try:
        return bool(json.loads((pizarra / "estado.json").read_text(encoding="utf-8")).get("parado"))
    except (OSError, ValueError):
        return False


def _espera_por_cupo(pizarra: Path) -> float:
    """6 horas, o menos si el lote anotó a qué hora se renueva el cupo."""
    try:
        renueva = json.loads((pizarra / "estado.json").read_text(encoding="utf-8"))["pausa"]["renueva"]
        return min(ESPERA_CUPO_S, max(60.0, float(renueva) - time.time() + 120))
    except (OSError, ValueError, KeyError, TypeError):
        return ESPERA_CUPO_S


def leer_trabajo(ruta: Path) -> tuple[list[str], Path]:
    """(argumentos de `lote`, carpeta de la pizarra). ValueError si el archivo no sirve."""
    try:
        args = json.loads(Path(ruta).read_text(encoding="utf-8"))["args"]
        if not (isinstance(args, list) and all(isinstance(x, str) for x in args)):
            raise ValueError("«args» debe ser una lista de textos")
        return args, Path(args[args.index("--pizarra") + 1])
    except (OSError, KeyError, IndexError, TypeError, ValueError) as e:
        raise ValueError(f"el trabajo pendiente no sirve ({ruta}): {e}") from None


def dormir_despertable(ruta: Path, segundos: float, dormir=time.sleep) -> None:
    """La espera de un lote en pausa, que `/reanudar` puede cortar.

    Mientras dura hay un archivo «.durmiendo» junto al pendiente; si aparece «.despertar», se deja de esperar.
    """
    durmiendo = ruta.with_name(ruta.name + ".durmiendo")
    despertar = ruta.with_name(ruta.name + ".despertar")
    despertar.unlink(missing_ok=True)
    durmiendo.touch()
    try:
        while segundos > 0 and not despertar.exists():
            dormir(min(5, segundos))
            segundos -= 5
    finally:
        durmiendo.unlink(missing_ok=True)
        despertar.unlink(missing_ok=True)


def correr(ruta: Path, lanzar, avisar, dormir=time.sleep, reloj=time.monotonic, paciente: bool = False,
           pausar=None) -> int:
    """lanzar(args) -> código de salida de `lote`; avisar(args, texto). 0 si quedó resuelto, 1 si se abandonó.

    `paciente` es para un dev que no es la Pi (p. ej. la laptop apagada): el lote lo espera, no se abandona.
    """
    ruta = Path(ruta)
    marca = marca_detener(ruta)
    try:
        with _atento(marca):
            return _correr(ruta, lanzar, avisar, dormir, reloj, paciente, pausar)
    except Detenido:
        print("Lote detenido desde la web.", flush=True)
        _detener(ruta)
        return 0
    finally:
        marca.unlink(missing_ok=True)


def _correr(ruta: Path, lanzar, avisar, dormir, reloj, paciente: bool, pausar) -> int:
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
            espera = _espera_por_cupo(pizarra)
            print(f"Lote pausado: se vuelve a intentar en {round(espera / 60)} minutos.", flush=True)
            (pausar or dormir)(espera)
        elif codigo == 4 and fallos < len(ESPERAS_ARRANQUE):
            print(f"Un servidor no responde: se reintenta en {ESPERAS_ARRANQUE[fallos]} s.", flush=True)
            dormir(ESPERAS_ARRANQUE[fallos])
            fallos += 1
        elif codigo == 4 and paciente:
            if fallos == len(ESPERAS_ARRANQUE):
                avisar(args, "El dev de este lote no responde (¿máquina apagada o puente cerrado?). "
                             "El lote lo espera: se vuelve a probar cada 5 minutos.")
                fallos += 1
            dormir(ESPERA_DEV_S)
        else:
            _apartar(ruta, "fallido")
            avisar(args, "El capataz no pudo correr el lote y lo dejó. Mira en la Pi: journalctl -u capataz-lote")
            return 1
