"""Sección «Modelos»: gratuitos agrupados por bolsa. Catálogo y bolsas inventados."""
import datetime
import json
import time
from pathlib import Path

from capataz import ajustes, web_config, web_modelos

PI = Path(__file__).resolve().parent.parent / "ejemplos" / "pi"
HOY = datetime.date(2026, 3, 1)
BOLSAS = """revisado = 2026-03-01
[[bolsa]]
proveedor = "opencode"
nombre = "Zen <b>"
cuota = "Compartida"
seguridad = "dudoso"
fuente = "javascript:alert(1)"
[[bolsa]]
proveedor = "nuevo"
gratis = true
[[modelo]]
id = "opencode/sin-sufijo"
gratuito = true
privacidad = "Se registra"
"""


def _catalogo(*modelos, hora=None):
    return {"hora": hora or time.time(), "proyectos": {"ficha.toml": {"modelos": {"a": list(modelos)}}}}


def _pagina(tmp_path, catalogo, hoy=HOY, bolsas=BOLSAS):
    if bolsas is not None:
        (tmp_path / "bolsas.toml").write_text(bolsas, encoding="utf-8")
    return web_modelos.pagina(tmp_path, web_config.fichas(PI), ajustes.leer(), catalogo, hoy=hoy).decode()


def test_solo_los_gratuitos_agrupados_y_lo_que_falta_dice_sin_datos(tmp_path):
    texto = _pagina(tmp_path, _catalogo("opencode/uno-free", "opencode/sin-sufijo", "opencode/caro", "nuevo/abierto",
                                        "otro/dos:free"))
    assert "uno-free" not in texto and ">uno<" in texto and "sin-sufijo" in texto and "Se registra" in texto
    assert "caro" not in texto and "abierto" in texto                # «gratis = true» en la bolsa
    assert "Bolsa otro" in texto and "Cuota: sin datos" in texto and "Privacidad: sin datos" in texto
    assert "Zen &lt;b&gt;" in texto and "javascript:" not in texto


def test_dice_quien_usa_cada_modelo(tmp_path):
    modelo = next(iter(web_modelos.en_uso(web_config.fichas(PI), ajustes.leer())))
    bolsas = f'[[modelo]]\nid = "{modelo}"\ngratuito = true\n'
    assert "En uso: " in _pagina(tmp_path, _catalogo(modelo), bolsas=bolsas)


def test_sin_archivo_o_sin_catalogo_no_falla(tmp_path):
    texto = _pagina(tmp_path, _catalogo("opencode/uno-free", hora=1), bolsas=None)
    assert "Todavía no hay datos" in texto and "No se pudo leer bolsas.toml" in texto


def test_avisa_si_las_cuotas_son_viejas(tmp_path):
    assert "desactualizadas" in _pagina(tmp_path, {}, hoy=HOY + datetime.timedelta(days=31))


def test_el_archivo_del_repositorio_se_lee_entero():
    datos = web_modelos.leer_bolsas(PI)
    assert datos["aviso"] == "" and datos["revisado"] and {"opencode", "openrouter", "kilo"} <= set(datos["bolsas"])
    for bolsa in datos["bolsas"].values():
        assert bolsa["seguridad"] in web_modelos.SEGURIDAD and bolsa.get("fuente", "https://").startswith("https://")


def test_sugerencia_y_cupo_aparte_en_la_pagina(tmp_path):
    casa = tmp_path / "casa"
    ruta = casa / ".config" / "capataz" / "examenes"
    ruta.mkdir(parents=True)
    (ruta / "resultados.json").write_text(json.dumps({
        "opencode/uno-free": {"worker": {"fecha": "2026-03-01", "texto": "aprobó (12 s)"}},
        "opencode/dos-free": {"worker": {"fecha": "2026-03-01", "texto": "aprobó (40 s)"},
                              "revisor": {"fecha": "2026-03-01", "texto": "6 de 6"}}}), encoding="utf-8")
    bolsas = BOLSAS + '[[modelo]]\nid = "opencode/dos-free"\nbolsa = "dos"\ncuota = "Su propio tope diario"\n'
    (tmp_path / "bolsas.toml").write_text(bolsas, encoding="utf-8")
    texto = web_modelos.pagina(tmp_path, web_config.fichas(PI), ajustes.leer(),
                               _catalogo("opencode/uno-free", "opencode/dos-free"), hoy=HOY, casa=casa).decode()
    assert "Worker: uno (aprobó en 12 s)" in texto and "Worker: dos (aprobó en 40 s)" in texto and "Revisor: dos (6 de 6)" in texto
    assert "Para usar: worker <b>uno</b>; respaldo <b>dos</b>; revisores <b>dos</b>." in texto
    assert "cupo aparte: dos" in texto and "Su propio tope diario" in texto


def test_de_google_solo_salen_los_marcados_como_gratuitos():
    bolsas = web_modelos.leer_bolsas(Path(__file__).resolve().parent.parent / "ejemplos" / "pi")
    assert web_modelos.es_gratuito("google/gemini-3.8-flash", bolsas)
    assert not web_modelos.es_gratuito("google/gemini-3.1-pro-preview", bolsas)
