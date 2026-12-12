"""Comando único: python3 -m capataz validar <carpeta del lote>."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .comun import Resultado
from .medir import ErrorMedicion, informe, leer_json_claude, medir
from .ficha import validar_ficha, validar_reglas
from .paquete import validar_lote

AYUDA = """Uso:
  python3 -m capataz validar CARPETA_DEL_LOTE [--ficha F] [--reglas R] [--proyecto DIR]
  python3 -m capataz medir FRAGMENTO [--sesion ID]... [--json F] [--base DIR]

validar: sin opciones, busca ficha.toml y reglas.toml dos carpetas más arriba del lote
(orquesta/lotes/L-004 -> orquesta/).
medir: tokens ponderados de la última sesión de Claude Code cuya carpeta contenga FRAGMENTO
(o de las sesiones dadas con --sesion, que se suman); --json compara con `claude -p`.
Los dos solo leen archivos; no usan la red."""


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
    p.add_argument("orden", choices=["validar", "medir"])
    p.add_argument("objetivo")  # carpeta del lote (validar) o fragmento del proyecto (medir)
    p.add_argument("--ficha", type=Path)
    p.add_argument("--reglas", type=Path)
    p.add_argument("--proyecto", type=Path)
    p.add_argument("--sesion", action="append")
    p.add_argument("--json", type=Path)
    p.add_argument("--base", type=Path)
    a = p.parse_args(argv)
    if a.orden == "medir":
        return _medir(a)
    a.lote = Path(a.objetivo)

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


def _medir(a) -> int:
    try:
        m = medir(a.objetivo, a.base, a.sesion)
        reporte = leer_json_claude(a.json) if a.json else None
    except ErrorMedicion as e:
        print(f"ERROR  {e}")
        return 1
    texto, ok = informe(m, reporte)
    print(texto)
    return 0 if ok else 1
