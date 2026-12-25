import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import time

import pytest

from capataz.cli import main
from capataz.opencode_api import (hora_de_reintento, ClienteOpenCode, ErrorApi, Limites, cliente_desde_ficha, modelos_de, sumar_tokens,
                                  texto_asistente, tokens_de)
from capataz.permisos import como_variable, construir_permiso

CLAVE = "clave-de-prueba-123"
CUPO = ["Free limit reached", "You've used today's free messages"]


class Reloj:
    """Tiempo falso: dormir() lo adelanta, así los relojes de 30 min no esperan de verdad."""
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def dormir(self, s):
        self.t += s


def msg(texto="", error=None, rol="assistant"):
    info = {"role": rol}
    if error:
        info["error"] = error
    return {"info": info, "parts": [{"type": "text", "text": texto}] if texto else []}


class Falso:
    """Servidor falso de OpenCode. `guion` decide qué ve el capataz según cuántas consultas van."""
    def __init__(self, guion="responde"):
        self.guion, self.consultas, self.abortos, self.pedidos = guion, 0, 0, []
        self.sigue_ocupada_tras_abort = False
        self.rechaza = False
        self.reintento = None
        self.version_dice = "1.19.6"
        falso = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _enviar(self, codigo, cuerpo):
                datos = json.dumps(cuerpo).encode() if not isinstance(cuerpo, bytes) else cuerpo
                self.send_response(codigo)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(datos)))
                self.end_headers()
                self.wfile.write(datos)

            def _auth(self):
                import base64
                esperado = "Basic " + base64.b64encode(f"opencode:{CLAVE}".encode()).decode()
                if self.headers.get("Authorization") != esperado:
                    self._enviar(401, {"error": "no autorizado"})
                    return False
                return True

            def do_GET(self):
                if not self._auth():
                    return
                if self.path == "/config/providers":
                    return self._enviar(200, {"providers": [{"id": "opencode", "models": {
                        "deepseek-v4.1-flash-free": {}, "grande": {}}}]})
                if self.path == "/global/health" and falso.version_dice:
                    return self._enviar(200, {"healthy": True, "version": falso.version_dice})
                if self.path == "/session/status":
                    falso.consultas += 1
                    ocupada = falso.estado_ocupada()
                    estado = falso.reintento if falso.reintento else {"type": "busy"}
                    return self._enviar(200, {"s1": estado} if ocupada else {})
                if self.path == "/session/s1/message":
                    return self._enviar(200, falso.mensajes())
                self._enviar(404, {})

            def do_POST(self):
                if not self._auth():
                    return
                largo = int(self.headers.get("Content-Length") or 0)
                cuerpo = self.rfile.read(largo)
                falso.pedidos.append((self.path, cuerpo))
                if self.path == "/session":
                    return self._enviar(200, {"id": "s1"})
                if self.path == "/session/s1/prompt_async":
                    if falso.rechaza:
                        return self._enviar(429, {"error": "You've used today's free messages"})
                    return self._enviar(204, b"")
                if self.path == "/session/s1/abort":
                    falso.abortos += 1
                    return self._enviar(200, True)
                self._enviar(404, {})

        self.servidor = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.servidor.server_address[1]}"
        threading.Thread(target=self.servidor.serve_forever, daemon=True).start()

    # Guiones
    def estado_ocupada(self):
        if self.abortos and not self.sigue_ocupada_tras_abort:
            return False
        if self.guion == "responde":
            return self.consultas <= 3
        return True  # cuelga, cupo, error: sigue ocupada

    def mensajes(self):
        if self.guion == "responde":
            return [msg("hecho")] if self.consultas > 3 else [msg("")]
        if self.guion in ("cuelga", "reintenta"):
            return [msg("")]
        if self.guion == "avanza":  # trabaja siempre y cambia siempre: solo corta el reloj total
            return [msg("x" * self.consultas)]
        if self.guion == "cupo":
            return [msg("You've used today's free messages. They reset at 19:28")]
        if self.guion == "error":
            return [msg("", error={"name": "ApiError", "message": "boom"})]
        return []

    def cerrar(self):
        self.servidor.shutdown()
        self.servidor.server_close()   # sin esto el puerto queda abierto y cada llamada espera su límite


@pytest.fixture
def falso():
    f = Falso()
    yield f
    f.cerrar()


def cliente(falso, reloj=None, clave=CLAVE):
    r = reloj or Reloj()
    return ClienteOpenCode(falso.url, clave, reloj=r, dormir=r.dormir), r


def test_lista_modelos(falso):
    c, _ = cliente(falso)
    assert c.listar_modelos() == ["opencode/deepseek-v4.1-flash-free", "opencode/grande"]


def test_clave_mala_y_servidor_caido(falso):
    c, _ = cliente(falso, clave="otra")
    with pytest.raises(ErrorApi, match="rechazó la clave"):
        c.listar_modelos()
    falso.cerrar()
    c2, _ = cliente(falso)
    with pytest.raises(ErrorApi, match="no se pudo hablar"):
        c2.listar_modelos()


def test_la_clave_no_aparece_en_repr_ni_en_errores(falso):
    c, _ = cliente(falso, clave="otra-clave-secreta")
    assert "otra-clave-secreta" not in repr(c)
    with pytest.raises(ErrorApi) as e:
        c.listar_modelos()
    assert "otra-clave-secreta" not in str(e.value)


def test_solo_acepta_direcciones_locales():
    for url in ("http://0.0.0.0:4096", "http://192.168.1.34:4096", "http://opencode.ai"):
        with pytest.raises(ErrorApi, match="solo se admite 127.0.0.1"):
            ClienteOpenCode(url, "x")
    assert ClienteOpenCode("http://192.168.1.34:4096", "x", vpn=True)
    assert ClienteOpenCode("http://localhost:4096", "x")
    with pytest.raises(ErrorApi, match="no es válida"):
        ClienteOpenCode("sin-direccion", "x")


def test_tarea_que_termina(falso):
    c, _ = cliente(falso)
    r = c.correr_tarea("haz algo", "opencode/deepseek-v4.1-flash-free", Limites(), CUPO)
    assert r.estado == "terminada" and r.texto == "hecho" and not r.es_fallo and r.quieta_tras_abort is None
    ruta, cuerpo = next(p for p in falso.pedidos if p[0].endswith("prompt_async"))
    enviado = json.loads(cuerpo)
    assert enviado["model"] == {"providerID": "opencode", "modelID": "deepseek-v4.1-flash-free"}
    assert enviado["parts"][0]["text"] == "haz algo"


def test_inactividad_cancela_y_cuenta_como_fallo(falso):
    falso.guion = "cuelga"
    c, _ = cliente(falso)
    r = c.correr_tarea("x", "p/m", Limites(total_s=1800, inactividad_s=300), CUPO)
    assert r.estado == "sin_actividad" and r.es_fallo and "permiso pendiente" in r.motivo
    assert falso.abortos == 1 and r.quieta_tras_abort is True
    assert 300 <= r.segundos < 330


def test_reloj_total_cancela_aunque_haya_novedades(falso):
    falso.guion = "avanza"
    c, _ = cliente(falso)
    r = c.correr_tarea("x", "p/m", Limites(total_s=60, inactividad_s=300), CUPO)
    assert r.estado == "tiempo_agotado" and r.es_fallo and falso.abortos == 1 and 60 <= r.segundos < 70


def test_abort_que_no_logra_detener_se_avisa(falso):
    falso.guion = "cuelga"
    falso.sigue_ocupada_tras_abort = True
    c, _ = cliente(falso)
    r = c.correr_tarea("x", "p/m", Limites(inactividad_s=30), CUPO)
    assert r.quieta_tras_abort is False and "sigue ocupada tras cancelar" in r.motivo


def test_limite_de_cupo_no_es_fallo(falso):
    falso.guion = "cupo"
    c, _ = cliente(falso)
    r = c.correr_tarea("x", "p/m", Limites(), CUPO)
    assert r.estado == "limite_cupo" and not r.es_fallo and falso.abortos == 1


def test_limite_de_cupo_al_enviar(falso):
    falso.rechaza = True
    c, _ = cliente(falso)
    r = c.correr_tarea("x", "p/m", Limites(), CUPO)
    assert r.estado == "limite_cupo" and not r.es_fallo


def test_error_del_modelo_es_fallo(falso):
    falso.guion = "error"
    c, _ = cliente(falso)
    r = c.correr_tarea("x", "p/m", Limites(), CUPO)
    assert r.estado == "error" and r.es_fallo and "boom" in r.motivo


def test_respuestas_raras_no_dan_por_buena_la_tarea(falso):
    falso.guion = "otro"  # mensajes vacíos y estado ocupado
    c, _ = cliente(falso)
    r = c.correr_tarea("x", "p/m", Limites(inactividad_s=60), CUPO)
    assert r.estado == "sin_actividad"


def test_ayudas_de_lectura():
    assert modelos_de({"all": [{"id": "a", "models": [{"id": "m"}]}]}) == ["a/m"]
    assert modelos_de("basura") == []
    assert texto_asistente("no es json") == "" and texto_asistente(json.dumps([msg("hola", rol="user")])) == ""


# --- permisos ---------------------------------------------------------------
def test_permisos_niegan_todo_salvo_lo_permitido():
    p = construir_permiso(["python -m pytest*"])
    assert p["edit"] == "allow" and p["webfetch"] == "deny" and p["external_directory"] == "deny"
    assert list(p["bash"].items()) == [("*", "deny"), ("python -m pytest*", "allow")]
    assert "ask" not in como_variable(["python -m pytest*"])
    assert "\n" not in como_variable([])


@pytest.mark.parametrize("malo", ["*", "", "pytest; ls", "pytest && ls", "ls | wc", "echo `id`", "echo $(id)", "a > b"])
def test_permisos_rechazan_patrones_peligrosos(malo):
    with pytest.raises(ValueError):
        construir_permiso([malo])


# --- desde la ficha y por la línea de comandos --------------------------------
@pytest.fixture
def entorno(orquesta, falso, tmp_path):
    clave = tmp_path / "clave"
    clave.write_text(CLAVE + "\n", encoding="utf-8")
    os.chmod(clave, 0o600)
    ficha = orquesta / "ficha.toml"
    t = ficha.read_text(encoding="utf-8")
    t = t.replace("http://127.0.0.1:4096", falso.url).replace("~/.config/capataz/opencode_clave", str(clave))
    ficha.write_text(t, encoding="utf-8")
    return ficha, clave


def test_cliente_desde_ficha(entorno):
    ficha, _ = entorno
    c, agente = cliente_desde_ficha(ficha)
    assert agente["nombre"] == "pi-opencode" and "opencode/deepseek-v4.1-flash-free" in c.listar_modelos()
    with pytest.raises(ErrorApi, match="no hay un agente"):
        cliente_desde_ficha(ficha, "otro")


@pytest.mark.skipif(os.name != "posix", reason="permisos de archivo solo en Linux")
def test_clave_con_permisos_abiertos_se_rechaza(entorno):
    ficha, clave = entorno
    os.chmod(clave, 0o644)
    with pytest.raises(ErrorApi, match="permisos 600"):
        cliente_desde_ficha(ficha)


def test_archivo_de_clave_inexistente(entorno):
    ficha, clave = entorno
    clave.unlink()
    with pytest.raises(ErrorApi, match="no se pudo leer"):
        cliente_desde_ficha(ficha)


def test_ficha_con_errores_se_rechaza(orquesta):
    f = orquesta / "ficha.toml"
    f.write_text(f.read_text(encoding="utf-8").replace('etapa = "mvp"', 'etapa = "x"'), encoding="utf-8")
    with pytest.raises(ErrorApi, match="la ficha tiene errores"):
        cliente_desde_ficha(f)


def test_cli_permisos(orquesta, capsys):
    assert main(["permisos", str(orquesta / "reglas.toml")]) == 0
    salida = capsys.readouterr().out.strip()
    assert json.loads(salida)["bash"]["python -m pytest*"] == "allow"


def test_cli_permisos_con_reglas_malas(orquesta, capsys):
    r = orquesta / "reglas.toml"
    r.write_text(r.read_text(encoding="utf-8").replace("python -m pytest*", "pytest; ls"), encoding="utf-8")
    assert main(["permisos", str(r)]) == 1


def test_cli_modelos_y_tarea(entorno, capsys, monkeypatch):
    ficha, _ = entorno
    original = ClienteOpenCode.__post_init__

    def sin_esperas(self):   # reloj de mentira: los sondeos de 3 s no se esperan de verdad
        original(self)
        r = Reloj()
        self.reloj, self.dormir = r, r.dormir
    monkeypatch.setattr(ClienteOpenCode, "__post_init__", sin_esperas)
    assert main(["opencode", "modelos", "--ficha", str(ficha)]) == 0
    assert "deepseek-v4.1-flash-free   (gratuito)" in capsys.readouterr().out
    assert main(["opencode", "tarea", "--ficha", str(ficha), "--modelo", "opencode/grande", "--texto", "hola"]) == 0
    salida = capsys.readouterr().out
    assert "Estado: terminada" in salida and "Tokens: sin datos" in salida


def test_cli_tarea_con_cupo_y_mal_uso(entorno, falso, capsys):
    ficha, _ = entorno
    falso.guion = "cupo"
    assert main(["opencode", "tarea", "--ficha", str(ficha), "--modelo", "a/b", "--texto", "x"]) == 0
    assert "limite_cupo" in capsys.readouterr().out
    assert main(["opencode", "tarea", "--ficha", str(ficha)]) == 2
    assert main(["opencode", "otra", "--ficha", str(ficha)]) == 2
    assert main(["opencode", "modelos"]) == 2


def test_la_sesion_se_avisa_antes_de_mandar_la_tarea(falso):
    c, _ = cliente(falso)
    vistos = []
    falso.pedidos_antes = None
    r = c.correr_tarea("haz algo", "opencode/deepseek-v4.1-flash-free",
                       al_abrir=lambda sid: vistos.append((sid, [p for p, _ in falso.pedidos])))
    assert r.estado == "terminada"
    assert vistos == [("s1", ["/session"])]  # al avisar, aún no se había mandado el prompt


def test_version_del_servidor(falso):
    c, _ = cliente(falso)
    assert c.version() == "1.19.6"
    falso.version_dice = None
    assert c.version() is None


def test_tokens_de_suma_los_mensajes_del_asistente():
    def m(rol, tokens):
        return {"info": {"role": rol, "tokens": tokens}, "parts": []}
    crudo = json.dumps([
        m("user", {"input": 999}),
        m("assistant", {"input": 100, "output": 20, "reasoning": 5, "cache": {"read": 300, "write": 0}}),
        m("assistant", {"input": 10, "output": 2, "reasoning": 1, "cache": {"read": 30, "write": 0}})])
    assert tokens_de(crudo) == {"entrada": 110, "salida": 22, "razonamiento": 6, "cache_lectura": 330, "cache_escritura": 0}


@pytest.mark.parametrize("crudo", [
    "", "no es json", "{}", "[1, null]", '[{"info": null}]', '[{"info": {"role": "assistant"}}]',
    '[{"info": {"role": "assistant", "tokens": 7}}]',
    '[{"info": {"role": "assistant", "tokens": {"input": "5", "output": true, "cache": 3}}}]',
    '[{"info": {"role": "assistant", "tokens": {"input": 0, "output": 0}}}]'])
def test_tokens_ausentes_son_none_y_no_cero(crudo):
    assert tokens_de(crudo) is None


def test_sumar_tokens():
    assert sumar_tokens(None, None) is None
    assert sumar_tokens(None, {"entrada": 3}) == {"entrada": 3}
    assert sumar_tokens({"entrada": 3, "salida": 1}, {"entrada": 4}) == {"entrada": 7, "salida": 1}


def _reintento(mensaje, **accion):
    d = {"type": "retry", "attempt": 1, "message": mensaje, "next": 1}
    return {**d, "action": accion} if accion else d


@pytest.mark.parametrize("reintento", [
    _reintento("Free usage exceeded, subscribe to Go", reason="free_tier_limit", title="Free limit reached"),
    _reintento("texto nuevo que no conocemos", reason="account_rate_limit"),
    _reintento("Free usage limit reached. Free models work in OpenCode"),
])
def test_sin_cupo_opencode_reintenta_callado_y_se_pausa_enseguida(falso, reintento):
    falso.guion, falso.reintento = "reintenta", reintento
    frases = ["Free usage limit reached"]
    r = cliente(falso)[0].correr_tarea("hola", "opencode/grande", Limites(total_s=900, inactividad_s=300), frases)
    assert r.estado == "limite_cupo" and not r.es_fallo and r.segundos < 30
    assert falso.abortos == 1 and r.quieta_tras_abort is True


def test_un_reintento_pasajero_no_es_cupo(falso):
    falso.guion, falso.reintento = "reintenta", _reintento("Too Many Requests")
    r = cliente(falso)[0].correr_tarea("hola", "opencode/grande", Limites(total_s=900, inactividad_s=60),
                                             ["Free usage limit reached"])
    assert r.estado == "sin_actividad"


def test_la_hora_de_renovacion_sale_del_reintento_solo_si_esta_lejos():
    ahora = time.time()
    assert hora_de_reintento({"next": (ahora + 3600) * 1000}) == pytest.approx(ahora + 3600)
    for n in (1, (ahora + 4) * 1000, (ahora + 30 * 86400) * 1000, "mañana", None):
        assert hora_de_reintento({"next": n}) is None
