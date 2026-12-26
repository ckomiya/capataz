"""Sugerencia de worker y revisores, y aviso de misma bolsa. Modelos y resultados inventados."""
from capataz import sugerencia

BOLSAS = {"bolsas": {}, "modelos": {"zen/promo": {"bolsa": "promo"}}}


def _hechos(**notas):
    """nombre=("worker" o None, "revisor" o None); los nombres van con «zen/» salvo que traigan «__»."""
    return {n.replace("__", "/") if "__" in n else f"zen/{n}": {t: {"texto": x} for t, x in zip(("worker", "revisor"), v) if x}
            for n, v in notas.items()}


def test_un_modelo_puede_tener_su_propia_bolsa():
    assert sugerencia.bolsa_de("zen/promo", BOLSAS) == "promo"
    assert sugerencia.bolsa_de("zen/otro", BOLSAS) == "zen"


def test_worker_el_mas_rapido_respaldo_de_otra_bolsa_y_revisores_sin_el_worker():
    hechos = _hechos(rapido=("aprobó (10 s)", "6 de 6"), lento=("aprobó (50 s)", None),
                     promo=("aprobó (90 s)", "6 de 6"), malo=("no aprobó", "5 de 6"),
                     dudoso=("sin juicio", "4 de 4 (2 sin juicio)"), otro__juez=(None, "6 de 6"))
    s = sugerencia.sugerir(list(hechos), hechos, BOLSAS)
    assert s == {"worker": "zen/rapido", "respaldo": "zen/promo", "revisores": ["otro/juez", "zen/promo"]}


def test_sin_examenes_no_inventa():
    assert sugerencia.sugerir(["zen/a"], {}, BOLSAS) == {"worker": None, "respaldo": None, "revisores": []}


def test_misma_bolsa():
    assert sugerencia.misma_bolsa("zen/a", ["zen/b", "zen/a"], BOLSAS) == "zen"
    assert sugerencia.misma_bolsa("zen/a", ["zen/b", "zen/promo"], BOLSAS) == ""
    assert sugerencia.misma_bolsa("zen/a", ["zen/a"], BOLSAS) == ""          # no hay quién lo revise: otro aviso
    assert sugerencia.misma_bolsa("llamacpp/a", ["llamacpp/b"], BOLSAS) == ""  # sin cuota que se agote


def test_lo_mejor_de_cada_bolsa():
    hechos = _hechos(a=("aprobó (30 s)", "6 de 6"), b=("aprobó (20 s)", "6 de 6"), promo=("no aprobó", None))
    assert sugerencia.por_bolsa(list(hechos), hechos, BOLSAS) == {
        "zen": {"worker": "zen/b", "revisores": ["zen/a", "zen/b"]}, "promo": {"worker": None, "revisores": []}}


def test_no_repite_el_mismo_modelo_aunque_venga_de_otra_bolsa():
    hechos = _hechos(rapido=("aprobó (10 s)", None), otra__gemelo=("aprobó (20 s)", "6 de 6"),
                     kilo__x__juez=(None, "6 de 6"), openrouter__y__juez=(None, "6 de 6"),
                     openrouter__z__rapido=(None, "6 de 6"), tercero=(None, "6 de 6"))
    s = sugerencia.sugerir(list(hechos), hechos, BOLSAS)
    assert s["respaldo"] == "otra/gemelo"
    assert s["revisores"] == ["kilo/x/juez", "zen/tercero", "otra/gemelo"]
