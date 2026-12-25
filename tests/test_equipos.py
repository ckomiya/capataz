"""Etapa 1: workers y revisores sacados de las fichas y ajustes de hoy."""
from pathlib import Path

from capataz import equipos, web_config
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
