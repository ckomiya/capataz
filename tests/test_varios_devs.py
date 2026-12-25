"""Varios devs: un lote por máquina, con turno para el revisor y para Telegram. Sin systemd ni red."""
import json
import re
import threading
from pathlib import Path
from types import SimpleNamespace

from capataz import repo, servicio
from capataz.lote import Agente, Config, Lote, Pizarra, ventanilla
from capataz.turnos import Turnos

from test_avisos import preguntar, tg, toque  # noqa: F401
from test_lanzar import lanzar, preparar, valor
from test_servicio import correr, quedo, trabajo


def args_de(ruta):
    return json.loads(ruta.read_text(encoding="utf-8"))["args"]


def etiqueta_de(enviado):
    return enviado["reply_markup"]["inline_keyboard"][0][0]["callback_data"].split(":")[2]


def test_el_toque_para_otro_lote_se_le_deja_en_sus_respuestas(tg, tmp_path):
    turnos = Turnos(tmp_path / "turnos")
    otra = tmp_path / "otra"
    otra.mkdir()
    ajena = turnos.registrar(otra)
    p = Pizarra(tmp_path / "pz")
    mia = turnos.registrar(p.carpeta)
    tg.novedades = [toque(1, f"1:parar:{ajena}"), toque(2, f"1:esperar:{mia}")]
    assert preguntar(p, tg.canal(), turnos=turnos) == ("esperar", "telegram")
    linea = json.loads((otra / "respuestas.jsonl").read_text(encoding="utf-8"))
    assert (linea["pregunta"], linea["respuesta"]) == (1, "parar")
    assert etiqueta_de(tg.enviados()[0]) == mia


def test_un_toque_sin_etiqueta_o_de_una_pizarra_desconocida_no_contesta(tg, tmp_path):
    turnos = Turnos(tmp_path / "turnos")
    p = Pizarra(tmp_path / "pz")
    tg.novedades = [toque(1, "1:parar"), toque(2, "1:parar:00000000"), toque(3, "1:parar:../../x")]
    assert preguntar(p, tg.canal(), turnos=turnos) == ("esperar", "sin_respuesta")
    assert not list(tmp_path.rglob("respuestas.jsonl"))


def test_el_turno_hace_esperar_al_segundo(tmp_path):
    turnos = Turnos(tmp_path / "turnos")
    esperando, entro = threading.Event(), threading.Event()

    def segundo():
        with turnos.cerrojo("revisor", esperando.set):
            entro.set()

    with turnos.cerrojo("revisor"):
        hilo = threading.Thread(target=segundo)
        hilo.start()
        assert esperando.wait(5) and not entro.is_set()
    hilo.join(5)
    assert entro.is_set()


def test_cada_dev_tiene_su_pendiente_y_solo_sus_workers(tmp_path):
    casa, _, _, entorno = preparar(tmp_path, "ficha-prueba-laptop.toml")
    ficha = "ejemplos/pi/ficha-prueba-laptop.toml"
    (casa / "trabajo-pendiente.json").write_text(json.dumps({"args": ["otro", "--pizarra", "/x"]}), encoding="utf-8")
    r = lanzar(casa, str(casa / "pz"), "L-001", FICHA=ficha, DEV="laptop", **entorno)
    assert r.returncode == 0, r.stderr + r.stdout  # el lote de la Pi no estorba al de la laptop
    args = args_de(casa / "trabajo-pendiente-laptop.json")
    assert valor(args, "--dev") == "laptop" and valor(args, "--turnos") == str(casa / ".config/capataz/turnos")
    r = lanzar(casa, str(casa / "pz2"), "L-001", FICHA=ficha, DEV="laptop", **entorno)
    assert r.returncode != 0 and "ya hay un lote pendiente" in r.stdout


def test_dos_devs_no_comparten_pizarra_ni_lote(tmp_path):
    casa, _, _, entorno = preparar(tmp_path, "ficha-monitor.toml")
    ficha = "ejemplos/pi/ficha-monitor.toml"
    assert lanzar(casa, str(casa / "pz"), "L-001", FICHA=ficha, **entorno).returncode == 0
    copia = casa / "trabajo-pendiente-laptop.json"
    (casa / "trabajo-pendiente.json").rename(copia)  # como si lo llevara otro dev
    r = lanzar(casa, str(casa / "pz"), "L-001", FICHA=ficha, **entorno)
    assert r.returncode != 0 and "pizarra ya la usa" in r.stderr
    r = lanzar(casa, str(casa / "pz2"), "L-001", FICHA=ficha, **entorno)
    assert r.returncode != 0 and "ya está pendiente" in r.stderr
    assert not (casa / "trabajo-pendiente.json").exists()


def test_un_nombre_de_dev_raro_no_se_acepta(tmp_path):
    r = lanzar(tmp_path, str(tmp_path / "pz"), DEV="../x")
    assert r.returncode != 0 and "DEV no válido" in r.stdout


def test_el_lote_de_un_dev_apagado_lo_espera_y_avisa_una_vez(tmp_path):
    ruta, _ = trabajo(tmp_path)
    muchos = [4] * (len(servicio.ESPERAS_ARRANQUE) + 3) + [0]
    codigo, esperas, avisos, _ = correr(ruta, muchos, paciente=True)
    assert codigo == 0 and len(avisos) == 1 and "no responde" in avisos[0]
    assert esperas[-3:] == [servicio.ESPERA_DEV_S] * 3 and quedo(ruta) == ["pendiente.json.hecho"]


def test_solo_se_suben_las_ramas_de_pizarra_conocidas():
    for rama in ("capataz/pizarra", "capataz/pizarra-laptop", "lote-L-001"):
        assert repo.RAMAS_SUBIBLES.match(rama), rama
    for rama in ("main", "capataz/pizarra-../x", "capataz/otra"):
        assert not repo.RAMAS_SUBIBLES.match(rama), rama


def test_el_servicio_de_los_otros_devs_vigila_su_propio_pendiente():
    carpeta = Path(__file__).parents[1] / "scripts" / "pi" / "systemd"
    servicio_dev = (carpeta / "capataz-lote-dev@.service").read_text(encoding="utf-8")
    camino = (carpeta / "capataz-lote-dev@.path").read_text(encoding="utf-8")
    pendiente = "/home/capataz/trabajo-pendiente-%i.json"
    assert pendiente in servicio_dev and pendiente in camino and "--paciente" in servicio_dev
    assert not re.search(r"^Requires=.*opencode-worker", servicio_dev, re.M)


def test_se_sabe_que_agente_esta_usando_otro_lote(tmp_path):
    turnos = Turnos(tmp_path / "turnos")
    mia, otra = tmp_path / "mia", tmp_path / "otra"
    with turnos.cerrojo("revisor"), turnos.usando("revisor", "argos", otra):
        assert turnos.en_uso_por_otro("revisor", mia) == "argos"
        assert turnos.en_uso_por_otro("revisor", otra) is None
    assert turnos.en_uso_por_otro("revisor", mia) is None


def lote_con_revisores(tmp_path, *modelos, **extra):
    """Un lote sin tareas, con un revisor por modelo (todos en el mismo servidor) y turnos de verdad."""
    revisores = [Agente(f"r{i}", object(), modelo=m, servidor="http://127.0.0.1:4097") for i, m in enumerate(modelos)]
    cfg = Config(repo=tmp_path, trabajo=tmp_path / "w", worker=object(), revisor=object(), modelo_worker="opencode/w",
                 modelos_revisor=[], revisores=revisores, turnos=Turnos(tmp_path / "turnos"), **extra)
    return Lote(cfg, "L-001", "", [], Pizarra(tmp_path / f"pz-{len(list(tmp_path.glob('pz-*')))}"))


def test_cada_lote_toma_el_primer_revisor_libre(tmp_path):
    uno, dos = lote_con_revisores(tmp_path, "x/a", "x/b"), lote_con_revisores(tmp_path, "x/a", "x/b")
    tarea = SimpleNamespace(id="T1")
    with uno._turno_revisor(tarea) as primero:
        with dos._turno_revisor(tarea) as segundo:
            assert (primero.nombre, segundo.nombre) == ("r0", "r1")
    with dos._turno_revisor(tarea) as libre:
        assert libre.nombre == "r0"


def test_con_todos_ocupados_espera_al_que_se_libere(tmp_path):
    turnos, soltar = Turnos(tmp_path / "turnos"), []
    lote = lote_con_revisores(tmp_path, "x/a", dormir=lambda s: soltar.pop().__exit__(None, None, None))
    ocupado = turnos.cerrojo(ventanilla(lote.agentes["revisor"][0]))
    ocupado.__enter__()
    soltar.append(ocupado)
    with lote._turno_revisor(SimpleNamespace(id="T1")) as ag:
        assert ag.nombre == "r0" and not soltar
    assert "turno_revisor_espera" in lote.p.ruta_registro.read_text(encoding="utf-8")


def test_no_revisa_el_mismo_modelo_que_programo_si_hay_otro(tmp_path):
    lote = lote_con_revisores(tmp_path, "opencode/deepseek-free", "x/otro")
    lote._programo = "deepseek/deepseek"
    assert lote._agente("revisor").nombre == "r1"
    lote.p.estado = {"elegido": {"revisor": "r0"}}   # lo que Chris elige manda
    assert lote._agente("revisor").nombre == "r0"
    solo = lote_con_revisores(tmp_path, "x/a")
    solo._programo = "x/a"
    assert solo._agente("revisor").nombre == "r0"
