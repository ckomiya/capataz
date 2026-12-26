"""Exámenes de modelos pedidos desde la web («Modelos» → «Examinar»).

La web solo deja una solicitud; el servicio capataz-examen la cumple con `scripts/prueba_worker.py` y
`scripts/prueba_revisor.py`, y guarda el resultado con su fecha. El examen de worker usa la carpeta de trabajo de la
Pi: un cerrojo hace que un lote que empiece mientras tanto espere, y el examen para al terminar la prueba en curso.
"""
from __future__ import annotations

import contextlib
import datetime
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from . import ajustes, consumo, sugerencia

MAX_MODELOS = 5
DIAS_APROBADO = 7   # «Examinar todo» no repite lo aprobado en estos días
FRENO = 2           # modelos seguidos «sin juicio» en una bolsa: se deja el resto de esa bolsa
VIGENCIA_S = 3600   # una solicitud más vieja no se cumple
AVISO_S = 3600      # cuánto se muestra cómo salió
TIPOS = ("worker", "revisor")
SCRIPTS = {"worker": "prueba_worker.py", "revisor": "prueba_revisor.py"}
PYTHON_PRUEBAS = "/srv/venv-worker/bin/python"
LIMITE_S = 4 * 3600
RAIZ = Path(__file__).resolve().parent.parent


def carpeta(casa: Path) -> Path:
    return Path(casa) / ".config" / "capataz" / "examenes"


def _leer(ruta: Path) -> dict:
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return datos if isinstance(datos, dict) else {}


def _escribir(ruta: Path, datos) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_name(ruta.name + ".tmp")
    temporal.write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temporal, ruta)


@contextlib.contextmanager
def cerrojo(casa: Path, esperar: bool = True, compartido: bool = False):
    """Dueño de la carpeta de trabajo de la Pi: un examen solo, o los lotes (`compartido`), que corren a la vez."""
    import fcntl  # solo Linux: la Pi (la laptop corre únicamente el puente)

    ruta = carpeta(casa) / "cerrojo"
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with ruta.open("a") as f:
        fcntl.flock(f, (fcntl.LOCK_SH if compartido else fcntl.LOCK_EX) | (0 if esperar else fcntl.LOCK_NB))
        yield


def candidatos(todas: dict[str, dict], catalogo: dict) -> dict[str, dict[str, tuple[str, str]]]:
    """{modelo: {tipo: (ficha, agente)}}: con qué agente de la Pi se puede examinar cada modelo."""
    res: dict[str, dict] = {}
    for ficha in sorted(todas, key=lambda n: (n != "ficha.toml", n)):
        listas = ((catalogo.get("proyectos") or {}).get(ficha) or {}).get("modelos") or {}
        for a in todas[ficha].get("agente", []):
            # los de Kilo también apagados: se examinan antes de decidir si vuelven
            if a.get("maquina") != "pi" or a.get("herramienta") not in ("opencode", "kilo") or (
                    a.get("estado") != "activo" and a.get("herramienta") != "kilo"):
                continue
            for tipo in TIPOS:
                if tipo in a.get("roles", []):
                    for m in listas.get(a["nombre"]) or []:
                        if ajustes.MODELO_VALIDO.fullmatch(str(m)):
                            res.setdefault(m, {}).setdefault(tipo, (ficha, a["nombre"]))
    return res


def pedir(casa: Path, modelos: list[str], tipos: list[str], todo: bool = False) -> str:
    """Deja la solicitud. Devuelve '' o por qué no."""
    tipos = [t for t in TIPOS if t in tipos]
    if not modelos or not tipos:
        return "Marca al menos un modelo y un examen."
    if len(modelos) > MAX_MODELOS and not todo:
        return f"Marca como mucho {MAX_MODELOS} modelos por vez."
    if (Path(casa) / "trabajo-pendiente.json").exists():
        return "Hay un lote en marcha en la Pi: espera a que termine."
    if en_curso(casa):
        return "Ya hay un examen en marcha."
    _escribir(carpeta(casa) / "solicitud.json", {"modelos": modelos, "tipos": tipos, "todo": todo, "hora": time.time()})
    return ""


def en_curso(casa: Path) -> str:
    """Qué se está examinando ahora; '' si nada."""
    if (carpeta(casa) / "solicitud.json").exists():
        return "Solicitud enviada, esperando…"
    estado = _leer(carpeta(casa) / "en_curso.json")
    if not estado:
        return ""
    try:
        with cerrojo(casa, esperar=False, compartido=True):   # un lote no cuenta como examen
            return ""   # el servicio murió a medias: no queda nada corriendo
    except (OSError, ImportError):
        return str(estado.get("texto") or "Examinando…")


def avance(casa: Path) -> dict | None:
    """{hechas, total, quedan_min (None hasta terminar la primera)} del examen en marcha."""
    estado = _leer(carpeta(casa) / "en_curso.json")
    try:
        hechas, total, inicio = int(estado["hechas"]), int(estado["total"]), float(estado["inicio"])
    except (KeyError, TypeError, ValueError):
        return None
    quedan = max(1, round((time.time() - inicio) / hechas * (total - hechas) / 60)) if hechas else None
    return {"hechas": hechas, "total": total, "quedan_min": quedan}


def resultados(casa: Path) -> dict:
    """{modelo: {tipo: {fecha, texto}}}."""
    return _leer(carpeta(casa) / "resultados.json")


def mensaje(casa: Path) -> str:
    """El último aviso, durante una hora."""
    datos = _leer(carpeta(casa) / "mensaje.json")
    try:
        viejo = time.time() - float(datos["hora"]) > AVISO_S
    except (KeyError, TypeError, ValueError):
        return ""
    return "" if viejo else str(datos.get("texto") or "")


def juicio(tipo: str, codigo: int, salida: str) -> str:
    """El resultado en pocas palabras. «sin juicio»: no dice nada del modelo (sin cupo, error, servidor caído)."""
    if tipo == "worker":
        fin = re.search(r"^Terminó: (\w+) en (\d+) s\.", salida, re.M)
        if fin is None or fin.group(1) != "terminada" or codigo not in (0, 1):
            return "sin juicio"
        return f"aprobó ({fin.group(2)} s)" if codigo == 0 else "no aprobó"
    nota = re.search(r"^Resultado: (\d+) de (\d+) correctos \((\d+) casos\)", salida, re.M)
    if nota is None or nota.group(2) == "0":
        return "sin juicio"
    bien, juzgados, casos = (int(x) for x in nota.groups())
    return f"{bien} de {juzgados}" + (f" ({casos - juzgados} sin juicio)" if juzgados < casos else "")


def _examinar(tipo: str, ficha: Path, agente: str, modelo: str, correr, apagado: bool = False) -> str:
    orden = [sys.executable, "-u", str(RAIZ / "scripts" / SCRIPTS[tipo]), "--ficha", str(ficha), "--agente", agente,
             "--modelo", modelo, "--python", PYTHON_PRUEBAS] + (["--cualquiera"] if apagado else [])
    try:
        r = correr(orden, cwd=str(RAIZ), capture_output=True, check=False, timeout=LIMITE_S)
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"ERROR  {e.__class__.__name__}", flush=True)
        return "sin juicio"
    salida = r.stdout.decode("utf-8", "replace")
    print(salida + r.stderr.decode("utf-8", "replace"), flush=True)   # al diario, para ver por qué
    return juicio(tipo, r.returncode, salida)


def _al_dia(hechos: dict, modelo: str, tipo: str, hoy: datetime.date) -> bool:
    """Juzgado hoy, o aprobado hace pocos días. Un «sin juicio» se vuelve a intentar."""
    r = (hechos.get(modelo) or {}).get(tipo)
    if not isinstance(r, dict) or r.get("texto") == "sin juicio":
        return False
    try:
        dias = (hoy - datetime.date.fromisoformat(str(r.get("fecha")))).days
    except ValueError:
        return False
    aprobo = (sugerencia.segundos_worker(hechos, modelo) is not None if tipo == "worker"
              else sugerencia.aprobo_revisor(hechos, modelo))
    return dias == 0 or (aprobo and 0 < dias < DIAS_APROBADO)


def openrouter_al_tope(cuenta: Path) -> bool:
    """El contador de hoy (día UTC) llegó a su límite. Sin dato de hoy no se frena."""
    datos = _leer(Path(cuenta))
    try:
        usados, limite, hora = int(datos["usados"]), int(datos["limite"]), float(datos["hora"])
    except (KeyError, TypeError, ValueError):
        return False
    return int(hora // 86400) == int(time.time() // 86400) and usados >= limite


def planear(modelos: list[str], tipos: list[str], disponibles: dict, hechos: dict, hoy: datetime.date, todo: bool,
            bolsas: dict, cuenta: Path) -> list[tuple[str, str]]:
    """Las pruebas (modelo, tipo) que se harían ahora."""
    pruebas = [(m, t) for m in (sorted(modelos) if todo else modelos[:MAX_MODELOS]) for t in TIPOS
               if t in tipos and t in disponibles.get(m, {})]
    if not todo:
        return pruebas
    tope = openrouter_al_tope(cuenta)
    return [(m, t) for m, t in pruebas if not _al_dia(hechos, m, t, hoy)
            and not (tope and sugerencia.bolsa_de(m, bolsas) == "openrouter")]


def cumplir(casa: Path, carpeta_fichas: Path, todas: dict[str, dict], catalogo: dict, correr=subprocess.run,
            hoy: datetime.date | None = None, cuenta: Path = consumo.ARCHIVO) -> str:
    """Cumple la solicitud pendiente, si hay. Devuelve lo que se le muestra a Chris."""
    ruta = carpeta(casa) / "solicitud.json"
    pedido = _leer(ruta)
    existia = ruta.exists()
    ruta.unlink(missing_ok=True)   # antes de correr: si algo falla, no se repite sola
    if not existia:
        return ""
    if time.time() - float(pedido.get("hora") or 0) > VIGENCIA_S:
        return _decir(casa, "La solicitud de examen era vieja y no se cumplió.")
    disponibles = candidatos(todas, catalogo)
    todo = pedido.get("todo") is True
    modelos = list(pedido.get("modelos") or [])
    hoy = hoy or datetime.date.today()
    bolsas = sugerencia.leer_bolsas(carpeta_fichas)
    pruebas = planear(modelos, pedido.get("tipos") or [], disponibles, resultados(casa), hoy, todo, bolsas, cuenta)
    if todo and not pruebas:
        return _decir(casa, f"Nada que examinar: lo aprobado en los últimos {DIAS_APROBADO} días y lo juzgado hoy "
                            "no se repite, y OpenRouter no se toca si llegó a su tope.")
    total, pendientes = len(pruebas), list(pruebas)
    hechas, parado, frenos, seguidos, notas, inicio = 0, "", [], {}, {}, time.time()
    with cerrojo(casa):
        try:
            while pendientes:
                if (Path(casa) / "trabajo-pendiente.json").exists():
                    parado = " Se paró porque empezó un lote."
                    break
                modelo, tipo = pendientes.pop(0)
                bolsa = sugerencia.bolsa_de(modelo, bolsas)
                if todo and bolsa == "openrouter" and openrouter_al_tope(cuenta):
                    pendientes = [p for p in pendientes if sugerencia.bolsa_de(p[0], bolsas) != bolsa]
                    frenos.append(" OpenRouter llegó a su tope de hoy: se dejó el resto.")
                    continue
                _escribir(carpeta(casa) / "en_curso.json",
                          {"texto": f"Examinando {modelo} como {tipo} ({hechas + 1} de {hechas + len(pendientes) + 1})…",
                           "hechas": hechas, "total": hechas + len(pendientes) + 1, "inicio": inicio})
                ficha, agente = disponibles[modelo][tipo]
                apagado = any(a.get("nombre") == agente and a.get("estado") != "activo"
                              for a in todas[ficha].get("agente", []))
                texto = _examinar(tipo, Path(carpeta_fichas) / ficha, agente, modelo, correr, apagado)
                todos = resultados(casa)
                todos.setdefault(modelo, {})[tipo] = {"fecha": hoy.isoformat(), "texto": texto}
                notas.setdefault(modelo, []).append(f"{tipo} {texto}")
                _escribir(carpeta(casa) / "resultados.json", todos)
                hechas += 1
                if texto == "sin juicio":   # cuenta modelos, no pruebas: uno roto no frena a los demás
                    seguidos.setdefault(bolsa, set()).add(modelo)
                else:
                    seguidos.pop(bolsa, None)
                resto = [p for p in pendientes if sugerencia.bolsa_de(p[0], bolsas) != bolsa]
                if todo and len(seguidos.get(bolsa, ())) >= FRENO and len(resto) < len(pendientes):
                    pendientes = resto
                    nombre = bolsas["bolsas"].get(bolsa, {}).get("nombre") or bolsa
                    frenos.append(f" Bolsa {nombre}: {FRENO} modelos seguidos «sin juicio», se dejó el resto.")
        finally:
            (carpeta(casa) / "en_curso.json").unlink(missing_ok=True)
    como = "".join(f" {m.split('/', 1)[-1]}: {', '.join(n)}." for m, n in notas.items())
    return _decir(casa, f"Examen terminado: {hechas} de {total} pruebas.{parado}{''.join(frenos)}{como}")


def _decir(casa: Path, texto: str) -> str:
    _escribir(carpeta(casa) / "mensaje.json", {"texto": f"{time.strftime('%H:%M')} · {texto}", "hora": time.time()})
    return texto
