"""Comando único: python3 -m capataz validar <carpeta del lote>."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import compuerta as _compuerta
from . import repo as _repo
from .comun import Resultado
from .medir import ErrorMedicion, informe, leer_json_claude, medir
from .ficha import validar_ficha, validar_reglas
from .carpeta import Transporte
from .opencode_api import ErrorApi, Limites, cliente_desde_ficha, tokens_de
from .paquete import leer_tarea, validar_lote
from .permisos import como_variable, revisor_como_variable
from . import revisor as _revisor
from . import informes as _informes
from . import lote as _lote
from . import avisos as _avisos
from . import servicio as _servicio
from . import lanzador as _lanzador
from . import lider as _lider

AYUDA = """Uso:
  python3 -m capataz validar CARPETA_DEL_LOTE [--ficha F] [--reglas R] [--proyecto DIR]
  python3 -m capataz medir FRAGMENTO [--sesion ID]... [--json F] [--base DIR]
  python3 -m capataz permisos [REGLAS.toml] [--rol revisor]
  python3 -m capataz revisar REPO --desde REF --hasta REF --tarea T.md --ficha F --modelo M [--reglas R] [--python PY] [--tiempo SEG] [--usuario-pruebas U]
  python3 -m capataz opencode modelos|tarea --ficha F [--reglas R] [--modelo M] [--texto T] [--rol worker|revisor] [--total-s N] [--inactividad-s N]
  python3 -m capataz lote CARPETA_DEL_LOTE --repo R --trabajo W --pizarra P --ficha F --agente-worker N --agente-revisor N
                          --modelo M [--modelo-respaldo M2] --modelo-revisor M [--modelo-revisor M2] [--reglas R]
                          [--python PY] [--base REF] [--remoto URL --clave-ssh RUTA] [--sin-avisos] [--reanudar]
  python3 -m capataz informe CARPETA_DEL_LOTE --pizarra P
  python -m capataz puente preparar | puente --pi puente@DIRECCION [--opencode RUTA] [--carpeta DIR] [--llave RUTA]
  python3 -m capataz equipo --ficha F --destino DIR
  python3 -m capataz equipos [--carpeta ejemplos/pi]
  python3 -m capataz examen   (lo usa el servicio capataz-examen)
  python3 -m capataz comprobar --ficha F [--agente-worker N] [--agente-revisor N]
  python3 -m capataz avisar --probar --ficha F [--pizarra P] [--espera-s N]
  python3 -m capataz responder --pizarra P --pregunta N --respuesta esperar|reintentar|otro_modelo|parar
  python3 -m capataz servicio --trabajo-pendiente ARCHIVO
  python3 -m capataz escucha --ficha FICHA [--turnos CARPETA]
  python3 -m capataz web-clave | web [--puerto 8091] [--host-permitido NOMBRE] [--pizarras CARPETA]
  python3 -m capataz analista pedido --funciones ARCHIVO --proyecto DIR --lote L-001 [--salida F] [--ficha F] [--reglas R]
  python3 -m capataz analista anotar --proyecto DIR --lote L-001 [--tipo pedido|cierre] [--sesion ID]... [--sin-subir]
  python3 -m capataz analista cierre --proyecto DIR --lote L-001 [--pizarra DIR] [--salida F]
  python3 -m capataz compuerta REPO --desde REF --hasta REF [--tarea T1.md] [--python PY] [--tiempo SEG]

validar: sin opciones, busca ficha.toml y reglas.toml dos carpetas más arriba del lote
(orquesta/lotes/L-004 -> orquesta/).
medir: tokens ponderados de la última sesión de Claude Code cuya carpeta contenga FRAGMENTO
(o de las sesiones dadas con --sesion, que se suman); --json compara con `claude -p`.
permisos: imprime el valor de OPENCODE_PERMISSION para arrancar `opencode serve` (worker).
lote: corre el lote tarea por tarea (worker, compuerta, revisor) y anota todo en la pizarra; si se corta o se agota el
cupo, al volver a correr sigue donde quedó. Si el worker queda mudo (sin actividad) y hay --modelo-respaldo (aprobado
en la ficha para worker y de otro grupo de cupo), la tarea vuelve a empezar con ese modelo y el resto del lote lo usa. Salida 0 todo aprobado, 1 hay escaladas o bloqueadas, 3 pausado (cupo agotado, o la sesión vieja del worker sigue ocupada tras un corte), 4 un servidor no responde, 5 otro error.
comprobar: antes de un lote, pregunta a cada agente opencode activo (o a los dos nombrados) si responde, su versión y
si sus modelos aprobados están disponibles ahora; revisa que la carpeta del worker se pueda escribir. No manda tareas.
Salida 0 sin errores (los avisos no bloquean), 1 hay errores.
--remoto URL --clave-ssh RUTA (lote): al terminar o pausarse, el capataz sube lote-<id> y la rama capataz/pizarra a ese
repositorio con esa llave (de escritura solo para él). Nunca sube la rama principal ni usa --force; un fallo al subir se
anota en el registro y no cambia el resultado del lote. Sin --remoto no sube nada.
informe: escribe plan.md e informe.md en la pizarra.
Telegram (paso 6e): si [avisos] de la ficha es telegram y trae chat_id (o chat_id_archivo), `lote` avisa cuando termina (con el
enlace para abrir el PR), cuando una tarea queda escalada y cuando falla una subida. Si el cupo se agota pregunta con botones
(esperar, reintentar ahora, otro modelo aprobado de otro grupo, parar el lote) y espera la respuesta hasta 12 horas; sin respuesta o con «esperar»
queda pausado (salida 3). «Parar» marca el lote: seguir exige --reanudar. Solo se atiende el chat de la ficha. --sin-avisos lo
apaga. Un fallo de Telegram se anota y no cambia el resultado.
avisar --probar: manda un mensaje de prueba con los tres botones y muestra qué tocaste (sin lote ni cupo).
servicio (paso 6f): lo usa systemd. Corre el lote del archivo pendiente {"args": [...]} y lo reintenta si se pausa (6 h) o si
un servidor no responde; al terminar renombra el archivo. `lote` sale con 4 si un servidor no responde y con 5 si hay otro error.
analista (paso 6g, en la laptop; `lider` sigue valiendo): `pedido` arma el texto para pegar en una sesión nueva de Claude Code abierta en el proyecto
(ficha por defecto: ejemplos/pi/ficha.toml); `anotar`, con la sesión ya cerrada, guarda sus tokens en lotes/<id>/cuota.json y
lo sube a la rama actual (solo paquete-* o lote-*); `cierre` arma el texto para terminar las tareas no aprobadas, leyendo la
pizarra de origin/capataz/pizarra.
responder: plan B si Telegram no está disponible; deja la respuesta en respuestas.jsonl de la pizarra y el lote que espera la lee.
equipo: guarda en DIR/equipo-<proyecto>.json los agentes de la ficha por rol y en orden, sin direcciones ni claves.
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


def _equipos_cmd(a) -> int:
    """Muestra los workers y el equipo de revisores que salen de las fichas y los ajustes de hoy."""
    from . import ajustes, equipos, web_config
    carpeta = a.carpeta or Path(__file__).resolve().parent.parent / "ejemplos" / "pi"
    try:
        modelo = equipos.modelo_de(web_config.fichas(carpeta), ajustes.leer())
    except (OSError, ValueError) as e:
        print(f"ERROR  {e}")
        return 5
    print(equipos.texto(modelo, web_config.nombre_maquina))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = _Parser(prog="capataz", add_help=False, usage=AYUDA)
    p.add_argument("orden", choices=["validar", "medir", "compuerta", "permisos", "opencode", "revisar", "lote", "informe", "comprobar",
                                        "avisar", "responder", "servicio", "escucha", "web", "web-clave", "lanzador", "examen", "analista", "lider", "puente", "equipo", "equipos"])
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
    p.add_argument("--agente-worker", action="append")  # repetible: el primero manda, los demás son respaldo
    p.add_argument("--agente-revisor", action="append")
    p.add_argument("--pi")
    p.add_argument("--llave", type=Path)
    p.add_argument("--carpeta", type=Path)
    p.add_argument("--destino", type=Path)
    p.add_argument("--opencode", default="opencode")
    p.add_argument("--texto")
    p.add_argument("--probar", action="store_true")
    p.add_argument("--sin-avisos", action="store_true")
    p.add_argument("--reanudar", action="store_true")
    p.add_argument("--dev")            # lote: máquina que hace de dev
    p.add_argument("--turnos", type=Path)  # lote: carpeta compartida para turnarse revisor y Telegram
    p.add_argument("--paciente", action="store_true")  # servicio: si un servidor no responde, no abandonar
    p.add_argument("--espera-s", type=float, default=120.0)
    p.add_argument("--pregunta", type=int)
    p.add_argument("--respuesta")
    p.add_argument("--trabajo-pendiente", type=Path)
    p.add_argument("--ajustes", type=Path)  # lote: copia de los ajustes tomada al lanzarlo
    p.add_argument("--puerto", type=int, default=8091)
    p.add_argument("--host-permitido", action="append", default=[])
    p.add_argument("--pizarras", type=Path)
    p.add_argument("--funciones", type=Path)
    p.add_argument("--lote", dest="id_lote")
    p.add_argument("--salida", type=Path)
    p.add_argument("--tipo", choices=_lider.TIPOS, default="pedido")
    p.add_argument("--sin-subir", action="store_true")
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
    if a.orden == "avisar":
        return _avisar_cmd(a, p)
    if a.orden == "responder":
        return _responder_cmd(a, p)
    if a.orden == "servicio":
        if not a.trabajo_pendiente:
            p.error("servicio necesita --trabajo-pendiente")
        def lanzar(args):
            from . import examen
            with examen.cerrojo(Path.home()):   # si hay un examen usando la carpeta del worker, espera
                return main(["lote", *args])
        return _servicio.correr(a.trabajo_pendiente, lanzar, _avisar_de_trabajo,
                                paciente=a.paciente,
                                pausar=lambda s: _servicio.dormir_despertable(a.trabajo_pendiente, s))
    if a.orden == "escucha":
        return _escucha_cmd(a, p)
    if a.orden in ("web", "web-clave"):
        return _web_cmd(a)
    if a.orden in ("analista", "lider"):
        return _lider_cmd(a, p)
    if a.orden == "lanzador":
        return _lanzador_cmd(a)
    if a.orden == "examen":
        return _examen_cmd()
    if a.orden == "puente":
        return _puente_cmd(a, p)
    if a.orden == "equipos":
        return _equipos_cmd(a)
    if a.orden == "equipo":
        if not (a.ficha and a.destino):
            p.error("equipo necesita --ficha y --destino")
        return _equipo_cmd(a)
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


def _equipo_cmd(a) -> int:
    from . import ajustes, equipo, equipos, web_config
    try:
        print(f"Equipo guardado en {equipo.guardar(a.ficha, a.destino)}")
        equipos.publicar(web_config.fichas(a.ficha.resolve().parent), ajustes.leer(), a.destino)
        return 0
    except (OSError, ValueError) as e:
        print(f"ERROR  no se pudo guardar el equipo: {e}")
        return 1


def _examen_cmd() -> int:
    from . import examen, lanzador, web_config
    casa = Path.home()
    fichas = Path(__file__).resolve().parents[1] / "ejemplos" / "pi"
    catalogo = lanzador._leer_json(lanzador.carpeta(casa) / "catalogo.json", {})
    print(examen.cumplir(casa, fichas, web_config.fichas(fichas), catalogo), flush=True)
    return 0


def _puente_cmd(a, p) -> int:
    from . import puente
    base = a.carpeta or Path.home() / ".capataz-puente"
    llave = a.llave or Path.home() / ".ssh" / "capataz_puente"
    try:
        if a.objetivo == "preparar":
            print(puente.preparar(base, llave))
            return 0
        if a.objetivo or not a.pi:
            p.error("usa: puente preparar, o puente --pi puente@DIRECCION [--opencode RUTA]")
        return puente.correr(base, llave, a.pi, a.opencode)
    except (puente.ErrorPuente, OSError) as e:
        print(f"ERROR  {e}")
        return 1


def _lanzador_cmd(a) -> int:
    fichas = Path(__file__).resolve().parent.parent / "ejemplos" / "pi"
    _lanzador.servir(fichas, Path.home(), Path(a.pizarras or "/srv/pizarras"))
    return 0


def _lider_cmd(a, p) -> int:
    if a.objetivo not in ("pedido", "anotar", "cierre"):
        p.error("analista necesita: pedido, anotar o cierre")
    if not (a.proyecto and a.id_lote):
        p.error(f"analista {a.objetivo} necesita --proyecto y --lote")
    capataz = Path(__file__).resolve().parent.parent
    try:
        if a.objetivo == "anotar":
            ruta, nota = _lider.anotar(a.proyecto, a.id_lote, a.tipo, a.sesion, a.base, not a.sin_subir)
            print(f"Sesión {', '.join(nota['sesiones'])}: {nota['ponderado']:,} tokens ponderados")
            print(f"Guardado en {ruta}" + ("" if a.sin_subir else " y subido"))
            return 0
        ficha = a.ficha or capataz / "ejemplos" / "pi" / "ficha.toml"
        if not ficha.is_file():
            raise _lider.ErrorLider(f"no existe la ficha {ficha}")
        if a.objetivo == "pedido":
            if not a.funciones:
                p.error("analista pedido necesita --funciones")
            texto = _lider.pedido(a.funciones, a.proyecto, ficha, a.reglas or ficha.parent / "reglas.toml",
                                  a.id_lote, capataz)
        else:
            texto = _lider.cierre(a.proyecto, a.id_lote, a.pizarra, _rama_principal(ficha))
        if a.salida:
            a.salida.write_text(texto, encoding="utf-8-sig")
            print(f"Pedido escrito en {a.salida.resolve()}: ábrelo, cópialo y pégalo en una sesión nueva de Claude Code")
        else:
            if hasattr(sys.stdout, "reconfigure"):
                sys.stdout.reconfigure(errors="replace")
            print(texto)
        return 0
    except (_lider.ErrorLider, ErrorMedicion, OSError) as e:
        print(f"ERROR  {e}")
        return 1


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
    from .turnos import Turnos
    if not a.pizarra:
        p.error(f"{a.orden} necesita --pizarra")
    carpeta = Path(a.objetivo)
    if a.ajustes:  # este proceso corre solo este lote
        os.environ["CAPATAZ_AJUSTES"] = str(a.ajustes)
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
            return 5
        reglas = _reglas(a.reglas or a.ficha.parent / "reglas.toml")
        t = reglas["tiempos"]
        error = _error_respaldo(a.ficha, a.modelo, a.modelo_respaldo)
        if error:
            print("ERROR  " + error)
            return 5
        if (a.usuario_pruebas or reglas.get("worker", {}).get("usuario_pruebas")) and not Path(_compuerta.AISLADOR).exists():
            print("ERROR  falta el entorno aislado de pruebas: corre  sudo sh /home/capataz/capataz/scripts/pi/alta_aislado.sh")
            return 5
        canal, aviso = (None, "") if a.sin_avisos else _canal(a.ficha)
        if aviso:
            print("AVISO  " + aviso)
        workers = _agentes(a.ficha, a.agente_worker)
        revisores = _agentes(a.ficha, a.agente_revisor)
        id_lote, texto, tareas = leer_lote(carpeta)
        proyecto, agentes = _quienes(a.ficha, a.agente_worker, a.agente_revisor)
        cfg = _lote.Config(
            repo=a.repo, trabajo=a.trabajo, worker=workers[0].cliente, revisor=revisores[0].cliente,
            workers=workers, revisores=revisores, modelo_worker=a.modelo,
            respaldo_worker=a.modelo_respaldo, modelos_revisor=a.modelo_revisor, python=a.python, base=a.desde or "HEAD",
            fallos_para_escalar=reglas["escalado"]["fallos_para_escalar"], frases_cupo=reglas["cupo"]["frases"],
            limites_worker=Limites(total_s=t["worker_max_min"] * 60, inactividad_s=t["inactividad_max_min"] * 60),
            limites_revisor=Limites(total_s=t["revisor_max_min"] * 60, inactividad_s=t["inactividad_max_min"] * 60),
            remoto=a.remoto, clave_ssh=a.clave_ssh, rama_principal=_rama_principal(a.ficha),
            tiempo_pruebas=a.tiempo, usuario_pruebas=a.usuario_pruebas or reglas.get("worker", {}).get("usuario_pruebas"),
            avisos=canal, grupos=_grupos(a.ficha), reanudar=a.reanudar,
            dev=a.dev, turnos=Turnos(a.turnos) if a.turnos else None,
            proyecto=proyecto, agentes=agentes)
        lote = _lote.Lote(cfg, id_lote, texto, tareas, _lote.Pizarra(a.pizarra))
        _copiar_cuota(carpeta, a.pizarra)
        resultado = lote.ejecutar()  # si el cupo se agota y hay Telegram, pregunta qué hacer
        _informes.escribir(a.pizarra, id_lote, tareas)
        lote.publicar()  # sube lote-<id> y la pizarra si hay --remoto; los fallos solo se anotan
        lote.avisar_final(resultado)
    except PermissionError as e:  # un archivo que no se puede leer o borrar: reintentar no lo arregla
        print(f"ERROR  sin permiso: {e}")
        return 5
    except (ErrorApi, OSError) as e:  # un servidor no responde o no hay red: se puede reintentar
        print(f"ERROR  {e}")
        return 4
    except (_repo.ErrorGit, ValueError, KeyError) as e:
        print(f"ERROR  {e}")
        return 5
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
    nombres = [*(a.agente_worker or []), *(a.agente_revisor or [])]
    res = comprobar_agentes(leer_toml(a.ficha, Resultado()), lambda n: cliente_desde_ficha(a.ficha, n)[0], nombres)
    _imprimir("agentes", res)
    return 1 if res.errores else 0


def _agentes(ficha: Path, nombres: list[str]) -> list:
    """El principal tiene que estar bien; a un respaldo mal preparado (p. ej. sin clave) se le avisa y se salta."""
    res = []
    for nombre in nombres:
        try:
            cliente, datos = cliente_desde_ficha(ficha, nombre)
        except ErrorApi as e:
            if not res:
                raise
            print(f"AVISO  sin respaldo «{nombre}»: {e}")
            continue
        transporte = None
        if datos.get("api_archivos"):
            transporte = Transporte(datos["api_archivos"], cliente.clave)
        a_pedido, limites = datos.get("a_pedido") is True, None
        if "tarea_max_min" in datos or "inactividad_max_min" in datos:
            base = Limites()
            limites = Limites(total_s=datos.get("tarea_max_min", base.total_s / 60) * 60,
                              inactividad_s=datos.get("inactividad_max_min", base.inactividad_s / 60) * 60)
        nota = ("usa tu plan Pro" if datos["herramienta"] == "claude" else "lento") if a_pedido else ""
        res.append(_lote.Agente(nombre, cliente, transporte, datos.get("modelo"), _etiqueta(datos),
                                datos.get("api"), a_pedido, limites, nota,
                                datos.get("maquina")))
    return res


def _etiqueta(agente: dict) -> str:
    """Herramienta y máquina, para que el aviso se entienda sin conocer los nombres de la ficha."""
    herramienta = {"opencode": "OpenCode", "kilo": "Kilo", "claude": "Claude Code"}.get(agente["herramienta"], agente["herramienta"])
    maquina = agente.get("maquina", "")
    modelo = agente.get("modelo", "").split("/")[-1].removesuffix(":free").removesuffix("-free")
    alias = str(agente.get("alias") or "")
    return (f"{alias}, " if alias else "") + f"{herramienta} de la {'Pi' if maquina == 'pi' else maquina}" \
        + (f" ({modelo})" if modelo else "")


def _canal(ficha: Path):
    from .ficha import leer_toml
    return _avisos.canal_desde_ficha((leer_toml(ficha, Resultado()) or {}).get("avisos"))


def _grupos(ficha: Path) -> dict:
    from .ficha import leer_toml
    return {m.get("id"): m.get("grupo_cupo") for m in (leer_toml(ficha, Resultado()) or {}).get("modelo", [])}


def _quienes(ficha: Path, worker, revisor) -> tuple[str | None, list[dict]]:
    """(proyecto, agentes) para mostrar en la pizarra. Son datos declarados en la ficha, no detectados.

    Se copian campos sueltos a propósito: la dirección y las rutas de claves no salen de la ficha.
    """
    from .ficha import leer_toml
    datos = leer_toml(ficha, Resultado()) or {}
    sistemas = {m.get("nombre"): m.get("sistema") for m in datos.get("maquina", [])}
    agentes = []
    if "lider" in datos:
        campos = datos["lider"]
        agentes.append({"rol": "lider", "nombre": "lider", "herramienta": campos.get("herramienta"), "version": None,
                        "maquina": campos.get("maquina"), "sistema": campos.get("sistema")})
    por_nombre = {x.get("nombre"): x for x in datos.get("agente", [])}
    pares = [(rol, n) for rol, ns in (("worker", worker), ("revisor", revisor))
             for n in ([ns] if isinstance(ns, str) else ns)]
    for rol, nombre in pares:
        x = por_nombre.get(nombre, {})
        agentes.append({"rol": rol, "nombre": nombre, "alias": x.get("alias"), "herramienta": x.get("herramienta"),
                        "version": x.get("version_opencode"), "modelo": x.get("modelo"), "maquina": x.get("maquina"),
                        "sistema": sistemas.get(x.get("maquina")),
                        **({"a_pedido": True} if x.get("a_pedido") else {})})
    return datos.get("proyecto", {}).get("nombre"), agentes


def _copiar_cuota(lote: Path, pizarra: Path) -> None:
    """Lo que gastó el líder viene con el paquete; se copia para que quien mira la pizarra no necesite el repositorio."""
    try:
        texto = (lote / "cuota.json").read_text(encoding="utf-8")
        (pizarra / "cuota.json").write_text(texto, encoding="utf-8")
    except FileNotFoundError:
        pass  # el plan se fusionó sin `lider anotar`: queda sin datos
    except (OSError, ValueError) as e:
        print(f"AVISO  no se pudo copiar cuota.json a la pizarra ({e.__class__.__name__})")


def _avisar_cmd(a, p) -> int:
    import tempfile
    if not (a.probar and a.ficha):
        p.error("avisar necesita --probar y --ficha")
    canal, aviso = _canal(a.ficha)
    if canal is None:
        print("ERROR  " + (aviso or "el canal de avisos de la ficha no es telegram"))
        return 1
    pizarra = _lote.Pizarra(a.pizarra or Path(tempfile.mkdtemp(prefix="capataz-avisar-")))
    pizarra.cargar()  # si la pizarra ya existe, sigue con su estado (preguntas y offset)
    respuesta, fuente = _avisos.decidir(
        pizarra, canal, "prueba", "prueba", "esto es una prueba del capataz. Toca un botón.",
        ["esperar", "otro_modelo", "parar"], espera_max_s=a.espera_s, sondeo_s=min(20.0, a.espera_s))
    if fuente == "sin_respuesta":
        print(f"Sin respuesta en {a.espera_s:g} s. La pregunta queda en {pizarra.ruta_estado}: al volver a correr se repite.")
        return 1
    print(f"Respuesta: {respuesta} (por {fuente}). Pregunta {pizarra.estado['preguntas'][-1]['n']} guardada en {pizarra.ruta_estado}")
    return 0


def _responder_cmd(a, p) -> int:
    if not (a.pizarra and a.pregunta is not None and a.respuesta):
        p.error("responder necesita --pizarra, --pregunta y --respuesta")
    pizarra = _lote.Pizarra(a.pizarra)
    if not pizarra.cargar():
        print(f"ERROR  no hay estado.json en {a.pizarra}")
        return 1
    q = next((x for x in pizarra.estado.get("preguntas", []) if x["n"] == a.pregunta), None)
    if q is None:
        print(f"ERROR  no hay una pregunta {a.pregunta} en esa pizarra")
        return 1
    if a.respuesta not in q["opciones"]:
        print(f"ERROR  la respuesta debe ser una de: {', '.join(q['opciones'])}")
        return 1
    _avisos.guardar_respuesta_archivo(a.pizarra, a.pregunta, a.respuesta, _lote._ahora())
    print(f"Anotado: pregunta {a.pregunta} = {a.respuesta}. El lote que la espera la leerá en unos segundos.")
    return 0


def _avisar_de_trabajo(args: list[str], texto: str) -> None:
    """Aviso por Telegram cuando el servicio abandona un lote. Si no se puede, queda en el registro de systemd."""
    try:
        canal, _ = _canal(Path(args[args.index("--ficha") + 1]))
        if canal is not None:
            canal.enviar(texto)
    except (_avisos.ErrorAvisos, OSError, ValueError, IndexError) as e:
        print(f"ERROR  no se pudo avisar: {e}")


def _escucha_cmd(a, p) -> int:
    from .escucha import escuchar
    from .turnos import Turnos
    if not a.ficha:
        p.error("escucha necesita --ficha")
    canal, aviso = _canal(a.ficha)
    if canal is None:
        print("ERROR  " + (aviso or "la ficha no usa Telegram"))
        return 5
    escuchar(canal, Turnos(a.turnos or "~/.config/capataz/turnos"), Path.home())
    return 0


def _web_cmd(a) -> int:
    from . import web_config
    archivo = Path("~/.config/capataz/web_clave").expanduser()
    if a.orden == "web-clave":
        import getpass
        clave = getpass.getpass("Contraseña nueva para la web (no se ve al escribir): ")
        if clave != getpass.getpass("Repítela: "):
            print("ERROR  no coinciden")
            return 1
        try:
            web_config.guardar_clave(clave, archivo)
        except ValueError as e:
            print(f"ERROR  {e}")
            return 1
        print("Contraseña guardada.")
        return 0
    if not archivo.exists():
        print("ERROR  falta la contraseña: python3 -m capataz web-clave")
        return 5
    fichas = Path(__file__).resolve().parents[1] / "ejemplos" / "pi"
    servidor = web_config.Servidor(("127.0.0.1", a.puerto), fichas, archivo, a.pizarras, a.host_permitido)
    print(f"Web de configuración en 127.0.0.1:{a.puerto}", flush=True)
    aviso = servidor.actualizar_equipos()   # que el monitor vea los equipos sin tener que guardar nada
    if aviso:
        print(aviso.strip(), flush=True)
    servidor.serve_forever()
    return 0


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
    tokens = tokens_de(r.mensajes)
    print("Tokens: " + (", ".join(f"{k} {v}" for k, v in tokens.items()) if tokens else "sin datos"))
    print("Respuesta: " + (r.texto[:400].replace("\n", " ") or "(sin texto)"))
    return 1 if r.es_fallo else 0
