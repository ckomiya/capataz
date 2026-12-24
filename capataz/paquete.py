"""Lee y valida el paquete de un lote: lote.md y T1.md…Tn.md (formato del Caso A)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .comun import Resultado, normalizar

# Cabecera de cada tarea. El título («# T1 …») cuenta como el séptimo campo.
CAMPOS = {
    "riesgo": "Riesgo",
    "archivos": "Archivos",
    "depende de": "Depende de",
    "pruebas nuevas minimas": "Pruebas nuevas mínimas",
    "pruebas existentes que puede cambiar": "Pruebas existentes que puede cambiar",
    "pruebas pesadas": "Pruebas pesadas",
}
SECCIONES = ["Objetivo", "Firmas nuevas o modificadas", "Pasos", "Criterios de aceptación", "Fuera de alcance"]
RIESGOS = ("bajo", "medio", "alto")
RE_TAREA = re.compile(r"^T(\d+)\.md$")
RE_TITULO = re.compile(r"^#\s+(T\d+)\s+(\S.*)$")
RE_CAMPO = re.compile(r"^([^:#]+):\s*(.*)$")
RE_PUNTO = re.compile(r"^\s*(?:[-*]|\d+[.)])\s+\S")


def _leer(ruta: Path, res: Resultado) -> list[str] | None:
    try:
        return ruta.read_text(encoding="utf-8-sig").splitlines()  # utf-8-sig: PowerShell 5 escribe BOM
    except FileNotFoundError:
        res.error(ruta.name, "no existe")
    except (OSError, UnicodeDecodeError) as e:
        res.error(ruta.name, f"no se pudo leer: {e.__class__.__name__}")
    return None


def _cabecera_y_secciones(lineas: list[str]):
    """Devuelve (campos, secciones): campos = {clave normalizada: valor}; secciones = {nombre: [líneas]}."""
    campos: dict[str, str] = {}
    secciones: dict[str, list[str]] = {}
    actual = None
    for linea in lineas[1:]:
        if linea.startswith("## "):
            actual = linea[3:].strip()
            secciones[actual] = []
        elif actual is not None:
            secciones[actual].append(linea)
        else:
            m = RE_CAMPO.match(linea)
            if m:
                campos.setdefault(normalizar(m.group(1)), m.group(2).strip())
    return campos, secciones


def _lista(valor: str) -> list[str]:
    return [x.strip() for x in valor.split(",") if x.strip()]


def validar_tarea(ruta: Path, res: Resultado):
    """Valida una tarea. Devuelve (id, dependencias, archivos) o None si no se pudo leer."""
    n = ruta.name
    lineas = _leer(ruta, res)
    if lineas is None:
        return None
    ident = "T" + RE_TAREA.match(n).group(1)
    m = RE_TITULO.match(lineas[0]) if lineas else None
    if not m:
        res.error(n, "la primera línea debe ser «# T<n> <título>»")
    elif m.group(1) != ident:
        res.error(n, f"el título dice {m.group(1)} pero el archivo es {ident}")
    campos, secciones = _cabecera_y_secciones(lineas)

    for clave, nombre in CAMPOS.items():
        if not campos.get(clave):
            res.error(n, f"falta el campo «{nombre}» en la cabecera")
    for clave in campos:
        if clave not in CAMPOS:
            res.aviso(n, f"campo desconocido en la cabecera: «{clave}»")

    riesgo = campos.get("riesgo")
    if riesgo and normalizar(riesgo) not in RIESGOS:
        res.error(n, f"«Riesgo» debe ser bajo, medio o alto (dice «{riesgo}»)")
    minimas = campos.get("pruebas nuevas minimas")
    if minimas and not minimas.isdigit():
        res.error(n, f"«Pruebas nuevas mínimas» debe ser un número entero (dice «{minimas}»)")
    pesadas = campos.get("pruebas pesadas")
    if pesadas and normalizar(pesadas) not in ("si", "no"):
        res.error(n, f"«Pruebas pesadas» debe ser sí o no (dice «{pesadas}»)")

    for nombre in SECCIONES:
        if nombre not in secciones:
            res.error(n, f"falta la sección «## {nombre}»")
    if "Criterios de aceptación" in secciones and not any(RE_PUNTO.match(x) for x in secciones["Criterios de aceptación"]):
        res.error(n, "«Criterios de aceptación» necesita al menos un punto (línea que empiece con - o con 1.)")

    deps_txt = campos.get("depende de", "")
    deps = [] if normalizar(deps_txt) in ("", "ninguna") else _lista(deps_txt)
    return ident, deps, _lista(campos.get("archivos", ""))


def _ciclo(deps: dict[str, list[str]]):
    """Devuelve una lista de tareas que forman un ciclo, o None."""
    estado: dict[str, int] = {}
    pila: list[str] = []

    def visitar(t):
        estado[t] = 1
        pila.append(t)
        for d in deps.get(t, []):
            if d not in deps:
                continue
            if estado.get(d) == 1:
                return pila[pila.index(d):] + [d]
            if d not in estado:
                c = visitar(d)
                if c:
                    return c
        pila.pop()
        estado[t] = 2
        return None

    for t in deps:
        if t not in estado:
            c = visitar(t)
            if c:
                return c
    return None


def lotes_previos(campos: dict) -> list[str]:
    """Los lotes de «Depende de lote» (en `lote.md`): deben estar fusionados antes de lanzar este."""
    texto = campos.get("depende de lote", "")
    return [] if normalizar(texto) in ("", "ninguno", "ninguna") else [x.rstrip(".") for x in _lista(texto)]


def validar_lote(carpeta: Path, proyecto: Path | None = None) -> Resultado:
    res = Resultado()
    if not carpeta.is_dir():
        res.error(str(carpeta), "no es una carpeta")
        return res

    lineas = _leer(carpeta / "lote.md", res)
    if lineas is not None:
        if not lineas or not re.match(r"^#\s+Lote\s+\S+", lineas[0]):
            res.error("lote.md", "la primera línea debe ser «# Lote <id>»")
        campos, _ = _cabecera_y_secciones(lineas)
        if not campos.get("variante"):
            res.error("lote.md", "falta el campo «Variante»")
        for previo in lotes_previos(campos):
            if previo == carpeta.name:
                res.error("lote.md", "un lote no puede depender de sí mismo")
            elif proyecto is not None and not (proyecto / "lotes" / previo).is_dir():
                res.error("lote.md", f"«Depende de lote» nombra {previo}, que no existe en lotes/")

    archivos = sorted((p for p in carpeta.iterdir() if RE_TAREA.match(p.name)), key=lambda p: int(RE_TAREA.match(p.name).group(1)))
    if not archivos:
        res.error(str(carpeta), "no hay tareas (T1.md, T2.md…)")
    if 0 < len(archivos) < 3:
        res.aviso("lote.md", "el lote tiene menos de 3 tareas: en tareas sueltas el ahorro fue nulo (R1)")

    tareas = {}
    for ruta in archivos:
        r = validar_tarea(ruta, res)
        if r:
            tareas[r[0]] = r
    deps = {t: d for t, (_, d, _) in tareas.items()}
    for t, ds in deps.items():
        for d in ds:
            if d == t:
                res.error(f"T{t[1:]}.md", "una tarea no puede depender de sí misma")
            elif d not in tareas:
                res.error(f"{t}.md", f"«Depende de» nombra {d}, que no está en el lote")
    ciclo = _ciclo({t: [d for d in ds if d != t] for t, ds in deps.items()})
    if ciclo:
        res.error("lote", "dependencias en ciclo: " + " -> ".join(ciclo))

    if proyecto is not None:
        for t, (_, _, archs) in tareas.items():
            for a in archs:
                ruta = proyecto / a
                if not ruta.exists() and not ruta.parent.is_dir():
                    res.aviso(f"{t}.md", f"«{a}» no existe y su carpeta tampoco")
    return res


@dataclass
class Tarea:
    """Lo que la compuerta necesita de la cabecera de una tarea."""
    archivos: list[str] = field(default_factory=list)
    pruebas_nuevas_minimas: int = 0
    pueden_cambiar: list[str] = field(default_factory=list)


def leer_tarea(ruta: Path) -> Tarea:
    res = Resultado()
    lineas = _leer(ruta, res)
    if lineas is None:
        raise ValueError(res.errores[0])
    campos, _ = _cabecera_y_secciones(lineas)
    minimas = campos.get("pruebas nuevas minimas", "0")
    cambiar = campos.get("pruebas existentes que puede cambiar", "")
    return Tarea(archivos=_lista(campos.get("archivos", "")),
                 pruebas_nuevas_minimas=int(minimas) if minimas.isdigit() else 0,
                 pueden_cambiar=[] if normalizar(cambiar) in ("", "ninguna") else _lista(cambiar))


def leer_secciones(ruta: Path) -> dict[str, str]:
    """Texto de cada sección «## …» de una tarea (Objetivo, Criterios de aceptación, …), para el revisor."""
    res = Resultado()
    lineas = _leer(ruta, res)
    if lineas is None:
        raise ValueError(res.errores[0])
    _, secciones = _cabecera_y_secciones(lineas)
    return {k: "\n".join(v).strip() for k, v in secciones.items()}


@dataclass
class TareaLote:
    id: str                  # «T1»
    titulo: str
    depende_de: list[str]
    ruta: Path               # archivo T<n>.md
    texto: str               # contenido completo, para el worker


def leer_lote(carpeta: Path) -> tuple[str, str, list[TareaLote]]:
    """(id del lote, texto de lote.md, tareas en orden de número). Se espera que `validar_lote` ya pasó."""
    res = Resultado()
    lineas = _leer(carpeta / "lote.md", res)
    if lineas is None:
        raise ValueError(res.errores[0])
    m = re.match(r"^#\s+Lote\s+(\S+)", lineas[0]) if lineas else None
    if not m:
        raise ValueError("lote.md: la primera línea debe ser «# Lote <id>»")
    tareas = []
    archivos = sorted((p for p in carpeta.iterdir() if RE_TAREA.match(p.name)),
                      key=lambda p: int(RE_TAREA.match(p.name).group(1)))
    for ruta in archivos:
        ls = _leer(ruta, res)
        if ls is None:
            raise ValueError(res.errores[0])
        campos, _ = _cabecera_y_secciones(ls)
        titulo = RE_TITULO.match(ls[0]).group(2) if ls and RE_TITULO.match(ls[0]) else ruta.stem
        deps_txt = campos.get("depende de", "")
        deps = [] if normalizar(deps_txt) in ("", "ninguna") else _lista(deps_txt)
        tareas.append(TareaLote("T" + RE_TAREA.match(ruta.name).group(1), titulo, deps, ruta, "\n".join(ls)))
    if not tareas:
        raise ValueError("el lote no tiene tareas")
    return m.group(1), "\n".join(lineas), tareas
