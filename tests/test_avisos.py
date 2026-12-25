"""Avisos por Telegram (paso 6e). El servidor de Telegram es falso y local: se prueba el HTTP de verdad, sin red."""
import json
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from capataz import avisos
from capataz.avisos import ErrorAvisos, Telegram, decidir
from capataz.cli import main
from capataz.lote import ESCALADA, Lote, Pizarra
from capataz.opencode_api import ResultadoTarea

from test_compuerta import repo  # noqa: F401
from test_lote import accion_buena, estados, montar, paquete, revisar_con  # noqa: F401

TOKEN = "123456789:AAFakeTokenParaPruebasNoEsReal_0123456789"
CHAT = 42


class Falso:
    """Un Telegram falso: apunta lo que recibe y entrega las novedades que se le pongan."""

    def __init__(self, tmp_path):
        self.recibido = []            # (método, datos)
        self.novedades = []           # lo que Chris toca DESPUÉS de que llega el mensaje
        self.entregables = []         # lo que Telegram guarda y reenvía hasta que se le confirma con un offset
        self.http = 200
        falso = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                datos = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                metodo = self.path.rsplit("/", 1)[-1]
                falso.recibido.append((metodo, datos, self.path))
                if falso.http != 200:
                    self.send_response(falso.http)
                    self.end_headers()
                    return
                if metodo == "getUpdates":
                    falso.entregables = [u for u in falso.entregables if u["update_id"] >= datos["offset"]]
                    resultado = list(falso.entregables)
                elif metodo == "sendMessage":
                    falso.entregables += falso.novedades
                    falso.novedades = []
                    resultado = {"message_id": 99 + len(falso.enviados())}
                else:
                    resultado = True
                cuerpo = json.dumps({"ok": True, "result": resultado}).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(cuerpo)

            def log_message(self, *a):
                pass

        self.servidor = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.servidor.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.servidor.server_port}"
        self.token_archivo = tmp_path / "token"
        self.token_archivo.write_text(TOKEN + "\n", encoding="utf-8")

    def enviados(self):
        return [d for m, d, _ in self.recibido if m == "sendMessage"]

    def offsets(self):
        return [d["offset"] for m, d, _ in self.recibido if m == "getUpdates"]

    def canal(self, chat=CHAT):
        sin_proxy = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
        return Telegram(self.token_archivo, chat, self.url, abrir=sin_proxy, tiempo_s=5)

    def cerrar(self):
        self.servidor.shutdown()
        self.servidor.server_close()   # sin esto el puerto queda abierto y cada llamada espera su límite


@pytest.fixture
def tg(tmp_path):
    f = Falso(tmp_path)
    yield f
    f.cerrar()


def toque(uid, dato, chat=CHAT):
    return {"update_id": uid, "callback_query": {"id": f"cb{uid}", "data": dato,
                                                  "message": {"message_id": 100, "chat": {"id": chat}}}}


def reloj_falso(paso=1.0):
    t = [0.0]

    def reloj():
        t[0] += paso
        return t[0]
    return reloj


def sin_dormir(_):
    pass


OPC = ["esperar", "otro_modelo", "parar"]


def preguntar(p, canal, espera=3.0, **k):
    return decidir(p, canal, "T1", "worker", "se agotó el cupo", OPC, espera_max_s=espera, sondeo_s=1,
                   reloj=reloj_falso(), dormir=sin_dormir, **k)


# --- el cliente ------------------------------------------------------------------------------------------
def test_enviar_lleva_el_chat_el_texto_y_los_botones(tg):
    assert tg.canal().enviar("hola", [("1:esperar", "Esperar"), ("1:parar", "Parar")]) == 100
    metodo, datos, ruta = tg.recibido[0]
    assert metodo == "sendMessage" and ruta == f"/bot{TOKEN}/sendMessage"
    assert datos["chat_id"] == CHAT and datos["text"] == "hola"
    assert datos["reply_markup"]["inline_keyboard"] == [[{"text": "Esperar", "callback_data": "1:esperar"}],
                                                        [{"text": "Parar", "callback_data": "1:parar"}]]


def test_un_error_de_telegram_no_muestra_el_token(tg, tmp_path):
    tg.http = 401
    with pytest.raises(ErrorAvisos) as e:
        tg.canal().enviar("hola")
    assert "401" in str(e.value) and TOKEN not in str(e.value) and "AAFake" not in repr(e.value)
    sin_servidor = Telegram(tg.token_archivo, CHAT, "http://127.0.0.1:1",
                            abrir=urllib.request.build_opener(urllib.request.ProxyHandler({})).open, tiempo_s=2)
    with pytest.raises(ErrorAvisos) as e2:
        sin_servidor.enviar("hola")
    assert TOKEN not in str(e2.value) and TOKEN not in repr(e2.value.__context__)  # `from None`: sin cadena de causa
    assert TOKEN not in repr(tg.canal())


def test_token_ausente_o_vacio_es_un_error_claro(tmp_path):
    with pytest.raises(ErrorAvisos, match="no se pudo leer"):
        Telegram(tmp_path / "no_existe", CHAT).enviar("hola")
    (tmp_path / "vacio").write_text("\n", encoding="utf-8")
    with pytest.raises(ErrorAvisos, match="vacío"):
        Telegram(tmp_path / "vacio", CHAT).enviar("hola")


def test_canal_desde_la_ficha(tmp_path):
    (tmp_path / "chat").write_text("77\n", encoding="utf-8")
    canal, aviso = avisos.canal_desde_ficha({"canal": "telegram", "token_archivo": "t", "chat_id_archivo": str(tmp_path / "chat")})
    assert canal.chat_id == 77 and aviso == ""
    canal, aviso = avisos.canal_desde_ficha({"canal": "telegram", "token_archivo": "t", "chat_id": -1001})
    assert canal.chat_id == -1001
    canal, aviso = avisos.canal_desde_ficha({"canal": "telegram", "token_archivo": "t"})
    assert canal is None and "chat_id" in aviso
    assert avisos.canal_desde_ficha({"canal": "archivo"}) == (None, "")
    canal, aviso = avisos.canal_desde_ficha({"canal": "telegram", "token_archivo": "t", "chat_id_archivo": str(tmp_path / "x")})
    assert canal is None and aviso


def test_enlace_para_abrir_el_pr():
    for remoto in ("git@github.com:ckomiya/gastos-exp.git", "https://github.com/ckomiya/gastos-exp"):
        assert avisos.enlace_comparar(remoto, "main", "lote-L-L2") == \
            "https://github.com/ckomiya/gastos-exp/compare/main...lote-L-L2?expand=1"
    assert avisos.enlace_comparar("/tmp/remoto.git", "main", "lote-L-L2") is None
    assert avisos.enlace_comparar(None, "main", "x") is None


# --- la pregunta (T6) --------------------------------------------------------------------------------------
def test_el_toque_se_guarda_antes_de_avanzar_el_offset(tg, tmp_path):
    tg.novedades = [toque(7, "1:esperar")]
    p = Pizarra(tmp_path / "pz")
    pasos = []
    original = p.guardar

    def guardar():
        original()
        q = p.estado["preguntas"][0] if p.estado.get("preguntas") else {}
        pasos.append((q.get("respuesta"), p.estado.get("telegram_offset", 0)))
    p.guardar = guardar
    assert preguntar(p, tg.canal()) == ("esperar", "telegram")
    assert ("esperar", 0) in pasos and ("esperar", 8) in pasos and pasos.index(("esperar", 0)) < pasos.index(("esperar", 8))
    disco = json.loads(p.ruta_estado.read_text(encoding="utf-8"))
    assert disco["preguntas"][0]["respuesta"] == "esperar" and disco["telegram_offset"] == 8
    assert any(m == "answerCallbackQuery" for m, _, _ in tg.recibido)
    # la pregunta se anotó antes de enviarse y lleva sus tres botones
    assert [b[0]["callback_data"] for b in tg.enviados()[0]["reply_markup"]["inline_keyboard"]] == \
        ["1:esperar", "1:otro_modelo", "1:parar"]
    # el token no queda en la pizarra
    assert TOKEN not in p.ruta_estado.read_text(encoding="utf-8") and TOKEN not in p.ruta_registro.read_text(encoding="utf-8")


def test_un_toque_de_otro_chat_se_ignora(tg, tmp_path):
    tg.novedades = [toque(5, "1:parar", chat=999), toque(6, "1:esperar")]
    p = Pizarra(tmp_path / "pz")
    assert preguntar(p, tg.canal()) == ("esperar", "telegram")
    assert p.estado["preguntas"][0]["respuesta"] == "esperar"
    assert tg.offsets()[-1] == 7  # el toque ajeno se descartó sin atenderlo y todo quedó confirmado


def test_botones_de_otra_pregunta_o_con_datos_raros_se_ignoran(tg, tmp_path):
    tg.novedades = [toque(1, "9:parar"), toque(2, "1:borrar_todo"), toque(3, "basura"),
                    {"update_id": 4, "message": {"chat": {"id": CHAT}, "text": "parar"}}]
    p = Pizarra(tmp_path / "pz")
    assert preguntar(p, tg.canal()) == ("esperar", "sin_respuesta")
    assert p.estado["preguntas"][0]["respuesta"] is None and p.estado["telegram_offset"] == 5


def test_al_reiniciar_vuelve_a_preguntar_con_el_mismo_numero(tg, tmp_path):
    p = Pizarra(tmp_path / "pz")
    assert preguntar(p, tg.canal()) == ("esperar", "sin_respuesta")
    p2 = Pizarra(tmp_path / "pz")
    assert p2.cargar()
    tg.novedades = [toque(10, "1:parar")]
    assert preguntar(p2, tg.canal()) == ("parar", "telegram")
    assert len(p2.estado["preguntas"]) == 1 and len(tg.enviados()) == 2
    assert [r for r in map(json.loads, p2.ruta_registro.read_text(encoding="utf-8").splitlines())
            if r["evento"] == "pregunta_enviada"][-1]["reenviada"] is True


def test_un_toque_viejo_de_otro_lote_no_contesta_una_pregunta_nueva(tg, tmp_path):
    tg.entregables = [toque(3, "1:parar")]  # quedó guardado en Telegram de un lote anterior
    tg.novedades = [toque(4, "1:esperar")]
    p = Pizarra(tmp_path / "pz_nueva")
    assert preguntar(p, tg.canal()) == ("esperar", "telegram")
    assert "novedades_viejas_descartadas" in p.ruta_registro.read_text(encoding="utf-8")


def test_tras_un_toque_se_le_confirma_a_telegram_que_ya_se_atendio(tg, tmp_path):
    tg.novedades = [toque(7, "1:esperar")]
    preguntar(Pizarra(tmp_path / "pz"), tg.canal())
    assert tg.offsets()[-1] == 8 and tg.entregables == []


def test_una_pregunta_contestada_no_se_reutiliza(tg, tmp_path):
    p = Pizarra(tmp_path / "pz")
    tg.novedades = [toque(1, "1:esperar")]
    preguntar(p, tg.canal())
    tg.novedades = [toque(2, "2:parar")]
    assert preguntar(p, tg.canal()) == ("parar", "telegram")
    assert [q["n"] for q in p.estado["preguntas"]] == [1, 2]


def test_respuesta_por_archivo_plan_b(tg, tmp_path):
    p = Pizarra(tmp_path / "pz")
    assert preguntar(p, tg.canal()) == ("esperar", "sin_respuesta")
    assert main(["responder", "--pizarra", str(p.carpeta), "--pregunta", "1", "--respuesta", "parar"]) == 0
    assert preguntar(p, tg.canal()) == ("parar", "archivo")
    assert p.estado["preguntas"][0]["fuente"] == "archivo"


def test_responder_rechaza_lo_que_no_es_una_opcion_o_una_pregunta_inexistente(tg, tmp_path, capsys):
    p = Pizarra(tmp_path / "pz")
    preguntar(p, tg.canal())
    assert main(["responder", "--pizarra", str(p.carpeta), "--pregunta", "1", "--respuesta", "borrar"]) == 1
    assert main(["responder", "--pizarra", str(p.carpeta), "--pregunta", "5", "--respuesta", "parar"]) == 1
    assert not (p.carpeta / "respuestas.jsonl").exists()


def test_si_telegram_no_esta_disponible_queda_el_plan_b_sin_romper_nada(tmp_path):
    f = Falso(tmp_path)
    caido = f.canal()
    f.cerrar()
    p = Pizarra(tmp_path / "pz")
    p.estado = {}
    p.guardar()
    avisos.guardar_respuesta_archivo(p.carpeta, 1, "esperar", "ahora")
    assert preguntar(p, caido) == ("esperar", "archivo")
    assert "aviso_fallido" in p.ruta_registro.read_text(encoding="utf-8")


def test_sin_canal_no_pregunta_y_espera(tmp_path):
    p = Pizarra(tmp_path / "pz")
    assert decidir(p, None, "T1", "worker", "x", OPC) == ("esperar", "sin_canal")


# --- dentro del lote ---------------------------------------------------------------------------------------
class CanalFalso:
    """Lo mismo que Telegram pero sin red: guarda lo enviado y entrega las respuestas puestas."""

    def __init__(self, *respuestas, falla=False):
        self.enviados, self.pendientes, self.falla, self.chat_id = [], list(respuestas), falla, CHAT

    def enviar(self, texto, botones=None):
        if self.falla:
            raise ErrorAvisos("Telegram respondió 500 a sendMessage")
        self.enviados.append((texto, botones))
        return len(self.enviados)

    def actualizaciones(self, offset, espera_s):
        return [toque(offset, self.pendientes.pop(0))] if self.pendientes and self.enviados else []

    def es_mi_chat(self, u):
        return True

    def confirmar_toque(self, i, t):
        pass


def _extras(canal, **k):
    return dict(avisos=canal, reloj=reloj_falso(), dormir=sin_dormir, sondeo_s=1.0, espera_respuesta_s=5.0, **k)


RESP_CUPO = {("T1", 1): ResultadoTarea("limite_cupo", 1.0, "You've used today's free messages", "s1")}


def test_cupo_agotado_pregunta_y_con_otro_modelo_el_lote_sigue(tmp_path, repo, paquete):
    canal = CanalFalso("1:otro_modelo")
    lote, cfg = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3"), "T2": accion_buena("sumar4")},
                       revisar_con("aprobado"), respuestas=RESP_CUPO,
                       **_extras(canal, respaldo_worker=["opencode/w2"], grupos={"opencode/w": "g1", "opencode/w2": "g2"}))
    assert lote.ejecutar() == "terminado"
    assert estados(lote)["T1"] == "aprobada" and lote._t("T1")["fallos"] == []
    assert [m for _, _, _, m in cfg.worker.llamadas] == ["opencode/w", "opencode/w2", "opencode/w2"]
    texto, botones = canal.enviados[0]
    assert [b[0] for b in botones] == ["1:esperar", "1:reintentar", "1:otro_modelo", "1:parar"] and "cupo del worker" in texto


def test_reintentar_ahora_sigue_sin_esperar_ni_cambiar_de_modelo(tmp_path, repo, paquete):
    canal = CanalFalso("1:reintentar")
    lote, cfg = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3"), "T2": accion_buena("sumar4")},
                       revisar_con("aprobado"), respuestas=RESP_CUPO, **_extras(canal))
    assert lote.ejecutar() == "terminado" and lote._t("T1")["fallos"] == []
    assert [m for _, _, _, m in cfg.worker.llamadas] == ["opencode/w"] * 3
    assert "reintento_pedido" in lote.p.ruta_registro.read_text(encoding="utf-8")


def test_sin_otro_modelo_de_otro_grupo_no_se_ofrece_el_cambio(tmp_path, repo, paquete):
    canal = CanalFalso("1:esperar")
    lote, cfg = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3")}, revisar_con("aprobado"),
                       respuestas=RESP_CUPO,
                       **_extras(canal, respaldo_worker=["opencode/w2"], grupos={"opencode/w": "g1", "opencode/w2": "g1"}))
    assert lote.ejecutar() == "pausado"
    assert [b[0] for b in canal.enviados[0][1]] == ["1:esperar", "1:reintentar", "1:parar"]
    assert "pausa_espera" in lote.p.ruta_registro.read_text(encoding="utf-8")


def test_el_cupo_del_revisor_cambia_al_siguiente_modelo_del_revisor(tmp_path, repo, paquete):
    from capataz.revisor import Revision
    canal = CanalFalso("1:otro_modelo")
    revisar = revisar_con(Revision("pausa_cupo", "cupo", "inf", "limite_cupo", 1.0), "aprobado")
    lote, cfg = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3"), "T2": accion_buena("sumar4")}, revisar,
                       **_extras(canal))
    cfg.modelos_revisor = ["opencode/r1", "opencode/r2"]
    cfg.grupos = {"opencode/r1": "g1", "opencode/r2": "g2"}
    assert lote.ejecutar() == "terminado"
    assert [m for m, _ in revisar.llamadas][:2] == ["opencode/r1", "opencode/r2"]  # la 2.ª revisión ya no usa r1


def test_parar_marca_el_lote_y_seguir_exige_reanudar(tmp_path, repo, paquete):
    canal = CanalFalso("1:parar")
    lote, cfg = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3"), "T2": accion_buena("sumar4")},
                       revisar_con("aprobado"), respuestas=RESP_CUPO, **_extras(canal))
    assert lote.ejecutar() == "pausado" and lote.p.estado["parado"] is True
    assert any("--reanudar" in t for t, _ in canal.enviados[1:])
    otro = Lote(cfg, lote.id, lote.texto, lote.tareas, Pizarra(tmp_path / "pizarra"))
    with pytest.raises(ValueError, match="--reanudar"):
        otro.correr()
    cfg.reanudar = True
    otro2 = Lote(cfg, lote.id, lote.texto, lote.tareas, Pizarra(tmp_path / "pizarra"))
    assert otro2.correr() == "terminado" and otro2.p.estado["parado"] is False


def test_sin_respuesta_en_la_espera_deja_el_lote_en_pausa_y_lo_avisa(tmp_path, repo, paquete):
    canal = CanalFalso()
    lote, _ = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3")}, revisar_con("aprobado"),
                     respuestas=RESP_CUPO, **_extras(canal))
    assert lote.ejecutar() == "pausado" and not lote.p.estado.get("parado")
    assert "sin respuesta" in canal.enviados[-1][0].lower()


def test_sin_canal_el_cupo_pausa_como_antes(tmp_path, repo, paquete):
    lote, _ = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3")}, revisar_con("aprobado"), respuestas=RESP_CUPO)
    assert lote.ejecutar() == "pausado" and "preguntas" not in lote.p.estado


def test_un_fallo_de_telegram_no_cambia_el_resultado_del_lote(tmp_path, repo, paquete):
    lote, _ = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3")}, revisar_con("escalar"),
                     **_extras(CanalFalso(falla=True)))
    assert lote.ejecutar() == "terminado" and estados(lote)["T1"] == ESCALADA
    assert "aviso_fallido" in lote.p.ruta_registro.read_text(encoding="utf-8")


def test_una_tarea_escalada_se_avisa(tmp_path, repo, paquete):
    canal = CanalFalso()
    lote, _ = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3")}, revisar_con("escalar"), **_extras(canal))
    lote.ejecutar()
    assert any("T1" in t and "ESCALADA" in t for t, _ in canal.enviados)


def test_el_aviso_final_lleva_el_enlace_solo_si_la_rama_subio(tmp_path, repo, paquete):
    canal = CanalFalso()
    lote, _ = montar(tmp_path, repo, paquete, {"T1": accion_buena("sumar3"), "T2": accion_buena("sumar4")},
                     revisar_con("aprobado"), remoto="git@github.com:ckomiya/gastos-exp.git", **_extras(canal))
    assert lote.ejecutar() == "terminado"
    lote.avisar_final("terminado")
    assert "terminado" in canal.enviados[-1][0] and "compare" not in canal.enviados[-1][0]
    lote.p.anotar("rama_subida", rama=lote.rama, commit="abc")
    lote.avisar_final("terminado")
    assert "https://github.com/ckomiya/gastos-exp/compare/main...lote-L-9?expand=1" in canal.enviados[-1][0]
    n = len(canal.enviados)
    lote.avisar_final("pausado")
    assert len(canal.enviados) == n  # un lote pausado no manda el aviso de fin


def test_avisar_probar_retoma_la_pizarra_existente(tmp_path, monkeypatch, capsys):
    ficha = tmp_path / "ficha.toml"
    ficha.write_text('[avisos]\ncanal = "telegram"\ntoken_archivo = "t"\nchat_id = 42\n', encoding="utf-8")
    p = Pizarra(tmp_path / "pz")
    p.estado = {"preguntas": [{"n": 1, "tarea": "prueba", "quien": "prueba", "opciones": OPC, "mensaje": 5,
                               "respuesta": "parar", "fuente": "telegram"}], "telegram_offset": 9}
    p.guardar()
    vistos = {}

    def falso_decidir(pizarra, *a, **k):
        vistos["estado"] = dict(pizarra.estado)
        return "esperar", "telegram"
    monkeypatch.setattr(avisos, "decidir", falso_decidir)
    assert main(["avisar", "--probar", "--ficha", str(ficha), "--pizarra", str(p.carpeta)]) == 0
    assert vistos["estado"]["telegram_offset"] == 9  # cargó lo que ya había


def test_avisar_probar_pide_un_canal_de_telegram(tmp_path, capsys):
    ficha = tmp_path / "ficha.toml"
    ficha.write_text('[avisos]\ncanal = "archivo"\n', encoding="utf-8")
    assert main(["avisar", "--probar", "--ficha", str(ficha)]) == 1
    assert "no es telegram" in capsys.readouterr().out


def test_la_ficha_avisa_si_falta_el_chat(tmp_path):
    from capataz.ficha import validar_ficha
    import shutil
    from pathlib import Path
    ficha = tmp_path / "ficha.toml"
    shutil.copy(Path(__file__).parent.parent / "ejemplos" / "orquesta" / "ficha.toml", ficha)
    assert validar_ficha(ficha).errores == [] and validar_ficha(ficha).avisos == []
    texto = ficha.read_text(encoding="utf-8")
    ficha.write_text("\n".join(l for l in texto.splitlines() if "chat_id" not in l) + "\n", encoding="utf-8")
    res = validar_ficha(ficha)
    assert res.errores == [] and any("chat_id" in a for a in res.avisos)


def test_el_enlace_del_pr_puede_llevar_titulo_y_descripcion():
    from urllib.parse import parse_qs, urlsplit
    remoto = "git@github.com:ckomiya/demo.git"
    enlace = avisos.enlace_comparar(remoto, "main", "lote-L-1", "Lote L-1", ["- T1 sumar & restar: APROBADA"])
    campos = parse_qs(urlsplit(enlace).query)
    assert campos["expand"] == ["1"] and campos["title"] == ["Lote L-1"]
    assert campos["body"] == ["- T1 sumar & restar: APROBADA"]
    largo = avisos.enlace_comparar(remoto, "main", "lote-L-1", "Lote L-1", [f"- T{i} " + "á" * 60 for i in range(40)])
    assert len(largo) <= avisos.MAX_ENLACE and "resto en informe.md" in parse_qs(urlsplit(largo).query)["body"][0]


def test_la_descripcion_del_pr_dice_como_quedo_cada_tarea():
    from capataz.informes import descripcion_pr
    estado = {"lote": "L-1", "tareas": [{"id": "T1", "titulo": "sumar", "estado": "aprobada", "intentos": 1},
                                        {"id": "T2", "titulo": "restar", "estado": "escalada", "intentos": 3}]}
    titulo, lineas = descripcion_pr(estado)
    assert titulo == "Lote L-1" and "1 de 2 tareas aprobadas" in lineas[0]
    assert "- T2 restar: ESCALADA a Claude, intentos: 3" in lineas and "NO está en este PR" in lineas[-1]


def test_el_alias_del_agente_sale_en_su_etiqueta():
    from capataz.cli import _etiqueta
    agente = {"herramienta": "opencode", "maquina": "pi", "modelo": "opencode/x-free"}
    assert _etiqueta({**agente, "alias": "MORBIUS"}) == "MORBIUS, OpenCode de la Pi (x)"
    assert _etiqueta(agente) == "OpenCode de la Pi (x)"
