"""Lee y valida ficha.toml y reglas.toml (formatos de T3, reglas de claves y red de T7)."""
from __future__ import annotations

import re
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

from . import ajustes
from .comun import Resultado, buscar_claves, revisar_tabla

S = ("str", True, None, None)  # atajo: texto obligatorio

ESQ_PROYECTO = {
    "nombre": S,
    "etapa": ("str", True, ("mvp", "crecimiento", "mantenimiento"), None),
    "criticidad": ("str", True, ("prototipo", "critico"), None),
    "prioridad": ("str", True, ("cuota", "rapidez"), None),
    "cuota_max_lote": ("int", True, None, 1),
    "proveedores_permitidos": ("lista", True, None, None),
    "rama_principal": S,
    "hogar_control": S,
    # Para lanzar lotes en la Pi (scripts/pi/lanzar.sh). Las rutas con ~ son del usuario capataz.
    "remoto": ("str", False, None, None),             # git@github.com:dueño/repo.git
    "clon": ("str", False, None, None),               # copia del proyecto que usa el capataz
    "clave_ssh_archivo": ("str", False, None, None),  # la ruta de la llave de ese repositorio, nunca la llave
}
ESQ_MAQUINA = {
    "nombre": S,
    "sistema": ("str", True, ("linux", "windows", "macos"), None),
    "ram_gb": ("num", False, None, 0),
    "ram_libre_gb": ("num", False, None, 0),
    "disco_libre_gb": ("num", False, None, 0),
    "disponibilidad": ("str|lista", True, None, None),
}
# Kilo trae el mismo servidor HTTP que OpenCode: se maneja igual.
HERRAMIENTAS = ("opencode", "kilo")
# «a_pedido»: un worker que nunca es principal ni respaldo; trabaja cuando Chris lo elige. Claude Code solo va así.
A_PEDIDO = "claude"

ESQ_AGENTE = {
    "nombre": S,
    "maquina": S,
    "herramienta": ("str", True, (*HERRAMIENTAS, A_PEDIDO), None),
    "roles": ("lista", True, None, None),
    "estado": ("str", True, ("activo", "retirado"), None),
    "prueba_minima": ("str", False, None, None),
    "api": ("str", False, None, None),
    "api_archivos": ("str", False, None, None),       # solo con puente: el worker está en otra máquina
    "clave_api_archivo": ("str", False, None, None),
    "carpeta_trabajo": ("str", False, None, None),
    "alias": ("str", False, None, None),              # nombre para mostrar en avisos y en el monitor
    "version_opencode": ("str", False, None, None),
    "vpn": ("bool", False, None, None),
    "a_pedido": ("bool", False, None, None),          # solo si se elige por Telegram (Claude Code, modelo local)
    "tarea_max_min": ("int", False, None, 1),         # límites propios del worker; si faltan, los de reglas.toml
    "inactividad_max_min": ("int", False, None, 1),
    "modelo": ("str", False, None, None),             # modelo propio: este agente no usa los del lote
}
ESQ_MODELO = {
    "id": S,
    "grupo_cupo": S,
    "gratuito": ("bool", True, None, None),
    "aprobado": ("bool", True, None, None),
    "roles": ("lista", True, None, None),
}
ESQ_LIDER = {   # opcional: quién planifica y cierra. Solo se muestra; el capataz no lo lanza ni lo vigila
    "herramienta": S,
    "maquina": S,
    "sistema": ("str", True, ("linux", "windows", "macos"), None),
}
ESQ_AVISOS = {
    "canal": ("str", True, ("telegram", "archivo"), None),
    "token_archivo": ("str", False, None, None),
    "chat_id": ("int", False, None, None),            # el chat de Telegram al que se le habla (E4); solo ese chat manda
    "chat_id_archivo": ("str", False, None, None),    # o la ruta de un archivo con ese número, para no ponerlo en el repo
}
ROLES = ("worker", "revisor")

ESQ_TIEMPOS = {
    "worker_max_min": ("int", True, None, 1),
    "revisor_max_min": ("int", True, None, 1),
    "inactividad_max_min": ("int", True, None, 1),
}
ESQ_UMBRALES = {
    "cuota_vs_claude_solo": ("num", True, None, 0.01),
    "minutos_chris": ("int", True, None, 1),
    "defectos_a_main": ("int", True, None, 0),
}
ESQ_ESCALADO = {"fallos_para_escalar": ("int", True, None, 1)}
ESQ_CUPO = {"frases": ("lista", True, None, None)}
ESQ_WORKER = {"comandos_permitidos": ("lista", False, None, None), "usuario_pruebas": ("str", False, None, None)}

# Un patrón de comando que contenga esto podría dejar pasar un segundo comando (V5b solo probó ; && $()).
PROHIBIDO_EN_PATRON = re.compile(r"[;&|<>`$\n\r(){}\\]")


def leer_toml(ruta: Path, res: Resultado, con_ajustes: dict | None = None):
    """Devuelve el contenido del TOML o None (con el error anotado).

    Una ficha sale con los ajustes de la web de configuración encima (`con_ajustes`, o los guardados).
    """
    try:
        with open(ruta, "rb") as f:
            datos = tomllib.load(f)
        if "agente" not in datos:
            return datos
        try:
            return ajustes.aplicar(datos, Path(ruta).name, ajustes.leer() if con_ajustes is None else con_ajustes)
        except (ValueError, AttributeError, TypeError) as e:
            res.error(ruta.name, f"los ajustes guardados no sirven ({ajustes.ruta()}): {e}")
            return None
    except FileNotFoundError:
        res.error(ruta.name, f"no existe ({ruta})")
    except tomllib.TOMLDecodeError as e:
        res.error(ruta.name, f"TOML inválido: {e}")
    except (OSError, UnicodeDecodeError) as e:
        res.error(ruta.name, f"no se pudo leer: {e.__class__.__name__}")
    return None


def _secciones(datos: dict, nombre: str, minimo: int, res: Resultado, donde: str) -> list:
    valor = datos.get(nombre)
    if valor is None:
        res.error(donde, f"falta [[{nombre}]] (al menos {minimo})")
        return []
    if not isinstance(valor, list) or not all(isinstance(x, dict) for x in valor):
        res.error(donde, f"«{nombre}» debe escribirse como [[{nombre}]]")
        return []
    if len(valor) < minimo:
        res.error(donde, f"falta [[{nombre}]] (al menos {minimo})")
    return valor


def _roles_validos(item: dict, donde: str, res: Resultado) -> None:
    roles = item.get("roles")
    if isinstance(roles, list):
        if not roles:
            res.error(donde, "«roles» no puede estar vacío")
        for r in roles:
            if r not in ROLES:
                res.error(donde, f"rol desconocido «{r}» (válidos: {', '.join(ROLES)})")


def _api_local(agente: dict, donde: str, res: Resultado) -> None:
    for campo in ("api", "api_archivos"):
        if isinstance(agente.get(campo), str):
            _direccion_local(agente, campo, donde, res)


def _direccion_local(agente: dict, campo: str, donde: str, res: Resultado) -> None:
    api = agente[campo]
    try:
        partes = urlsplit(api)
        host = partes.hostname
        partes.port  # noqa: B018  (lanza ValueError si el puerto es inválido)
    except ValueError:
        res.error(donde, f"«{campo}» no es una dirección válida")
        return
    if partes.scheme not in ("http", "https") or not host:
        res.error(donde, f"«{campo}» debe ser una dirección http://host:puerto")
    elif host not in ("127.0.0.1", "localhost", "::1") and agente.get("vpn") is not True:
        res.error(donde, f"«{campo}» apunta a {host}: solo se admite 127.0.0.1, salvo que el agente declare vpn = true (T7)")


def validar_ficha(ruta: Path, con_ajustes: dict | None = None) -> Resultado:
    res = Resultado()
    datos = leer_toml(ruta, res, con_ajustes)
    if datos is None:
        return res
    n = ruta.name
    buscar_claves(datos, n, res)

    permitidas = {"proyecto", "maquina", "agente", "modelo", "avisos", "lider"}
    for k in datos:
        if k not in permitidas:
            res.error(n, f"sección desconocida «{k}»")

    proyecto = datos.get("proyecto")
    if proyecto is None:
        res.error(n, "falta [proyecto]")
    else:
        revisar_tabla(proyecto, ESQ_PROYECTO, f"{n} [proyecto]", res)

    maquinas = _secciones(datos, "maquina", 1, res, n)
    agentes = _secciones(datos, "agente", 1, res, n)
    modelos = _secciones(datos, "modelo", 1, res, n)
    for i, m in enumerate(maquinas, 1):
        revisar_tabla(m, ESQ_MAQUINA, f"{n} [[maquina]] #{i}", res)
    for i, a in enumerate(agentes, 1):
        d = f"{n} [[agente]] #{i}"
        revisar_tabla(a, ESQ_AGENTE, d, res)
        _roles_validos(a, d, res)
        _api_local(a, d, res)
        if a.get("estado") == "activo" and a.get("herramienta") in HERRAMIENTAS:
            for campo in ("api", "clave_api_archivo", "carpeta_trabajo"):
                if campo not in a:
                    res.error(d, f"un agente opencode activo necesita «{campo}»")
        if a.get("herramienta") == A_PEDIDO:
            if a.get("a_pedido") is not True or a.get("roles") != ["worker"]:
                res.error(d, "Claude Code solo puede ser worker y con «a_pedido = true»")
            for campo in ("api", "api_archivos", "clave_api_archivo", "carpeta_trabajo", "modelo"):
                if campo not in a:
                    res.error(d, f"un agente claude necesita «{campo}»")
        elif a.get("a_pedido") is True and (a.get("roles") != ["worker"] or "modelo" not in a):
            res.error(d, "un agente «a_pedido» solo puede ser worker y necesita su «modelo»")
    for i, m in enumerate(modelos, 1):
        d = f"{n} [[modelo]] #{i}"
        revisar_tabla(m, ESQ_MODELO, d, res)
        _roles_validos(m, d, res)
    if "lider" in datos:
        revisar_tabla(datos["lider"], ESQ_LIDER, f"{n} [lider]", res)
    avisos = datos.get("avisos")
    if avisos is None:
        res.error(n, "falta [avisos]")
    else:
        revisar_tabla(avisos, ESQ_AVISOS, f"{n} [avisos]", res)
        if isinstance(avisos, dict) and avisos.get("canal") == "telegram" and "token_archivo" not in avisos:
            res.error(f"{n} [avisos]", "con canal telegram hace falta «token_archivo» (ruta del archivo del token)")
        if isinstance(avisos, dict) and avisos.get("canal") == "telegram" and not (
                "chat_id" in avisos or "chat_id_archivo" in avisos):
            res.aviso(f"{n} [avisos]", "sin «chat_id» ni «chat_id_archivo» el capataz no podrá avisar por Telegram")

    # Referencias cruzadas
    for i, a in enumerate(agentes, 1):
        propio = a.get("modelo")
        if not isinstance(propio, str):
            continue
        ficha_modelo = next((m for m in modelos if m.get("id") == propio), None)
        roles = a.get("roles") if isinstance(a.get("roles"), list) else []
        if ficha_modelo is None or ficha_modelo.get("aprobado") is not True or \
                not set(roles) <= set(ficha_modelo.get("roles") or []):
            res.error(f"{n} [[agente]] #{i}", f"su modelo «{propio}» debe estar en [[modelo]], aprobado para sus roles")
    nombres_maq = _unicos(maquinas, "nombre", f"{n} [[maquina]]", res)
    _unicos(agentes, "nombre", f"{n} [[agente]]", res)
    _unicos(modelos, "id", f"{n} [[modelo]]", res)
    if isinstance(proyecto, dict) and isinstance(proyecto.get("hogar_control"), str):
        if proyecto["hogar_control"] not in nombres_maq:
            res.error(f"{n} [proyecto]", f"hogar_control «{proyecto['hogar_control']}» no es una máquina de la ficha")
    for i, a in enumerate(agentes, 1):
        if isinstance(a.get("maquina"), str) and a["maquina"] not in nombres_maq:
            res.error(f"{n} [[agente]] #{i}", f"la máquina «{a['maquina']}» no está en la ficha")
    activos = [a for a in agentes if a.get("estado") == "activo"]
    if agentes and not any(isinstance(a.get("roles"), list) and "worker" in a["roles"] and not a.get("a_pedido")
                           for a in activos):
        res.error(n, "ningún agente activo tiene el rol worker")
    if modelos and not any(m.get("aprobado") is True and isinstance(m.get("roles"), list) and "worker" in m["roles"] for m in modelos):
        res.error(n, "ningún modelo aprobado tiene el rol worker")
    return res


def _unicos(items: list, campo: str, donde: str, res: Resultado) -> set:
    vistos: set = set()
    for it in items:
        v = it.get(campo)
        if isinstance(v, str):
            if v in vistos:
                res.error(donde, f"«{campo}» repetido: {v}")
            vistos.add(v)
    return vistos


def validar_reglas(ruta: Path) -> Resultado:
    res = Resultado()
    datos = leer_toml(ruta, res)
    if datos is None:
        return res
    n = ruta.name
    buscar_claves(datos, n, res)
    esquemas = {
        "tiempos": (ESQ_TIEMPOS, True),
        "umbrales_aviso": (ESQ_UMBRALES, True),
        "escalado": (ESQ_ESCALADO, True),
        "cupo": (ESQ_CUPO, True),
        "worker": (ESQ_WORKER, False),
    }
    for k in datos:
        if k not in esquemas:
            res.error(n, f"sección desconocida «{k}»")
    for nombre, (esq, obligatoria) in esquemas.items():
        if nombre in datos:
            revisar_tabla(datos[nombre], esq, f"{n} [{nombre}]", res)
        elif obligatoria:
            res.error(n, f"falta [{nombre}]")

    cupo = datos.get("cupo")
    if isinstance(cupo, dict) and isinstance(cupo.get("frases"), list):
        if not cupo["frases"] or any(not f.strip() for f in cupo["frases"] if isinstance(f, str)):
            res.error(f"{n} [cupo]", "«frases» necesita al menos una frase y ninguna vacía")
    worker = datos.get("worker")
    if isinstance(worker, dict) and isinstance(worker.get("usuario_pruebas"), str):
        if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", worker["usuario_pruebas"]):
            res.error(f"{n} [worker] usuario_pruebas", "debe ser un nombre de usuario de Linux (minúsculas, números, _ y -)")
    if isinstance(worker, dict) and isinstance(worker.get("comandos_permitidos"), list):
        for i, patron in enumerate(worker["comandos_permitidos"], 1):
            d = f"{n} [worker] comandos_permitidos #{i}"
            if not patron.strip() or patron.strip() == "*":
                res.error(d, "el patrón no puede estar vacío ni ser «*» (permitiría cualquier comando)")
            elif PROHIBIDO_EN_PATRON.search(patron):
                res.error(d, "el patrón no puede tener ; & | < > ` $ ( ) { } \\ ni saltos de línea (podría dejar pasar comandos encadenados)")
    return res
