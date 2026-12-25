"""Revisor (paso 4b): un agente de otro grupo de cupo mira lo que hizo el worker y responde APROBADO o ESCALAR.

Orden: primero la compuerta (sin IA). Si ya rechaza o la suite falla, no se gasta revisor.
Todo lo dudoso cuenta como ESCALAR: respuesta sin la línea de veredicto, tiempo agotado, error,
diff demasiado grande. Un límite de cupo no es un rechazo: se pausa (decisión 4).

Limitación: el pedido lleva el diff completo y la salida real de pytest, pero el revisor no ejecuta
nada. Se le pide permiso de solo lectura con `permisos --rol revisor` en SU `opencode serve`
(el servidor del worker tiene edit = allow para todas sus sesiones).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from . import compuerta as _compuerta
from . import repo as git
from .opencode_api import ClienteOpenCode, Limites, sumar_tokens, tokens_de
from .paquete import leer_secciones, leer_tarea

MAX_DIFF = 60_000      # caracteres; más que eso no se revisa, se escala
MAX_SALIDA = 4_000
RE_VEREDICTO = re.compile(r"^\W*VEREDICTO\s*:\s*(APROBADO|ESCALAR)\b\s*:?\s*(.*)$", re.IGNORECASE)

INSTRUCCIONES = """Eres el revisor de un cambio de código hecho por otro agente. No escribas ni ejecutes nada: \
todo lo que necesitas está en este mensaje.

Juzga SOLO si el cambio cumple cada criterio de aceptación de la tarea y si el código hace lo que dice. \
No pidas mejoras de estilo. Busca en especial:
- criterios que el código no cumple o cumple solo en parte (bordes, redondeos, mayúsculas, errores);
- pruebas que no comprueban lo que dicen, o pruebas cuyo reporte no coincide con lo que verifican;
- comportamiento que ya existía y se rompió, aunque las pruebas pasen.
Que las pruebas pasen no basta: las pruebas las escribió el mismo agente.

Termina SIEMPRE con una última línea exactamente así:
VEREDICTO: APROBADO
o
VEREDICTO: ESCALAR: <motivo en una frase: qué criterio falla y dónde>
Ante la duda, ESCALAR."""


@dataclass
class Revision:
    decision: str            # aprobado | escalar | rechazo_compuerta | fallo_pruebas | pausa_cupo
    motivo: str = ""
    compuerta: str = ""      # informe de la compuerta
    estado_tarea: str = ""   # estado del agente: terminada, tiempo_agotado…
    segundos: float = 0.0
    respuesta: str = ""      # lo que contestó el revisor (para auditar)
    intentos: int = 1        # cuántas veces se le pidió (se repite si se queda sin novedades)
    tokens: dict | None = None  # suma de todas las sesiones de esta revisión; None si OpenCode no los informa
    renueva: float | None = None  # con pausa por cupo: cuándo se renueva (epoch), si se sabe
    en_caja: bool = False    # las pruebas de este cambio corrieron en la caja


def leer_veredicto(texto: str):
    """(decisión, motivo) de la última línea de veredicto. Sin línea clara -> ('escalar', motivo)."""
    for linea in reversed([x.strip() for x in texto.splitlines() if x.strip()]):
        m = RE_VEREDICTO.match(linea)
        if m:
            decision = "aprobado" if m.group(1).upper() == "APROBADO" else "escalar"
            motivo = m.group(2).strip()
            if decision == "aprobado" and motivo:
                return "escalar", "APROBADO con reparos: " + motivo  # un aprobado con dudas no es aprobado
            return decision, motivo
    return "escalar", "el revisor no terminó con una línea de veredicto"


def construir_pedido(secciones: dict[str, str], diff: str, salida_pruebas: str, informe_compuerta: str) -> str:
    def sec(nombre):
        return secciones.get(nombre, "(no indicado)") or "(no indicado)"
    salida = salida_pruebas.strip()[-MAX_SALIDA:] or "(sin salida)"
    return "\n\n".join([
        INSTRUCCIONES,
        "## Objetivo de la tarea\n" + sec("Objetivo"),
        "## Criterios de aceptación\n" + sec("Criterios de aceptación"),
        "## Fuera de alcance\n" + sec("Fuera de alcance"),
        "## Informe de la compuerta (reglas automáticas, ya pasaron)\n" + informe_compuerta,
        "## Salida real de pytest sobre el cambio\n```\n" + salida + "\n```",
        "## Diff completo del cambio\n```diff\n" + diff + "\n```",
    ])


def revisar(cliente: ClienteOpenCode, modelo: str, repo: Path, base: str, cabeza: str, tarea_ruta: Path,
            python: str | None = None, tiempo_pruebas: int = 600, limites: Limites | None = None,
            frases_cupo: list[str] | None = None, intentos: int = 3,
            usuario_pruebas: str | None = None, al_revisar=None) -> Revision:
    """`al_revisar()` se llama cuando la compuerta ya aprobó y el trabajo pasa al revisor."""
    tarea = leer_tarea(tarea_ruta)
    v = _compuerta.evaluar(repo, base, cabeza, tarea, python, tiempo_pruebas, usuario_pruebas)
    informe = _compuerta.informe(v)
    rev = _juzgar(cliente, modelo, repo, base, cabeza, tarea_ruta, v, informe, limites, frases_cupo, intentos,
                  al_revisar)
    rev.en_caja = v.en_caja
    return rev


def _juzgar(cliente, modelo, repo, base, cabeza, tarea_ruta, v, informe, limites, frases_cupo, intentos,
            al_revisar) -> Revision:
    """Lo que viene después de la compuerta."""
    if v.resultado != "aprobado":
        return Revision("rechazo_compuerta" if v.resultado == "rechazo" else "fallo_pruebas",
                        "la compuerta no aprueba; no se gasta revisor", informe)
    diff = git.git(repo, "diff", "--no-renames", git.resolver(repo, base), git.resolver(repo, cabeza))
    if len(diff) > MAX_DIFF:
        return Revision("escalar", f"el diff tiene {len(diff)} caracteres (máximo {MAX_DIFF}): no se puede revisar entero",
                        informe)
    pedido = construir_pedido(leer_secciones(tarea_ruta), diff, v.salida_pruebas, informe)
    # El modelo gratuito se queda colgado a veces (visto en la Pi: sesiones paradas a mitad de una respuesta).
    # Una sesión colgada se cancela (abort) y se pide de nuevo en una sesión nueva; el resto de fallos no se repite.
    if al_revisar:
        al_revisar()
    total, tokens = 0.0, None
    for n in range(1, max(1, intentos) + 1):
        r = cliente.correr_tarea(pedido, modelo, limites, frases_cupo, titulo="capataz-revisor")
        total += r.segundos
        tokens = sumar_tokens(tokens, tokens_de(r.mensajes))
        if r.estado != "sin_actividad":
            break
    if r.estado == "limite_cupo":
        return Revision("pausa_cupo", r.motivo, informe, r.estado, total, intentos=n, tokens=tokens,
                        renueva=r.renueva)
    if r.es_fallo:
        return Revision("escalar", f"el revisor no terminó ({r.estado}, {n} intento(s)): {r.motivo}", informe,
                        r.estado, total, intentos=n, tokens=tokens)
    decision, motivo = leer_veredicto(r.texto)
    return Revision(decision, motivo, informe, r.estado, total, r.texto, n, tokens)
