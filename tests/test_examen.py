"""«Examinar»: solicitud, cerrojo y resultados. Sin llamar a ningún modelo."""
import datetime
import subprocess
import time
from pathlib import Path

from capataz import ajustes, examen, web_config, web_modelos

PI = Path(__file__).resolve().parent.parent / "ejemplos" / "pi"
HOY = datetime.date(2026, 3, 1)
MODELO = "opencode/uno-free"


def _catalogo(todas):
    agentes = {a["nombre"]: [MODELO] for a in todas["ficha.toml"]["agente"]}
    return {"hora": time.time(), "proyectos": {"ficha.toml": {"modelos": agentes}}}


def _correr(salidas, ordenes):
    def correr(orden, **_):
        ordenes.append(orden)
        codigo, texto = salidas[Path(orden[2]).name]
        return subprocess.CompletedProcess(orden, codigo, texto.encode(), b"")
    return correr


def test_solo_agentes_activos_de_la_pi(tmp_path):
    todas = web_config.fichas(PI)
    elegidos = examen.candidatos(todas, _catalogo(todas))[MODELO]
    agentes = {a["nombre"]: a for a in todas["ficha.toml"]["agente"]}
    for tipo, (ficha, nombre) in elegidos.items():
        assert ficha == "ficha.toml" and agentes[nombre]["maquina"] == "pi" and tipo in agentes[nombre]["roles"]
    assert set(elegidos) == {"worker", "revisor"}


def test_juicios():
    assert examen.juicio("worker", 0, "Terminó: terminada en 45 s. \nCompuerta: aprobado") == "aprobó (45 s)"
    assert examen.juicio("worker", 1, "Terminó: terminada en 45 s. \nCompuerta: escalar") == "no aprobó"
    assert examen.juicio("worker", 1, "Terminó: pausa_cupo en 2 s. limit") == "sin juicio"
    assert examen.juicio("worker", 2, "ERROR  no responde") == "sin juicio"
    assert examen.juicio("revisor", 1, "Resultado: 4 de 4 correctos (6 casos).") == "4 de 4 (2 sin juicio)"
    assert examen.juicio("revisor", 0, "Resultado: 6 de 6 correctos (6 casos).") == "6 de 6"
    assert examen.juicio("revisor", 1, "Resultado: 0 de 0 correctos (6 casos).") == "sin juicio"


def test_pide_examina_y_guarda_con_fecha(tmp_path):
    todas, ordenes = web_config.fichas(PI), []
    assert examen.pedir(tmp_path, [MODELO], ["worker", "revisor"]) == ""
    assert "Ya hay un examen" in examen.pedir(tmp_path, [MODELO], ["worker"])
    salidas = {"prueba_worker.py": (0, "Terminó: terminada en 30 s. "),
               "prueba_revisor.py": (0, "Resultado: 6 de 6 correctos (6 casos).")}
    assert "2 de 2" in examen.cumplir(tmp_path, PI, todas, _catalogo(todas), _correr(salidas, ordenes), HOY)
    assert examen.resultados(tmp_path)[MODELO] == {
        "worker": {"fecha": "2026-03-01", "texto": "aprobó (30 s)"},
        "revisor": {"fecha": "2026-03-01", "texto": "6 de 6"}}
    assert all(o[-3] == MODELO and o[-1] == examen.PYTHON_PRUEBAS for o in ordenes)
    assert examen.en_curso(tmp_path) == "" and examen.cumplir(tmp_path, PI, todas, {}) == ""


def test_no_corre_con_un_lote_y_para_si_empieza_uno(tmp_path):
    todas, ordenes = web_config.fichas(PI), []
    pendiente = tmp_path / "trabajo-pendiente.json"
    pendiente.write_text("{}", encoding="utf-8")
    assert "lote en marcha" in examen.pedir(tmp_path, [MODELO], ["worker"])
    pendiente.unlink()
    examen.pedir(tmp_path, [MODELO], ["worker", "revisor"])

    def correr(orden, **_):
        ordenes.append(orden)
        pendiente.write_text("{}", encoding="utf-8")
        assert examen.en_curso(tmp_path).startswith("Examinando")   # el cerrojo está tomado
        return subprocess.CompletedProcess(orden, 0, b"Termin\xc3\xb3: terminada en 1 s. ", b"")

    assert "empezó un lote" in examen.cumplir(tmp_path, PI, todas, _catalogo(todas), correr, HOY)
    assert len(ordenes) == 1


def test_la_pagina_muestra_casillas_resultados_y_marcha(tmp_path):
    todas = web_config.fichas(PI)

    def pagina():
        return web_modelos.pagina(PI, todas, ajustes.leer(), _catalogo(todas), casa=tmp_path, token="t").decode()

    assert f"name='m:{MODELO}'" in pagina() and "Worker: sin examen" in pagina()
    examen.pedir(tmp_path, [MODELO], ["worker"])
    assert "esperando" in pagina() and "disabled>Examinar" in pagina()


def test_los_de_kilo_se_examinan_aunque_esten_apagados(tmp_path):
    todas = web_config.fichas(PI)
    kilo = "kilo/inventado/modelo:free"
    agentes = {a["nombre"]: [kilo] for a in todas["ficha-monitor.toml"]["agente"] if a.get("herramienta") == "kilo"}
    catalogo = {"hora": time.time(), "proyectos": {"ficha-monitor.toml": {"modelos": agentes}}}
    elegidos = examen.candidatos(todas, catalogo)[kilo]
    assert elegidos == {"worker": ("ficha-monitor.toml", "pi-kilo-worker"),
                        "revisor": ("ficha-monitor.toml", "pi-kilo-revisor")}
    assert examen.pedir(tmp_path, [kilo], ["worker"]) == ""
    ordenes = []
    salidas = {"prueba_worker.py": (0, "Terminó: terminada en 30 s.\n")}
    assert "1 de 1" in examen.cumplir(tmp_path, PI, todas, catalogo, _correr(salidas, ordenes), HOY)
    assert ordenes[0][-1] == "--cualquiera"


def test_examinar_todo_salta_lo_de_hoy_avisa_con_nombres_y_caduca(tmp_path, monkeypatch):
    todas = web_config.fichas(PI)
    salidas = {"prueba_worker.py": (0, "Terminó: terminada en 30 s.\n"),
               "prueba_revisor.py": (0, "Resultado: 6 de 6 correctos (6 casos)\n")}
    ordenes = []
    assert examen.pedir(tmp_path, [MODELO], list(examen.TIPOS), todo=True) == ""
    texto = examen.cumplir(tmp_path, PI, todas, _catalogo(todas), _correr(salidas, ordenes), HOY)
    assert "2 de 2" in texto and "worker aprobó (30 s), revisor 6 de 6." in texto and len(ordenes) == 2
    assert "revisor 6 de 6" in examen.mensaje(tmp_path)
    examen.pedir(tmp_path, [MODELO], list(examen.TIPOS), todo=True)
    assert "ya tiene resultado de hoy" in examen.cumplir(tmp_path, PI, todas, _catalogo(todas),
                                                         _correr(salidas, ordenes), HOY)
    assert len(ordenes) == 2
    ahora = time.time()
    monkeypatch.setattr(examen.time, "time", lambda: ahora + examen.AVISO_S + 1)
    assert examen.mensaje(tmp_path) == ""
