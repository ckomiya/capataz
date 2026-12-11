"""Mide los tokens de sesiones de Claude Code desde los registros locales (~/.claude/projects).

Sin red y sin gastar cuota. Lógica tomada de medir_sesion_v2.py (validada en V2: 0,0 % de
diferencia con `claude -p`). El ponderado es: entrada + 5 x salida + 0,1 x caché lectura
+ 1,25 x caché escritura.
"""
from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

CAMPOS = ["input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"]
NOMBRES = {"input_tokens": "Entrada", "output_tokens": "Salida",
           "cache_read_input_tokens": "Cache lectura", "cache_creation_input_tokens": "Cache escritura"}
PESOS = {"input_tokens": 1, "output_tokens": 5, "cache_read_input_tokens": 0.1, "cache_creation_input_tokens": 1.25}
UMBRAL_DIFERENCIA = 5.0  # % máximo de diferencia con claude -p para dar OK


class ErrorMedicion(Exception):
    """Algo impide medir (no existe la carpeta o la sesión, JSON ilegible…)."""


def ponderado(tokens: dict) -> int:
    return round(sum((tokens.get(c) or 0) * PESOS[c] for c in CAMPOS))


@dataclass
class Medicion:
    sesiones: list[str] = field(default_factory=list)
    total: dict = field(default_factory=lambda: dict.fromkeys(CAMPOS, 0))
    modelos: list[str] = field(default_factory=list)
    inicio: str | None = None
    fin: str | None = None

    @property
    def ponderado(self) -> int:
        return ponderado(self.total)

    @property
    def sin_cache(self) -> int:
        t = self.total
        return t["input_tokens"] + t["output_tokens"] + t["cache_creation_input_tokens"]


def fragmento_de_carpeta(texto: str) -> str:
    """Claude Code nombra la carpeta del proyecto cambiando \\ / : _ por guiones."""
    return texto.replace("\\", "-").replace("/", "-").replace(":", "-").replace("_", "-")


def carpetas_del_proyecto(fragmento: str, base: Path) -> list[Path]:
    if not base.is_dir():
        raise ErrorMedicion(f"No existe la carpeta de registros {base}")
    frag = fragmento_de_carpeta(fragmento).lower()
    dirs = [d for d in base.iterdir() if d.is_dir() and frag in d.name.lower()]
    if not dirs:
        raise ErrorMedicion(f"No hay carpetas de proyecto que contengan «{fragmento}» en {base}")
    return dirs


def _archivos_de_sesion(principal: Path) -> list[Path]:
    # Las sub-sesiones viven en una carpeta con el mismo nombre que la sesión.
    return [principal] + sorted((principal.parent / principal.stem).rglob("*.jsonl"))


def _sumar_archivos(archivos: list[Path], m: Medicion, por_modelo: dict) -> None:
    vistos: set = set()
    for f in archivos:
        with f.open(encoding="utf-8-sig") as fh:
            for linea in fh:
                try:
                    e = json.loads(linea)
                except ValueError:
                    continue
                if not isinstance(e, dict):
                    continue
                ts = e.get("timestamp")
                if ts:
                    m.inicio = min(m.inicio or ts, ts)
                    m.fin = max(m.fin or ts, ts)
                msg = e.get("message")
                if not isinstance(msg, dict) or not isinstance(msg.get("usage"), dict):
                    continue
                clave = (msg.get("id"), e.get("requestId"))
                if msg.get("id") and clave in vistos:  # un mensaje se registra varias veces
                    continue
                vistos.add(clave)
                for c in CAMPOS:
                    por_modelo[msg.get("model", "?")][c] += msg["usage"].get(c) or 0


def medir(fragmento: str, base: Path | None = None, sesiones: list[str] | None = None) -> Medicion:
    """Mide la última sesión del proyecto, o la suma de las sesiones indicadas por su identificador."""
    base = base or Path.home() / ".claude" / "projects"
    dirs = carpetas_del_proyecto(fragmento, base)
    existentes = [f for d in dirs for f in d.glob("*.jsonl")]
    if sesiones:
        elegidas = []
        for s in sesiones:
            hallada = [f for f in existentes if f.stem == s]
            if not hallada:
                raise ErrorMedicion(f"No encuentro la sesión {s} en {', '.join(d.name for d in dirs)}")
            elegidas.append(hallada[0])
    else:
        if not existentes:
            raise ErrorMedicion("No hay sesiones registradas para ese proyecto")
        elegidas = [max(existentes, key=lambda f: f.stat().st_mtime)]

    m = Medicion(sesiones=[f.stem for f in elegidas])
    por_modelo = defaultdict(lambda: dict.fromkeys(CAMPOS, 0))
    for principal in elegidas:
        _sumar_archivos(_archivos_de_sesion(principal), m, por_modelo)
    for modelo, v in por_modelo.items():
        if modelo != "<synthetic>":  # mensajes internos, no cuentan
            m.modelos.append(modelo)
            for c in CAMPOS:
                m.total[c] += v[c]
    return m


def leer_json_claude(ruta: Path) -> dict:
    """Lee la salida de `claude -p --output-format json` (PowerShell 5 escribe BOM: utf-8-sig lo acepta)."""
    try:
        texto = ruta.read_text(encoding="utf-8-sig").strip()
    except OSError as e:
        raise ErrorMedicion(f"No se pudo leer {ruta}: {e.__class__.__name__}")
    try:
        d = json.loads(texto)
    except ValueError:
        d = None  # quizá un objeto por línea: tomar el último con session_id
        for linea in texto.splitlines():
            try:
                o = json.loads(linea)
            except ValueError:
                continue
            if isinstance(o, dict) and o.get("session_id"):
                d = o
        if d is None:
            raise ErrorMedicion(f"{ruta} no es un JSON legible")
    if isinstance(d, list):  # algunas versiones devuelven una lista de eventos
        d = next((o for o in reversed(d) if isinstance(o, dict) and o.get("type") == "result"), d[-1] if d else None)
    if not isinstance(d, dict):
        raise ErrorMedicion(f"{ruta} no tiene el formato de claude -p")
    return d


def diferencia_porcentual(a: int, b: int) -> float:
    return abs(a - b) / max(a, b, 1) * 100


def informe(m: Medicion, reporte: dict | None = None) -> tuple[str, bool]:
    """Texto para imprimir y, si hay reporte de claude -p, si coincide (<= 5 %)."""
    uso = (reporte or {}).get("usage") or {}
    lineas = [f"Sesion/es: {', '.join(m.sesiones)}  desde {m.inicio} hasta {m.fin}",
              f"Modelos: {', '.join(m.modelos) or '(ninguno)'}",
              f"\n{'':<16}{'Registro local':>16}" + (f"{'claude -p':>14}" if reporte else "")]
    for c in CAMPOS:
        fila = f"{NOMBRES[c]:<16}{m.total[c]:>16,}"
        if reporte:
            fila += f"{(uso.get(c) or 0):>14,}"
        lineas.append(fila)
    lineas.append(f"{'Sin cache lect.':<16}{m.sin_cache:>16,}")
    lineas.append(f"{'PONDERADO':<16}{m.ponderado:>16,}" + (f"{ponderado(uso):>14,}" if reporte else ""))
    ok = True
    if reporte:
        if not uso:
            lineas.append("\nEl JSON de claude -p no trae 'usage'.")
            ok = False
        else:
            dif = diferencia_porcentual(m.ponderado, ponderado(uso))
            ok = dif <= UMBRAL_DIFERENCIA
            lineas.append(f"\nDiferencia ponderada: {dif:.1f}%")
            lineas.append("RESULTADO: OK, el registro local y claude -p miden lo mismo (<=5%)." if ok
                          else "RESULTADO: DIFIEREN (>5%).")
    return "\n".join(lineas), ok
