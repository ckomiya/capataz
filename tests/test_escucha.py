import json

from capataz import avisos, escucha, servicio
from capataz.turnos import Turnos


class Canal:
    """Bot de mentira: entrega las novedades una vez y guarda lo que se le manda."""

    def __init__(self, *novedades):
        self.novedades, self.enviados, self.confirmados = list(novedades), [], []

    def actualizaciones(self, offset, espera_s):
        return [u for u in self.novedades if u["update_id"] >= offset]

    def es_mi_chat(self, u):
        cb = u.get("callback_query")
        return ((cb or {}).get("message") or u.get("message"))["chat"]["id"] == 1

    def enviar(self, texto, botones=None):
        self.enviados.append((texto, botones))

    def confirmar_toque(self, ident, texto):
        self.confirmados.append(texto)


def mensaje(n, texto="/reanudar", fecha=1000, chat=1):
    return {"update_id": n, "message": {"chat": {"id": chat}, "text": texto, "date": fecha}}


def toque(n, dato, chat=1):
    return {"update_id": n, "callback_query": {"id": "t", "data": dato, "message": {"chat": {"id": chat}}}}


def lote(casa, sufijo=".parado", dev="pi", parado=True, estados=("aprobada", "pendiente"), ident="L-001"):
    pizarra = casa / f"pizarra-{dev}-{ident}"
    pizarra.mkdir(exist_ok=True)
    (pizarra / "estado.json").write_text(json.dumps({
        "lote": ident, "proyecto": "inventado", "parado": parado,
        "tareas": [{"id": f"T{i}", "estado": e} for i, e in enumerate(estados)]}), encoding="utf-8")
    base = "trabajo-pendiente.json" if dev == "pi" else f"trabajo-pendiente-{dev}.json"
    contenido = json.dumps({"args": [f"/x/lotes/{ident}", "--pizarra", str(pizarra)]})
    (casa / (base + (".parado" if sufijo == ".parado" else ".fallido" if sufijo == ".fallido" else ""))).write_text(
        contenido, encoding="utf-8")
    if sufijo == ".durmiendo":
        (casa / (base + ".durmiendo")).touch()
    return casa / base


def test_lista_un_boton_por_lote_a_medias(tmp_path):
    lote(tmp_path)
    lote(tmp_path, ".fallido", dev="laptop", ident="L-002", parado=False)
    canal = Canal(mensaje(1))
    escucha.vuelta(canal, Turnos(tmp_path / "turnos"), tmp_path, 0, ahora=lambda: 1010)
    (texto, botones), = canal.enviados
    assert texto == "¿Cuál reanudo?"
    assert [e for _, e in botones] == ["L-002 · inventado · laptop · abandonado por el capataz",
                                       "L-001 · inventado · pi · parado por ti"]
    assert all(len(d.encode()) <= 64 for d, _ in botones)


def test_no_ofrece_lo_terminado_ni_lo_que_no_esta_parado(tmp_path):
    lote(tmp_path, estados=("aprobada", "escalada"))
    lote(tmp_path, dev="laptop", parado=False)
    assert escucha.a_medias(tmp_path) == []


def test_tocar_el_boton_deja_el_lote_pendiente_con_reanudar(tmp_path):
    pendiente = lote(tmp_path)
    dato = escucha.a_medias(tmp_path)[0].dato
    canal = Canal(toque(1, dato))
    escucha.vuelta(canal, Turnos(tmp_path / "turnos"), tmp_path, 0)
    assert json.loads(pendiente.read_text(encoding="utf-8"))["args"][-1] == "--reanudar"
    assert not pendiente.with_name(pendiente.name + ".parado").exists()
    assert canal.confirmados == ["Reanudado: L-001 (pi)."]
    assert "ya no está a medias" in escucha.reanudar(tmp_path, dato)  # un botón viejo no hace nada


def test_con_otro_lote_pendiente_en_el_dev_no_toca_nada(tmp_path):
    lote(tmp_path)
    dato = escucha.a_medias(tmp_path)[0].dato
    otro = lote(tmp_path, "", ident="L-002", parado=False)
    antes = otro.read_text(encoding="utf-8")
    assert "ya tiene un lote pendiente" in escucha.reanudar(tmp_path, dato)
    assert otro.read_text(encoding="utf-8") == antes


def test_un_lote_en_pausa_se_despierta(tmp_path):
    pendiente = lote(tmp_path, ".durmiendo", parado=False)
    (a,) = escucha.a_medias(tmp_path)
    assert a.situacion == "pausa"
    assert "Reintentando" in escucha.reanudar(tmp_path, a.dato)
    assert pendiente.with_name(pendiente.name + ".despertar").exists()


def test_la_espera_se_corta_al_pedir_reanudar_y_no_deja_marcas(tmp_path):
    ruta = tmp_path / "trabajo-pendiente.json"
    pasos = []

    def dormir(s):
        pasos.append(s)
        assert (tmp_path / "trabajo-pendiente.json.durmiendo").exists()
        if len(pasos) == 3:
            (tmp_path / "trabajo-pendiente.json.despertar").touch()

    servicio.dormir_despertable(ruta, 21600, dormir)
    assert pasos == [5, 5, 5]
    assert list(tmp_path.iterdir()) == []


def test_ignora_otro_chat_y_pedidos_viejos(tmp_path):
    lote(tmp_path)
    dato = escucha.a_medias(tmp_path)[0].dato
    canal = Canal(mensaje(1, chat=2), toque(2, dato, chat=2), mensaje(3, fecha=1))
    escucha.vuelta(canal, Turnos(tmp_path / "turnos"), tmp_path, 0, ahora=lambda: 1000)
    assert canal.enviados == []
    assert (tmp_path / "trabajo-pendiente.json.parado").exists()


def test_el_pedido_que_lee_un_lote_queda_anotado_para_la_escucha(tmp_path):
    turnos = Turnos(tmp_path / "turnos")
    canal = Canal()
    assert avisos._repartir(canal, mensaje(1), turnos, "abcd1234")
    assert avisos._repartir(canal, toque(2, "r:pi:parado:00000000"), turnos, "abcd1234")
    with turnos.cerrojo("telegram"):  # el lote sigue leyendo: la escucha no consulta, pero atiende la cola
        escucha.vuelta(canal, turnos, tmp_path, 0, ahora=lambda: 1000)
    assert [t for t, _ in canal.enviados] == ["No hay lotes a medias.",
                                             "Ese lote ya no está a medias. Escribe /reanudar para ver la lista."]
    assert turnos.tomar_pedidos() == []


def test_la_escucha_entrega_al_lote_su_toque(tmp_path):
    turnos = Turnos(tmp_path / "turnos")
    pizarra = tmp_path / "pizarra"
    pizarra.mkdir()
    etiqueta = turnos.registrar(pizarra)
    escucha.vuelta(Canal(toque(1, f"2:parar:{etiqueta}")), turnos, tmp_path, 0)
    linea = json.loads((pizarra / "respuestas.jsonl").read_text(encoding="utf-8"))
    assert (linea["pregunta"], linea["respuesta"]) == (2, "parar")
