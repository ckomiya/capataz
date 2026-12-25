"""Claude Code «a pedido»: nunca solo, solo la tarea en curso, sin API key y por el puente. Sin Claude real."""
import json
import sys
import threading
import time
from pathlib import Path

import pytest

from capataz import claude_code, cli, equipo, puente
from capataz.carpeta import Transporte
from capataz.comun import Resultado
from capataz.ficha import leer_toml, validar_ficha
from capataz.lote import Agente
from capataz.opencode_api import Limites, ResultadoTarea, tokens_de

from test_respaldo import ACCIONES, CanalDeToques, SinCupo, registro
from test_lote import Worker, estados, montar, paquete, repo, revisar_con  # noqa: F401

PRUEBA = Path(__file__).resolve().parent.parent / "ejemplos" / "pi" / "ficha-prueba-laptop.toml"

# Hace de `claude -p`: lee el pedido, anota lo que ve y responde como --output-format json.
FALSO = """
import json, os, pathlib, sys, time
pedido = sys.stdin.read()
if "ESPERA" in pedido:
    time.sleep(60)
pathlib.Path("hecho.txt").write_text("visto .claude=%s key=%s" % (
    os.path.exists(".claude"), "ANTHROPIC_API_KEY" in os.environ), encoding="utf-8")
print(json.dumps({"is_error": False, "result": "listo", "usage": {"input_tokens": 6, "output_tokens": 229,
      "cache_read_input_tokens": 9245, "cache_creation_input_tokens": 1807}}))
"""


def test_la_ficha_de_la_laptop_trae_claude_solo_a_pedido():
    assert not validar_ficha(PRUEBA).errores
    agentes = [a for a in leer_toml(PRUEBA, Resultado())["agente"] if a["herramienta"] == "claude"]
    assert [(a["a_pedido"], a["roles"], a["maquina"]) for a in agentes] == [(True, ["worker"], "laptop")]


@pytest.mark.parametrize("quitar, poner", [("a_pedido = true\n", ""), ('roles = ["worker"]\nestado = "activo"\na_pedido',
                                            'roles = ["revisor"]\nestado = "activo"\na_pedido')])
def test_claude_sin_a_pedido_o_de_revisor_no_vale(tmp_path, quitar, poner):
    texto = PRUEBA.read_text(encoding="utf-8")
    assert quitar in texto
    ficha = tmp_path / "f.toml"
    ficha.write_text(texto.replace(quitar, poner), encoding="utf-8")
    assert any("Claude Code solo puede ser worker" in e for e in validar_ficha(ficha).errores)


def test_la_orden_no_da_comandos_ni_carga_configuraciones():
    orden = claude_code.orden_claude("claude")
    assert orden[orden.index("--tools") + 1] == "Read,Edit,Write,Glob,Grep"
    assert "--safe-mode" in orden and "--strict-mcp-config" in orden and "--bare" not in orden
    entorno = claude_code.entorno_claude({"PATH": "/x", "ANTHROPIC_API_KEY": "k", "ANTHROPIC_BASE_URL": "u",
                                          "CLAUDE_CODE_OAUTH_TOKEN": "t", "CLAUDE_CODE_USE_BEDROCK": "1"})
    assert entorno == {"PATH": "/x"}


@pytest.mark.parametrize("salida, codigo, estado", [
    ({"is_error": True, "result": "You've hit your session limit", "api_error_status": 429}, 1, "limite_cupo"),
    ({"is_error": True, "result": "Claude usage limit reached"}, 1, "limite_cupo"),
    ({"is_error": True, "result": "API Error: 500"}, 1, "error"),
    ({"is_error": False, "result": "hecho"}, 0, "terminada"),
])
def test_como_se_lee_la_respuesta(salida, codigo, estado):
    assert claude_code.leer_salida(json.dumps(salida), codigo)["estado"] == estado


@pytest.fixture
def puente_con_claude(tmp_path, monkeypatch):
    falso = tmp_path / "claude_falso.py"
    falso.write_text(FALSO, encoding="utf-8")
    monkeypatch.setattr(claude_code, "orden_claude", lambda programa: [sys.executable, str(falso)])
    monkeypatch.setenv("ANTHROPIC_API_KEY", "no-debe-llegar")
    carpeta = tmp_path / "laptop"
    carpeta.mkdir()
    corredor = claude_code.Corredor("claude", carpeta, puente._matar)
    servidor = puente.servidor_carpeta(0, carpeta, "clave", corredor.abortar, corredor)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{servidor.server_address[1]}"
    yield url, carpeta, corredor
    corredor.abortar()
    servidor.shutdown()
    servidor.server_close()


def test_de_la_pi_a_claude_y_de_vuelta(tmp_path, puente_con_claude):
    url, carpeta, _ = puente_con_claude
    local = tmp_path / "pi"
    (local / ".claude").mkdir(parents=True)
    (local / ".claude" / "settings.json").write_text("{}", encoding="utf-8")
    transporte, cliente = Transporte(url, "clave"), claude_code.ClienteClaude(url, "clave")
    enviados = transporte.enviar(local)
    r = cliente.correr_tarea("haz algo", "claude/sonnet", Limites(total_s=30, sondeo_s=0.05))
    assert (r.estado, r.texto) == ("terminada", "listo")
    assert tokens_de(r.mensajes) == {"entrada": 6, "salida": 229, "cache_lectura": 9245, "cache_escritura": 1807}
    transporte.recibir(local, enviados)
    assert (local / "hecho.txt").read_text(encoding="utf-8") == "visto .claude=False key=False"
    assert (local / ".claude" / "settings.json").exists(), "lo que se apartó vuelve a su sitio"
    assert cliente.abortar(r.sesion)


def test_si_tarda_demasiado_se_mata(tmp_path, puente_con_claude):
    url, _, corredor = puente_con_claude
    (tmp_path / "pi").mkdir()
    Transporte(url, "clave").enviar(tmp_path / "pi")
    r = claude_code.ClienteClaude(url, "clave").correr_tarea("ESPERA", "claude/sonnet",
                                                             Limites(total_s=0.3, sondeo_s=0.05))
    assert r.estado == "tiempo_agotado" and r.quieta_tras_abort is True and not corredor.ocupado()


def test_sin_la_clave_del_puente_no_se_arranca_nada(puente_con_claude):
    url, _, corredor = puente_con_claude
    assert claude_code.ClienteClaude(url, "otra").pedir("POST", "/claude", {"pedido": "x"})[0] == 401
    assert corredor.ident is None


# --- en el lote -------------------------------------------------------------
def con_claude(tmp_path, repo, paquete, claude, gratis=None, **extra):
    lote, _ = montar(tmp_path, repo, paquete, {}, revisar=revisar_con("aprobado"), **extra)
    gratis = gratis or SinCupo(tmp_path / "trabajo")
    lote.agentes["worker"] = [Agente("gratis", gratis, modelo="opencode/uno-free"),
                              Agente("claude", claude, modelo="claude/sonnet", a_pedido=True, nota="usa tu plan Pro")]
    return lote


def test_nunca_entra_solo_como_respaldo(tmp_path, repo, paquete):
    claude = Worker(tmp_path / "trabajo", ACCIONES)
    lote = con_claude(tmp_path, repo, paquete, claude)
    assert lote.correr() == "pausado" and not claude.llamadas
    assert lote.p.estado["pausa"]["evento"] == "pausa_por_cupo"


def test_elegido_hace_solo_la_tarea_en_curso(tmp_path, repo, paquete):
    class SinCupoUnaVez(Worker):
        veces = 0

        def correr_tarea(self, *a, **k):
            SinCupoUnaVez.veces += 1
            if SinCupoUnaVez.veces == 1:
                return ResultadoTarea("limite_cupo", motivo="cupo agotado", sesion="s", renueva=time.time() + 3600)
            return super().correr_tarea(*a, **k)

    canal = CanalDeToques("elegir", "agente1")
    claude = Worker(tmp_path / "trabajo", ACCIONES)
    lote = con_claude(tmp_path, repo, paquete, claude, SinCupoUnaVez(tmp_path / "trabajo", ACCIONES),
                      avisos=canal, sondeo_s=1.0, espera_respuesta_s=60.0, dormir=lambda s: None)
    assert lote.ejecutar() == "terminado"
    assert [t["agente_worker"] for t in lote.p.estado["tareas"]][:2] == ["claude", "gratis"]
    assert [x[0] for x in claude.llamadas] == ["T1"]
    assert not lote.p.estado.get("pedido") and not lote.p.estado.get("elegido")
    texto, _ = [(t, b) for t, b in canal.enviados if b][1]
    assert "a pedido, usa tu plan Pro" in texto


def test_si_claude_se_queda_sin_cupo_vuelve_a_los_gratuitos_y_no_cuenta_como_fallo(tmp_path, repo, paquete):
    gratis = Worker(tmp_path / "trabajo", ACCIONES)
    lote = con_claude(tmp_path, repo, paquete, SinCupo(tmp_path / "trabajo"), gratis)
    lote.iniciar()
    lote.p.estado["pedido"] = {"worker": "claude"}
    lote.p.guardar()
    assert lote.correr() == "terminado"
    assert set(estados(lote).values()) == {"aprobada"}
    assert [(x["de"], x["a"]) for x in registro(lote, "agente_cambiado")] == [("claude", "gratis")]
    assert all(not t["fallos"] for t in lote.p.estado["tareas"])


# --- modelo local a pedido --------------------------------------------------
MONITOR = PRUEBA.with_name("ficha-monitor.toml")


def test_el_modelo_local_es_a_pedido_y_lleva_sus_limites(tmp_path, monkeypatch):
    from capataz.cli import _agentes
    assert not validar_ficha(MONITOR).errores
    monkeypatch.setenv("HOME", str(tmp_path))
    clave = tmp_path / ".config" / "capataz" / "opencode_clave_worker"
    clave.parent.mkdir(parents=True)
    clave.write_text("a")
    clave.chmod(0o600)
    gratis, local = _agentes(MONITOR, ["pi-opencode-worker", "pi-local-worker"])
    assert not gratis.a_pedido and gratis.limites is None
    assert local.a_pedido and local.nota == "lento"
    assert (local.limites.total_s, local.limites.inactividad_s) == (240 * 60, 45 * 60)


def test_el_elegido_corre_con_sus_limites(tmp_path, repo, paquete):
    vistos = []

    class Mirando(Worker):
        def correr_tarea(self, texto, modelo, limites=None, *a, **k):
            vistos.append(limites)
            return super().correr_tarea(texto, modelo, limites, *a, **k)

    lote = con_claude(tmp_path, repo, paquete, Mirando(tmp_path / "trabajo", ACCIONES),
                      Worker(tmp_path / "trabajo", ACCIONES))
    lote.agentes["worker"][1].limites = Limites(total_s=7, inactividad_s=5)
    lote.iniciar()
    lote.p.estado["pedido"] = {"worker": "claude"}
    lote.p.guardar()
    assert lote.correr() == "terminado"
    assert [x.total_s for x in vistos] == [7]


def test_el_monitor_recibe_cuales_agentes_son_a_pedido():
    ficha = Path(__file__).resolve().parents[1] / "ejemplos" / "pi" / "ficha-monitor.toml"
    workers = equipo.equipo(ficha)["roles"]["worker"]
    assert [a["nombre"] for a in workers if a.get("a_pedido")] == ["pi-local-worker"]
    _, agentes = cli._quienes(ficha, ["pi-opencode-worker", "pi-local-worker"], [])
    assert [a.get("a_pedido", False) for a in agentes if a["rol"] == "worker"] == [False, True]


def test_la_pi_sabe_si_la_laptop_tiene_claude(tmp_path, puente_con_claude):
    url, _, _ = puente_con_claude
    assert claude_code.ClienteClaude(url, "clave").disponibilidad() == "disponible"
    assert claude_code.ClienteClaude(url, "otra").disponibilidad() == ""
    sin = puente.servidor_carpeta(0, tmp_path, "clave")
    threading.Thread(target=sin.serve_forever, daemon=True).start()
    cliente = claude_code.ClienteClaude(f"http://127.0.0.1:{sin.server_address[1]}", "clave")
    assert cliente.disponibilidad() == "sin_claude"
    sin.shutdown()
    sin.server_close()
    assert cliente.disponibilidad() == "apagado"
