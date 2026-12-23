"""plan.md e informe.md: se escriben solo a partir de estado.json y registro.jsonl (sin IA)."""
from __future__ import annotations

import json
from pathlib import Path

from .paquete import TareaLote

NOMBRES = {"pendiente": "pendiente", "en_curso": "en curso", "aprobada_sin_integrar": "aprobada (sin integrar)",
           "aprobada": "APROBADA", "escalada": "ESCALADA a Claude", "bloqueada": "bloqueada"}


def leer_registro(ruta: Path) -> list[dict]:
    if not ruta.exists():
        return []
    res = []
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        try:
            res.append(json.loads(linea))
        except ValueError:
            continue  # una línea cortada por un apagón no debe romper el informe
    return res


def plan_md(id_lote: str, tareas: list[TareaLote]) -> str:
    filas = ["| Tarea | Título | Depende de |", "| --- | --- | --- |"]
    filas += [f"| {t.id} | {t.titulo} | {', '.join(t.depende_de) or '-'} |" for t in tareas]
    return f"# Plan del lote {id_lote}\n\nSe corren en este orden, una a la vez.\n\n" + "\n".join(filas) + "\n"


def informe_md(estado: dict, registro: list[dict]) -> str:
    tareas = estado["tareas"]
    cuenta = {}
    for t in tareas:
        cuenta[t["estado"]] = cuenta.get(t["estado"], 0) + 1
    resumen = ", ".join(f"{n} {NOMBRES.get(e, e)}" for e, n in cuenta.items())
    cortes = sum(1 for r in registro if r["evento"] == "intento_repetido_tras_corte")
    lineas = [f"# Informe del lote {estado['lote']}", "",
              f"Rama: `{estado['rama']}` (parte de `{estado['base'][:10]}`). Resultado: {resumen}.", ""]
    if estado.get("pausa"):
        p = estado["pausa"]
        lineas += [f"**Pausado** por cupo agotado en {p['tarea']} ({p['quien']}). Se reanuda al volver a correr.", ""]
    if cortes:
        lineas += [f"Hubo {cortes} intento(s) repetido(s) tras un corte (apagón o cierre).", ""]
    for r in registro:
        if r["evento"] == "worker_sin_respuesta":
            lineas += [f"En {r['tarea']} el worker quedó mudo con `{r['modelo']}`; desde ahí siguió con "
                       f"`{r['nuevo_modelo']}`.", ""]
    lineas += ["| Tarea | Estado | Intentos | Modelo del worker | Worker (s) | Revisor (s) | Commit |",
               "| --- | --- | --- | --- | --- | --- | --- |"]
    for t in tareas:
        lineas.append(f"| {t['id']} | {NOMBRES.get(t['estado'], t['estado'])} | {t['intentos']} | "
                      f"{t.get('modelo_worker') or '-'} | {t['segundos_worker']} | {t['segundos_revisor']} | "
                      f"{(t['commit'] or '-')[:10]} |")
    con_fallos = [t for t in tareas if t["fallos"]]
    if con_fallos:
        lineas += ["", "## Intentos rechazados", ""]
        for t in con_fallos:
            lineas.append(f"**{t['id']}**")
            lineas += [f"- intento {i}: {m[:300]}" for i, m in enumerate(t["fallos"], 1)]
    escaladas = [t["id"] for t in tareas if t["estado"] == "escalada"]
    bloqueadas = [t["id"] for t in tareas if t["estado"] == "bloqueada"]
    if escaladas or bloqueadas:
        lineas += ["", "## Para Claude", ""]
        if escaladas:
            lineas.append("Escaladas (el worker no logró pasar la compuerta y el revisor): " + ", ".join(escaladas))
        if bloqueadas:
            lineas.append("Bloqueadas por depender de una no aprobada: " + ", ".join(bloqueadas))
    return "\n".join(lineas) + "\n"


def descripcion_pr(estado: dict) -> tuple[str, list[str]]:
    """Título y líneas de la descripción del PR de un lote: qué tareas trae y cómo quedó cada una."""
    tareas = estado["tareas"]
    aprobadas = sum(1 for t in tareas if t["estado"] == "aprobada")
    lineas = [f"Lote {estado['lote']} hecho con el capataz: {aprobadas} de {len(tareas)} tareas aprobadas.", ""]
    for t in tareas:
        titulo = (t.get("titulo") or "sin título")[:80]
        lineas.append(f"- {t['id']} {titulo}: {NOMBRES.get(t['estado'], t['estado'])}, intentos: {t.get('intentos', 0)}")
    if aprobadas < len(tareas):
        lineas += ["", "Lo que no quedó aprobado NO está en este PR."]
    return f"Lote {estado['lote']}", lineas


def escribir(pizarra_dir: Path, id_lote: str, tareas: list[TareaLote]) -> None:
    estado = json.loads((pizarra_dir / "estado.json").read_text(encoding="utf-8"))
    (pizarra_dir / "plan.md").write_text(plan_md(id_lote, tareas), encoding="utf-8")
    (pizarra_dir / "informe.md").write_text(
        informe_md(estado, leer_registro(pizarra_dir / "registro.jsonl")), encoding="utf-8")
