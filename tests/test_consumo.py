"""Contador de OpenRouter. Respuestas y clave inventadas."""
import json
import time

from capataz import ajustes, consumo, web_config, web_modelos

from test_web_modelos import BOLSAS, PI, _catalogo


def _responde(cuerpo):
    return lambda clave: json.dumps(cuerpo).encode()


def test_solo_salen_los_dos_numeros():
    r = consumo.consultar("clave-inventada", _responde({"data": {
        "label": "x", "free_model_daily_requests": {"used": 11, "limit": 50, "remaining": 39}}}))
    assert (r["usados"], r["limite"]) == (11, 50) and set(r) == {"usados", "limite", "hora"}
    assert consumo.consultar("c", _responde({"data": {}})) is None
    assert consumo.consultar("c", _responde({"data": {"free_model_daily_requests": {"used": "x", "limit": 1}}})) is None


def test_sin_contador_no_escribe_ni_imprime_la_clave(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("OPENROUTER_API_KEY", "clave-inventada")
    monkeypatch.setattr(consumo, "consultar", lambda clave: None)
    assert consumo.main(tmp_path / "o.json") == 1 and not (tmp_path / "o.json").exists()
    assert "clave-inventada" not in "".join(capsys.readouterr())


def test_la_bolsa_de_openrouter_muestra_el_consumo_de_hoy(tmp_path):
    (tmp_path / "bolsas.toml").write_text(BOLSAS, encoding="utf-8")
    cuenta = tmp_path / "o.json"

    def pagina():
        return web_modelos.pagina(tmp_path, web_config.fichas(PI), ajustes.leer(),
                                  _catalogo("openrouter/x:free"), casa=tmp_path, cuenta=cuenta).decode()

    assert "Consumo de hoy: sin datos" in pagina()
    cuenta.write_text(json.dumps({"usados": 11, "limite": 50, "hora": time.time()}))
    assert "Hoy: 11 de 50 pedidos" in pagina()
    cuenta.write_text(json.dumps({"usados": 11, "limite": 50, "hora": time.time() - 90000}))
    assert "Consumo de hoy: sin datos" in pagina()
