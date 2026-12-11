from capataz.paquete import validar_lote


def _cambiar(ruta, viejo, nuevo):
    t = ruta.read_text(encoding="utf-8")
    assert viejo in t
    ruta.write_text(t.replace(viejo, nuevo), encoding="utf-8")


def _errores(res):
    return "\n".join(res.errores)


def test_lote_bueno(orquesta):
    res = validar_lote(orquesta / "lotes" / "L-004")
    assert res.errores == [] and res.avisos == []


def test_cada_lote_roto_se_rechaza_con_su_motivo(orquesta):
    casos = {
        "ROTO-falta-campo": "falta el campo «Pruebas pesadas»",
        "ROTO-ciclo": "dependencias en ciclo",
        "ROTO-riesgo-invalido": "«Riesgo» debe ser bajo, medio o alto",
    }
    for carpeta, motivo in casos.items():
        e = _errores(validar_lote(orquesta / "lotes" / carpeta))
        assert motivo in e, carpeta


def test_carpeta_inexistente(tmp_path):
    assert "no es una carpeta" in _errores(validar_lote(tmp_path / "nada"))


def test_falta_seccion(orquesta):
    t = orquesta / "lotes" / "L-004" / "T1.md"
    _cambiar(t, "## Pasos", "## Otra cosa")
    assert "falta la sección «## Pasos»" in _errores(validar_lote(t.parent))


def test_criterios_sin_ningun_punto(orquesta):
    t = orquesta / "lotes" / "L-004" / "T1.md"
    texto = t.read_text(encoding="utf-8")
    inicio = texto.index("## Criterios de aceptación")
    fin = texto.index("## Fuera de alcance")
    t.write_text(texto[:inicio] + "## Criterios de aceptación\nque funcione bien\n\n" + texto[fin:], encoding="utf-8")
    assert "al menos un punto" in _errores(validar_lote(t.parent))


def test_dependencia_inexistente_y_propia(orquesta):
    c = orquesta / "lotes" / "L-004"
    _cambiar(c / "T2.md", "Depende de: T1", "Depende de: T9")
    _cambiar(c / "T3.md", "Depende de: T1, T2", "Depende de: T3")
    e = _errores(validar_lote(c))
    assert "T9, que no está en el lote" in e and "depender de sí misma" in e


def test_titulo_distinto_del_archivo(orquesta):
    c = orquesta / "lotes" / "L-004"
    _cambiar(c / "T2.md", "# T2 Gastos", "# T7 Gastos")
    assert "el título dice T7 pero el archivo es T2" in _errores(validar_lote(c))


def test_campos_sin_acentos_ni_mayusculas_se_aceptan(orquesta):
    c = orquesta / "lotes" / "L-004"
    _cambiar(c / "T1.md", "Pruebas nuevas mínimas: 6", "pruebas nuevas minimas: 6")
    _cambiar(c / "T1.md", "Pruebas pesadas: no", "Pruebas pesadas: NO")
    assert validar_lote(c).errores == []


def test_lote_con_bom_de_powershell(orquesta):
    t = orquesta / "lotes" / "L-004" / "T1.md"
    t.write_bytes(b"\xef\xbb\xbf" + t.read_bytes())
    assert validar_lote(t.parent).errores == []


def test_numero_de_pruebas_invalido(orquesta):
    c = orquesta / "lotes" / "L-004"
    _cambiar(c / "T1.md", "Pruebas nuevas mínimas: 6", "Pruebas nuevas mínimas: seis")
    assert "número entero" in _errores(validar_lote(c))


def test_menos_de_tres_tareas_avisa_sin_detener(orquesta):
    c = orquesta / "lotes" / "L-004"
    (c / "T3.md").unlink()
    _cambiar(c / "T2.md", "Depende de: T1", "Depende de: ninguna")
    res = validar_lote(c)
    assert res.errores == [] and any("menos de 3 tareas" in a for a in res.avisos)


def test_lote_sin_tareas_o_sin_lote_md(orquesta):
    c = orquesta / "lotes" / "vacio"
    c.mkdir()
    e = _errores(validar_lote(c))
    assert "lote.md: no existe" in e and "no hay tareas" in e


def test_archivos_inexistentes_avisan_solo_con_proyecto(orquesta, tmp_path):
    c = orquesta / "lotes" / "L-004"
    proyecto = tmp_path / "proy"
    (proyecto / "gastos").mkdir(parents=True)
    (proyecto / "gastos" / "cli.py").write_text("")
    assert validar_lote(c).avisos == []
    res = validar_lote(c, proyecto)
    assert res.errores == []
    assert any("tests/test_reglas.py" in a for a in res.avisos)  # carpeta tests/ no existe
    assert not any("gastos/cli.py" in a for a in res.avisos)
    assert not any("gastos/reglas.py" in a for a in res.avisos)  # carpeta gastos/ existe: archivo nuevo
