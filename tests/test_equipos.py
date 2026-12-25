"""Etapa 1: workers y revisores sacados de las fichas y ajustes de hoy."""
from pathlib import Path

import pytest

from capataz import ajustes, equipos, web_config
from capataz.cli import main

VACIOS = {"alias": {}, "fichas": {}}


def _agente(nombre, maquina, rol, modelo, alias, **extra):
    return {"nombre": nombre, "alias": alias, "maquina": maquina, "herramienta": "opencode", "roles": [rol],
            "estado": "activo", "modelo": modelo, **extra}


def _ficha(proyecto, *agentes):
    return {"proyecto": {"nombre": proyecto, "remoto": f"git@ejemplo:{proyecto}"}, "agente": list(agentes)}


PI = _agente("pi-w", "pi", "worker", "opencode/a-free", "UNO")
LAPTOP = _agente("lap-w", "laptop", "worker", "opencode/b-free", "DOS")
REV = _agente("rev-a", "pi", "revisor", "opencode/a-free", "JUEZ")
REV2 = _agente("rev-b", "pi", "revisor", "openrouter/c:free", "JUEZ")


def test_cada_maquina_da_un_worker_con_el_orden_con_que_hoy_se_lanza():
    m = equipos.convertir({"ficha.toml": _ficha("uno", PI, LAPTOP, REV)}, VACIOS)
    assert [(w["nombre"], [x["maquina"] for x in w["miembros"]]) for w in m["workers"]] == \
        [("UNO", ["pi", "laptop"]), ("DOS", ["laptop", "pi"])]
    assert m["proyectos"]["ficha.toml"]["workers"] == ["w1", "w2"]


def test_quien_hoy_no_ve_un_proyecto_queda_excluido():
    m = equipos.convertir({"ficha.toml": _ficha("uno", PI, REV, REV2),
                           "ficha-dos.toml": _ficha("dos", PI, REV)}, VACIOS)
    assert [r["nombre"] for r in m["revisores"]] == ["JUEZ", "JUEZ 2"]
    assert m["proyectos"]["ficha.toml"]["excluidos"] == []
    assert m["proyectos"]["ficha-dos.toml"]["excluidos"] == ["r2"]
    assert [w["nombre"] for w in m["workers"]] == ["UNO"]   # la misma fila es el mismo worker en los dos


def test_a_pedido_apagados_y_ajustes():
    a_pedido = _agente("claude", "pi", "worker", "claude/sonnet", "TRES", a_pedido=True)
    apagado = _agente("no", "pi", "worker", "opencode/z-free", "CUATRO") | {"estado": "retirado"}
    actuales = {"alias": {}, "fichas": {"ficha.toml": {"uso": {"lap-w": "apagado"}}}}
    m = equipos.convertir({"ficha.toml": _ficha("uno", PI, a_pedido, apagado, LAPTOP, REV)}, actuales)
    assert [(x["programa"], x["modo"]) for x in m["workers"][0]["miembros"]] == \
        [("opencode", "solo"), ("opencode", "a_pedido")]
    assert len(m["workers"]) == 1


def test_la_variante_del_mismo_repositorio_solo_completa_la_maquina_que_falta():
    base = _ficha("uno", PI, REV)
    variante = _ficha("uno", PI, LAPTOP, REV) | {"proyecto": {"nombre": "prueba", "remoto": "git@ejemplo:uno"}}
    m = equipos.convertir({"ficha.toml": base, "ficha-prueba.toml": variante}, VACIOS)
    assert list(m["proyectos"]) == ["ficha.toml"]
    assert [w["miembros"][0]["maquina"] for w in m["workers"]] == ["pi", "laptop"]


def test_las_fichas_del_repositorio_se_convierten(capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("CAPATAZ_AJUSTES", str(tmp_path / "no-hay.json"))
    fichas = web_config.fichas(Path(__file__).parent.parent / "ejemplos" / "pi")
    m = equipos.convertir(fichas, VACIOS)
    assert m["workers"] and m["revisores"] and m["proyectos"]
    assert main(["equipos"]) == 0
    salida = capsys.readouterr().out
    assert "WORKERS" in salida and "REVISORES" in salida and "gastos-exp" in salida


def test_un_worker_con_menos_respaldos_se_une_al_completo():
    m = equipos.convertir({"ficha.toml": _ficha("uno", PI, LAPTOP, REV), "ficha-dos.toml": _ficha("dos", PI, REV)},
                          VACIOS)
    assert m["proyectos"]["ficha-dos.toml"]["workers"] == m["proyectos"]["ficha.toml"]["workers"][:1]
    assert [w["nombre"] for w in m["workers"]] == ["UNO", "DOS"]


def test_lanzar_con_un_worker_pone_sus_agentes_en_orden_y_con_su_nombre():
    fichas = {"ficha.toml": _ficha("uno", PI, LAPTOP, REV), "ficha-dos.toml": _ficha("dos", PI, REV2)}
    usada, maquina, lote = equipos.para_lote(fichas, VACIOS, "ficha.toml", "DOS")
    assert (usada, maquina) == ("ficha.toml", "laptop")
    agentes = ajustes.aplicar(fichas[usada], usada, lote)["agente"]
    activos = [(a["nombre"], a["alias"]) for a in agentes if a["estado"] == "activo"]
    assert activos == [("lap-w", "DOS"), ("pi-w", "DOS"), ("rev-a", "JUEZ")]   # sin el revisor de otro proyecto


def test_el_worker_unido_completa_lo_que_la_ficha_no_tenia():
    otro = _agente("lap-apagado", "laptop", "worker", "opencode/x-free", "DOS") | {"estado": "retirado"}
    fichas = {"ficha.toml": _ficha("uno", PI, LAPTOP, REV), "ficha-dos.toml": _ficha("dos", PI, otro, REV)}
    usada, maquina, lote = equipos.para_lote(fichas, VACIOS, "ficha-dos.toml", "UNO")
    activos = [a for a in ajustes.aplicar(fichas[usada], usada, lote)["agente"] if a["estado"] == "activo"]
    assert [(a["maquina"], a["modelo"]) for a in activos] == \
        [("pi", "opencode/a-free"), ("laptop", "opencode/b-free"), ("pi", "opencode/a-free")]


def test_un_worker_que_no_es_del_proyecto_no_se_lanza():
    with pytest.raises(ValueError, match="NADIE"):
        equipos.para_lote({"ficha.toml": _ficha("uno", PI, REV)}, VACIOS, "ficha.toml", "NADIE")


def test_publicar_deja_para_el_monitor_solo_nombres(tmp_path):
    modelo = {"workers": [{"id": "w1", "nombre": "UNO", "miembros": [
                  {"maquina": "pi", "programa": "opencode", "modelo": "m/a", "modo": "solo"}]}],
              "revisores": [{"id": "r1", "nombre": "JUEZ", "maquina": "pi", "programa": "opencode", "modelo": "m/b",
                             "clave": "no-sale"}],
              "proyectos": {"ficha.toml": {"nombre": "demo", "workers": ["w1"], "excluidos": ["r1"]}}}
    assert equipos.para_monitor(modelo) == {
        "workers": [{"nombre": "UNO", "miembros": [
            {"maquina": "pi", "programa": "opencode", "modelo": "m/a", "modo": "solo"}]}],
        "revisores": [{"nombre": "JUEZ", "maquina": "pi", "programa": "opencode", "modelo": "m/b"}],
        "proyectos": [{"proyecto": "demo", "workers": ["UNO"], "excluidos": ["JUEZ"]}],
    }
