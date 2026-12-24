import json
import threading
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.parse import urlencode

import pytest

from capataz import ajustes, cli, equipo, web_config
from capataz.comun import Resultado
from capataz.ficha import leer_toml, validar_ficha

PI = Path(__file__).resolve().parent.parent / "ejemplos" / "pi"
FICHA = "ficha-monitor.toml"
PRINCIPAL, RESPALDO, LOCAL = "pi-opencode-worker-deepseek", "pi-opencode-worker", "pi-local-worker"


def workers(nombre=FICHA):
    return [a for a in leer_toml(PI / nombre, Resultado())["agente"] if a["roles"] == ["worker"] and a["estado"] == "activo"]


def cambio(**campos):
    nuevos = web_config.cambiar(ajustes.leer(), web_config.fichas(PI), {"ficha": FICHA, **campos})
    assert web_config.comprobar(PI, nuevos) == ""
    ajustes.guardar(nuevos)
    return nuevos


def nombres(**campos):
    nuevos = web_config.cambiar_nombres(ajustes.leer(), web_config.fichas(PI), campos)
    assert web_config.comprobar(PI, nuevos) == ""
    ajustes.guardar(nuevos)
    return nuevos


def test_sin_ajustes_la_ficha_sale_igual():
    assert [a["nombre"] for a in workers()] == [PRINCIPAL, RESPALDO, LOCAL]
    assert ajustes.leer() == {"alias": {}, "fichas": {}}


def test_subir_el_respaldo_lo_hace_principal():
    cambio(mover=f"{RESPALDO}:-1")
    assert [a["nombre"] for a in workers()] == [RESPALDO, PRINCIPAL, LOCAL]
    assert validar_ficha(PI / FICHA).errores == []


def test_apagar_y_poner_a_pedido():
    cambio(**{f"uso:{PRINCIPAL}": "apagado", f"uso:{RESPALDO}": "activo", f"uso:{LOCAL}": "activo"})
    assert [(a["nombre"], a.get("a_pedido", False)) for a in workers()] == [(RESPALDO, False), (LOCAL, False)]
    cambio(**{f"uso:{LOCAL}": "a_pedido"})
    assert [a.get("a_pedido", False) for a in workers()] == [False, True]


def test_un_alias_vale_para_la_combinacion_en_todos_los_proyectos():
    nombres(**{"alias:pi|revisor|opencode": "LINCE"})
    for nombre in ("ficha.toml", FICHA, "ficha-prueba-laptop.toml"):
        alias = {a.get("alias") for a in leer_toml(PI / nombre, Resultado())["agente"]
                 if a["maquina"] == "pi" and a["roles"] == ["revisor"] and a["herramienta"] == "opencode"}
        assert alias <= {"LINCE"}, nombre
    assert equipo.equipo(PI / FICHA)["roles"]["revisor"][0]["alias"] == "LINCE"
    nombres(**{"alias:pi|revisor|opencode": ""})
    assert ajustes.leer()["alias"] == {}


def test_guardar_sin_cambiar_nada_no_crea_ajustes():
    formulario = {f"uso:{a['nombre']}": web_config._uso(a) for a in web_config.fichas(PI)[FICHA]["agente"]}
    assert nombres(**{"alias:pi|worker|opencode": "MORBIUS"}) == {"alias": {}, "fichas": {}}
    assert cambio(**formulario) == {"alias": {}, "fichas": {}}


def test_volver_a_la_ficha_quita_orden_y_uso_pero_no_nombres():
    cambio(mover=f"{RESPALDO}:-1")
    nombres(**{"alias:pi|worker|opencode": "LINCE"})
    cambio(restablecer="1")
    assert [a["nombre"] for a in workers()] == [PRINCIPAL, RESPALDO, LOCAL]
    assert ajustes.leer()["alias"] == {"pi|worker|opencode": "LINCE"}


def test_no_deja_un_rol_sin_principal():
    nuevos = web_config.cambiar(ajustes.leer(), web_config.fichas(PI),
                                {"ficha": FICHA, f"uso:{PRINCIPAL}": "apagado", f"uso:{RESPALDO}": "a_pedido"})
    assert "sin principal" in web_config.comprobar(PI, nuevos)


@pytest.mark.parametrize("campos", [{f"uso:{PRINCIPAL}": "borrar"}, {"mover": "nadie:1"}, {"ficha": "../x.toml"}])
def test_rechaza_lo_que_no_vale(campos):
    with pytest.raises(ValueError):
        web_config.cambiar(ajustes.leer(), web_config.fichas(PI), {"ficha": FICHA, **campos})


@pytest.mark.parametrize("campos", [{"alias:pi|worker|opencode": "<b>"}, {"alias:otra|cosa|x": "A"}])
def test_rechaza_un_nombre_que_no_vale(campos):
    with pytest.raises(ValueError):
        web_config.cambiar_nombres(ajustes.leer(), web_config.fichas(PI), campos)


def test_un_archivo_de_ajustes_roto_no_se_ignora(sin_ajustes):
    sin_ajustes.parent.mkdir()
    sin_ajustes.write_text("{roto", encoding="utf-8")
    res = Resultado()
    assert leer_toml(PI / FICHA, res) is None
    assert "ajustes" in res.errores[0]


def test_la_clave_se_guarda_resumida_y_solo_para_su_dueno(tmp_path):
    archivo = tmp_path / "web_clave"
    with pytest.raises(ValueError):
        web_config.guardar_clave("corta", archivo)
    web_config.guardar_clave("inventada-123", archivo)
    assert "inventada" not in archivo.read_text(encoding="utf-8")
    assert web_config.clave_correcta("inventada-123", archivo)
    assert not web_config.clave_correcta("otra-cosa-1", archivo)


class SinRedirigir(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None


@pytest.fixture
def web(tmp_path):
    clave = tmp_path / "web_clave"
    web_config.guardar_clave("inventada-123", clave)
    pizarras = tmp_path / "pizarras"
    pizarras.mkdir()
    s = web_config.Servidor(("127.0.0.1", 0), PI, clave, pizarras, dormir=lambda s: None)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    abrir = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()), SinRedirigir).open

    def pedir(ruta, datos=None, **cabeceras):
        req = urllib.request.Request(f"http://127.0.0.1:{s.server_port}{ruta}",
                                     data=urlencode(datos).encode() if datos is not None else None, headers=cabeceras)
        try:
            with abrir(req, timeout=5) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    pedir.pizarras, pedir.servidor = pizarras, s
    yield pedir
    s.shutdown()
    s.server_close()


def token(pedir):
    assert pedir("/entrar", {"clave": "inventada-123"})[0] == 303
    codigo, html = pedir(f"/?ficha={FICHA}")
    assert codigo == 200
    return html.split("name=token value='")[1].split("'")[0]


def test_sin_contrasena_no_se_ve_ni_se_guarda_nada(web):
    assert "MORBIUS" not in web("/")[1]
    assert web("/entrar", {"clave": "mala-mala-1"})[0] == 403
    assert web("/guardar", {"ficha": FICHA, "mover": f"{RESPALDO}:-1"})[0] == 403
    assert ajustes.leer()["fichas"] == {}


def test_con_sesion_guarda_y_actualiza_el_monitor(web):
    t = token(web)
    assert web("/guardar", {"token": t, "ficha": FICHA, "mover": f"{RESPALDO}:-1"})[0] == 303
    datos = json.loads((web.pizarras / "equipo-capataz-monitor.json").read_text(encoding="utf-8"))
    assert datos["roles"]["worker"][0]["nombre"] == RESPALDO
    codigo, html = web("/guardar", {"token": t, "ficha": FICHA, f"uso:{RESPALDO}": "apagado",
                                    f"uso:{PRINCIPAL}": "apagado"})
    assert codigo == 400 and "sin principal" in html


def test_token_o_host_ajenos_se_rechazan(web):
    token(web)
    assert web("/guardar", {"token": "otro", "ficha": FICHA, "restablecer": "1"})[0] == 403
    assert web("/", Host="ejemplo.invalid")[0] == 403


def test_la_orden_web_pide_la_contrasena(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert cli.main(["web"]) == 5
    assert "web-clave" in capsys.readouterr().out


def test_la_pagina_de_agentes_es_comun_a_todos_los_proyectos(web):
    t = token(web)
    codigo, html = web("/agentes")
    assert codigo == 200 and "QUIRÓN" in html and "MORBIUS" in html and "CÓNDOR" in html
    assert "name='alias:" not in web(f"/?ficha={FICHA}")[1]
    assert web("/agentes", {"token": t, "alias:pi|worker|opencode": "LINCE"})[0] == 303
    assert "LINCE" in web(f"/?ficha={FICHA}")[1]


def test_el_tema_se_recuerda_y_no_redirige_fuera(web):
    assert web("/tema?t=oscuro&v=%2Fagentes")[0] == 303
    assert "data-tema=oscuro" in web("/")[1]
    assert web("/tema?t=raro&v=https%3A%2F%2Fejemplo.invalid")[0] == 303
    assert "data-tema=auto" in web("/")[1]
