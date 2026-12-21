"""Comando único: python3 -m capataz validar <carpeta del lote>."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import compuerta as _compuerta
from . import repo as _repo
from .comun import Resultado
from .medir import ErrorMedicion, informe, leer_json_claude, medir
from .ficha import validar_ficha, validar_reglas
from .opencode_api import ErrorApi, Limites, cliente_desde_ficha
from .paquete import leer_tarea, validar_lote
from .permisos import como_variable, revisor_como_variable
from . import revisor as _revisor
from . import informes as _informes
from . import lote as _lote

AYUDA = """Uso:
  python3 -m capataz validar CARPETA_DEL_LOTE [--ficha F] [--reglas R] [--proyecto DIR]
  python3 -m capataz medir FRAGMENTO [--sesion ID]... [--json F] [--base DIR]
  python3 -m capataz permisos [REGLAS.toml] [--rol revisor]
  python3 -m capataz revisar REPO --desde REF --hasta REF --tarea T.md --ficha F --modelo M [--reglas R] [--python PY] [--tiempo SEG] [--usuario-pruebas U]
  python3 -m capataz opencode modelos|tarea --ficha F [--reglas R] [--modelo M] [--texto T] [--rol worker|revisor] [--total-s N] [--inactividad-s N]
  python3 -m capataz lote CARPETA_DEL_LOTE --repo R --trabajo W --pizarra P --ficha F --agente-worker N --agente-revisor N
                          --modelo M [--modelo-respaldo M2] --modelo-revisor M [--modelo-revisor M2] [--reglas R]
                          [--python PY] [--base REF] [--remoto URL --clave-ssh RUTA]
  python3 -m capataz informe CARPETA_DEL_LOTE --pizarra P
  python3 -m capataz comprobar --ficha F [--agente-worker N] [--agente-revisor N]
  python3 -m capataz compuerta REPO --desde REF --hasta REF [--tarea T1.md] [--python PY] [--tiempo SEG]

validar: sin opciones, busca ficha.toml y reglas.toml dos carpetas más arriba del lote
(orquesta/lotes/L-004 -> orquesta/).
medir: tokens ponderados de la última sesión de Claude Code cuya carpeta contenga FRAGMENTO
(o de las sesiones dadas con --sesion, que se suman); --json compara con `claude -p`.
permisos: imprime el valor de OPENCODE_PERMISSION para arrancar `opencode serve` (worker).
lote: corre el lote tarea por tarea (worker, compuerta, revisor) y anota todo en la pizarra; si se corta o se agota el
cupo, al volver a correr sigue donde quedó. Si el worker queda mudo (sin actividad) y hay --modelo-respaldo (aprobado
en la ficha para worker y de otro grupo de cupo), la tarea vuelve a empezar con ese modelo y el resto del lote lo usa. Salida 0 todo aprobado, 1 hay escaladas o bloqueadas, 3 pausado (cupo agotado, o la sesión vieja del worker sigue ocupada tras un corte).
comprobar: antes de un lote, pregunta a cada agente opencode activo (o a los dos nombrados) si responde, su versión y
si sus modelos aprobados están disponibles ahora; revisa que la carpeta del worker se pueda escribir. No manda tareas.
Salida 0 sin errores (los avisos no bloquean), 1 hay errores.
--remoto URL --clave-ssh RUTA (lote): al terminar o pausarse, el capataz sube lote-<id> y la rama capataz/pizarra a ese
repositorio con esa llave (de escritura solo para él). Nunca sube la rama principal ni usa --force; un fallo al subir se
anota en el registro y no cambia el resultado del lote. Sin --remoto no sube nada.
informe: escribe plan.md e informe.md en la pizarra.
revisar: compuerta y, si pasa, un agente revisor responde APROBADO o ESCALAR (salida 0 solo si APROBADO).
opencode: habla con el `opencode serve` local de la ficha (modelos, o una tarea con relojes y abort).
--usuario-pruebas U (o [worker] usuario_pruebas en reglas.toml): las pruebas del worker corren como ese usuario del sistema,
sin llaves, con `sudo -n -u U` (el intérprete de --python debe poder leerlo ese usuario). Sin esto corren como el usuario del capataz.
compuerta: las 8 reglas de integridad de pruebas entre dos versiones del repositorio REPO
(--desde = punto de partida de la tarea, --hasta = lo que hizo el worker). Corre pytest con
el intérprete --python (por defecto, el actual). Salida 0 aprobado, 1 rechazo o fallo.
Ninguno usa la red."""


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
    p.add_argument("orden", choices=["validar", "medir", "compuerta", "permisos", "opencode", "revisar", "lote", "informe", "comprobar"])
    p.add_argument("objetivo", nargs="?")  # carpeta del lote, fragmento del proyecto, repo o subcomando
    p.add_argument("--ficha", type=Path)
    p.add_argument("--reglas", type=Path)
    p.add_argument("--proyecto", type=Path)
    p.add_argument("--sesion", action="append")
    p.add_argument("--json", type=Path)
    p.add_argument("--base", type=Path)
    p.add_argument("--desde")
    p.add_argument("--hasta")
    p.add_argument("--tarea", type=Path)
    p.add_argument("--python")
    p.add_argument("--tiempo", type=int, default=600)
    p.add_argument("--usuario-pruebas")
    p.add_argument("--remoto")
    p.add_argument("--clave-ssh", type=Path)
    p.add_argument("--modelo")
    p.add_argument("--modelo-revisor", action="append")
    p.add_argument("--modelo-respaldo", action="append", default=[])
    p.add_argument("--repo", type=Path)
    p.add_argument("--trabajo", type=Path)
    p.add_argument("--pizarra", type=Path)
    p.add_argument("--agente-worker")
    p.add_argument("--agente-revisor")
    p.add_argument("--texto")
    p.add_argument("--rol", choices=["worker", "revisor"], default="worker")
    p.add_argument("--total-s", type=float)
    p.add_argument("--inactividad-s", type=float)
    a = p.parse_args(argv)
    if a.orden == "permisos":
        return _permisos(a)
    if a.orden == "opencode":
        return _opencode(a)
    if a.orden == "comprobar":
        return _comprobar_cmd(a, p)
    if a.objetivo is None:
        p.error(f"{a.orden} necesita un argumento")
    if a.orden in ("lote", "informe"):
        return _lote_cmd(a, p)
    if a.orden == "revisar":
        if not (a.desde and a.hasta and a.tarea and a.ficha and a.modelo):
            p.error("revisar necesita --desde, --hasta, --tarea, --ficha y --modelo")
        return _revisar_cmd(a)
    if a.orden == "medir":
        return _medir(a)
    if a.orden == "compuerta":
        if not a.desde or not a.hasta:
            p.error("compuerta necesita --desde y --hasta")
        return _compuerta_cmd(a)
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


def _compuerta_cmd(a) -> int:
    try:
        tarea = leer_tarea(a.tarea) if a.tarea else None
        v = _compuerta.evaluar(Path(a.objetivo), a.desde, a.hasta, tarea, a.python, a.tiempo, a.usuario_pruebas)
    except (_repo.ErrorGit, ValueError) as e:
        print(f"ERROR  {e}")
        return 1
    print(_compuerta.informe(v))
    return 0 if v.resultado == "aprobado" else 1


def _revisar_cmd(a) -> int:
    try:
        cliente, _ = cliente_desde_ficha(a.ficha)
        reglas = _reglas(a.reglas or a.ficha.parent / "reglas.toml")
        t = reglas["tiempos"]
        lim = Limites(total_s=a.total_s or t["revisor_max_min"] * 60,
                      inactividad_s=a.inactividad_s or t["inactividad_max_min"] * 60)
        usuario = a.usuario_pruebas or reglas.get("worker", {}).get("usuario_pruebas")
        r = _revisor.revisar(cliente, a.modelo, Path(a.objetivo), a.desde, a.hasta, a.tarea, a.python, a.tiempo,
                             lim, reglas["cupo"]["frases"], usuario_pruebas=usuario)
    except (ErrorApi, _repo.ErrorGit, ValueError) as e:
        print(f"ERROR  {e}")
        return 1
    print(r.compuerta)
    print(f"\nRevisión: {r.decision}" + (f"  ({r.segundos} s)" if r.estado_tarea else ""))
    if r.motivo:
        print(f"Motivo: {r.motivo}")
    return 0 if r.decision == "aprobado" else 1


def _lote_cmd(a, p) -> int:
    from .paquete import leer_lote, validar_lote
    if not a.pizarra:
        p.error(f"{a.orden} necesita --pizarra")
    carpeta = Path(a.objetivo)
    try:
        if a.orden == "informe":
            id_lote, _, tareas = leer_lote(carpeta)
            _informes.escribir(a.pizarra, id_lote, tareas)
            print(f"Escritos plan.md e informe.md en {a.pizarra}")
            return 0
        faltan = [n for n in ("repo", "trabajo", "ficha", "agente_worker", "agente_revisor", "modelo")
                  if not getattr(a, n)] + ([] if a.modelo_revisor else ["modelo_revisor"])
        if faltan:
            p.error("lote necesita " + ", ".join("--" + n.replace("_", "-") for n in faltan))
        chequeo = validar_lote(carpeta)
        if chequeo.errores:
            print("ERROR  el lote tiene errores (corre `validar`): " + chequeo.errores[0])
            return 1
        reglas = _reglas(a.reglas or a.ficha.parent / "reglas.toml")
        t = reglas["tiempos"]
        error = _error_respaldo(a.ficha, a.modelo, a.modelo_respaldo)
        if error:
            print("ERROR  " + error)
            return 1
        worker, _ = cliente_desde_ficha(a.ficha, a.agente_worker)
        revisor, _ = cliente_desde_ficha(a.ficha, a.agente_revisor)
        id_lote, texto, tareas = leer_lote(carpeta)
        cfg = _lote.Config(
            repo=a.repo, trabajo=a.trabajo, worker=worker, revisor=revisor, modelo_worker=a.modelo,
            respaldo_worker=a.modelo_respaldo, modelos_revisor=a.modelo_revisor, python=a.python, base=a.desde or "HEAD",
            fallos_para_escalar=reglas["escalado"]["fallos_para_escalar"], frases_cupo=reglas["cupo"]["frases"],
            limites_worker=Limites(total_s=t["worker_max_min"] * 60, inactividad_s=t["inactividad_max_min"] * 60),
            limites_revisor=Limites(total_s=t["revisor_max_min"] * 60, inactividad_s=t["inactividad_max_min"] * 60),
            remoto=a.remoto, clave_ssh=a.clave_ssh, rama_principal=_rama_principal(a.ficha),
            tiempo_pruebas=a.tiempo, usuario_pruebas=a.usuario_pruebas or reglas.get("worker", {}).get("usuario_pruebas"))
        lote = _lote.Lote(cfg, id_lote, texto, tareas, _lote.Pizarra(a.pizarra))
        resultado = lote.correr()
        _informes.escribir(a.pizarra, id_lote, tareas)
        lote.publicar()  # sube lote-<id> y la pizarra si hay --remoto; los fallos solo se anotan
    except (ErrorApi, _repo.ErrorGit, ValueError, KeyError, OSError) as e:
        print(f"ERROR  {e}")
        return 1
    estados = [x["estado"] for x in lote.p.estado["tareas"]]
    print(f"Lote {id_lote}: {resultado}. " + ", ".join(f"{x}: {estados.count(x)}" for x in sorted(set(estados))))
    print(f"Informe: {a.pizarra / 'informe.md'}")
    if resultado == "pausado":
        return 3
    return 0 if all(x == "aprobada" for x in estados) else 1


def _comprobar_cmd(a, p) -> int:
    from .comprobar import comprobar_agentes
    from .ficha import leer_toml
    if not a.ficha:
        p.error("comprobar necesita --ficha")
    chequeo = validar_ficha(a.ficha)
    if chequeo.errores:
        print("ERROR  la ficha tiene errores (corre `validar`): " + chequeo.errores[0])
        return 1
    nombres = [n for n in (a.agente_worker, a.agente_revisor) if n]
    res = comprobar_agentes(leer_toml(a.ficha, Resultado()), lambda n: cliente_desde_ficha(a.ficha, n)[0], nombres)
    _imprimir("agentes", res)
    return 1 if res.errores else 0


def _rama_principal(ficha: Path) -> str:
    from .ficha import leer_toml
    return leer_toml(ficha, Resultado()).get("proyecto", {}).get("rama_principal", "main")


def _error_respaldo(ficha: Path, principal: str, respaldos: list[str]) -> str:
    """Cada respaldo del worker debe estar aprobado para worker y no compartir cupo con los anteriores."""
    if not respaldos:
        return ""
    from .ficha import leer_toml
    modelos = {m.get("id"): m for m in leer_toml(ficha, Resultado()).get("modelo", [])}
    vistos = []
    for ident in [principal, *respaldos]:
        m = modelos.get(ident)
        if m is None:
            return f"el modelo {ident} no está en la ficha (hace falta su grupo de cupo para el respaldo)"
        if ident != principal and not (m.get("aprobado") is True and "worker" in m.get("roles", [])):
            return f"el modelo de respaldo {ident} no está aprobado para el rol worker en la ficha"
        grupo = m.get("grupo_cupo")
        if grupo in vistos:
            return f"el modelo de respaldo {ident} comparte el grupo de cupo {grupo} con otro modelo del worker"
        vistos.append(grupo)
    return ""


def _reglas(ruta: Path):
    from .ficha import leer_toml, validar_reglas
    res = validar_reglas(ruta)
    if res.errores:
        raise ValueError("las reglas tienen errores (corre `validar`): " + res.errores[0])
    return leer_toml(ruta, Resultado())


def _permisos(a) -> int:
    if a.rol == "revisor":
        print(revisor_como_variable())
        return 0
    try:
        reglas = _reglas(Path(a.objetivo) if a.objetivo else Path("orquesta/reglas.toml"))
        print(como_variable(reglas.get("worker", {}).get("comandos_permitidos", [])))
    except ValueError as e:
        print(f"ERROR  {e}", file=sys.stderr)
        return 1
    return 0


def _opencode(a) -> int:
    if a.objetivo not in ("modelos", "tarea") or not a.ficha:
        print("Error de uso: opencode modelos|tarea --ficha F\n\n" + AYUDA, file=sys.stderr)
        return 2
    try:
        cliente, agente = cliente_desde_ficha(a.ficha)
        if a.objetivo == "modelos":
            modelos = cliente.listar_modelos()
            for m in modelos:
                print(m + ("   (gratuito)" if "free" in m.lower() else ""))
            print(f"\n{len(modelos)} modelos")
            return 0
        if not a.modelo or not a.texto:
            print("Error de uso: opencode tarea necesita --modelo y --texto", file=sys.stderr)
            return 2
        reglas = _reglas(a.reglas or a.ficha.parent / "reglas.toml")
        t = reglas["tiempos"]
        lim = Limites(total_s=a.total_s or t[f"{a.rol}_max_min"] * 60,
                      inactividad_s=a.inactividad_s or t["inactividad_max_min"] * 60)
        r = cliente.correr_tarea(a.texto, a.modelo, lim, reglas["cupo"]["frases"], titulo=f"capataz-{a.rol}")
    except (ErrorApi, ValueError) as e:
        print(f"ERROR  {e}")
        return 1
    print(f"Estado: {r.estado}  ({r.segundos} s)" + (f"\nMotivo: {r.motivo}" if r.motivo else ""))
    if r.quieta_tras_abort is not None:
        print("Tras cancelar, la sesión " + ("quedó quieta" if r.quieta_tras_abort else "SIGUE ocupada"))
    print("Respuesta: " + (r.texto[:400].replace("\n", " ") or "(sin texto)"))
    return 1 if r.es_fallo else 0
