import time
import json
import threading
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.parse import urlencode

import pytest

from capataz import ajustes, cli, equipos, web_config, web_equipos
from capataz.comun import Resultado
from capataz.ficha import leer_toml, validar_ficha

PI = Path(__file__).resolve().parent.parent / "ejemplos" / "pi"
FICHA = "ficha-monitor.toml"


BASE = "ficha.toml"   # el proyecto gastos-exp
MIMO, CLAUDE = "laptop|opencode|opencode/mimo-v2.6-flash-free", "laptop|claude|claude/sonnet"


def todas():
    return web_config.fichas(PI)


def modelo(actuales=None):
    return equipos.modelo_de(todas(), actuales or ajustes.leer())


def w(campos, actuales=None):
    return web_equipos.cambiar_workers(actuales or ajustes.leer(), todas(), campos, {})


def r(campos, actuales=None):
    return web_equipos.cambiar_revisores(actuales or ajustes.leer(), todas(), campos, {})


def pr(campos, actuales=None):
    return web_equipos.cambiar_proyecto(actuales or ajustes.leer(), todas(), {"ficha": BASE, **campos})


def valido(nuevos):
    assert web_equipos.comprobar(PI, nuevos) == ""
    ajustes.guardar(nuevos)
    return nuevos


def test_sin_tocar_nada_sale_de_las_fichas_y_se_puede_lanzar():
    assert ajustes.leer() == {"alias": {}, "fichas": {}}
    assert web_equipos.comprobar(PI, ajustes.leer()) == ""
    assert [x["nombre"] for x in modelo()["workers"]][0] == "MORBIUS"


def test_crear_un_worker_y_sumarlo_a_un_proyecto():
    nuevos = valido(w({"crear": "1", "nuevo_nombre": " SILVIO ", "nuevo_miembro": MIMO}))
    ident = nuevos["equipos"]["workers"][-1]["id"]
    assert ident not in modelo()["proyectos"][BASE]["workers"]
    valido(pr({"sumar": "1", "nuevo_worker": ident}))
    assert "SILVIO" in [x["nombre"] for x in equipos.workers_de(todas(), ajustes.leer(), BASE)]
    usada, maquina, lote = equipos.para_lote(todas(), ajustes.leer(), BASE, "SILVIO")
    assert maquina == "laptop" and validar_ficha(PI / usada, lote).errores == []


def test_claude_como_respaldo_va_solo_si_lo_pides():
    morbius = modelo()["workers"][0]["id"]
    nuevos = valido(w({"agregar": morbius, f"miembro:{morbius}": CLAUDE, f"modo_nuevo:{morbius}": "solo"}))
    assert nuevos["equipos"]["workers"][0]["miembros"][-1]["modo"] == "a_pedido"
    usada, _, lote = equipos.para_lote(todas(), nuevos, BASE, "MORBIUS")
    claude = next(a for a in ajustes.aplicar(todas()[usada], usada, lote)["agente"] if a["herramienta"] == "claude")
    assert (claude["estado"], claude["a_pedido"], claude["alias"]) == ("activo", True, "MORBIUS")
    assert validar_ficha(PI / usada, lote).errores == []
    principal = w({"crear": "1", "nuevo_nombre": "SOLO", "nuevo_miembro": CLAUDE})
    assert "no puede ser" in web_equipos.comprobar(PI, principal)


def test_cambiar_el_principal_y_quitar_miembros():
    antes = modelo()["workers"][0]
    nuevos = valido(w({"subir": f"{antes['id']}:1", f"nombre:{antes['id']}": "LINCE"}))
    despues = nuevos["equipos"]["workers"][0]
    assert despues["nombre"] == "LINCE" and despues["miembros"][0] == antes["miembros"][1]
    with pytest.raises(ValueError, match="principal"):
        solo = w({"crear": "1", "nuevo_nombre": "SOLO", "nuevo_miembro": MIMO})
        w({"quitar": f"{solo['equipos']['workers'][-1]['id']}:0"}, solo)


def test_los_revisores_tienen_nombre_y_un_proyecto_puede_excluirlos():
    ids = [x["id"] for x in modelo()["revisores"]]
    nuevos = valido(r({f"nombre:{ids[0]}": "ARGOS", f"nombre:{ids[1]}": "MINOS", f"nombre:{ids[2]}": "TALOS"}))
    nuevos = valido(pr({f"excluir:{ids[1]}": "1"}))
    usada, _, lote = equipos.para_lote(todas(), nuevos, BASE, "MORBIUS")
    jueces = [a["alias"] for a in ajustes.aplicar(todas()[usada], usada, lote)["agente"]
              if a["roles"] == ["revisor"] and a["estado"] == "activo"]
    assert jueces == ["ARGOS", "TALOS"]
    nada = pr({f"excluir:{i}": "1" for i in ids})
    assert "sin revisores" in web_equipos.comprobar(PI, nada)


def test_nunca_queda_un_proyecto_sin_workers_ni_dos_nombres_iguales():
    nuevos = ajustes.leer()
    for i in list(modelo()["proyectos"][BASE]["workers"]):
        nuevos = pr({"quitar_worker": i}, nuevos)
    assert "sin workers" in web_equipos.comprobar(PI, nuevos)
    repetido = w({"crear": "1", "nuevo_nombre": "morbius", "nuevo_miembro": MIMO})
    assert "mismo nombre" in web_equipos.comprobar(PI, repetido)


@pytest.mark.parametrize("cambiar, campos", [
    (w, {"crear": "1", "nuevo_nombre": "<b>", "nuevo_miembro": MIMO}),
    (w, {"crear": "1", "nuevo_nombre": "A", "nuevo_miembro": "otra|cosa|x/y"}),
    (w, {"quitar": "nadie:0"}), (w, {"subir": "w1:99"}), (r, {"quitar_revisor": "r99"}),
    (pr, {"ficha": "../x.toml"}), (pr, {"sumar": "1", "nuevo_worker": "w99"})])
def test_rechaza_lo_que_no_vale(cambiar, campos):
    with pytest.raises(ValueError):
        cambiar(campos)


def test_sin_elegir_worker_se_usa_el_primero_de_esa_maquina_solo_si_hay_equipos_guardados():
    assert equipos.por_defecto(todas(), ajustes.leer(), BASE, "pi") == ""
    nuevos = valido(r({}))
    assert equipos.por_defecto(todas(), nuevos, BASE, "pi") == "MORBIUS"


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
    assert web("/workers", {"quitar_worker": "w1"})[0] == 403
    assert "equipos" not in ajustes.leer()


def test_con_sesion_guarda_y_actualiza_el_monitor(web):
    t = token(web)
    ident = modelo()["workers"][0]["id"]
    assert web("/workers", {"token": t, f"nombre:{ident}": "LINCE"})[0] == 303
    datos = json.loads((web.pizarras / "equipo-capataz-monitor.json").read_text(encoding="utf-8"))
    assert datos["roles"]["worker"][0]["alias"] == "LINCE"
    codigo, html = web("/workers", {"token": t, f"nombre:{ident}": "<b>"})
    assert codigo == 400 and "nombre no válido: «&lt;b&gt;»" in html and "value='<b>" not in html
    codigo, html = web(f"/?ficha={BASE}")
    assert "LINCE" in html and "no pueden ver" in html
    ids = {f"excluir:{x['id']}": "1" for x in modelo()["revisores"]}
    assert web("/guardar", {"token": t, "ficha": BASE, **ids})[0] == 400
    assert web("/revisores")[0] == 200
    assert web("/modelos")[0] == 200
    assert web("/agentes")[0] == 404


def test_token_o_host_ajenos_se_rechazan(web):
    token(web)
    assert web("/workers", {"token": "otro", "quitar_worker": "w1"})[0] == 403
    assert web("/", Host="ejemplo.invalid")[0] == 403


def test_la_orden_web_pide_la_contrasena(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert cli.main(["web"]) == 5
    assert "web-clave" in capsys.readouterr().out


def test_el_tema_se_recuerda_y_no_redirige_fuera(web):
    assert web("/tema?t=oscuro&v=%2Fworkers")[0] == 303
    assert "data-tema=oscuro" in web("/")[1]
    assert web("/tema?t=raro&v=https%3A%2F%2Fejemplo.invalid")[0] == 303
    assert "data-tema=auto" in web("/")[1]


def test_no_deja_un_worker_sin_revisor_de_otro_modelo():
    ids = [x["id"] for x in modelo()["revisores"]]
    solo_deepseek = pr({f"excluir:{ids[0]}": "1", f"excluir:{ids[2]}": "1"})
    assert "otro modelo" in web_equipos.comprobar(PI, solo_deepseek)


def test_examinar_deja_la_solicitud_solo_con_modelos_gratuitos_y_token(web, monkeypatch):
    from capataz import examen
    pedidos = []
    monkeypatch.setattr(examen, "candidatos", lambda *_: {"opencode/uno-free": {}, "opencode/caro": {}})
    monkeypatch.setattr(examen, "pedir", lambda casa, modelos, tipos, todo: pedidos.append((modelos, tipos)) or "")
    campos = {"m:opencode/uno-free": "on", "m:opencode/caro": "on", "m:inventado/x-free": "on", "tipo_worker": "on"}
    t = token(web)
    assert web("/examinar", {**campos, "token": "otro"})[0] == 403 and not pedidos
    assert web("/examinar", {**campos, "token": t})[0] == 303
    assert pedidos == [(["opencode/uno-free"], ["worker"])]


@pytest.mark.parametrize("claude, texto", [({"laptop": "disponible"}, "Disponible"),
                                           ({"laptop": "apagado"}, "Puente apagado"),
                                           ({"laptop": "sin_claude"}, "No hay Claude Code en esa máquina"),
                                           ({}, "Disponibilidad: sin datos")])
def test_dice_si_claude_code_esta_disponible(claude, texto):
    catalogo = {"hora": time.time(), "claude": claude}
    lista = web_equipos.opciones(todas(), catalogo, "worker")
    suyo = next(t for c, (_m, t, _marca) in lista.items() if "|claude|" in c)
    assert suyo.endswith(texto)
    viejo = web_equipos.opciones(todas(), {**catalogo, "hora": 0}, "worker")
    assert next(t for c, (_m, t, _marca) in viejo.items() if "|claude|" in c).endswith("sin datos")
