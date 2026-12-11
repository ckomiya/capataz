import json

import pytest

from capataz.cli import main
from capataz.medir import ErrorMedicion, informe, leer_json_claude, medir, ponderado

# Cifras guardadas de L1 y L2 (entrada, salida, caché lectura, caché escritura) y su ponderado registrado.
CIFRAS = {
    "L1 brazo A": ((32, 26385, 1105617, 54080), 310119),
    "L1 B especificación": ((8, 15399, 191299, 40251), 146447),
    "L2 brazo A": ((22, 20715, 738621, 55596), 246954),
    "L2 B especificación": ((9, 15303, 252284, 47071), 160591),
}


def _tokens(i, o, l, e):
    return {"input_tokens": i, "output_tokens": o, "cache_read_input_tokens": l, "cache_creation_input_tokens": e}


@pytest.mark.parametrize("nombre", CIFRAS)
def test_la_formula_reproduce_las_cifras_de_l1_y_l2(nombre):
    conteos, esperado = CIFRAS[nombre]
    assert ponderado(_tokens(*conteos)) == esperado


def _linea(msg_id, req, usage, modelo="claude-sonnet-5-5", ts="2026-12-10T10:00:00Z"):
    return json.dumps({"timestamp": ts, "requestId": req,
                       "message": {"id": msg_id, "model": modelo, "usage": usage}})


@pytest.fixture
def base(tmp_path):
    carpeta = tmp_path / "C--exp-gastos-exp"
    carpeta.mkdir()
    return tmp_path


def _sesion(base, nombre, lineas, carpeta="C--exp-gastos-exp"):
    ruta = base / carpeta / f"{nombre}.jsonl"
    ruta.write_text("\n".join(lineas) + "\n", encoding="utf-8")
    return ruta


def test_suma_y_no_cuenta_dos_veces_el_mismo_mensaje(base):
    u = _tokens(10, 100, 1000, 50)
    _sesion(base, "s1", [_linea("m1", "r1", u), _linea("m1", "r1", u), _linea("m2", "r2", u)])
    m = medir("gastos-exp", base)
    assert m.total == _tokens(20, 200, 2000, 100)
    assert m.ponderado == ponderado(_tokens(20, 200, 2000, 100))
    assert m.sesiones == ["s1"]


def test_incluye_subsesiones_y_omite_synthetic(base):
    u = _tokens(1, 10, 100, 5)
    _sesion(base, "s1", [_linea("m1", "r1", u), _linea("x", "rx", u, modelo="<synthetic>")])
    sub = base / "C--exp-gastos-exp" / "s1" / "subagents"
    sub.mkdir(parents=True)
    (sub / "a.jsonl").write_text(_linea("m9", "r9", u) + "\n", encoding="utf-8")
    m = medir("gastos-exp", base)
    assert m.total == _tokens(2, 20, 200, 10)
    assert m.modelos == ["claude-sonnet-5-5"]


def test_lineas_ilegibles_y_bom(base):
    ruta = _sesion(base, "s1", ["no es json", _linea("m1", "r1", _tokens(1, 1, 1, 1)), "[1, 2]"])
    ruta.write_bytes(b"\xef\xbb\xbf" + ruta.read_bytes())
    assert medir("gastos-exp", base).total == _tokens(1, 1, 1, 1)


def test_sesion_por_id_y_suma_de_varias(base):
    _sesion(base, "s1", [_linea("m1", "r1", _tokens(1, 10, 0, 0))])
    _sesion(base, "s2", [_linea("m2", "r2", _tokens(2, 20, 0, 0))])
    assert medir("gastos-exp", base, ["s2"]).total == _tokens(2, 20, 0, 0)
    ambas = medir("gastos-exp", base, ["s1", "s2"])
    assert ambas.total == _tokens(3, 30, 0, 0) and ambas.sesiones == ["s1", "s2"]


def test_sin_id_toma_la_mas_reciente(base):
    import os
    a = _sesion(base, "vieja", [_linea("m1", "r1", _tokens(1, 1, 1, 1))])
    b = _sesion(base, "nueva", [_linea("m2", "r2", _tokens(5, 5, 5, 5))])
    os.utime(a, (1, 1))
    assert medir("gastos-exp", base).sesiones == ["nueva"]


def test_el_fragmento_acepta_rutas_de_windows(base):
    _sesion(base, "s1", [_linea("m1", "r1", _tokens(1, 1, 1, 1))])
    assert medir("C:\\exp\\gastos_exp", base).sesiones == ["s1"]


def test_errores_claros(base, tmp_path):
    with pytest.raises(ErrorMedicion, match="No existe la carpeta"):
        medir("x", tmp_path / "nada")
    with pytest.raises(ErrorMedicion, match="No hay carpetas de proyecto"):
        medir("otro-proyecto", base)
    with pytest.raises(ErrorMedicion, match="No hay sesiones"):
        medir("gastos-exp", base)
    _sesion(base, "s1", [_linea("m1", "r1", _tokens(1, 1, 1, 1))])
    with pytest.raises(ErrorMedicion, match="No encuentro la sesión zzz"):
        medir("gastos-exp", base, ["zzz"])


def _json_claude(tmp_path, usage, forma="objeto", bom=True):
    reporte = {"type": "result", "session_id": "s1", "usage": usage}
    texto = json.dumps(reporte) if forma == "objeto" else json.dumps([{"type": "system"}, reporte])
    ruta = tmp_path / "r.json"
    ruta.write_bytes((b"\xef\xbb\xbf" if bom else b"") + texto.encode("utf-8"))
    return ruta


def test_comparacion_con_claude_p(base, tmp_path):
    u = _tokens(10, 100, 1000, 50)
    _sesion(base, "s1", [_linea("m1", "r1", u)])
    m = medir("gastos-exp", base)
    for forma in ("objeto", "lista"):
        texto, ok = informe(m, leer_json_claude(_json_claude(tmp_path, u, forma)))
        assert ok and "Diferencia ponderada: 0.0%" in texto
    texto, ok = informe(m, leer_json_claude(_json_claude(tmp_path, _tokens(10, 300, 1000, 50))))
    assert not ok and "DIFIEREN" in texto


def test_json_sin_usage_o_ilegible(base, tmp_path):
    _sesion(base, "s1", [_linea("m1", "r1", _tokens(1, 1, 1, 1))])
    _, ok = informe(medir("gastos-exp", base), {"session_id": "s1"})
    assert not ok
    malo = tmp_path / "malo.json"
    malo.write_text("esto no es json", encoding="utf-8")
    with pytest.raises(ErrorMedicion, match="no es un JSON legible"):
        leer_json_claude(malo)
    with pytest.raises(ErrorMedicion, match="No se pudo leer"):
        leer_json_claude(tmp_path / "nada.json")


def test_cli_medir(base, capsys, tmp_path):
    u = _tokens(10, 100, 1000, 50)
    _sesion(base, "s1", [_linea("m1", "r1", u)])
    assert main(["medir", "gastos-exp", "--base", str(base)]) == 0
    assert f"{ponderado(u):,}" in capsys.readouterr().out
    assert main(["medir", "gastos-exp", "--base", str(base), "--json", str(_json_claude(tmp_path, u))]) == 0
    assert main(["medir", "otro", "--base", str(base)]) == 1
    assert "ERROR" in capsys.readouterr().out
    assert main(["medir", "gastos-exp", "--base", str(base), "--sesion", "zzz"]) == 1
