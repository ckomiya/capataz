"""Ejecutar desde la web: estados de los lotes, reglas entre lotes y la solicitud. Todo con repositorios inventados."""
import json
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.parse import urlencode

import pytest

from capataz.opencode_api import ErrorApi, cliente_desde_ficha
from capataz import ajustes, lanzador, paquete, web_config
from capataz.ficha import validar_ficha

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="hace falta git")
PI = Path(__file__).resolve().parent.parent / "ejemplos" / "pi"


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=p", "-c", "user.email=p@ejemplo.invalid", *args],
                   check=True, capture_output=True)


def escribir(repo, ident, archivos, depende="ninguno"):
    carpeta = repo / "lotes" / ident
    carpeta.mkdir(parents=True)
    (carpeta / "lote.md").write_text(f"# Lote {ident}\nVariante: serie-1\nDepende de lote: {depende}\n", encoding="utf-8")
    (carpeta / "T1.md").write_text(f"# T1 Tarea de {ident}\nArchivos: {archivos}\n", encoding="utf-8")


def commit(repo, mensaje):
    git(repo, "add", "-A")
    git(repo, "commit", "--allow-empty", "-m", mensaje)


def publicar(repo):
    git(repo, "update-ref", "refs/remotes/origin/main", "main")


@pytest.fixture
def mundo(tmp_path):
    """Una cuenta capataz inventada: ficha, copia del proyecto con tres lotes y carpeta de pizarras."""
    clon = tmp_path / "copia-inventada"
    clon.mkdir()
    git(clon, "init", "-q", "-b", "main")
    escribir(clon, "L-001", "app/cli.py, tests/test_a.py")
    escribir(clon, "L-002", "app/cli.py, tests/test_b.py")
    escribir(clon, "L-003", "app/otro.py", depende="L-001")
    commit(clon, "lotes")
    publicar(clon)
    fichas = tmp_path / "fichas"
    fichas.mkdir()
    texto = (PI / "ficha.toml").read_text(encoding="utf-8").replace('clon = "~/gastos-lote"', f'clon = "{clon}"')
    (fichas / "ficha.toml").write_text(texto, encoding="utf-8")
    casa = tmp_path / "casa"
    casa.mkdir()
    return fichas, casa, clon


def mirar(mundo):
    fichas, casa, _ = mundo
    proyecto = lanzador.proyecto_de(lanzador._fichas(fichas)["ficha.toml"], casa, traer_antes=False)
    return {x["id"]: x for x in proyecto["lotes"]}, proyecto


def pendiente(casa, clon, ident, sufijo="", dev=""):
    args = [f"{casa}/paquetes/{clon.name}/{ident}/lotes/{ident}", "--repo", str(clon), "--pizarra", f"{casa}/p"]
    nombre = f"trabajo-pendiente{'-' + dev if dev else ''}.json{sufijo}"
    (casa / nombre).write_text(json.dumps({"args": args}), encoding="utf-8")


def rama_del_lote(clon, ident, con_trabajo=True):
    git(clon, "checkout", "-q", "-b", f"lote-{ident}", "main")
    if con_trabajo:
        (clon / f"{ident}.txt").write_text("hecho", encoding="utf-8")
        commit(clon, f"trabajo de {ident}")
    git(clon, "checkout", "-q", "main")


def fusionar(clon, ident):
    git(clon, "merge", "--no-ff", "-m", f"Merge pull request #1 from alguien/lote-{ident}", f"lote-{ident}")
    publicar(clon)


def test_sin_nada_corriendo_los_dos_primeros_pueden_y_el_dependiente_espera(mundo):
    lotes, proyecto = mirar(mundo)
    assert [lotes[i]["estado"] for i in lotes] == ["pendiente"] * 3
    assert lotes["L-001"]["bloqueo"] == lotes["L-002"]["bloqueo"] == ""
    assert "L-001" in lotes["L-003"]["bloqueo"] and "depende" in lotes["L-003"]["bloqueo"]
    assert proyecto["maquinas"][0] == "pi"


def test_comparten_archivos_espera_hasta_que_se_fusione(mundo):
    _, casa, clon = mundo
    pendiente(casa, clon, "L-001")
    lotes, proyecto = mirar(mundo)
    assert lotes["L-001"]["estado"] == "corriendo" and proyecto["ocupadas"] == {"pi": "L-001"}
    assert "app/cli.py" in lotes["L-002"]["bloqueo"]
    (casa / "trabajo-pendiente.json").unlink()
    rama_del_lote(clon, "L-001")
    lotes, _ = mirar(mundo)
    assert lotes["L-001"]["estado"] == "sin fusionar" and "app/cli.py" in lotes["L-002"]["bloqueo"]
    fusionar(clon, "L-001")
    lotes, _ = mirar(mundo)
    assert lotes["L-001"]["estado"] == "fusionado"
    assert lotes["L-002"]["bloqueo"] == lotes["L-003"]["bloqueo"] == ""


def test_pausa_detenido_y_rama_sin_cambios(mundo):
    _, casa, clon = mundo
    pendiente(casa, clon, "L-001")
    (casa / "trabajo-pendiente.json.durmiendo").touch()
    assert mirar(mundo)[0]["L-001"]["estado"] == "en pausa"
    (casa / "trabajo-pendiente.json.durmiendo").unlink()
    (casa / "trabajo-pendiente.json").rename(casa / "trabajo-pendiente.json.parado")
    assert mirar(mundo)[0]["L-001"]["estado"] == "detenido"
    (casa / "trabajo-pendiente.json.parado").unlink()
    rama_del_lote(clon, "L-002", con_trabajo=False)
    commit(clon, "otra cosa en main")
    publicar(clon)
    assert mirar(mundo)[0]["L-002"]["estado"] == "sin cambios"


class Falso:
    def __init__(self, codigo=0):
        self.llamadas, self.codigo = [], codigo

    def __call__(self, orden, **opciones):
        self.llamadas.append((orden, opciones))
        return subprocess.CompletedProcess(orden, self.codigo, b"", b"motivo inventado")


def cumplir(mundo, correr, accion="ejecutar", lote="L-001", worker="MORBIUS", ficha="ficha.toml", hace=0):
    fichas, casa, _ = mundo
    lanzador.pedir(casa, accion, ficha, lote, worker)
    ruta = lanzador.solicitudes(casa)[-1]
    if hace:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        ruta.write_text(json.dumps({**datos, "hora": datos["hora"] - hace}), encoding="utf-8")
    mensaje = lanzador.atender_una(ruta, fichas, casa, casa / "pizarras", correr)
    assert not ruta.exists()
    return mensaje


@pytest.fixture
def sin_red(monkeypatch):
    monkeypatch.setattr(lanzador, "traer", lambda clon, proyecto: True)
    monkeypatch.setattr(lanzador, "modelos_del_servidor", lambda ficha, agente: None)


def test_ejecutar_llama_a_lanzar_con_lo_elegido(mundo, sin_red):
    correr = Falso()
    assert "L-001 lanzado" in cumplir(mundo, correr)
    orden, opciones = correr.llamadas[0]
    assert orden[1].endswith("lanzar.sh") and orden[2].endswith("copia-inventada-L-001") and orden[3] == "L-001"
    assert opciones["env"]["SUBIR"] == "1" and opciones["env"]["WORKER"] == "MORBIUS"
    assert opciones["env"]["FICHA"].endswith("ficha.toml")


@pytest.mark.parametrize("cambios", [{"lote": "L-003"}, {"lote": "L-999"}, {"lote": "L-1; rm -rf x"},
                                     {"worker": "OTRO"}, {"ficha": "../x.toml"}, {"accion": "borrar"}, {"hace": 3600}])
def test_lo_que_no_se_debe_lanzar_no_se_lanza(mundo, sin_red, cambios):
    correr = Falso()
    cumplir(mundo, correr, **cambios)
    assert correr.llamadas == []


def test_maquina_ocupada_y_fallo_de_lanzar(mundo, sin_red):
    _, casa, clon = mundo
    assert "motivo inventado" in cumplir(mundo, Falso(1))
    pendiente(casa, clon, "L-003", dev="pi")
    (casa / "trabajo-pendiente-pi.json").rename(casa / "trabajo-pendiente.json")
    correr = Falso()
    assert "ya tiene el lote L-003" in cumplir(mundo, correr, lote="L-001") and correr.llamadas == []


def test_descartar_libera_los_archivos(mundo, sin_red):
    _, _, clon = mundo
    rama_del_lote(clon, "L-001")
    correr = Falso()
    assert "app/cli.py" in cumplir(mundo, correr, lote="L-002")
    assert "ya no retiene" in cumplir(mundo, correr, accion="descartar", lote="L-001")
    lotes, _ = mirar(mundo)
    assert lotes["L-001"]["estado"] == "descartado" and lotes["L-002"]["bloqueo"] == ""
    assert lotes["L-003"]["bloqueo"]  # lo que depende de él sigue esperando
    assert correr.llamadas == []


def test_la_web_muestra_confirma_y_solo_deja_la_solicitud(mundo, sin_red):
    fichas, casa, clon = mundo
    (clon / "lotes" / "L-001" / "T1.md").write_text("# T1 <b>título</b>\nArchivos: app/cli.py\n", encoding="utf-8")
    commit(clon, "título con signos")
    publicar(clon)
    lanzador.refrescar(fichas, casa)
    web_config.guardar_clave("clave-inventada", casa / "web_clave")
    servidor = web_config.Servidor(("127.0.0.1", 0), fichas, casa / "web_clave", None, casa=casa)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{servidor.server_address[1]}"
    navegador = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))

    def abrir(ruta, datos=None):
        return navegador.open(base + ruta, urlencode(datos).encode() if datos else None, timeout=10).read().decode()

    try:
        abrir("/entrar", {"clave": "clave-inventada"})
        pagina = abrir("/lotes?ficha=ficha.toml")
        assert "L-001" in pagina and "Ejecutar" in pagina and "&lt;b&gt;título" in pagina and "<b>título" not in pagina
        confirmar = abrir("/confirmar?ficha=ficha.toml&lote=L-001&worker=MORBIUS&accion=ejecutar")
        assert "Confirmar" in confirmar and "Worker <b>MORBIUS</b>" in confirmar
        assert lanzador.solicitudes(casa) == []
        token = confirmar.split("name=token value='")[1].split("'")[0]
        with pytest.raises(urllib.error.HTTPError):
            abrir("/lanzar", {"token": "otro", "ficha": "ficha.toml", "lote": "L-001", "accion": "ejecutar"})
        assert lanzador.solicitudes(casa) == []
        enviada = abrir("/lanzar", {"token": token, "ficha": "ficha.toml", "lote": "L-001", "accion": "ejecutar",
                                    "worker": "MORBIUS"})
        assert "esperando" in enviada and len(lanzador.solicitudes(casa)) == 1
    finally:
        servidor.shutdown()
        servidor.server_close()


def test_depende_de_lote_se_valida(tmp_path):
    escribir(tmp_path, "L-002", "a.py", depende="L-001, L-002")
    errores = " ".join(paquete.validar_lote(tmp_path / "lotes" / "L-002", tmp_path).errores)
    assert "L-001, que no existe" in errores and "sí mismo" in errores


def test_la_laptop_sale_de_otra_ficha_del_mismo_repositorio(mundo, sin_red):
    fichas, _, clon = mundo
    texto = (PI / "ficha-prueba-laptop.toml").read_text(encoding="utf-8").replace('clon = "~/gastos-lote"', f'clon = "{clon}"')
    (fichas / "ficha-prueba-laptop.toml").write_text(texto, encoding="utf-8")
    assert list(lanzador.fichas_por_maquina(lanzador._fichas(fichas), "ficha.toml")) == ["pi", "laptop"]
    correr = Falso()
    assert [(w["nombre"], w["maquina"]) for w in lanzador._workers(fichas, "ficha.toml")] == \
        [("MORBIUS", "pi"), ("CÓNDOR", "laptop")]
    assert "lanzado con CÓNDOR" in cumplir(mundo, correr, worker="CÓNDOR")
    assert correr.llamadas[0][1]["env"]["WORKER"] == "CÓNDOR"


def test_la_web_espera_hasta_que_el_catalogo_refleja_la_solicitud(mundo, sin_red, monkeypatch):
    fichas, casa, clon = mundo
    rama_del_lote(clon, "L-001")
    lanzador.refrescar(fichas, casa)
    original, visto = lanzador.refrescar, []

    def refrescar(*args):
        visto.append(lanzador.en_curso(casa))
        original(*args)
        visto.append(lanzador.en_curso(casa))

    monkeypatch.setattr(lanzador, "refrescar", refrescar)
    cumplir(mundo, Falso(), accion="descartar")
    assert visto == [True, True] and not lanzador.en_curso(casa)
    catalogo = json.loads((lanzador.carpeta(casa) / "catalogo.json").read_text(encoding="utf-8"))
    lote = catalogo["proyectos"]["ficha.toml"]["lotes"][0]
    assert lote["estado"] == "descartado" and "ya no retiene" in catalogo["mensaje"]


def test_marca_el_modelo_que_el_servidor_ya_no_ofrece(mundo, monkeypatch):
    fichas, casa, _ = mundo
    monkeypatch.setattr(lanzador, "traer", lambda clon, proyecto: True)
    ofrecidos = {"opencode/deepseek-v4.1-flash-free", "openrouter/particle-ai/particle-1:free", "llamacpp/qwen3-4b"}
    monkeypatch.setattr(lanzador, "modelos_del_servidor", lambda ficha, agente: ofrecidos)
    lanzador.refrescar(fichas, casa)
    catalogo = json.loads((lanzador.carpeta(casa) / "catalogo.json").read_text(encoding="utf-8"))
    assert catalogo["proyectos"]["ficha.toml"]["sin_modelo"] == ["pi-opencode-worker", "pi-opencode-revisor"]
    todas = web_config.fichas(fichas)
    html = web_config.pagina(todas, {"alias": {}, "fichas": {}}, "ficha.toml", "t", catalogo=catalogo).decode()
    assert html.count(">No disponible<") == 2 and "mimo-v2.6-flash (pi-opencode-worker)" in html
    monkeypatch.setattr(lanzador, "modelos_del_servidor", lambda ficha, agente: None)   # servidor apagado
    lanzador.refrescar(fichas, casa)
    catalogo = json.loads((lanzador.carpeta(casa) / "catalogo.json").read_text(encoding="utf-8"))
    assert catalogo["proyectos"]["ficha.toml"]["sin_modelo"] == []


def _catalogo_con(mundo, monkeypatch, ofrecidos):
    fichas, casa, _ = mundo
    monkeypatch.setattr(lanzador, "traer", lambda clon, proyecto: True)
    monkeypatch.setattr(lanzador, "modelos_del_servidor", lambda ficha, agente: ofrecidos)
    (casa / ".config" / "capataz").mkdir(parents=True, exist_ok=True)
    (casa / ".config" / "capataz" / "de_pago.json").write_text('["deepseek"]', encoding="utf-8")
    lanzador.refrescar(fichas, casa)
    return json.loads((lanzador.carpeta(casa) / "catalogo.json").read_text(encoding="utf-8"))


def test_elegir_un_modelo_de_pago_a_pedido(mundo, monkeypatch):
    fichas, _, _ = mundo
    catalogo = _catalogo_con(mundo, monkeypatch, {"deepseek/deepseek-otro", "opencode/nuevo-free", "opencode/caro",
                                                  "openai/gpt-x", "opencode/deepseek-v4.1-flash-free"})
    todas, nada = web_config.fichas(fichas), {"alias": {}, "fichas": {}}
    agente = next(a for a in todas["ficha.toml"]["agente"] if a["nombre"] == "pi-pago-worker")
    assert web_config.opciones_de_modelo(todas["ficha.toml"], agente, catalogo, "ficha.toml") == {
        "deepseek/deepseek-otro": "de pago, sin probar", "opencode/deepseek-v4.1-flash-free": "",
        "opencode/nuevo-free": "sin probar"}
    formulario = {"ficha": "ficha.toml", "uso:pi-pago-worker": "a_pedido",
                  "modelo:pi-pago-worker": "deepseek/deepseek-otro"}
    with pytest.raises(ValueError, match="confirmación"):
        web_config.cambiar(nada, todas, formulario, catalogo)
    with pytest.raises(ValueError, match="no se puede elegir"):
        web_config.cambiar(nada, todas, {**formulario, "modelo:pi-pago-worker": "openai/gpt-x", "confirmo": "1"}, catalogo)
    nuevos = web_config.cambiar(nada, todas, {**formulario, "confirmo": "1"}, catalogo)
    assert web_config.comprobar(fichas, nuevos) == ""
    lista = ajustes.aplicar(todas["ficha.toml"], "ficha.toml", nuevos)
    elegido = next(a for a in lista["agente"] if a["nombre"] == "pi-pago-worker")
    assert (elegido["estado"], elegido["a_pedido"], elegido["modelo"]) == ("activo", True, "deepseek/deepseek-otro")
    assert next(m for m in lista["modelo"] if m["id"] == "deepseek/deepseek-otro")["gratuito"] is False
    ajustes.guardar(nuevos)
    for nombre in ("ficha.toml",):
        assert validar_ficha(fichas / nombre).errores == []
    html = web_config.pagina(todas, nuevos, "ficha.toml", "t", catalogo=catalogo).decode()
    assert "DeepSeek · de pago (sin probar)" in html and "nuevo · OpenCode · gratis (sin probar)" in html and "name=confirmo" in html


NADA = {"alias": {}, "fichas": {}}
BASE = "pi-opencode-worker-deepseek"
WORKER, REVISOR = "pi|worker|opencode", "pi|revisor|opencode"


def _web(mundo, monkeypatch):
    catalogo = _catalogo_con(mundo, monkeypatch, {"opencode/nuevo-free", "opencode/deepseek-v4.1-flash-free"})
    return mundo[0], web_config.fichas(mundo[0]), catalogo


def _anadir(rol, ident, modelo="opencode/nuevo-free", **mas):
    return {"ficha": "ficha.toml", "agregar": rol, f"nuevo_agente:{rol}": f"{ident}#{modelo}",
            f"nuevo_uso:{rol}": "activo", **mas}


def _agentes(todas, nuevos):
    return {a["nombre"]: a for a in ajustes.aplicar(todas["ficha.toml"], "ficha.toml", nuevos)["agente"]}


def test_anadir_y_quitar_un_agente(mundo, monkeypatch):
    fichas, todas, catalogo = _web(mundo, monkeypatch)
    for rol, ident in (("worker", WORKER), ("revisor", REVISOR)):
        html = web_config.pagina(todas, NADA, "ficha.toml", "t", catalogo=catalogo).decode()
        assert f"name='nuevo_agente:{rol}'" in html
        with pytest.raises(ValueError, match="confirmación"):
            web_config.cambiar(NADA, todas, _anadir(rol, ident), catalogo)
        nuevos = web_config.cambiar(NADA, todas, _anadir(rol, ident, confirmo="1"), catalogo)
        assert web_config.comprobar(fichas, nuevos) == ""
        nombre = f"pi-{rol}-extra1"
        nuevo = _agentes(todas, nuevos)[nombre]
        assert (nuevo["modelo"], nuevo["roles"], nuevo["estado"]) == ("opencode/nuevo-free", [rol], "activo")
        ajustes.guardar(nuevos)
        assert validar_ficha(fichas / "ficha.toml").errores == []
        # Guardar sin más no lo borra; quitarlo sí, y la ficha vuelve a quedar como estaba.
        igual = web_config.cambiar(nuevos, todas, {"ficha": "ficha.toml"}, catalogo)
        assert igual["fichas"]["ficha.toml"]["nuevos"][0]["nombre"] == nombre
        assert web_config.cambiar(nuevos, todas, {"ficha": "ficha.toml", "quitar": nombre}, catalogo) == NADA
        ajustes.guardar(NADA)


def test_quitar_cualquiera_y_volver_a_ponerlo(mundo, monkeypatch):
    fichas, todas, catalogo = _web(mundo, monkeypatch)
    html = web_config.pagina(todas, NADA, "ficha.toml", "t", catalogo=catalogo).decode()
    assert f"value='{BASE}' aria-label='Quitar" in html
    sin = web_config.cambiar(NADA, todas, {"ficha": "ficha.toml", "quitar": BASE}, catalogo)
    assert BASE not in _agentes(todas, sin) and web_config.comprobar(fichas, sin) == ""
    # Volver a ponerlo recupera el agente de la ficha, también sin datos del servidor.
    otra_vez = web_config.cambiar(sin, todas, _anadir("worker", WORKER, "opencode/deepseek-v4.1-flash-free"), {})
    assert BASE in _agentes(todas, otra_vez) and "nuevos" not in otra_vez["fichas"]["ficha.toml"]
    # Nunca queda un proyecto sin principal.
    for nombre, a in _agentes(todas, NADA).items():
        if "revisor" in a["roles"]:
            sin = web_config.cambiar(sin, todas, {"ficha": "ficha.toml", "quitar": nombre}, catalogo) \
                if nombre in _agentes(todas, sin) else sin
    assert "sin principal el revisor" in web_config.comprobar(fichas, sin)


def test_crear_y_quitar_agentes_en_el_maestro(mundo, monkeypatch):
    fichas, todas, catalogo = _web(mundo, monkeypatch)
    crear = {"crear": "1", "nuevo_nombre": " EUCLIDES ", "nuevo_programa": WORKER}
    nuevos = web_config.cambiar_nombres(NADA, todas, crear)
    assert nuevos["maestro"] == [{"id": "m1", "nombre": "EUCLIDES", "combinacion": WORKER}]
    html = web_config.pagina_nombres(todas, nuevos, "t").decode()
    assert "value='m1'>Quitar agente" in html and f"value='{WORKER}'>Quitar agente" not in html
    with pytest.raises(ValueError, match="lo usa"):
        web_config.cambiar_nombres(nuevos, todas, {"quitar": WORKER})
    # Se añade a un proyecto con su nombre; mientras se usa no se puede quitar del maestro.
    puesto = web_config.cambiar(nuevos, todas, _anadir("worker", "m1", confirmo="1"), catalogo)
    assert _agentes(todas, puesto)["pi-worker-extra1"]["alias"] == "EUCLIDES"
    assert web_config.comprobar(fichas, puesto) == ""
    with pytest.raises(ValueError, match="lo usa gastos-exp"):
        web_config.cambiar_nombres(puesto, todas, {"quitar": "m1"})
    libre = web_config.cambiar(puesto, todas, {"ficha": "ficha.toml", "quitar": "pi-worker-extra1"}, catalogo)
    assert "maestro" not in web_config.cambiar_nombres(libre, todas, {"quitar": "m1"})
    with pytest.raises(ValueError, match="nombre no válido"):
        web_config.cambiar_nombres(NADA, todas, {**crear, "nuevo_nombre": "<b>x"})


def test_si_no_se_guarda_no_se_pierde_lo_elegido(mundo, monkeypatch):
    _, todas, catalogo = _web(mundo, monkeypatch)
    enviado = {**_anadir("worker", WORKER), f"uso:{BASE}": "apagado", f"modelo:{BASE}": "opencode/nuevo-free",
               "nuevo_uso:worker": "a_pedido"}
    html = web_config.pagina(todas, NADA, "ficha.toml", "t", "No se guardó: x", catalogo=catalogo,
                             enviado=enviado).decode()
    assert "<option value=apagado selected>" in html and "<option value=a_pedido selected>" in html
    assert f"<option value='{WORKER}#opencode/nuevo-free' selected>" in html
    assert "<details class=entrada open>" in html and html.count("No se guardó: x") == 2


def test_etiqueta_de_origen_y_costo():
    ficha = {"modelo": [{"id": "openrouter/x/raro", "gratuito": True}]}
    assert web_config._etiqueta(ficha, "llamacpp/qwen3-4b") == "qwen3-4b · en la máquina · local"
    assert web_config._etiqueta(ficha, "openrouter/x/raro", "no disponible") == "raro · OpenRouter · gratis (no disponible)"
    assert web_config._etiqueta({}, "kilo/a:free") == "a · Kilo · gratis"
    assert web_config._etiqueta({}, "sonnet", programa="claude") == "sonnet · Claude · tu suscripción"


def test_sin_respuesta_de_la_maquina_se_dice():
    todas = web_config.fichas(PI)
    html = web_config.pagina(todas, {"alias": {}, "fichas": {}}, "ficha-prueba-laptop.toml", "t", catalogo={}).decode()
    assert "Sin datos de modelos: Laptop valtian no responde. Enciende el puente" in html
    assert "Ahora no hay otro modelo disponible" not in html



def test_se_preguntan_los_modelos_aunque_el_agente_este_apagado(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))   # sin claves: basta ver que llega hasta leer la clave
    with pytest.raises(ErrorApi, match="no hay un agente"):
        cliente_desde_ficha(PI / "ficha.toml", "laptop-opencode-worker")
    with pytest.raises(ErrorApi, match="clave"):
        cliente_desde_ficha(PI / "ficha.toml", "laptop-opencode-worker", cualquiera=True)
