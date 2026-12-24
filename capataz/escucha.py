"""`/reanudar` por Telegram: un servicio pequeño que escucha el bot y vuelve a dejar pendiente un lote detenido.

Solo atiende el chat de la ficha y solo continúa lotes que ya existían: no lanza lotes nuevos ni acepta otras órdenes.
Telegram se lee de a uno (turno «telegram», el mismo de los lotes). Si un lote está preguntando algo, lee él y deja
los pedidos de `/reanudar` en la carpeta de turnos; los toques que lee este servicio para un lote se le entregan.

Un lote a medias es uno parado por el usuario (.parado), abandonado por el capataz (.fallido) o en pausa con el
servicio dormido hasta el próximo intento (.durmiendo).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from . import avisos
from .lote import TERMINALES

SONDEO_S = 10       # cada consulta queda abierta este rato; Telegram contesta antes si llega algo
DESCANSO_S = 2      # entre consultas, para que un lote pueda tomar el turno
VIGENCIA_S = 300    # un /reanudar más viejo que esto no se atiende
SITUACIONES = {"parado": "parado por ti", "fallido": "abandonado por el capataz", "pausa": "en pausa"}
_PENDIENTE = re.compile(r"trabajo-pendiente(?:-([a-z0-9]+))?\.json(\.parado|\.fallido|\.durmiendo)?")


@dataclass(frozen=True)
class AMedias:
    dev: str
    situacion: str          # parado | fallido | pausa
    archivo: Path           # el pendiente apartado, o el pendiente vigente si está en pausa
    lote: str
    proyecto: str
    pizarra: Path

    @property
    def dato(self) -> str:
        """Lo que viaja en el botón (Telegram admite 64 bytes): con la huella, un botón viejo no reanuda otro lote."""
        huella = hashlib.sha256(f"{self.pizarra}\n{self.lote}".encode("utf-8")).hexdigest()[:8]
        return f"r:{self.dev}:{self.situacion}:{huella}"

    @property
    def etiqueta(self) -> str:
        partes = [self.lote, self.proyecto, self.dev, SITUACIONES[self.situacion]]
        return " · ".join(x for x in partes if x)


def _args(archivo: Path) -> list[str]:
    args = json.loads(archivo.read_text(encoding="utf-8"))["args"]
    if not (args and isinstance(args, list) and all(isinstance(x, str) for x in args)):
        raise ValueError("«args» debe ser una lista de textos")
    return args


def _pizarra(args: list[str]) -> Path:
    return Path(args[args.index("--pizarra") + 1])


def a_medias(casa: Path) -> list[AMedias]:
    """Los lotes que se pueden continuar. Lo que no se puede leer no se ofrece."""
    casa = Path(casa)
    nombres = sorted(x.name for x in casa.glob("trabajo-pendiente*"))
    en_marcha: set[Path] = set()
    for nombre in nombres:
        m = _PENDIENTE.fullmatch(nombre)
        if m and not m.group(2):
            try:
                en_marcha.add(_pizarra(_args(casa / nombre)))
            except (OSError, KeyError, IndexError, TypeError, ValueError):
                pass
    lista = []
    for nombre in nombres:
        m = _PENDIENTE.fullmatch(nombre)
        if not m or not m.group(2):
            continue
        dev, sufijo = m.group(1) or "pi", m.group(2)[1:]
        situacion = "pausa" if sufijo == "durmiendo" else sufijo
        archivo = casa / (nombre.removesuffix(".durmiendo") if situacion == "pausa" else nombre)
        try:
            args = _args(archivo)
            pizarra = _pizarra(args)
            if situacion != "pausa" and pizarra in en_marcha:
                continue
            ruta = pizarra / "estado.json"
            estado = json.loads(ruta.read_text(encoding="utf-8")) if ruta.exists() else {}
            tareas = estado.get("tareas", [])
            if tareas and all(t["estado"] in TERMINALES for t in tareas):
                continue
            if situacion == "parado" and not estado.get("parado"):
                continue
            lote = str(estado.get("lote") or Path(args[0]).name)
            proyecto = str(estado.get("proyecto") or "")
        except (OSError, KeyError, IndexError, TypeError, ValueError, AttributeError):
            continue
        lista.append(AMedias(dev, situacion, archivo, lote, proyecto, pizarra))
    return lista


def reanudar(casa: Path, dato: str) -> str:
    """Continúa el lote del botón. Devuelve lo que se le responde al usuario."""
    lote = next((x for x in a_medias(casa) if x.dato == dato), None)
    if lote is None:
        return "Ese lote ya no está a medias. Escribe /reanudar para ver la lista."
    if lote.situacion == "pausa":
        lote.archivo.with_name(lote.archivo.name + ".despertar").touch()
        return f"Reintentando ya: {lote.lote} ({lote.dev})."
    destino = lote.archivo.with_suffix("")  # quita .parado o .fallido
    if destino.exists():
        return f"El dev «{lote.dev}» ya tiene un lote pendiente. Espera a que termine y vuelve a escribir /reanudar."
    args = _args(lote.archivo)
    if "--reanudar" not in args:
        args.append("--reanudar")
    temporal = destino.with_name(destino.name + ".tmp")
    temporal.write_text(json.dumps({"args": args}, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temporal, destino)  # systemd lo arranca
    lote.archivo.unlink()
    return f"Reanudado: {lote.lote} ({lote.dev})."


def atender(canal, casa: Path, update: dict, ahora: float) -> None:
    toque = update.get("callback_query")
    if toque:
        texto = reanudar(casa, str(toque.get("data", "")))
        canal.confirmar_toque(str(toque.get("id", "")), texto)
        canal.enviar(texto)
        return
    if ahora - float((update.get("message") or {}).get("date", 0)) > VIGENCIA_S:
        return
    lotes = a_medias(casa)
    if not lotes:
        canal.enviar("No hay lotes a medias.")
        return
    canal.enviar("¿Cuál reanudo?", [(x.dato, x.etiqueta) for x in lotes])


def vuelta(canal, turnos, casa: Path, offset: int, sondeo_s: float = SONDEO_S, ahora=time.time) -> int:
    """Una consulta a Telegram (si nadie más la está haciendo) y los pedidos pendientes. Devuelve el offset."""
    with turnos.intentar("telegram") as libre:
        if libre:
            novedades = canal.actualizaciones(offset, sondeo_s)
            for u in novedades:
                offset = u["update_id"] + 1
                avisos._repartir(canal, u, turnos, "")  # lo de un lote, al lote; los pedidos, a la cola
            if novedades:
                avisos._olvidar(canal, offset)
    for pedido in turnos.tomar_pedidos():
        try:
            atender(canal, casa, pedido, ahora())
        except (avisos.ErrorAvisos, OSError, ValueError, KeyError) as e:
            print(f"ERROR  no se pudo atender un pedido: {type(e).__name__}: {e}", flush=True)
    return offset


def escuchar(canal, turnos, casa: Path, dormir=time.sleep) -> None:
    offset, fallando = 0, False
    print("Escuchando /reanudar.", flush=True)
    while True:
        try:
            offset = vuelta(canal, turnos, casa, offset)
            fallando = False
            dormir(DESCANSO_S)
        except (avisos.ErrorAvisos, OSError) as e:
            if not fallando:  # una línea por corte, no una cada 30 segundos
                print(f"ERROR  {e}", flush=True)
                fallando = True
            dormir(30)
