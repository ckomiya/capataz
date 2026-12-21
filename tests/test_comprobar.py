import os

from capataz.cli import main
from capataz.comprobar import comprobar_agentes
from capataz.comun import Resultado
from capataz.ficha import leer_toml
from capataz.opencode_api import ErrorApi


class Falso:
    def __init__(self, modelos, version="1.19.6", error=None):
        self.modelos, self._version, self.error = modelos, version, error

    def listar_modelos(self):
        if self.error:
            raise ErrorApi(self.error)
        return self.modelos

    def version(self):
        return self._version


def datos(orquesta, carpeta):
    t = leer_toml(orquesta / "ficha.toml", Resultado())
    for a in t["agente"]:
        a["carpeta_trabajo"] = str(carpeta)
        a["roles"] = ["worker", "revisor"]
    for m in t["modelo"]:
        m["roles"], m["aprobado"] = ["worker", "revisor"], True
    return t


def modelos_aprobados(t):
    return [m["id"] for m in t["modelo"] if m["aprobado"]]


def test_todo_bien(orquesta, tmp_path):
    t = datos(orquesta, tmp_path)
    r = comprobar_agentes(t, lambda n: Falso(modelos_aprobados(t), t["agente"][0].get("version_opencode", "1.19.6")))
    assert r.errores == []


def test_agente_que_no_responde_es_error(orquesta, tmp_path):
    t = datos(orquesta, tmp_path)
    r = comprobar_agentes(t, lambda n: Falso([], error="OpenCode rechazó la clave (401)"))
    assert len(r.errores) == 1 and "401" in r.errores[0]


def test_sin_modelo_aprobado_disponible_es_error_y_con_uno_solo_es_aviso(orquesta, tmp_path):
    t = datos(orquesta, tmp_path)
    r = comprobar_agentes(t, lambda n: Falso(["opencode/otro"]))
    assert any("ningún modelo aprobado" in e for e in r.errores)
    ids = modelos_aprobados(t)
    r = comprobar_agentes(t, lambda n: Falso(ids[:1]))
    assert r.errores == [] and any(f"{ids[1]} no está disponible" in a for a in r.avisos)


def test_version_distinta_o_ausente_solo_avisa(orquesta, tmp_path):
    t = datos(orquesta, tmp_path)
    ids = modelos_aprobados(t)
    assert comprobar_agentes(t, lambda n: Falso(ids, "9.9.9")).errores == []
    assert any("versión 9.9.9" in a for a in comprobar_agentes(t, lambda n: Falso(ids, "9.9.9")).avisos)
    assert any("no dijo su versión" in a for a in comprobar_agentes(t, lambda n: Falso(ids, None)).avisos)


def test_carpeta_de_trabajo_inexistente_es_error(orquesta, tmp_path):
    t = datos(orquesta, tmp_path / "no-existe")
    r = comprobar_agentes(t, lambda n: Falso(modelos_aprobados(t)))
    assert any("carpeta de trabajo" in e for e in r.errores)


def test_agente_pedido_que_no_existe(orquesta, tmp_path):
    t = datos(orquesta, tmp_path)
    r = comprobar_agentes(t, lambda n: Falso([]), ["fantasma"])
    assert r.errores and "fantasma" in r.errores[0]


def test_cli_comprobar_pide_ficha(capsys):
    try:
        main(["comprobar"])
    except SystemExit as e:
        assert e.code == 2
