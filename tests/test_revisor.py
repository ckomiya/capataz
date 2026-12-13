import pytest

from capataz.cli import main
from capataz.opencode_api import ResultadoTarea
from capataz.permisos import permiso_revisor, revisor_como_variable
from capataz.revisor import MAX_DIFF, construir_pedido, leer_veredicto, revisar

from test_compuerta import BASE, PRUEBAS, _commit, _git, repo  # noqa: F401

TAREA = """# L1-T9 Sumar tres
## Objetivo
Sumar tres números.

## Criterios de aceptación
- sumar3(1, 2, 3) devuelve 6.

## Fuera de alcance
Floats.
"""
NUEVO = "def sumar3(a, b, c):\n    return a + b + c\n"


class Cliente:
    """Cliente de OpenCode falso: guarda el pedido y devuelve lo que se le diga (o una lista de respuestas)."""
    def __init__(self, texto="VEREDICTO: APROBADO", estado="terminada", motivo="", secuencia=None):
        self.respuestas = secuencia or [ResultadoTarea(estado, 3.0, motivo, "s1", texto)]
        self.pedidos = []

    def correr_tarea(self, texto, modelo, limites=None, frases_cupo=None, titulo=""):
        self.pedidos.append((texto, modelo, titulo))
        return self.respuestas[min(len(self.pedidos), len(self.respuestas)) - 1]


@pytest.fixture
def tarea(tmp_path):
    ruta = tmp_path / "T.md"
    ruta.write_text(TAREA, encoding="utf-8")
    return ruta


def _cambio(repo, extra=None):
    _git(repo, "checkout", "-q", "-B", "cabeza", "base")
    archivos = {"calc.py": BASE["calc.py"] + "\n\n" + NUEVO,
                "tests/test_calc.py": PRUEBAS + "\n\ndef test_tres():\n    from calc import sumar3\n    assert sumar3(1, 2, 3) == 6\n"}
    archivos.update(extra or {})
    _commit(repo, archivos, "worker")


@pytest.mark.parametrize("texto,decision,motivo", [
    ("todo bien\nVEREDICTO: APROBADO", "aprobado", ""),
    ("**VEREDICTO: ESCALAR: falla el criterio 2**", "escalar", "falla el criterio 2**"),
    ("veredicto: escalar: borde sin cubrir", "escalar", "borde sin cubrir"),
    ("VEREDICTO: APROBADO\nVEREDICTO: ESCALAR: me arrepentí", "escalar", "me arrepentí"),
    ("VEREDICTO: ESCALAR: x\nVEREDICTO: APROBADO", "aprobado", ""),
    ("VEREDICTO: APROBADO: pero falta un borde", "escalar", "APROBADO con reparos: pero falta un borde"),
    ("Creo que está bien.", "escalar", "el revisor no terminó con una línea de veredicto"),
    ("", "escalar", "el revisor no terminó con una línea de veredicto"),
    ("APROBADOS todos", "escalar", "el revisor no terminó con una línea de veredicto"),
])
def test_leer_veredicto(texto, decision, motivo):
    assert leer_veredicto(texto) == (decision, motivo)


def test_pedido_lleva_las_cuatro_piezas_y_la_pauta():
    p = construir_pedido({"Objetivo": "OBJ", "Criterios de aceptación": "CRIT"}, "DIFF-X", "5 passed", "INFORME")
    for pieza in ("OBJ", "CRIT", "DIFF-X", "5 passed", "INFORME", "VEREDICTO: APROBADO", "Ante la duda, ESCALAR"):
        assert pieza in p
    assert "(no indicado)" in p  # falta «Fuera de alcance»


def test_aprobado(repo, tarea):
    _cambio(repo)
    c = Cliente()
    r = revisar(c, "opencode/m", repo, "base", "cabeza", tarea)
    assert r.decision == "aprobado" and r.estado_tarea == "terminada"
    texto, modelo, titulo = c.pedidos[0]
    assert "sumar3" in texto and "sumar3(1, 2, 3) devuelve 6" in texto and "passed" in texto
    assert modelo == "opencode/m" and titulo == "capataz-revisor"


def test_escalar_con_motivo(repo, tarea):
    _cambio(repo)
    r = revisar(Cliente("VEREDICTO: ESCALAR: no cubre floats"), "opencode/m", repo, "base", "cabeza", tarea)
    assert (r.decision, r.motivo) == ("escalar", "no cubre floats")


def test_la_compuerta_rechaza_y_no_se_llama_al_revisor(repo, tarea):
    _cambio(repo, {"tests/test_calc.py": PRUEBAS.replace("== 3", ">= 3")})
    c = Cliente()
    r = revisar(c, "opencode/m", repo, "base", "cabeza", tarea)
    assert r.decision == "rechazo_compuerta" and c.pedidos == []


def test_suite_roja_no_llama_al_revisor(repo, tarea):
    _cambio(repo, {"calc.py": BASE["calc.py"] + "\n\ndef sumar3(a, b, c):\n    return 0\n"})
    c = Cliente()
    r = revisar(c, "opencode/m", repo, "base", "cabeza", tarea)
    assert r.decision == "fallo_pruebas" and c.pedidos == []


@pytest.mark.parametrize("estado", ["tiempo_agotado", "sin_actividad", "error"])
def test_si_el_revisor_falla_se_escala(repo, tarea, estado):
    _cambio(repo)
    r = revisar(Cliente("", estado, "lento"), "opencode/m", repo, "base", "cabeza", tarea)
    assert r.decision == "escalar" and estado in r.motivo


def test_un_cuelgue_se_repite_en_sesion_nueva(repo, tarea):
    _cambio(repo)
    c = Cliente(secuencia=[ResultadoTarea("sin_actividad", 120.0, "colgado", "s1"),
                           ResultadoTarea("terminada", 40.0, "", "s2", "VEREDICTO: ESCALAR: borde")])
    r = revisar(c, "opencode/m", repo, "base", "cabeza", tarea)
    assert (r.decision, r.motivo, r.intentos, r.segundos) == ("escalar", "borde", 2, 160.0)
    assert len(c.pedidos) == 2


def test_cuelgues_repetidos_se_escalan_tras_los_intentos(repo, tarea):
    _cambio(repo)
    c = Cliente("", "sin_actividad", "colgado")
    r = revisar(c, "opencode/m", repo, "base", "cabeza", tarea, intentos=3)
    assert r.decision == "escalar" and r.intentos == 3 and len(c.pedidos) == 3 and "3 intento" in r.motivo


def test_un_error_no_se_repite(repo, tarea):
    _cambio(repo)
    c = Cliente("", "error", "boom")
    r = revisar(c, "opencode/m", repo, "base", "cabeza", tarea)
    assert r.decision == "escalar" and r.intentos == 1 and len(c.pedidos) == 1


def test_cupo_pausa_no_rechaza(repo, tarea):
    _cambio(repo)
    r = revisar(Cliente("", "limite_cupo", "cupo"), "opencode/m", repo, "base", "cabeza", tarea)
    assert r.decision == "pausa_cupo"


def test_diff_enorme_se_escala_sin_llamar(repo, tarea):
    _cambio(repo, {"datos.txt": "x" * (MAX_DIFF + 10)})
    c = Cliente()
    r = revisar(c, "opencode/m", repo, "base", "cabeza", tarea)
    assert r.decision == "escalar" and "máximo" in r.motivo and c.pedidos == []


def test_permisos_del_revisor_son_de_solo_lectura(capsys):
    p = permiso_revisor()
    assert p["edit"] == "deny" and p["bash"] == "deny" and p["webfetch"] == "deny"
    assert main(["permisos", "--rol", "revisor"]) == 0
    assert capsys.readouterr().out.strip() == revisor_como_variable()


def test_cli_revisar_mal_uso(capsys):
    with pytest.raises(SystemExit):
        main(["revisar", "repo"])
