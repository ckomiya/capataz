from capataz.ficha import validar_ficha, validar_reglas


def _cambiar(ruta, viejo, nuevo):
    t = ruta.read_text(encoding="utf-8")
    assert viejo in t
    ruta.write_text(t.replace(viejo, nuevo), encoding="utf-8")


def _errores(res):
    return "\n".join(res.errores)


def test_ficha_buena(orquesta):
    res = validar_ficha(orquesta / "ficha.toml")
    assert res.errores == [] and res.avisos == []


def test_ficha_inexistente(tmp_path):
    assert "no existe" in _errores(validar_ficha(tmp_path / "nada.toml"))


def test_ficha_toml_invalido(tmp_path):
    f = tmp_path / "ficha.toml"
    f.write_text("[proyecto\n", encoding="utf-8")
    assert "TOML inválido" in _errores(validar_ficha(f))


def test_campo_desconocido_y_faltante(orquesta):
    f = orquesta / "ficha.toml"
    _cambiar(f, 'prioridad = "cuota"', 'prioridda = "cuota"')
    e = _errores(validar_ficha(f))
    assert "campo desconocido «prioridda»" in e and "falta el campo «prioridad»" in e


def test_valor_no_permitido_y_tipo(orquesta):
    f = orquesta / "ficha.toml"
    _cambiar(f, 'etapa = "mvp"', 'etapa = "beta"')
    _cambiar(f, "cuota_max_lote = 200000", 'cuota_max_lote = "mucho"')
    e = _errores(validar_ficha(f))
    assert "«etapa» debe ser uno de" in e and "«cuota_max_lote» debe ser número entero" in e


def test_api_fuera_de_localhost_se_rechaza(orquesta):
    f = orquesta / "ficha.toml"
    _cambiar(f, "http://127.0.0.1:4096", "http://0.0.0.0:4096")
    assert "solo se admite 127.0.0.1" in _errores(validar_ficha(f))


def test_api_remota_con_vpn_declarada(orquesta):
    f = orquesta / "ficha.toml"
    _cambiar(f, 'api = "http://127.0.0.1:4096"', 'api = "http://10.8.0.2:4096"\nvpn = true')
    assert validar_ficha(f).errores == []


def test_referencias_cruzadas(orquesta):
    f = orquesta / "ficha.toml"
    _cambiar(f, 'hogar_control = "pi"', 'hogar_control = "laptop"')
    _cambiar(f, 'maquina = "pi"', 'maquina = "nube"')
    e = _errores(validar_ficha(f))
    assert "hogar_control «laptop»" in e and "la máquina «nube»" in e


def test_agente_activo_sin_api(orquesta):
    f = orquesta / "ficha.toml"
    _cambiar(f, 'api = "http://127.0.0.1:4096"\n', "")
    assert "necesita «api»" in _errores(validar_ficha(f))


def test_token_pegado_se_rechaza_sin_mostrarlo(orquesta):
    f = orquesta / "ficha.toml"
    token = "123456789:" + "A" * 35
    _cambiar(f, 'canal = "telegram"', f'canal = "telegram"\ntoken_archivo2 = "{token}"')
    res = validar_ficha(f)
    e = _errores(res)
    assert "parece una clave o un token" in e
    assert token not in e and "A" * 10 not in e


def test_campo_llamado_token_no_se_admite_aunque_no_parezca_clave(orquesta):
    f = orquesta / "ficha.toml"
    _cambiar(f, 'canal = "telegram"', 'canal = "telegram"\ntoken = "hola"')
    e = _errores(validar_ficha(f))
    assert "los secretos no van en el archivo" in e and "hola" not in e


def test_url_con_clave_dentro(orquesta):
    f = orquesta / "ficha.toml"
    _cambiar(f, "http://127.0.0.1:4096", "http://opencode:secreto@127.0.0.1:4096")
    e = _errores(validar_ficha(f))
    assert "parece una clave o un token" in e and "secreto" not in e


def test_reglas_buenas(orquesta):
    res = validar_reglas(orquesta / "reglas.toml")
    assert res.errores == []


def test_reglas_faltan_secciones_y_valores(orquesta):
    f = orquesta / "reglas.toml"
    _cambiar(f, "worker_max_min = 30", "worker_max_min = 0")
    _cambiar(f, "[escalado]\nfallos_para_escalar = 2\n", "")
    e = _errores(validar_reglas(f))
    assert "«worker_max_min» debe ser al menos 1" in e and "falta [escalado]" in e


def test_reglas_frases_vacias(orquesta):
    f = orquesta / "reglas.toml"
    _cambiar(f, 'frases = ["Free limit reached", "You\'ve used today\'s free messages", "Free usage limit reached", "Free usage exceeded"]', "frases = []")
    assert "al menos una frase" in _errores(validar_reglas(f))


def test_patrones_de_comando_peligrosos(orquesta):
    f = orquesta / "reglas.toml"
    for malo in ["pytest; rm -rf x", "pytest && ls", "pytest | tee", "pytest > a", "pytest `id`", "pytest $(id)", "*", ""]:
        _cambiar(f, 'comandos_permitidos = ["python -m pytest*"]', f"comandos_permitidos = [{malo!r}]".replace("'", '"'))
        assert validar_reglas(f).errores, malo
        _cambiar(f, f"comandos_permitidos = [{malo!r}]".replace("'", '"'), 'comandos_permitidos = ["python -m pytest*"]')


def test_usuario_de_pruebas_se_valida(orquesta):
    f = orquesta / "reglas.toml"
    texto = f.read_text(encoding="utf-8")
    f.write_text(texto.rstrip("\n") + '\nusuario_pruebas = "worker"\n', encoding="utf-8") if "[worker]" in texto else \
        f.write_text(texto + '\n[worker]\nusuario_pruebas = "worker"\n', encoding="utf-8")
    assert validar_reglas(f).errores == []
    f.write_text(f.read_text(encoding="utf-8").replace('"worker"\n', '"Worker; rm -rf /"\n'), encoding="utf-8")
    assert any("usuario_pruebas" in e for e in validar_reglas(f).errores)
