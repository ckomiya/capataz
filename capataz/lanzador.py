"""Ejecutar un lote desde la web: la web deja una solicitud y este servicio la cumple con `scripts/pi/lanzar.sh`.

La web no tiene acceso a internet ni ejecuta nada. Este servicio trae la rama principal y las ramas de lote de cada
proyecto, escribe `catalogo.json` (lo que la web muestra) y atiende las solicitudes. También pregunta a cada servidor
OpenCode qué modelos ofrece, para marcar en la web el agente cuyo modelo ya no está (no manda tareas ni gasta cupo).
Antes de lanzar vuelve a mirar
las reglas entre lotes, sin IA:

- un lote con «Depende de lote» espera a que esos lotes estén fusionados en la rama principal;
- un lote que comparte archivos con otro que está corriendo, detenido o sin fusionar, espera.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import time
from pathlib import Path

from .comun import normalizar
from .escucha import _PENDIENTE, a_medias, reanudar
from .ficha import HERRAMIENTAS
from .opencode_api import ErrorApi, cliente_desde_ficha
from .paquete import RE_TAREA, _cabecera_y_secciones, _lista, lotes_previos
from .servicio import marca_detener
from .web_config import fichas, nombre_maquina
from . import ajustes

RE_LOTE = re.compile(r"L-[A-Za-z0-9._-]{1,30}")
CADA_CATALOGO_S = 60
CADA_SOLICITUD_S = 5
VIGENCIA_S = 300    # una solicitud más vieja no se cumple: el servicio pudo estar apagado
OCUPAN = ("corriendo", "en pausa", "detenido", "sin fusionar")   # sus archivos están tomados


def carpeta(casa: Path) -> Path:
    return Path(casa) / ".config" / "capataz" / "lanzador"


def _leer_json(ruta: Path, defecto):
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return defecto


def _escribir_json(ruta: Path, datos) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_name(ruta.name + ".tmp")
    temporal.write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temporal, ruta)


def pedir(casa: Path, accion: str, ficha: str, lote: str, worker: str = "") -> None:
    """Lo único que hace la web: dejar la solicitud."""
    nombre = f"{int(time.time())}-{secrets.token_hex(4)}.json"
    _escribir_json(carpeta(casa) / "solicitudes" / nombre,
                   {"accion": accion, "ficha": ficha, "lote": lote, "worker": worker, "hora": time.time()})


def solicitudes(casa: Path) -> list[Path]:
    return sorted((carpeta(casa) / "solicitudes").glob("*.json"))


def en_curso(casa: Path) -> bool:
    """¿Queda algo por mostrar? Vale hasta que el catálogo ya refleja la solicitud."""
    for ruta in (carpeta(casa) / "solicitudes").glob("*"):
        try:
            if ruta.suffix in (".json", ".curso") and time.time() - ruta.stat().st_mtime <= VIGENCIA_S:
                return True
        except OSError:
            pass   # el servicio la acaba de borrar
    return False


# --- lo que hay en cada proyecto -------------------------------------------------------------------------
def _git(clon: Path, *args: str, env: dict | None = None) -> tuple[int, str]:
    try:
        r = subprocess.run(["git", "-C", str(clon), *args], capture_output=True, check=False, timeout=120,
                           env={**os.environ, **(env or {})})
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""
    return r.returncode, r.stdout.decode("utf-8", "replace")


def traer(clon: Path, proyecto: dict) -> bool:
    rama, llave = str(proyecto["rama_principal"]), os.path.expanduser(str(proyecto["clave_ssh_archivo"]))
    ssh = f"ssh -o BatchMode=yes -o ConnectTimeout=10 -i {llave} -o IdentitiesOnly=yes"   # sin GitHub, la web no espera
    codigo, _ = _git(clon, "fetch", "--quiet", "--prune", str(proyecto["remoto"]),
                     f"+refs/heads/{rama}:refs/remotes/origin/{rama}", "+refs/heads/lote-*:refs/remotes/origin/lote-*",
                     env={"GIT_SSH_COMMAND": ssh})
    return codigo == 0


def _lote(clon: Path, rama: str, ident: str) -> dict:
    """Tareas, archivos y dependencias de `lotes/<ident>` tal como están en la rama principal."""
    base = f"origin/{rama}:lotes/{ident}"
    _, lista = _git(clon, "ls-tree", "--name-only", base)
    tareas, archivos, depende = [], set(), []
    for nombre in sorted((n for n in lista.split() if RE_TAREA.match(n)),
                         key=lambda n: int(RE_TAREA.match(n).group(1))):
        _, texto = _git(clon, "show", f"{base}/{nombre}")
        lineas = texto.lstrip("\ufeff").splitlines()
        campos, _ = _cabecera_y_secciones(lineas)
        tareas.append(lineas[0].lstrip("# ").strip() if lineas else nombre)
        archivos.update(a.removeprefix("./") for a in _lista(campos.get("archivos", "")) if normalizar(a) != "ninguno")
    codigo, texto = _git(clon, "show", f"{base}/lote.md")
    if codigo == 0:
        depende = lotes_previos(_cabecera_y_secciones(texto.lstrip("\ufeff").splitlines())[0])
    return {"id": ident, "tareas": tareas, "archivos": sorted(archivos), "depende": depende}


def _en_la_rama(clon: Path, rama: str, ident: str, fusiones: list[str], propios: set[str]) -> str:
    """'fusionado', 'sin fusionar', 'sin cambios' o '' (nunca se corrió)."""
    if any(s.endswith(f"/lote-{ident}") for s in fusiones):
        return "fusionado"
    for ref in (f"refs/remotes/origin/lote-{ident}", f"refs/heads/lote-{ident}"):
        codigo, punta = _git(clon, "rev-parse", "--verify", "--quiet", ref)
        if codigo:
            continue
        if _git(clon, "merge-base", "--is-ancestor", ref, f"origin/{rama}")[0]:
            return "sin fusionar"
        # Una punta que ya está en la línea principal no trae trabajo propio: no es una fusión.
        return "sin cambios" if punta.strip() in propios else "fusionado"
    return ""


def _pendientes(casa: Path, repo: str) -> tuple[dict[str, str], dict[str, str]]:
    """({lote: situación}, {dev: lote que tiene pendiente}) a partir de los archivos de `lanzar.sh`."""
    situaciones: dict[str, str] = {}
    ocupadas: dict[str, str] = {}
    nombres = sorted(x.name for x in Path(casa).glob("trabajo-pendiente*"))
    for nombre in sorted(nombres, key=lambda n: bool((m := _PENDIENTE.fullmatch(n)) and not m.group(2))):
        m = _PENDIENTE.fullmatch(nombre)
        if not m or m.group(2) == ".durmiendo":
            continue
        args = _leer_json(Path(casa) / nombre, {}).get("args") or []
        try:
            lote, suyo = Path(args[0]).name, Path(args[args.index("--repo") + 1]).name
        except (IndexError, ValueError, TypeError):
            continue
        if not m.group(2):
            ocupadas[m.group(1) or "pi"] = lote
        if suyo == repo:
            if m.group(2):
                situaciones[lote] = "detenido"
            else:
                situaciones[lote] = "en pausa" if (Path(casa) / f"{nombre}.durmiendo").exists() else "corriendo"
    return situaciones, ocupadas


def _pendiente_de(casa: Path, repo: str, ident: str) -> Path | None:
    """El archivo pendiente con que corre ese lote de ese proyecto."""
    for ruta in sorted(Path(casa).glob("trabajo-pendiente*.json")):
        args = _leer_json(ruta, {}).get("args") or []
        try:
            if Path(args[0]).name == ident and Path(args[args.index("--repo") + 1]).name == repo:
                return ruta
        except (IndexError, ValueError, TypeError):
            continue
    return None


def _a_medias_de(casa: Path, repo: str, ident: str) -> list:
    """Lo que `/reanudar` ofrecería de ese lote, del más antiguo al más reciente."""
    res = []
    for dato in a_medias(casa):
        args = _leer_json(dato.archivo, {}).get("args") or []
        try:
            if Path(args[0]).name == ident and Path(args[args.index("--repo") + 1]).name == repo:
                res.append(dato)
        except (IndexError, ValueError, TypeError):
            continue
    return sorted(res, key=lambda x: x.archivo.stat().st_mtime if x.archivo.exists() else 0)


def bloqueo(lote: dict, todos: list[dict]) -> str:
    """'' si se puede lanzar; si no, por qué espera."""
    estados = {x["id"]: x["estado"] for x in todos}
    faltan = [d for d in lote["depende"] if estados.get(d) != "fusionado"]
    if faltan:
        return f"Espera a {', '.join(faltan)}: depende de {'él' if len(faltan) == 1 else 'ellos'} y falta fusionar."
    for otro in todos:
        comunes = sorted(set(lote["archivos"]) & set(otro["archivos"]))
        if otro["id"] != lote["id"] and otro["estado"] in OCUPAN and comunes:
            resto = f" y {len(comunes) - 3} más" if len(comunes) > 3 else ""
            return f"Espera a {otro['id']} ({otro['estado']}): comparten {', '.join(comunes[:3])}{resto}."
    return ""


def _con_worker(datos: dict) -> set[str]:
    return {str(a.get("maquina")) for a in datos["agente"]
            if a.get("estado") == "activo" and not a.get("a_pedido") and "worker" in a.get("roles", [])
            and a.get("herramienta") in ("opencode", "kilo", "claude")}


def fichas_por_maquina(todas: dict[str, dict], nombre: str) -> dict[str, str]:
    """{máquina: ficha con que se lanza en ella}. Vale la elegida y, para las máquinas que le faltan, otra ficha del
    mismo repositorio (gastos-exp usa `ficha-prueba-laptop.toml` para la laptop)."""
    remoto = todas[nombre]["proyecto"].get("remoto")
    res = {m: nombre for m in _con_worker(todas[nombre])}
    for otra, datos in todas.items():
        if datos["proyecto"].get("remoto") == remoto:
            for m in _con_worker(datos):
                res.setdefault(m, otra)
    return dict(sorted(res.items(), key=lambda par: (par[0] != "pi", par[0])))


def proyecto_de(datos: dict, casa: Path, traer_antes: bool = True, maquinas=None) -> dict:
    """La parte del catálogo de una ficha (ya con los ajustes encima)."""
    proyecto = datos["proyecto"]
    maquinas = list(maquinas) if maquinas is not None else sorted(_con_worker(datos), key=lambda m: (m != "pi", m))
    principal = next((str(a.get("maquina")) for a in datos["agente"]
                      if a.get("estado") == "activo" and not a.get("a_pedido") and "worker" in a.get("roles", [])), "")
    res = {"proyecto": str(proyecto.get("nombre")), "maquinas": maquinas, "principal": principal, "ocupadas": {},
           "lotes": [], "aviso": ""}
    clon = Path(os.path.expanduser(str(proyecto.get("clon") or "")))
    if not proyecto.get("clon") or not clon.is_dir():
        res["aviso"] = "Falta la copia del proyecto en la cuenta del capataz."
        return res
    rama = str(proyecto.get("rama_principal") or "main")
    if traer_antes and not traer(clon, proyecto):
        res["aviso"] = "No se pudo traer lo último de GitHub: puede faltar información."
    _, lista = _git(clon, "ls-tree", "--name-only", f"origin/{rama}:lotes")
    _, fusiones = _git(clon, "log", "--merges", "--format=%s", f"origin/{rama}")
    _, linea = _git(clon, "rev-list", "--first-parent", f"origin/{rama}")
    situaciones, res["ocupadas"] = _pendientes(casa, clon.name)
    descartados = set(_leer_json(carpeta(casa) / "descartados.json", []))
    for ident in sorted((n for n in lista.split() if RE_LOTE.fullmatch(n)), key=_orden):
        lote = _lote(clon, rama, ident)
        en_rama = _en_la_rama(clon, rama, ident, fusiones.splitlines(), set(linea.split()))
        estado = "fusionado" if en_rama == "fusionado" else situaciones.get(ident) or en_rama or "pendiente"
        if estado in ("detenido", "sin fusionar", "pendiente") and f"{clon.name}/{ident}" in descartados:
            estado = "descartado"
        res["lotes"].append({**lote, "estado": estado, "bloqueo": ""})
    for lote in res["lotes"]:
        if lote["estado"] == "pendiente":
            lote["bloqueo"] = bloqueo(lote, res["lotes"]) if lote["tareas"] else "No se pudieron leer sus tareas."
    return res


def _orden(ident: str):
    return [(0, int(p)) if p.isdigit() else (1, p) for p in re.split(r"(\d+)", ident) if p]


def _fichas(carpeta_fichas: Path) -> dict[str, dict]:
    actuales = ajustes.leer()
    return {n: ajustes.aplicar(d, n, actuales) for n, d in fichas(carpeta_fichas).items()}


def _workers(carpeta_fichas: Path, ficha: str) -> list[dict]:
    """Los workers del proyecto, para elegir al lanzar: nombre y máquina de su principal."""
    from . import equipos  # aquí: equipos usa este módulo
    return [{"nombre": w["nombre"], "maquina": w["maquina"]}
            for w in equipos.workers_de(fichas(carpeta_fichas), ajustes.leer(), ficha)]


def modelos_del_servidor(ruta_ficha: Path, agente: str) -> set[str] | None:
    """Lo que ofrece hoy el servidor de ese agente; None si no se pudo preguntar (sin datos, no «no disponible»)."""
    try:
        return set(cliente_desde_ficha(ruta_ficha, agente, cualquiera=True)[0].listar_modelos())
    except (ErrorApi, OSError, ValueError, KeyError, TypeError):
        return None


def de_pago(casa: Path) -> set[str]:
    """Proveedores de pago dados de alta en la Pi (los anota el script de alta; aquí no hay claves)."""
    datos = _leer_json(Path(casa) / ".config" / "capataz" / "de_pago.json", [])
    return {str(x) for x in datos} if isinstance(datos, list) else set()


def sin_modelo(ruta_ficha: Path, datos: dict, vistos: dict) -> list[str]:
    """Agentes (sin contar los retirados) cuyo modelo fijo ya no figura en su servidor."""
    res = []
    for a in datos.get("agente", []):
        if a.get("herramienta") not in HERRAMIENTAS or not a.get("modelo"):
            continue
        servidor = str(a.get("api"))
        if vistos.get(servidor) is None:
            vistos[servidor] = modelos_del_servidor(ruta_ficha, a["nombre"])
        if a.get("estado") == "activo" and vistos[servidor] is not None and a["modelo"] not in vistos[servidor]:
            res.append(a["nombre"])
    return res


def estado_claude(carpeta_fichas: Path, crudas: dict[str, dict]) -> dict[str, str]:
    """{máquina: disponibilidad de Claude Code}, preguntando a su puente; sin respuesta clara no se anota."""
    res: dict[str, str] = {}
    for nombre, datos in crudas.items():
        for a in datos.get("agente", []):
            maquina = str(a.get("maquina"))
            if a.get("herramienta") != "claude" or maquina in res:
                continue
            try:
                cliente = cliente_desde_ficha(Path(carpeta_fichas) / nombre, a["nombre"], cualquiera=True)[0]
                estado = cliente.disponibilidad()
            except (ErrorApi, OSError, ValueError, KeyError, TypeError):
                continue
            if estado:
                res[maquina] = estado
    return res


def refrescar(carpeta_fichas: Path, casa: Path, traer_antes: bool = True) -> None:
    anterior = _leer_json(carpeta(casa) / "catalogo.json", {})
    todas = _fichas(carpeta_fichas)
    proyectos = {n: proyecto_de(d, casa, traer_antes, fichas_por_maquina(todas, n)) for n, d in todas.items()}
    for n in proyectos:
        proyectos[n]["workers"] = _workers(carpeta_fichas, n)
    vistos: dict = {}
    crudas = fichas(carpeta_fichas)   # sin ajustes: sus servidores, aunque el agente esté quitado del proyecto
    for n, d in crudas.items():
        sin_modelo(Path(carpeta_fichas) / n, d, vistos)
    for n, d in todas.items():
        proyectos[n]["sin_modelo"] = sin_modelo(Path(carpeta_fichas) / n, d, vistos)
        proyectos[n]["modelos"] = {a["nombre"]: sorted(vistos[str(a.get("api"))])
                                   for a in [*crudas.get(n, {}).get("agente", []), *d["agente"]]
                                   if a.get("herramienta") in HERRAMIENTAS and vistos.get(str(a.get("api")))}
    _escribir_json(carpeta(casa) / "catalogo.json",
                   {"hora": time.time(), "proyectos": proyectos, "mensaje": anterior.get("mensaje", ""),
                    "de_pago": sorted(de_pago(casa)), "claude": estado_claude(carpeta_fichas, crudas)})


# --- cumplir una solicitud -------------------------------------------------------------------------------
def cumplir(solicitud: dict, carpeta_fichas: Path, casa: Path, pizarras: Path, correr=subprocess.run) -> str:
    """Lo que se le muestra a Chris. Nada de la solicitud llega a la orden sin estar en las fichas y en el lote."""
    accion, nombre, ident = (str(solicitud.get(k, "")) for k in ("accion", "ficha", "lote"))
    elegido = str(solicitud.get("worker", ""))
    if time.time() - float(solicitud.get("hora") or 0) > VIGENCIA_S:
        return f"La solicitud de {ident[:40]} era vieja y no se cumplió. Vuelve a pedirla."
    todas = _fichas(carpeta_fichas)
    datos = todas.get(nombre)
    if datos is None or not RE_LOTE.fullmatch(ident):
        return "Solicitud no válida."
    proyecto = proyecto_de(datos, casa, maquinas=fichas_por_maquina(todas, nombre))
    lote = next((x for x in proyecto["lotes"] if x["id"] == ident), None)
    if lote is None:
        return f"{ident} no está en la rama principal de {proyecto['proyecto']}."
    repo = Path(os.path.expanduser(str(datos["proyecto"]["clon"]))).name
    if accion == "descartar":
        if lote["estado"] not in ("detenido", "sin fusionar"):
            return f"{ident} está {lote['estado']}: no hay nada que descartar."
        ruta = carpeta(casa) / "descartados.json"
        _escribir_json(ruta, sorted({*_leer_json(ruta, []), f"{repo}/{ident}"}))
        return f"{ident} ya no retiene sus archivos. Su rama no se borró."
    if accion == "detener":
        pendiente = _pendiente_de(casa, repo, ident)
        if pendiente is None:
            return f"{ident} no está corriendo: no hay nada que detener."
        marca_detener(pendiente).touch()
        return f"Se pidió detener {ident}. En unos segundos queda detenido; se continúa con «Reanudar»."
    if accion == "reanudar":
        suyos = _a_medias_de(casa, repo, ident)
        if not suyos:
            return f"{ident} no tiene nada que reanudar."
        return reanudar(casa, suyos[-1].dato)
    if accion != "ejecutar":
        return "Solicitud no válida."
    if proyecto["aviso"]:
        return f"No se lanzó {ident}. {proyecto['aviso']}"
    if lote["estado"] != "pendiente":
        return f"No se lanzó {ident}: está {lote['estado']}."
    if lote["bloqueo"]:
        return f"No se lanzó {ident}. {lote['bloqueo']}"
    worker = next((w for w in _workers(carpeta_fichas, nombre) if w["nombre"] == elegido), None)
    if worker is None:
        return f"No se lanzó {ident}: ese proyecto no tiene ese worker."
    dev = str(worker["maquina"])
    if dev in proyecto["ocupadas"]:
        return (f"No se lanzó {ident}: {elegido} está ocupado, {nombre_maquina(dev)} ya tiene el lote "
                f"{proyecto['ocupadas'][dev]}.")
    raiz = Path(__file__).resolve().parent.parent
    ficha = os.path.relpath(Path(carpeta_fichas) / nombre, raiz)
    try:
        r = correr(["sh", str(raiz / "scripts" / "pi" / "lanzar.sh"), str(Path(pizarras) / f"{repo}-{ident}"), ident],
                   cwd=str(raiz), env={**os.environ, "FICHA": ficha, "WORKER": elegido, "SUBIR": "1"},
                   capture_output=True, check=False, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"No se pudo lanzar {ident} ({e.__class__.__name__})."
    if r.returncode:
        salida = (r.stdout + r.stderr).decode("utf-8", "replace").strip().splitlines()
        return f"No se lanzó {ident}: {salida[-1][:300] if salida else 'lanzar.sh falló'}"
    return f"{ident} lanzado con {elegido}. Míralo en el monitor."


def atender_una(ruta: Path, carpeta_fichas: Path, casa: Path, pizarras: Path, correr=subprocess.run) -> str:
    """Cumple la solicitud y actualiza el catálogo. Mientras tanto queda como `.curso`, para que la web espere."""
    apartada = ruta.with_suffix(".curso")   # ya no es «*.json»: si algo falla, no se repite sola
    ruta.replace(apartada)
    solicitud = _leer_json(apartada, {})
    try:
        mensaje = cumplir(solicitud, carpeta_fichas, casa, pizarras, correr)
    except (OSError, ValueError, KeyError, TypeError) as e:
        mensaje = f"No se pudo cumplir la solicitud ({e.__class__.__name__})."
    catalogo = _leer_json(carpeta(casa) / "catalogo.json", {})
    catalogo["mensaje"] = f"{time.strftime('%H:%M')} · {mensaje}"
    _escribir_json(carpeta(casa) / "catalogo.json", catalogo)
    try:   # el mensaje y el estado de los lotes llegan juntos a la web
        refrescar(carpeta_fichas, casa)
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(f"ERROR  {e.__class__.__name__}: {e}", flush=True)
    apartada.unlink(missing_ok=True)
    return mensaje


def servir(carpeta_fichas: Path, casa: Path, pizarras: Path, dormir=time.sleep) -> None:
    proximo = 0.0
    while True:
        try:
            for ruta in solicitudes(casa):
                print(atender_una(ruta, carpeta_fichas, casa, pizarras), flush=True)
            if time.time() >= proximo:
                refrescar(carpeta_fichas, casa)
                proximo = time.time() + CADA_CATALOGO_S
        except (OSError, ValueError, KeyError, TypeError) as e:
            print(f"ERROR  {e.__class__.__name__}: {e}", flush=True)
            proximo = time.time() + CADA_CATALOGO_S
        dormir(CADA_SOLICITUD_S)
