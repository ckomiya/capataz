"""Servicio (paso 6f): qué hace con el lote pendiente según cómo termine. Sin systemd ni red."""
import json
import signal
import time
from pathlib import Path

import pytest

from capataz import servicio
from capataz.cli import main

from test_lote import paquete  # noqa: F401


def trabajo(tmp_path, args=None):
    pizarra = tmp_path / "pizarra"
    pizarra.mkdir(exist_ok=True)
    ruta = tmp_path / "pendiente.json"
    ruta.write_text(json.dumps({"args": args if args is not None else ["lote-x", "--pizarra", str(pizarra)]}),
                    encoding="utf-8")
    return ruta, pizarra


def correr(ruta, codigos, **extra):
    """Corre el servicio con un `lote` falso que devuelve esos códigos; apunta esperas y avisos."""
    esperas, avisos, llamadas = [], [], []

    def lanzar(args):
        llamadas.append(args)
        c = codigos.pop(0)
        if isinstance(c, BaseException):
            raise c
        return c

    codigo = servicio.correr(ruta, lanzar, lambda a, t: avisos.append(t), dormir=esperas.append, **extra)
    return codigo, esperas, avisos, len(llamadas)


def quedo(ruta):
    return sorted(p.name for p in ruta.parent.glob("pendiente.json*"))


@pytest.mark.parametrize("codigo", [0, 1])
def test_un_lote_terminado_se_marca_hecho_y_no_se_repite(tmp_path, codigo):
    ruta, _ = trabajo(tmp_path)
    assert correr(ruta, [codigo]) == (0, [], [], 1)
    assert quedo(ruta) == ["pendiente.json.hecho"]


def test_tras_una_pausa_por_cupo_reintenta_a_las_6_horas(tmp_path):
    ruta, _ = trabajo(tmp_path)
    assert correr(ruta, [3, 3, 0]) == (0, [21600, 21600], [], 3)
    assert quedo(ruta) == ["pendiente.json.hecho"]


def test_un_lote_parado_por_chris_no_se_reintenta(tmp_path):
    ruta, pizarra = trabajo(tmp_path)
    (pizarra / "estado.json").write_text('{"parado": true}', encoding="utf-8")
    assert correr(ruta, [3]) == (0, [], [], 1)
    assert quedo(ruta) == ["pendiente.json.parado"]


def test_si_un_servidor_aun_no_responde_reintenta_pronto(tmp_path):
    ruta, _ = trabajo(tmp_path)
    assert correr(ruta, [4, 4, 0]) == (0, [5, 10], [], 3)


def test_tras_demasiados_intentos_sin_servidor_lo_deja_y_avisa(tmp_path):
    ruta, _ = trabajo(tmp_path)
    n = len(servicio.ESPERAS_ARRANQUE)
    codigo, esperas, avisos, llamadas = correr(ruta, [4] * (n + 1))
    assert (codigo, esperas, llamadas) == (1, servicio.ESPERAS_ARRANQUE, n + 1)
    assert len(avisos) == 1 and "journalctl" in avisos[0]
    assert quedo(ruta) == ["pendiente.json.fallido"]


def test_una_corrida_larga_reinicia_la_cuenta_de_fallos(tmp_path):
    ruta, _ = trabajo(tmp_path)
    horas = iter(range(0, 100000, 1000))  # cada lectura del reloj avanza 1000 s
    codigo, esperas, _, _ = correr(ruta, [4, 4, 0], reloj=lambda: next(horas))
    assert codigo == 0 and esperas == [5, 5]


@pytest.mark.parametrize("fallo", [5, 2, SystemExit(2), RuntimeError("boom")])
def test_un_error_que_no_se_arregla_solo_se_abandona_sin_dejarlo_pendiente(tmp_path, fallo):
    ruta, _ = trabajo(tmp_path)
    codigo, esperas, avisos, _ = correr(ruta, [fallo])
    assert (codigo, esperas, len(avisos)) == (1, [], 1)
    assert quedo(ruta) == ["pendiente.json.fallido"]


@pytest.mark.parametrize("texto", ["esto no es json", '{"args": "lote"}', '{"args": ["x"]}', '{"args": ["--pizarra"]}', "{}"])
def test_un_archivo_de_trabajo_roto_se_aparta(tmp_path, texto):
    ruta = tmp_path / "pendiente.json"
    ruta.write_text(texto, encoding="utf-8")
    assert correr(ruta, [])[0] == 1
    assert quedo(ruta) == ["pendiente.json.fallido"]


def test_lote_sale_con_4_si_el_servidor_no_responde_y_con_5_por_otro_error(tmp_path, paquete, monkeypatch, capsys):
    from capataz import cli
    from capataz.opencode_api import ErrorApi
    args = ["lote", str(paquete), "--pizarra", str(tmp_path / "pz"), "--repo", str(tmp_path), "--trabajo",
            str(tmp_path / "w"), "--ficha", str(Path(__file__).parent.parent / "ejemplos" / "pi" / "ficha.toml"),
            "--reglas", str(Path(__file__).parent.parent / "ejemplos" / "pi" / "reglas.toml"), "--agente-worker",
            "pi-worker", "--agente-revisor", "pi-revisor", "--modelo", "m", "--modelo-revisor", "m", "--sin-avisos"]

    monkeypatch.setattr("capataz.compuerta.AISLADOR", __file__)  # como si el entorno aislado estuviera instalado

    def sin_servidor(*a, **k):
        raise ErrorApi("no responde")
    monkeypatch.setattr(cli, "cliente_desde_ficha", sin_servidor)
    assert main(args) == 4
    monkeypatch.setattr(cli, "cliente_desde_ficha", lambda *a: (_ for _ in ()).throw(ValueError("ficha rara")))
    assert main(args) == 5


def test_las_unidades_de_systemd_apuntan_a_lo_mismo():
    raiz = Path(__file__).parent.parent / "scripts" / "pi"
    lote = (raiz / "systemd" / "capataz-lote.service").read_text(encoding="utf-8")
    camino = (raiz / "systemd" / "capataz-lote.path").read_text(encoding="utf-8")
    assert "/home/capataz/trabajo-pendiente.json" in lote and "/home/capataz/trabajo-pendiente.json" in camino
    assert "trabajo-pendiente.json" in (raiz / "lanzar.sh").read_text(encoding="utf-8")
    for nombre in ("opencode-worker.service", "opencode-revisor.service"):
        texto = (raiz / "systemd" / nombre).read_text(encoding="utf-8")
        assert "--hostname 127.0.0.1" in texto and "StopWhenUnneeded=yes" in texto and nombre in lote


def test_si_el_lote_anoto_cuando_se_renueva_el_cupo_vuelve_entonces(tmp_path):
    ruta, pizarra = trabajo(tmp_path)
    (pizarra / "estado.json").write_text(json.dumps({"pausa": {"renueva": time.time() + 3600}}), encoding="utf-8")
    _, esperas, _, _ = correr(ruta, [3, 0])
    assert esperas == [pytest.approx(3720, abs=30)]


@pytest.mark.skipif(not hasattr(signal, "SIGALRM"), reason="solo en Linux")
@pytest.mark.parametrize("empezado", [True, False])
def test_detener_corta_el_lote_y_lo_deja_para_reanudar(tmp_path, monkeypatch, empezado):
    monkeypatch.setattr(servicio, "MIRAR_DETENER_S", 0.05)
    ruta, pizarra = trabajo(tmp_path)
    if empezado:
        (pizarra / "estado.json").write_text(json.dumps(
            {"tareas": [{"id": "T1", "estado": "aprobada"}, {"id": "T2", "estado": "en_curso"}]}), encoding="utf-8")

    def lanzar(args):
        servicio.marca_detener(ruta).touch()
        time.sleep(30)

    assert servicio.correr(ruta, lanzar, lambda *a: None) == 0
    assert not ruta.exists() and not servicio.marca_detener(ruta).exists()
    parado = ruta.with_name(ruta.name + ".parado")
    assert parado.exists() == empezado
    if empezado:
        assert json.loads((pizarra / "estado.json").read_text(encoding="utf-8"))["parado"] is True
        assert '"tarea": "T2"' in (pizarra / "registro.jsonl").read_text(encoding="utf-8")
