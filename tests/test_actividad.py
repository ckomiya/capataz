"""Qué está haciendo el agente, para el monitor: solo metadatos."""
import json

from capataz.lote import Lote, Pizarra
from capataz.opencode_api import paso_actual


def mensajes(*partes):
    return json.dumps([{"info": {"role": "user"}, "parts": [{"type": "text", "text": "SECRETO del pedido"}]},
                       {"info": {"role": "assistant"}, "parts": list(partes)}])


def herramienta(nombre, **entrada):
    return {"type": "tool", "tool": nombre, "state": {"status": "running", "input": entrada}}


def test_dice_la_accion_el_archivo_y_los_pasos():
    crudo = mensajes(herramienta("read", filePath="/srv/trabajo/gastos/cli.py"),
                     herramienta("edit", filePath="/srv/trabajo/gastos/comun.py", newString="SECRETO"))
    paso = paso_actual(crudo, "/srv/trabajo")
    assert paso == {"accion": "editando", "archivo": "gastos/comun.py", "pasos": 2}


def test_no_copia_comandos_ni_texto():
    crudo = mensajes(herramienta("bash", command="curl -H 'Authorization: SECRETO'"))
    assert paso_actual(crudo) == {"accion": "ejecutando un comando", "archivo": None, "pasos": 1}
    crudo = mensajes({"type": "text", "text": "SECRETO"})
    assert "SECRETO" not in json.dumps(paso_actual(crudo))


def test_fuera_de_la_carpeta_solo_el_nombre():
    for ruta in ("/home/alguien/notas.txt", "C:\\Users\\alguien\\notas.txt", "../../notas.txt"):
        assert paso_actual(mensajes(herramienta("read", filePath=ruta)), "/srv/trabajo")["archivo"] == "notas.txt"


def test_datos_raros_no_rompen():
    assert paso_actual("no es json") is None
    crudo = mensajes(herramienta(["lista"], filePath=7), {"type": "tool"}, "texto suelto")
    assert paso_actual(crudo) == {"accion": "usando una herramienta", "archivo": None, "pasos": 2}


class Cliente:
    pass


def test_se_anota_mientras_dura_y_se_borra_al_terminar(tmp_path):
    lote = Lote.__new__(Lote)
    lote.p = Pizarra(tmp_path)
    (tmp_path / "actividad.json").write_text("{}", encoding="utf-8")
    cliente = Cliente()
    with lote._observar(cliente, "worker", "T2", "w-uno", "/srv/trabajo"):
        assert not (tmp_path / "actividad.json").exists()
        cliente.observador(mensajes(herramienta("read", filePath="/srv/trabajo/a.py")))
        dato = json.loads((tmp_path / "actividad.json").read_text(encoding="utf-8"))
        assert {k: dato[k] for k in ("tarea", "quien", "agente", "accion", "archivo", "pasos")} == {
            "tarea": "T2", "quien": "worker", "agente": "w-uno", "accion": "leyendo", "archivo": "a.py", "pasos": 1}
        assert dato["hora"]
    assert cliente.observador is None and not (tmp_path / "actividad.json").exists()
