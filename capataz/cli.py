"""Comando único: python3 -m capataz validar <carpeta del lote>."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .comun import Resultado
from .ficha import validar_ficha, validar_reglas
from .paquete import validar_lote

AYUDA = """Uso: python3 -m capataz validar CARPETA_DEL_LOTE [--ficha F] [--reglas R] [--proyecto DIR]

Sin opciones, busca ficha.toml y reglas.toml dos carpetas más arriba del lote
(orquesta/lotes/L-004 -> orquesta/). Solo lee archivos; no usa la red."""


class _Parser(argparse.ArgumentParser):
    def error(self, mensaje):  # código de salida 2 y mensaje en español
        print(f"Error de uso: {mensaje}\n\n{AYUDA}", file=sys.stderr)
        raise SystemExit(2)


def _imprimir(titulo: str, res: Resultado) -> None:
    estado = "ERROR" if res.errores else "OK   "
    print(f"{estado} {titulo}")
    for e in res.errores:
        print(f"  ERROR  {e}")
    for a in res.avisos:
        print(f"  AVISO  {a}")


def main(argv: list[str] | None = None) -> int:
    p = _Parser(prog="capataz", add_help=False, usage=AYUDA)
    p.add_argument("orden", choices=["validar"])
    p.add_argument("lote", type=Path)
    p.add_argument("--ficha", type=Path)
    p.add_argument("--reglas", type=Path)
    p.add_argument("--proyecto", type=Path)
    a = p.parse_args(argv)

    orquesta = a.lote.resolve().parent.parent
    total = Resultado()
    for titulo, res in (
        ("ficha", validar_ficha(a.ficha or orquesta / "ficha.toml")),
        ("reglas", validar_reglas(a.reglas or orquesta / "reglas.toml")),
        (f"lote {a.lote.name}", validar_lote(a.lote, a.proyecto)),
    ):
        _imprimir(titulo, res)
        total.sumar(res)
    print(f"\nResultado: {len(total.errores)} errores, {len(total.avisos)} avisos")
    return 1 if total.errores else 0
