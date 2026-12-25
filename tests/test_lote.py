import json
import os
from pathlib import Path

import pytest

from capataz import informes, trabajo
from capataz.cli import main
from capataz.lote import APROBADA, BLOQUEADA, ESCALADA, SIN_INTEGRAR, Config, Lote, Pizarra, prompt_worker
from capataz.opencode_api import ResultadoTarea
from capataz.paquete import leer_lote
from capataz.repo import commit_desde_carpeta, extraer, git, leer_archivo, resolver
from capataz.revisor import Revision

from test_compuerta import BASE, PRUEBAS, _commit, _git, repo  # noqa: F401

CABECERA = """# {id} {titulo}
Riesgo: bajo
Archivos: calc.py, tests/test_calc.py
Depende de: {dep}
Pruebas nuevas mínimas: 1
Pruebas existentes que puede cambiar: ninguna
Pruebas pesadas: no

## Objetivo
{titulo}.

## Firmas nuevas o modificadas
- `{fn}(a, b, c)`

## Pasos
1. Implementar.

## Criterios de aceptación
- `{fn}(1, 2, 3)` devuelve 6.

## Fuera de alcance
Nada más.
"""


@pytest.fixture
def paquete(tmp_path):
    d = tmp_path / "lote"
    d.mkdir()
    (d / "lote.md").write_text("# Lote L-9\nVariante: serie-3\nMotivo: prueba.\nConvenciones: solo stdlib.\n", encoding="utf-8")
    for ident, dep, fn in (("T1", "ninguna", "sumar3"), ("T2", "T1", "sumar4")):
        (d / f"{ident}.md").write_text(CABECERA.format(id=ident, titulo=f"Hacer {fn}", dep=dep, fn=fn), encoding="utf-8")
    return d


def accion_buena(fn):
    """Lo que hace un worker correcto: añade la función y su prueba."""
    def hacer(carpeta):
        calc = carpeta / "calc.py"
        calc.write_text(calc.read_text(encoding="utf-8") + f"\n\ndef {fn}(a, b, c):\n    return a + b + c\n", encoding="utf-8")
        (carpeta / "tests" / f"test_{fn}.py").write_text(
            f"from calc import {fn}\n\n\ndef test_{fn}():\n    assert {fn}(1, 2, 3) == 6\n", encoding="utf-8")
    return hacer


class Worker:
    """Cliente falso del worker: ejecuta una acción sobre la carpeta según tarea e intento."""
    def __init__(self, carpeta, acciones=None, respuestas=None):
        self.carpeta, self.acciones, self.respuestas = carpeta, acciones or {}, respuestas or {}
        self.llamadas = []
        self.cuenta = {}
        self.abortados = []
        self.abort_quieta = True

    abortos = None

    def abortar(self, sid, intentos=10):
        self.abortados.append(sid)
        return self.abort_quieta

    def correr_tarea(self, texto, modelo, limites=None, frases_cupo=None, titulo="", al_abrir=None):
        ident = titulo.rsplit("-", 1)[-1]
        self.cuenta[ident] = n = self.cuenta.get(ident, 0) + 1
        if al_abrir:
            al_abrir(f"ses-{ident}-{n}")
        self.llamadas.append((ident, n, texto, modelo))
        accion = self.acciones.get((ident, n), self.acciones.get(ident))
        if callable(accion):
            accion(self.carpeta)
        r = self.respuestas.get((ident, n))
        if isinstance(r, BaseException):
            raise r
        return r or ResultadoTarea("terminada", 5.0, "", "s1", "hecho")


class Revisor:
    """Cliente falso del revisor (para pruebas con la compuerta real)."""
    def __init__(self, texto="VEREDICTO: APROBADO"):
        self.texto = texto

    def correr_tarea(self, texto, modelo, limites=None, frases_cupo=None, titulo=""):
        return ResultadoTarea("terminada", 2.0, "", "s2", self.texto)


def revisar_con(*decisiones):
    """Sustituto de `revisar` que devuelve, en orden, las decisiones dadas (la última se repite)."""
    llamadas = []

    def f(cliente, modelo, repo, base, cabeza, tarea, *a, **k):
        llamadas.append((modelo, tarea.name))
        d = decisiones[min(len(llamadas), len(decisiones)) - 1]
        if isinstance(d, Revision):
            return d
        return Revision(d, "motivo de prueba" if d != "aprobado" else "", "informe de la compuerta", "terminada", 2.0)
    f.llamadas = llamadas
    return f


def montar(tmp_path, repo, paquete, worker_acciones, revisar=None, revisor=None, **extra):
    _git(repo, "branch", "-f", "partida", "base")
    w = tmp_path / "trabajo"
    cfg = Config(repo=repo, trabajo=w, worker=Worker(w, worker_acciones, extra.pop("respuestas", None)),
                 revisor=revisor or Revisor(), modelo_worker="opencode/w", modelos_revisor=["opencode/r1"],
                 base="partida", python=extra.pop("python", None), **extra)
    if revisar:
        cfg.revisar = revisar
    id_lote, texto, tareas = leer_lote(paquete)
    return Lote(cfg, id_lote, texto, tareas, Pizarra(tmp_path / "pizarra")), cfg


def estados(lote):
    return {t["id"]: t["estado"] for t in lote.p.estado["tareas"]}


# --- flujo completo con la compuerta real ----------------------------------------------------------
def test_lote_completo_con_compuerta_real(tmp_path, repo, paquete):
    import sys
    lote, cfg = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3"), "T2": accion_buena("sumar4")},
                       python=sys.executable)
    assert lote.correr() == "terminado"
    assert estados(lote) == {"T1": APROBADA, "T2": APROBADA}
    # la rama del lote lleva las dos tareas, una encima de la otra
    assert "def sumar4" in git(repo, "show", "lote-L-9:calc.py") and "def sumar3" in git(repo, "show", "lote-L-9:calc.py")
    assert git(repo, "rev-list", "--count", "partida..lote-L-9").strip() == "2"
    assert cfg.worker.cuenta == {"T1": 1, "T2": 1}
    informes.escribir(lote.p.carpeta, "L-9", lote.tareas)
    assert "APROBADA" in (lote.p.carpeta / "informe.md").read_text(encoding="utf-8")
    assert "| T2 | Hacer sumar4 | T1 |" in (lote.p.carpeta / "plan.md").read_text(encoding="utf-8")


def test_la_carpeta_de_trabajo_no_tiene_git_y_parte_limpia(tmp_path, repo, paquete):
    lote, cfg = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3")}, revisar_con("aprobado"))
    lote.correr()
    assert not (cfg.trabajo / ".git").exists()
    assert not (cfg.trabajo / "tests" / "test_sumar4.py").exists()


def test_el_repo_del_capataz_no_cambia_su_carpeta_de_trabajo(tmp_path, repo, paquete):
    antes = (repo / "calc.py").read_text(encoding="utf-8")
    lote, _ = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3"), "T2": accion_buena("sumar4")},
                     revisar_con("aprobado"))
    lote.correr()
    assert (repo / "calc.py").read_text(encoding="utf-8") == antes


# --- reintentos y escalada -------------------------------------------------------------------------
def test_reintento_con_el_motivo_y_luego_aprueba(tmp_path, repo, paquete):
    lote, cfg = montar(tmp_path, repo, paquete, {("T1", 2): accion_buena("sumar3"), "T2": accion_buena("sumar4")},
                       revisar_con("aprobado"))
    lote.correr()
    t1 = lote._t("T1")
    assert t1["estado"] == APROBADA and len(t1["fallos"]) == 1 and "no cambió ningún archivo" in t1["fallos"][0]
    segundo = cfg.worker.llamadas[1]
    assert segundo[0] == "T1" and segundo[1] == 2 and "no cambió ningún archivo" in segundo[2]


def test_dos_fallos_escalan_y_bloquean_a_las_que_dependen(tmp_path, repo, paquete):
    lote, cfg = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3")}, revisar_con("escalar"))
    assert lote.correr() == "terminado"
    assert estados(lote) == {"T1": ESCALADA, "T2": BLOQUEADA}
    assert len(lote._t("T1")["fallos"]) == 2 and cfg.worker.cuenta == {"T1": 2}
    informes.escribir(lote.p.carpeta, "L-9", lote.tareas)
    inf = (lote.p.carpeta / "informe.md").read_text(encoding="utf-8")
    assert "ESCALADA" in inf and "Para Claude" in inf and "Bloqueadas" in inf


def test_el_worker_que_falla_cuenta_como_intento(tmp_path, repo, paquete):
    resp = {("T1", 1): ResultadoTarea("sin_actividad", 300.0, "colgado", "s1")}
    lote, _ = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3"), "T2": accion_buena("sumar4")},
                     revisar_con("aprobado"), respuestas=resp)
    lote.correr()
    assert "el worker no terminó (sin_actividad)" in lote._t("T1")["fallos"][0] and estados(lote)["T1"] == APROBADA


def test_cambios_no_aceptados_cuentan_como_fallo(tmp_path, repo, paquete):
    def mala(carpeta):
        accion_buena("sumar3")(carpeta)
        (carpeta / "opencode.json").write_text("{}", encoding="utf-8")
    lote, _ = montar(tmp_path, repo, paquete, {("T1", 1): mala, ("T1", 2): accion_buena("sumar3"),
                                                "T2": accion_buena("sumar4")}, revisar_con("aprobado"))
    lote.correr()
    assert "permisos de OpenCode" in lote._t("T1")["fallos"][0]


def test_la_compuerta_rechaza_y_el_motivo_vuelve_al_worker(tmp_path, repo, paquete):
    import sys

    def debilita(carpeta):
        accion_buena("sumar3")(carpeta)
        t = carpeta / "tests" / "test_calc.py"
        t.write_text(t.read_text(encoding="utf-8").replace("== 3", ">= 3"), encoding="utf-8")
    lote, cfg = montar(tmp_path, repo, paquete, {("T1", 1): debilita, ("T1", 2): accion_buena("sumar3"),
                                                  "T2": accion_buena("sumar4")}, python=sys.executable)
    lote.correr()
    assert lote._t("T1")["fallos"][0].startswith("rechazo_compuerta")
    assert "FALLA 3." in cfg.worker.llamadas[1][2] and estados(lote)["T1"] == APROBADA


# --- respaldo del revisor ---------------------------------------------------------------------------
def test_si_el_revisor_se_cuelga_se_usa_el_modelo_de_respaldo(tmp_path, repo, paquete):
    colgado = Revision("escalar", "el revisor no terminó (sin_actividad, 3 intento(s))", "inf", "sin_actividad", 360.0, "", 3)
    revisar = revisar_con(colgado, "aprobado")
    lote, cfg = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3")}, revisar)
    cfg.modelos_revisor = ["opencode/r1", "opencode/r2"]
    lote.tareas = lote.tareas[:1]
    lote.p = Pizarra(tmp_path / "otra")
    lote.correr()
    assert [m for m, _ in revisar.llamadas] == ["opencode/r1", "opencode/r2"]
    assert lote._t("T1")["estado"] == APROBADA
    eventos = [json.loads(x)["evento"] for x in (tmp_path / "otra" / "registro.jsonl").read_text(encoding="utf-8").splitlines()]
    assert "revisor_sin_respuesta" in eventos


def test_un_escalar_con_juicio_no_pasa_al_respaldo(tmp_path, repo, paquete):
    revisar = revisar_con("escalar")
    lote, cfg = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3")}, revisar)
    cfg.modelos_revisor = ["opencode/r1", "opencode/r2"]
    lote.correr()
    assert {m for m, _ in revisar.llamadas} == {"opencode/r1"}


# --- cupo, cortes y reanudación -----------------------------------------------------------------------
def test_cupo_agotado_pausa_y_al_volver_sigue_sin_contar_fallo(tmp_path, repo, paquete):
    resp = {("T1", 1): ResultadoTarea("limite_cupo", 1.0, "You've used today's free messages", "s1")}
    lote, cfg = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3"), "T2": accion_buena("sumar4")},
                       revisar_con("aprobado"), respuestas=resp)
    assert lote.correr() == "pausado"
    assert lote.p.estado["pausa"]["quien"] == "worker" and lote._t("T1")["fallos"] == []
    lote2 = Lote(cfg, lote.id, lote.texto, lote.tareas, Pizarra(tmp_path / "pizarra"))
    assert lote2.correr() == "terminado"
    assert estados(lote2) == {"T1": APROBADA, "T2": APROBADA} and lote2._t("T1")["fallos"] == []


def test_cupo_agotado_del_revisor_pausa(tmp_path, repo, paquete):
    revisar = revisar_con(Revision("pausa_cupo", "cupo", "inf", "limite_cupo", 1.0), "aprobado")
    lote, _ = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3"), "T2": accion_buena("sumar4")}, revisar)
    assert lote.correr() == "pausado" and lote.p.estado["pausa"]["quien"] == "revisor"
    assert lote._t("T1")["fallos"] == []


def test_apagon_durante_el_worker_retoma_sin_repetir_lo_hecho(tmp_path, repo, paquete):
    class Corte(BaseException):
        pass
    lote, cfg = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3"), "T2": accion_buena("sumar4")},
                       revisar_con("aprobado"), respuestas={("T2", 1): Corte()})
    with pytest.raises(Corte):
        lote.correr()
    # el estado quedó en disco: T1 aprobada y T2 a medias
    nuevo = Pizarra(tmp_path / "pizarra")
    nuevo.cargar()
    assert [t["estado"] for t in nuevo.estado["tareas"]] == [APROBADA, "en_curso"]
    # «reiniciar»: un Lote nuevo, el worker ya no se corta
    cfg.worker.respuestas = {}
    lote2 = Lote(cfg, lote.id, lote.texto, lote.tareas, Pizarra(tmp_path / "pizarra"))
    assert lote2.correr() == "terminado"
    assert estados(lote2) == {"T1": APROBADA, "T2": APROBADA}
    assert cfg.worker.cuenta["T1"] == 1  # T1 no se repitió
    assert lote2._t("T2")["fallos"] == []  # el corte no cuenta como fallo
    eventos = [json.loads(x)["evento"] for x in (tmp_path / "pizarra" / "registro.jsonl").read_text(encoding="utf-8").splitlines()]
    assert "intento_repetido_tras_corte" in eventos and "reanudado" in eventos
    informes.escribir(lote2.p.carpeta, "L-9", lote2.tareas)
    assert "repetido(s) tras un corte" in (lote2.p.carpeta / "informe.md").read_text(encoding="utf-8")


def test_corte_entre_aprobar_e_integrar_integra_sin_repetir_al_worker(tmp_path, repo, paquete, monkeypatch):
    lote, cfg = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3"), "T2": accion_buena("sumar4")},
                       revisar_con("aprobado"))
    original = Lote._integrar

    def roto(self, tarea, t):
        raise RuntimeError("apagón")
    monkeypatch.setattr(Lote, "_integrar", roto)
    with pytest.raises(RuntimeError):
        lote.correr()
    guardado = Pizarra(tmp_path / "pizarra")
    guardado.cargar()
    assert guardado.estado["tareas"][0]["estado"] == SIN_INTEGRAR
    monkeypatch.setattr(Lote, "_integrar", original)
    lote2 = Lote(cfg, lote.id, lote.texto, lote.tareas, Pizarra(tmp_path / "pizarra"))
    assert lote2.correr() == "terminado"
    assert cfg.worker.cuenta["T1"] == 1 and estados(lote2) == {"T1": APROBADA, "T2": APROBADA}
    assert git(repo, "rev-list", "--count", "partida..lote-L-9").strip() == "2"


def test_estado_de_otro_lote_se_rechaza(tmp_path, repo, paquete):
    lote, cfg = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3")}, revisar_con("aprobado"))
    lote.correr()
    lote2 = Lote(cfg, "L-OTRO", lote.texto, lote.tareas, Pizarra(tmp_path / "pizarra"))
    with pytest.raises(ValueError, match="otro lote"):
        lote2.correr()


def test_una_linea_de_registro_cortada_no_rompe_el_informe(tmp_path):
    ruta = tmp_path / "registro.jsonl"
    ruta.write_text('{"hora":"x","evento":"a"}\n{"hora":"x","even', encoding="utf-8")
    assert [r["evento"] for r in informes.leer_registro(ruta)] == ["a"]


def test_prompt_del_worker_lleva_contexto_tarea_y_motivo(paquete):
    _, texto, tareas = leer_lote(paquete)
    p = prompt_worker(texto, tareas[0], 2, "falló X")
    assert "Convenciones: solo stdlib" in p and "TAREA T1" in p and "falló X" in p and "no uses git" in p
    assert "falló X" not in prompt_worker(texto, tareas[0], 1, "")


# --- carpeta del worker ------------------------------------------------------------------------------
@pytest.fixture
def partida(repo, tmp_path):
    w = tmp_path / "w"
    trabajo.preparar(w, repo, "main")
    return w


def test_preparar_deja_la_version_sin_git(partida):
    assert (partida / "calc.py").exists() and not (partida / ".git").exists()


def test_cambios_agregados_modificados_borrados_y_ruido_ignorado(repo, partida):
    (partida / "calc.py").write_text("x = 1\n", encoding="utf-8")
    (partida / "nuevo.py").write_text("y = 2\n", encoding="utf-8")
    (partida / "tests" / "test_calc.py").unlink()
    (partida / "__pycache__").mkdir()
    (partida / "__pycache__" / "calc.cpython-313.pyc").write_bytes(b"x")
    (partida / ".pytest_cache").mkdir()
    (partida / ".pytest_cache" / "v").write_text("x", encoding="utf-8")
    from capataz.repo import copia_temporal
    with copia_temporal(repo, "main") as limpia:
        c = trabajo.comparar(partida, limpia)
    assert (c.agregados, c.modificados, c.borrados, c.rechazos) == (["nuevo.py"], ["calc.py"], ["tests/test_calc.py"], [])


@pytest.mark.skipif(os.name != "posix", reason="enlaces simbólicos")
def test_enlaces_simbolicos_se_rechazan_y_no_se_siguen(repo, partida, tmp_path):
    fuera = tmp_path / "fuera"
    fuera.mkdir()
    (fuera / "secreto.txt").write_text("no leer", encoding="utf-8")
    os.symlink(fuera, partida / "atajo")
    os.symlink(fuera / "secreto.txt", partida / "otro.txt")
    from capataz.repo import copia_temporal
    with copia_temporal(repo, "main") as limpia:
        c = trabajo.comparar(partida, limpia)
    assert any("atajo" in r for r in c.rechazos) and any("otro.txt" in r for r in c.rechazos)
    assert "secreto.txt" not in " ".join(c.agregados)
    trabajo.vaciar(partida)  # no debe borrar lo de fuera
    assert (fuera / "secreto.txt").exists()


def test_opencode_json_y_archivos_enormes_se_rechazan(repo, partida):
    (partida / "opencode.json").write_text("{}", encoding="utf-8")
    (partida / "grande.bin").write_bytes(b"x" * (trabajo.MAX_BYTES + 1))
    from capataz.repo import copia_temporal
    with copia_temporal(repo, "main") as limpia:
        c = trabajo.comparar(partida, limpia)
    texto = " ".join(c.rechazos)
    assert "opencode.json" in texto and "grande.bin" in texto


def test_confirmar_crea_un_commit_con_lo_cambiado_y_nada_mas(repo, partida):
    (partida / "calc.py").write_text("def sumar(a, b):\n    return a + b + 0\n", encoding="utf-8")
    (partida / "__pycache__").mkdir()
    (partida / "__pycache__" / "x.pyc").write_bytes(b"x")
    c, sha = trabajo.confirmar(repo, "main", partida, "lote-prueba", "T1")
    assert sha and c.modificados == ["calc.py"]
    assert git(repo, "diff", "--name-only", "main", "lote-prueba").split() == ["calc.py"]
    assert git(repo, "log", "-1", "--format=%an <%ae>", "lote-prueba").strip() == "capataz <capataz@localhost>"


def test_confirmar_sin_cambios_no_crea_commit(repo, partida):
    c, sha = trabajo.confirmar(repo, "main", partida, "lote-prueba", "T1")
    assert c.vacio and sha is None
    assert "lote-prueba" not in git(repo, "branch", "--list")


def test_commit_desde_carpeta_no_toca_la_carpeta_del_repo(repo, tmp_path):
    d = tmp_path / "copia"
    d.mkdir()
    extraer(repo, "main", d)
    (d / "extra.txt").write_text("hola", encoding="utf-8")
    sha = commit_desde_carpeta(repo, "main", d, "rama-x", "mensaje")
    assert resolver(repo, "rama-x") == sha
    assert not (repo / "extra.txt").exists() and git(repo, "status", "--porcelain").strip() == ""


# --- lo que mira el monitor -------------------------------------------------------------------------
def _uso(entrada):
    return json.dumps([{"info": {"role": "assistant", "tokens": {"input": entrada, "output": 1}}}])


def test_la_pizarra_dice_quien_tiene_la_posta(tmp_path, repo, paquete):
    import sys
    lote, _ = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3"), "T2": accion_buena("sumar4")},
                     python=sys.executable)
    lote.correr()
    eventos = [e for e in lote.p.ruta_registro.read_text(encoding="utf-8").splitlines() if '"T1"' in e]
    nombres = [json.loads(e)["evento"] for e in eventos]
    assert nombres[:7] == ["tarea_lanzada", "sesion_worker", "worker_termino", "cambios_recogidos",
                           "compuerta_iniciada", "revisor_lanzado", "revision"]
    assert json.loads(eventos[5])["modelo"] == "opencode/r1"


def test_si_la_compuerta_rechaza_la_posta_no_llega_al_revisor(tmp_path, repo, paquete):
    def rota(carpeta):
        (carpeta / "calc.py").write_text("def sumar(a, b):\n    return 0\n", encoding="utf-8")
    lote, _ = montar(tmp_path, repo, paquete, {"T1": rota}, python=__import__("sys").executable)
    lote.correr()
    registro = lote.p.ruta_registro.read_text(encoding="utf-8")
    assert "compuerta_iniciada" in registro and "revisor_lanzado" not in registro


def test_tokens_por_tarea_suman_los_intentos_y_lo_ausente_queda_en_null(tmp_path, repo, paquete):
    respuestas = {("T1", 1): ResultadoTarea("terminada", 5.0, mensajes=_uso(100)),
                  ("T1", 2): ResultadoTarea("terminada", 5.0, mensajes=_uso(40))}
    revisar = revisar_con(Revision("escalar", "falta un borde", tokens={"entrada": 7}),
                          Revision("aprobado", tokens={"entrada": 3}), Revision("aprobado"))
    lote, _ = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3"), "T2": accion_buena("sumar4")},
                     revisar=revisar, respuestas=respuestas)
    lote.correr()
    t1, t2 = lote.p.estado["tareas"]
    assert t1["tokens_worker"] == {"entrada": 140, "salida": 2} and t1["tokens_revisor"] == {"entrada": 10}
    assert t2["tokens_worker"] is None and t2["tokens_revisor"] is None
    assert t1["titulo"] == "Hacer sumar3" and t2["depende_de"] == ["T1"]


def test_los_tokens_del_revisor_colgado_tambien_cuentan(tmp_path, repo, paquete):
    revisar = revisar_con(Revision("escalar", "mudo", estado_tarea="sin_actividad", tokens={"entrada": 7}),
                          Revision("aprobado", estado_tarea="terminada", tokens={"entrada": 3}), Revision("aprobado"))
    lote, cfg = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3"), "T2": accion_buena("sumar4")},
                       revisar=revisar)
    cfg.modelos_revisor = ["opencode/r1", "opencode/r2"]
    lote.correr()
    assert lote.p.estado["tareas"][0]["tokens_revisor"] == {"entrada": 10}


def test_se_retoma_una_pizarra_de_antes_de_estos_campos(tmp_path, repo, paquete):
    lote, cfg = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3"), "T2": accion_buena("sumar4")},
                       revisar=revisar_con("aprobado"), agentes=[{"rol": "worker"}], proyecto="demo")
    lote.iniciar()
    for t in lote.p.estado["tareas"]:
        for campo in ("titulo", "depende_de", "tokens_worker", "tokens_revisor"):
            del t[campo]
    del lote.p.estado["agentes"], lote.p.estado["proyecto"]
    lote.p.guardar()
    assert lote.correr() == "terminado"
    assert lote.p.estado["proyecto"] == "demo" and lote.p.estado["agentes"] == [{"rol": "worker"}]


def test_quienes_salen_de_la_ficha_sin_rutas_ni_direcciones():
    from capataz.cli import _quienes
    ficha = Path(__file__).resolve().parent.parent / "ejemplos" / "pi" / "ficha.toml"
    proyecto, agentes = _quienes(ficha, "pi-opencode-worker", "pi-opencode-revisor")
    assert proyecto == "gastos-exp"
    assert [(a["rol"], a["herramienta"], a["maquina"], a["sistema"]) for a in agentes] == [
        ("lider", "claude-code", "laptop", "windows"), ("worker", "opencode", "pi", "linux"),
        ("revisor", "opencode", "pi", "linux")]
    assert "clave" not in json.dumps(agentes) and "127.0.0.1" not in json.dumps(agentes)


def test_el_gasto_del_lider_se_copia_a_la_pizarra_si_vino_en_el_paquete(tmp_path):
    from capataz.cli import _copiar_cuota
    lote, piz = tmp_path / "l", tmp_path / "p"
    lote.mkdir(), piz.mkdir()
    _copiar_cuota(lote, piz)
    assert not (piz / "cuota.json").exists()
    (lote / "cuota.json").write_text('{"lote": "L-9"}', encoding="utf-8")
    _copiar_cuota(lote, piz)
    assert json.loads((piz / "cuota.json").read_text(encoding="utf-8")) == {"lote": "L-9"}


# --- CLI ---------------------------------------------------------------------------------------------
def test_cli_informe(tmp_path, paquete, capsys):
    piz = tmp_path / "pz"
    p = Pizarra(piz)
    p.estado = {"lote": "L-9", "rama": "lote-L-9", "base": "a" * 40, "pausa": None, "tareas": [
        {"id": "T1", "estado": "aprobada", "fallos": [], "commit": "b" * 40, "revision": "aprobado",
         "segundos_worker": 1.0, "segundos_revisor": 2.0, "intentos": 1}]}
    p.guardar()
    assert main(["informe", str(paquete), "--pizarra", str(piz)]) == 0
    assert (piz / "informe.md").exists() and (piz / "plan.md").exists()


def test_cli_lote_pide_lo_que_falta(paquete):
    with pytest.raises(SystemExit):
        main(["lote", str(paquete), "--pizarra", "x"])


def test_preparar_deja_todo_escribible_para_el_worker(partida):
    for ruta in partida.rglob("*"):
        modo = ruta.stat().st_mode & 0o777
        assert modo in (0o666, 0o777), (ruta, oct(modo))


# --- respaldo del worker ------------------------------------------------------------------------------
MUDO = ResultadoTarea("sin_actividad", 300.0, "300 s sin novedades: ¿permiso pendiente?", "s1")


def eventos_de(pizarra):
    return [json.loads(x) for x in (pizarra / "registro.jsonl").read_text(encoding="utf-8").splitlines()]


def test_worker_mudo_pasa_al_respaldo_sin_contar_fallo_y_el_lote_sigue_con_el(tmp_path, repo, paquete):
    lote, cfg = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3"), "T2": accion_buena("sumar4")},
                       revisar_con("aprobado"), respuestas={("T1", 1): MUDO})
    cfg.respaldo_worker = ["opencode/w2"]
    assert lote.correr() == "terminado"
    assert [(i, m) for i, _, _, m in cfg.worker.llamadas] == [("T1", "opencode/w"), ("T1", "opencode/w2"),
                                                              ("T2", "opencode/w2")]
    t1 = lote._t("T1")
    assert t1["fallos"] == [] and t1["intentos"] == 1 and t1["modelo_worker"] == "opencode/w2"
    assert estados(lote) == {"T1": APROBADA, "T2": APROBADA}
    ev = [e for e in eventos_de(tmp_path / "pizarra") if e["evento"] == "worker_sin_respuesta"]
    assert ev == [{**ev[0], "tarea": "T1", "modelo": "opencode/w", "nuevo_modelo": "opencode/w2"}]
    assert not any(e["evento"] == "intento_repetido_tras_corte" for e in eventos_de(tmp_path / "pizarra"))


def test_el_respaldo_reinicia_la_tarea_desde_cero(tmp_path, repo, paquete):
    def ensucia(carpeta):
        (carpeta / "basura.txt").write_text("a medias", encoding="utf-8")
    lote, cfg = montar(tmp_path, repo, paquete, {("T1", 1): ensucia, ("T1", 2): accion_buena("sumar3")},
                       revisar_con("aprobado"), respuestas={("T1", 1): MUDO})
    cfg.respaldo_worker = ["opencode/w2"]
    lote.tareas = lote.tareas[:1]
    lote.correr()
    assert lote._t("T1")["estado"] == APROBADA
    assert leer_archivo(repo, lote._t("T1")["commit"], "basura.txt") is None


def test_sin_respaldo_el_worker_mudo_cuenta_como_fallo(tmp_path, repo, paquete):
    lote, cfg = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3")}, revisar_con("aprobado"),
                       respuestas={("T1", 1): MUDO})
    lote.tareas = lote.tareas[:1]
    lote.correr()
    t1 = lote._t("T1")
    assert len(t1["fallos"]) == 1 and "sin_actividad" in t1["fallos"][0] and t1["estado"] == APROBADA
    assert {m for *_, m in cfg.worker.llamadas} == {"opencode/w"}


def test_si_el_respaldo_tambien_queda_mudo_cuenta_fallo_y_escala(tmp_path, repo, paquete):
    lote, cfg = montar(tmp_path, repo, paquete, {}, revisar_con("aprobado"),
                       respuestas={("T1", n): MUDO for n in range(1, 6)})
    cfg.respaldo_worker = ["opencode/w2"]
    lote.correr()
    assert [m for *_, m in cfg.worker.llamadas] == ["opencode/w", "opencode/w2", "opencode/w2"]
    assert estados(lote) == {"T1": ESCALADA, "T2": BLOQUEADA}


def test_un_fallo_que_no_es_mudez_no_cambia_de_modelo(tmp_path, repo, paquete):
    lento = ResultadoTarea("tiempo_agotado", 1800.0, "pasó el tiempo máximo", "s1")
    lote, cfg = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3")}, revisar_con("aprobado"),
                       respuestas={("T1", 1): lento})
    cfg.respaldo_worker = ["opencode/w2"]
    lote.tareas = lote.tareas[:1]
    lote.correr()
    assert [m for *_, m in cfg.worker.llamadas] == ["opencode/w", "opencode/w"]
    assert len(lote._t("T1")["fallos"]) == 1


def test_tras_un_apagon_sigue_con_el_modelo_de_respaldo(tmp_path, repo, paquete):
    class Apagon(BaseException):
        pass
    lote, cfg = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3"), "T2": accion_buena("sumar4")},
                       revisar_con("aprobado"), respuestas={("T1", 1): MUDO, ("T1", 2): Apagon()})
    cfg.respaldo_worker = ["opencode/w2"]
    with pytest.raises(Apagon):
        lote.correr()
    lote2 = Lote(cfg, lote.id, lote.texto, lote.tareas, Pizarra(tmp_path / "pizarra"))
    assert lote2.correr() == "terminado"
    assert [m for *_, m in cfg.worker.llamadas][2:] == ["opencode/w2", "opencode/w2"]
    assert lote2._t("T1")["fallos"] == []


def test_el_informe_muestra_el_modelo_del_worker_y_el_cambio(tmp_path, repo, paquete):
    lote, cfg = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3"), "T2": accion_buena("sumar4")},
                       revisar_con("aprobado"), respuestas={("T1", 1): MUDO})
    cfg.respaldo_worker = ["opencode/w2"]
    lote.correr()
    informes.escribir(tmp_path / "pizarra", lote.id, lote.tareas)
    texto = (tmp_path / "pizarra" / "informe.md").read_text(encoding="utf-8")
    assert "Modelo del worker" in texto and "| opencode/w2 |" in texto
    assert "quedó mudo con `opencode/w`" in texto


def test_respaldo_del_worker_se_valida_contra_la_ficha(tmp_path):
    from capataz.cli import _error_respaldo
    ficha = tmp_path / "ficha.toml"
    ficha.write_text(
        '[[modelo]]\nid = "a"\ngrupo_cupo = "g1"\naprobado = true\nroles = ["worker"]\n'
        '[[modelo]]\nid = "b"\ngrupo_cupo = "g2"\naprobado = true\nroles = ["worker", "revisor"]\n'
        '[[modelo]]\nid = "c"\ngrupo_cupo = "g1"\naprobado = true\nroles = ["worker"]\n'
        '[[modelo]]\nid = "d"\ngrupo_cupo = "g3"\naprobado = true\nroles = ["revisor"]\n'
        '[[modelo]]\nid = "e"\ngrupo_cupo = "g4"\naprobado = false\nroles = ["worker"]\n', encoding="utf-8")
    assert _error_respaldo(ficha, "a", []) == ""
    assert _error_respaldo(ficha, "a", ["b"]) == ""
    assert "grupo de cupo g1" in _error_respaldo(ficha, "a", ["c"])
    assert "no está aprobado" in _error_respaldo(ficha, "a", ["d"])
    assert "no está aprobado" in _error_respaldo(ficha, "a", ["e"])
    assert "no está en la ficha" in _error_respaldo(ficha, "a", ["z"])


# --- sesión vieja del worker tras un corte (paso 6b) -------------------------------------------------
def test_la_sesion_del_worker_se_anota_antes_de_mandar_la_tarea(tmp_path, repo, paquete):
    class Corte(BaseException):
        pass
    lote, cfg = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3"), "T2": accion_buena("sumar4")},
                       revisar_con("aprobado"), respuestas={("T2", 1): Corte()})
    with pytest.raises(Corte):
        lote.correr()
    nuevo = Pizarra(tmp_path / "pizarra")
    nuevo.cargar()
    assert [t["sesion_worker"] for t in nuevo.estado["tareas"]] == [None, "ses-T2-1"]


def test_tras_un_corte_se_cancela_la_sesion_vieja_antes_de_vaciar_la_carpeta(tmp_path, repo, paquete):
    class Corte(BaseException):
        pass
    lote, cfg = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3"), "T2": accion_buena("sumar4")},
                       revisar_con("aprobado"), respuestas={("T2", 1): Corte()})
    with pytest.raises(Corte):
        lote.correr()
    cfg.worker.respuestas = {}
    lote2 = Lote(cfg, lote.id, lote.texto, lote.tareas, Pizarra(tmp_path / "pizarra"))
    assert lote2.correr() == "terminado"
    assert cfg.worker.abortados == ["ses-T2-1"]
    ev = [e["evento"] for e in eventos_de(tmp_path / "pizarra")]
    assert ev.index("sesion_vieja_cancelada") < len(ev) - 1 - ev[::-1].index("tarea_lanzada")
    assert lote2._t("T2")["sesion_worker"] is None


def test_si_la_sesion_vieja_sigue_ocupada_se_pausa_sin_tocar_la_carpeta(tmp_path, repo, paquete):
    class Corte(BaseException):
        pass
    lote, cfg = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3"), "T2": accion_buena("sumar4")},
                       revisar_con("aprobado"), respuestas={("T2", 1): Corte()})
    with pytest.raises(Corte):
        lote.correr()
    (cfg.trabajo / "marca.txt").write_text("no tocar", encoding="utf-8")
    cfg.worker.respuestas, cfg.worker.abort_quieta = {}, False
    lote2 = Lote(cfg, lote.id, lote.texto, lote.tareas, Pizarra(tmp_path / "pizarra"))
    assert lote2.correr() == "pausado"
    assert lote2.p.estado["pausa"]["quien"] == "worker" and lote2._t("T2")["fallos"] == []
    assert (cfg.trabajo / "marca.txt").exists() and lote2._t("T2")["sesion_worker"] == "ses-T2-1"
    assert "pausa_sesion_vieja" in [e["evento"] for e in eventos_de(tmp_path / "pizarra")]
    cfg.worker.abort_quieta = True  # al volver a correr, ya quedó quieta y sigue
    lote3 = Lote(cfg, lote.id, lote.texto, lote.tareas, Pizarra(tmp_path / "pizarra"))
    assert lote3.correr() == "terminado"


def test_sin_corte_no_se_cancela_nada(tmp_path, repo, paquete):
    lote, cfg = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3"), "T2": accion_buena("sumar4")},
                       revisar_con("aprobado"))
    assert lote.correr() == "terminado" and cfg.worker.abortados == []
    assert all(t["sesion_worker"] is None for t in lote.p.estado["tareas"])


@pytest.mark.parametrize("usuario", [None, "worker"])
def test_la_pizarra_dice_si_las_pruebas_corrieron_en_la_caja(tmp_path, repo, paquete, monkeypatch, usuario):
    import sys
    from capataz import compuerta
    original = compuerta._correr    # sin sudo en las pruebas: se corre igual, sin cambiar de usuario
    monkeypatch.setattr(compuerta, "_correr", lambda cmd, carpeta, tiempo, _u=None: original(cmd, carpeta, tiempo))
    lote, _ = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3")}, python=sys.executable,
                     usuario_pruebas=usuario)
    lote.correr()
    eventos = {e["evento"]: e for e in map(json.loads, lote.p.ruta_registro.read_text(encoding="utf-8").splitlines())
               if e.get("tarea") == "T1"}
    assert eventos["compuerta_iniciada"].get("caja", False) is bool(usuario)
    assert eventos["revision"].get("en_caja", False) is bool(usuario)
