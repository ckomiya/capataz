"""Director de lote (paso 5): corre un lote de tareas una a una y no pierde el hilo si se apaga.

Por tarea: carpeta limpia del worker -> worker -> cambios (sin git dentro de su carpeta) -> commit en una
rama temporal -> compuerta y revisor -> si aprueba, avanza la rama del lote; si no, reintenta con el motivo
y, al llegar a `fallos_para_escalar`, la tarea queda «escalada» para Claude. Un límite de cupo pausa el lote.

Todo paso se anota en estado.json (y en registro.jsonl) ANTES de actuar. Al relanzar, un intento a medias se
repite sin contarlo como fallo, y una aprobación sin integrar se integra (la integración es idempotente).
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import subprocess
import tempfile
import time
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import avisos as _avisos
from . import repo as git
from . import revisor as _revisor
from . import trabajo
from .opencode_api import ErrorApi, Limites, paso_actual, sumar_tokens, tokens_de
from .paquete import TareaLote

PENDIENTE, EN_CURSO, SIN_INTEGRAR, APROBADA, ESCALADA, BLOQUEADA = (
    "pendiente", "en_curso", "aprobada_sin_integrar", "aprobada", "escalada", "bloqueada")
TERMINALES = (APROBADA, ESCALADA, BLOQUEADA)
ESPERA_REVISOR_S = 3  # cada cuánto mira si se liberó un revisor
MARGEN_RENOVACION_S = 120  # se prueba un poco después de la hora anunciada


def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Pizarra:
    """estado.json y registro.jsonl: solo los escribe el capataz. Escritura atómica y con fsync."""

    def __init__(self, carpeta: Path, ahora=_ahora):
        self.carpeta, self.ahora = Path(carpeta), ahora
        self.carpeta.mkdir(parents=True, exist_ok=True)
        self.estado: dict = {}

    @property
    def ruta_estado(self) -> Path:
        return self.carpeta / "estado.json"

    @property
    def ruta_registro(self) -> Path:
        return self.carpeta / "registro.jsonl"

    def cargar(self) -> bool:
        if not self.ruta_estado.exists():
            return False
        self.estado = json.loads(self.ruta_estado.read_text(encoding="utf-8"))
        return True

    def guardar(self) -> None:
        tmp = self.ruta_estado.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(self.estado, ensure_ascii=False, indent=1))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.ruta_estado)

    @property
    def ruta_actividad(self) -> Path:
        return self.carpeta / "actividad.json"

    def actividad(self, dato: dict | None) -> None:
        """Lo que hace el agente ahora, para el monitor. Es prescindible: un fallo no toca el lote."""
        try:
            if dato is None:
                self.ruta_actividad.unlink(missing_ok=True)
                return
            tmp = self.ruta_actividad.with_suffix(".json.tmp")
            tmp.write_text(json.dumps({"hora": self.ahora(), **dato}, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.ruta_actividad)
        except (OSError, ValueError):
            pass

    def anotar(self, evento: str, **datos) -> None:
        linea = json.dumps({"hora": self.ahora(), "evento": evento, **datos}, ensure_ascii=False)
        with open(self.ruta_registro, "a", encoding="utf-8") as f:
            f.write(linea + "\n")
            f.flush()
            os.fsync(f.fileno())


def mismo_modelo(uno: str | None, otro: str | None) -> bool:
    """El mismo modelo aunque venga de otro proveedor o sea su versión gratuita."""
    def corto(m):
        return m.split("/")[-1].removesuffix(":free").removesuffix("-free")
    return bool(uno and otro) and corto(uno) == corto(otro)


def ventanilla(agente: "Agente") -> str:
    """El nombre del turno de un revisor: el mismo para todos los lotes que usen ese servidor y modelo."""
    return "revisor-" + hashlib.sha256(f"{agente.servidor}|{agente.modelo}".encode("utf-8")).hexdigest()[:8]


@dataclass
class Agente:
    """Un OpenCode que puede hacer de worker o de revisor. Con `transporte` está en otra máquina (puente)."""
    nombre: str
    cliente: object
    transporte: object | None = None
    modelo: str | None = None  # modelo propio (otra herramienta, otros nombres); None = los del lote
    etiqueta: str | None = None  # cómo se le nombra en los avisos, p. ej. «Kilo de la Pi»
    servidor: str | None = None  # su «api»: si no responde, caen todas las entradas que la comparten
    a_pedido: bool = False       # solo trabaja si Chris lo elige, y solo en la tarea en curso
    limites: Limites | None = None  # tiempos propios como worker (un modelo local es mucho más lento)
    nota: str = ""               # qué saber antes de elegirlo «a pedido»
    maquina: str | None = None   # dónde trabaja; la de otro dev solo se usa si está libre


@dataclass
class Config:
    repo: Path                       # copia propia del capataz (donde viven las ramas)
    trabajo: Path                    # carpeta del worker
    worker: object                   # cliente OpenCode del worker
    revisor: object                  # cliente OpenCode del revisor (otro servidor, solo lectura)
    modelo_worker: str
    modelos_revisor: list[str]       # el primero manda; los demás son respaldo ante un cuelgue
    respaldo_worker: list[str] = field(default_factory=list)  # modelos del worker si el actual queda mudo
    python: str | None = None
    base: str = "HEAD"
    fallos_para_escalar: int = 2
    frases_cupo: list[str] = field(default_factory=list)
    limites_worker: Limites | None = None
    limites_revisor: Limites | None = None
    tiempo_pruebas: int = 600
    remoto: str | None = None        # dirección del repositorio en GitHub; sin ella el lote no sube nada (paso 6d)
    clave_ssh: Path | None = None    # llave de escritura SOLO de ese repositorio (ruta; no se lee)
    rama_principal: str = "main"
    usuario_pruebas: str | None = None  # usuario sin llaves que corre las pruebas del worker (paso 6c)
    revisar: object = _revisor.revisar  # se puede sustituir en pruebas
    avisos: object | None = None     # canal de Telegram (paso 6e); sin él no se avisa ni se pregunta nada
    grupos: dict = field(default_factory=dict)  # modelo -> grupo de cupo, de la ficha: «otro modelo» debe ser de otro grupo
    espera_respuesta_s: float = _avisos.ESPERA_MAX_S  # cuánto espera una respuesta tras una pausa por cupo (12 h)
    sondeo_s: float = 20.0
    reanudar: bool = False           # sigue un lote que Chris mandó parar
    proyecto: str | None = None      # nombre del proyecto en la ficha; solo para mostrarlo
    agentes: list[dict] = field(default_factory=list)  # quién hace qué y dónde, según la ficha; solo para mostrarlo
    dev: str | None = None           # máquina que hace de dev en este lote («pi», «laptop»); sale en los avisos
    turnos: object | None = None     # turnos.Turnos: revisor y Telegram de a uno cuando hay varios lotes
    reloj: object = time.monotonic   # se pueden sustituir en pruebas
    dormir: object = time.sleep
    # En orden de preferencia. Vacías: solo `worker` y `revisor`.
    workers: list[Agente] = field(default_factory=list)
    revisores: list[Agente] = field(default_factory=list)


def _leer_registro(ruta: Path) -> list[dict]:
    from .informes import leer_registro
    return leer_registro(ruta)


def _instrucciones(repo: Path, base: str) -> str:
    """AGENTS.md o CLAUDE.md del proyecto, tal como está en la versión de partida."""
    for nombre in ("AGENTS.md", "CLAUDE.md"):
        try:
            texto = git.leer_archivo(repo, base, nombre)
        except git.ErrorGit:
            continue
        if texto:
            return texto
    return ""


def prompt_worker(texto_lote: str, tarea: TareaLote, intento: int, motivo_anterior: str,
                  probar: str = "python -m pytest -q", instrucciones: str = "") -> str:
    partes = [
        "Eres el worker de un capataz. Trabaja SOLO en la carpeta actual e implementa la tarea de abajo.",
        "Reglas: no borres ni debilites pruebas existentes; no uses skip ni xfail; no cambies la configuración de "
        f"pytest ni archivos opencode.json; no uses git. Antes de terminar corre `{probar}`. "
        "Al terminar responde con un resumen corto de lo que cambiaste.",
        "Contexto del lote:\n" + texto_lote.strip(),
    ]
    if instrucciones:  # OpenCode no las lee solo: la configuración de proyecto está apagada
        partes.insert(2, "Instrucciones del proyecto:\n" + instrucciones[:8000].strip())
    if motivo_anterior:
        partes.append(f"El intento anterior (intento {intento - 1}) fue rechazado. Motivo:\n{motivo_anterior}\n"
                      "Corrige eso sin romper lo demás.")
    partes.append(f"TAREA {tarea.id}\n{tarea.texto.strip()}")
    return "\n\n".join(partes)


class Lote:
    def __init__(self, cfg: Config, id_lote: str, texto_lote: str, tareas: list[TareaLote], pizarra: Pizarra):
        self.cfg, self.id, self.texto, self.tareas, self.p = cfg, id_lote, texto_lote, tareas, pizarra
        self.rama = f"lote-{id_lote}"
        self.agentes = {"worker": cfg.workers or [Agente("worker", cfg.worker)],
                        "revisor": cfg.revisores or [Agente("revisor", cfg.revisor)]}
        self._fuera: dict = {"worker": {}, "revisor": {}}  # índice -> motivo; solo dura esta corrida
        self._renuevan: list[float] = []                   # horas de renovación de cupo vistas en esta corrida
        self._hasta: dict = {"worker": {}, "revisor": {}}  # índice -> hora en que ese agente recupera cupo
        self._prestada: tuple | None = None                # (máquina de otro dev, su cerrojo) mientras se usa
        self._en_turno: Agente | None = None               # el revisor que tiene la tarea en curso
        self._programo: str | None = None                  # modelo del worker cuyo trabajo se está revisando

    # --- respaldo entre máquinas ------------------------------------------
    # Cada lote retiene la máquina de su dev mientras corre. Un respaldo en otra máquina solo se usa si nadie la
    # tiene: su carpeta de trabajo es una sola.
    def _ajena(self, a: Agente) -> bool:
        return bool(self.cfg.turnos and self.cfg.dev and a.maquina and a.maquina != self.cfg.dev)

    def _ocupada(self, a: Agente) -> bool:
        if not self._ajena(a) or (self._prestada and self._prestada[0] == a.maquina):
            return False
        with self.cfg.turnos.intentar(f"maquina-{a.maquina}") as libre:
            return not libre

    def _tomar_maquina(self, a: Agente) -> bool:
        """Reserva la máquina del agente si es de otro dev. False si la tiene otro lote."""
        if self._prestada and self._prestada[0] == a.maquina:
            return True
        self._soltar_maquina()
        if not self._ajena(a):
            return True
        cerrojo = self.cfg.turnos.intentar(f"maquina-{a.maquina}")
        if not cerrojo.__enter__():
            cerrojo.__exit__(None, None, None)
            return False
        self._prestada = (a.maquina, cerrojo)
        return True

    def _soltar_maquina(self) -> None:
        if self._prestada:
            self._prestada[1].__exit__(None, None, None)
            self._prestada = None

    def _agente(self, quien: str) -> Agente:
        """El primero que no se haya descartado (si no queda ninguno, el último): el elegido por Telegram y
        después los demás, en el orden de la ficha. Los «a pedido» solo cuando se pidieron para esta tarea."""
        lista = self.agentes[quien]
        pedido = (self.p.estado.get("pedido") or {}).get(quien)
        for i, a in enumerate(lista):
            if a.a_pedido and a.nombre == pedido and i not in self._fuera[quien]:
                return a
        if quien == "revisor" and self._en_turno is not None and lista.index(self._en_turno) not in self._fuera[quien]:
            return self._en_turno
        orden = self._elegibles(quien)
        sanos = [i for i in orden if i not in self._fuera[quien]]
        libres = [i for i in sanos if quien != "worker" or not self._ocupada(lista[i])]
        return lista[(libres or sanos or orden[-1:])[0]]

    def _elegibles(self, quien: str) -> list[int]:
        """Los que pueden entrar solos, en orden de preferencia (el elegido por Telegram, primero). No revisa el mismo
        modelo que programó, si el equipo tiene otro."""
        lista = self.agentes[quien]
        elegido = (self.p.estado.get("elegido") or {}).get(quien)
        orden = sorted((i for i, a in enumerate(lista) if not a.a_pedido), key=lambda i: lista[i].nombre != elegido)
        if quien == "revisor" and self._programo:
            otros = [i for i in orden if lista[i].nombre == elegido
                     or not mismo_modelo(lista[i].modelo, self._programo)]
            return otros or orden
        return orden

    def _cambiar(self, quien: str, tarea: TareaLote, motivo: str, por_cupo: bool = False,
                 renueva: float | None = None, caido: bool = False) -> bool:
        """Descarta el agente actual por lo que queda de la corrida. False si no hay otro."""
        lista = self.agentes[quien]
        actual = self._agente(quien)
        if renueva:
            if not actual.a_pedido:  # que vuelva tu plan no hace que el lote pueda seguir solo
                self._renuevan.append(renueva)
            self._hasta[quien][lista.index(actual)] = renueva
        self._fuera[quien][lista.index(actual)] = "cupo" if por_cupo else "sin_conexion"
        if caido and actual.servidor:  # el mismo servidor con otro modelo tampoco va a responder
            for i, a in enumerate(lista):
                if a.servidor == actual.servidor:
                    self._fuera[quien].setdefault(i, "sin_conexion")
        if actual.a_pedido:
            self.p.estado["pedido"].pop(quien, None)
        if all(i in self._fuera[quien] or (quien == "worker" and self._ocupada(lista[i]))
               for i in self._elegibles(quien)):
            return False
        if quien == "revisor":
            self._en_turno = None
        nuevo = self._agente(quien)
        self.p.estado[f"agente_{quien}"] = nuevo.nombre
        self.p.guardar()
        self.p.anotar("agente_cambiado", quien=quien, tarea=tarea.id, de=actual.nombre, a=nuevo.nombre,
                      motivo=motivo[:200])
        causa = "sin cupo" if por_cupo else "no responde"
        self._avisar(f"Lote {self.id}: el {quien} {actual.etiqueta or actual.nombre} {causa}. "
                     f"Sigo con {nuevo.etiqueta or nuevo.nombre}.")
        return True

    def _hubo_cupo(self, quien: str) -> bool:
        return "cupo" in self._fuera[quien].values()

    # --- arranque ------------------------------------------------------------
    def iniciar(self) -> None:
        if self.p.cargar():
            e = self.p.estado
            if e.get("lote") != self.id or [t["id"] for t in e["tareas"]] != [t.id for t in self.tareas]:
                raise ValueError("el estado guardado es de otro lote o de otro plan: usa otra carpeta de pizarra")
            if e.get("parado"):
                if not self.cfg.reanudar:
                    raise ValueError("el lote fue parado por una decisión tuya en Telegram: usa --reanudar para seguir")
                e["parado"] = False
                self.p.guardar()
                self.p.anotar("lote_reanudado_tras_parar")
            self._anotar_quienes()
            self.p.guardar()
            self.p.anotar("reanudado")
            return
        base = git.resolver(self.cfg.repo, self.cfg.base)
        git.mover_rama(self.cfg.repo, self.rama, base)
        self.p.estado = {"lote": self.id, "rama": self.rama, "base": base, "pausa": None, "modelo_worker": 0,
                         "tareas": [{"id": t.id, "titulo": t.titulo, "depende_de": list(t.depende_de),
                                     "estado": PENDIENTE, "fallos": [], "commit": None,
                                     "revision": None, "segundos_worker": 0.0, "segundos_revisor": 0.0,
                                     "tokens_worker": None, "tokens_revisor": None,
                                     "intentos": 0, "modelo_worker": None,
                                     "sesion_worker": None} for t in self.tareas]}
        self._anotar_quienes()
        self.p.guardar()
        self.p.anotar("lote_iniciado", lote=self.id, base=base)

    def _anotar_quienes(self) -> None:
        """Proyecto y agentes de esta corrida: para quien mira la pizarra; el capataz no los usa para decidir."""
        self.p.estado["proyecto"], self.p.estado["agentes"] = self.cfg.proyecto, self.cfg.agentes

    def _t(self, ident: str) -> dict:
        return next(t for t in self.p.estado["tareas"] if t["id"] == ident)

    # --- bucle ---------------------------------------------------------------
    def correr(self) -> str:
        """Devuelve 'terminado' o 'pausado'."""
        self.iniciar()
        self.p.estado["pausa"] = None
        self._renuevan = []
        self._hasta = {"worker": {}, "revisor": {}}
        self._sin_cupo: dict[str, list[str]] = {"worker": [], "revisor": []}  # modelos agotados en la corrida
        self._fuera = {"worker": {}, "revisor": {}}  # en cada corrida se prueba otra vez desde el primero
        self._en_turno = self._programo = None
        for quien in ("worker", "revisor"):
            self.p.estado[f"agente_{quien}"] = self._agente(quien).nombre
        for tarea in self.tareas:
            t = self._t(tarea.id)
            if t["estado"] in TERMINALES:
                continue
            if t["estado"] == SIN_INTEGRAR:
                self._integrar(tarea, t)
                continue
            faltan = [d for d in tarea.depende_de if self._t(d)["estado"] != APROBADA]
            if faltan:
                t["estado"] = BLOQUEADA
                self.p.guardar()
                self.p.anotar("tarea_bloqueada", tarea=tarea.id, depende_de=faltan)
                continue
            if self._tarea(tarea, t) == "pausa":
                return "pausado"
        self.p.anotar("lote_terminado", estados={t["id"]: t["estado"] for t in self.p.estado["tareas"]})
        return "terminado"

    def publicar(self) -> None:
        """Se llama al terminar o pausarse, ya escritos plan.md e informe.md. Sube a GitHub la rama del lote y la pizarra (rama capataz/pizarra). Un fallo se anota y no cambia el resultado."""
        c = self.cfg
        if not c.remoto:
            return
        # Cada dev que no es la Pi sube a su propia rama: así dos lotes del mismo repositorio no se pisan.
        pizarra = "capataz/pizarra" if c.dev in (None, "pi") else f"capataz/pizarra-{c.dev}"
        try:
            git.commit_pizarra(c.repo, self.p.carpeta, pizarra, mensaje=f"pizarra del lote {self.id}")
        except git.ErrorGit as e:
            self.p.anotar("pizarra_no_guardada", motivo=str(e)[:300])
        for rama in (self.rama, pizarra):
            try:
                commit = git.subir(c.repo, rama, c.remoto, c.clave_ssh, c.rama_principal)
                self.p.anotar("rama_subida", rama=rama, commit=commit)
            except (git.ErrorGit, OSError, subprocess.SubprocessError) as e:
                self.p.anotar("subida_fallida", rama=rama, motivo=str(e)[:300])
                self._avisar(f"Lote {self.id}: no pude subir la rama {rama} a GitHub. Revisa el registro de la pizarra.")

    # --- avisos y decisiones por Telegram (paso 6e) -------------------------------------------------------
    def ejecutar(self) -> str:
        """Como `correr`, pero si el cupo se agota pregunta qué hacer y, si Chris elige otro modelo, sigue."""
        c = self.cfg
        propia = contextlib.nullcontext()
        if c.turnos and c.dev:  # si otro lote está usando esta máquina de respaldo, se espera a que termine su tarea
            propia = c.turnos.cerrojo(f"maquina-{c.dev}", lambda: self.p.anotar("maquina_espera", maquina=c.dev))
        with propia:
            while True:
                resultado = self.correr()
                if resultado != "pausado" or self._decidir_pausa() != "reintentar":
                    return resultado

    def _avisar(self, texto: str) -> None:
        if self.cfg.avisos is None:
            return
        try:
            self.cfg.avisos.enviar(self._de_quien() + texto)
        except (_avisos.ErrorAvisos, OSError) as e:  # un fallo de Telegram nunca cambia el resultado del lote
            self.p.anotar("aviso_fallido", motivo=str(e)[:200])

    def _de_quien(self) -> str:
        """Con varios devs, dos lotes pueden llamarse igual: el aviso dice de qué dev y proyecto es."""
        if not self.cfg.dev:
            return ""
        return "[" + " · ".join(x for x in (self.cfg.dev, self.cfg.proyecto) if x) + "] "

    def avisar_final(self, resultado: str) -> None:
        """Aviso de lote terminado, con el enlace para abrir el PR si la rama subió. Llamar tras `publicar`."""
        if resultado != "terminado":
            return
        estados = [x["estado"] for x in self.p.estado["tareas"]]
        partes = [f"{estados.count(e)} {e}" for e in sorted(set(estados))]
        texto = f"Lote {self.id} terminado: " + ", ".join(partes) + "."
        subida = any(r["evento"] == "rama_subida" and r.get("rama") == self.rama
                     for r in _leer_registro(self.p.ruta_registro))
        enlace = None
        if subida:
            from .informes import descripcion_pr
            titulo, lineas = descripcion_pr(self.p.estado)
            enlace = _avisos.enlace_comparar(self.cfg.remoto, self.cfg.rama_principal, self.rama, titulo, lineas)
        self._avisar(texto + (f"\nPara abrir el PR: {enlace}" if enlace else ""))

    def _siguiente_modelo(self, quien: str):
        """(clave del estado, índice, modelo) del siguiente modelo de OTRO grupo de cupo, o None."""
        c = self.cfg
        lista = [c.modelo_worker, *c.respaldo_worker] if quien == "worker" else list(c.modelos_revisor)
        clave = "modelo_worker" if quien == "worker" else "modelo_revisor"
        i = self.p.estado.get(clave, 0)
        actual = lista[min(i, len(lista) - 1)]
        for j in range(i + 1, len(lista)):
            g1, g2 = c.grupos.get(actual), c.grupos.get(lista[j])
            if g1 is None or g2 is None or g1 != g2:
                return clave, j, lista[j]
        return None

    def _decidir_pausa(self) -> str:
        """'reintentar' (ahora, o con otro modelo) o 'salir' (el lote queda pausado, salida 3)."""
        c, p = self.cfg, self.p
        pausa = p.estado["pausa"]
        if pausa.get("evento") != "pausa_por_cupo":
            self._avisar(f"Lote {self.id}: pausado en {pausa['tarea']}. {pausa['motivo']}")
            return "salir"
        if c.avisos is None:
            return "salir"
        quien, siguiente = pausa["quien"], self._siguiente_modelo(pausa["quien"])
        lista = self.agentes[quien]
        con_lista = len(lista) > 1 and all(a.modelo for a in lista)  # agentes de la ficha: se elige uno
        cambio = ["elegir"] if con_lista else (["otro_modelo"] if siguiente else [])
        opciones = ["esperar", "reintentar"] + cambio + ["parar"]
        espera, despues = c.espera_respuesta_s, "Si no respondes en 12 horas, queda en espera."
        renueva = pausa.get("renueva")
        if renueva:
            hora = datetime.fromtimestamp(renueva).strftime("%H:%M")
            espera = min(espera, max(60.0, renueva - time.time() + MARGEN_RENOVACION_S))
            despues = f"El cupo se renueva hacia las {hora}: si no respondes, vuelvo a probar entonces."
        modelo = f" (modelo {pausa['modelo']})" if pausa.get("modelo") else ""
        texto = (f"{self._de_quien()}el lote {self.id} se pausó porque se agotó el cupo del {quien}{modelo} en la tarea {pausa['tarea']}. "
                 + ("El último respaldo también falló. " if pausa.get("respaldo_fallo") else "") +
                 f"¿Qué hago? {despues}"
                 "\nPlan de pago o Claude con costo: son decisiones tuyas fuera de Telegram.")
        while True:
            respuesta, fuente = _avisos.decidir(p, c.avisos, pausa["tarea"], quien, texto, opciones, espera,
                                               c.sondeo_s, c.reloj, c.dormir, c.turnos)
            if respuesta != "elegir":
                break
            respuesta, fuente = self._preguntar_agente(quien, pausa["tarea"], espera)
            if respuesta.startswith("agente"):
                agente = lista[int(respuesta.removeprefix("agente"))]
                nuevo = agente.nombre
                p.estado.get("pedido", {}).pop(quien, None)
                p.estado.setdefault("pedido" if agente.a_pedido else "elegido", {})[quien] = nuevo
                p.guardar()
                p.anotar("agente_elegido", quien=quien, agente=nuevo)
                return "reintentar"
            if respuesta != "volver":
                break
        if respuesta == "reintentar":
            p.anotar("reintento_pedido", tarea=pausa["tarea"])
            return "reintentar"  # la corrida nueva vuelve a empezar por el principal
        if respuesta == "otro_modelo" and siguiente:
            clave, indice, modelo = siguiente
            p.estado[clave] = indice
            p.guardar()
            p.anotar("modelo_cambiado_por_decision", quien=quien, nuevo_modelo=modelo)
            return "reintentar"
        if respuesta == "parar":
            p.estado["parado"] = True
            p.guardar()
            p.anotar("lote_parado", tarea=pausa["tarea"])
            self._avisar(f"Lote {self.id} parado. Para seguir: vuelve a correrlo con --reanudar.")
            return "salir"
        p.anotar("pausa_espera", fuente=fuente)
        if fuente == "sin_respuesta" and not renueva:
            self._avisar(f"Lote {self.id}: sin respuesta en 12 horas. Queda pausado; se reanuda al volver a correrlo.")
        return "salir"

    def _preguntar_agente(self, quien: str, tarea: str, espera: float) -> tuple[str, str]:
        """Segunda pregunta: la lista de agentes con su estado. Devuelve como `avisos.decidir`."""
        c, lista = self.cfg, self.agentes[quien]
        ocupados = set()
        if quien == "revisor" and c.turnos:
            for a in lista:
                nombre = ventanilla(a) if all(x.modelo for x in lista) else "revisor"
                if c.turnos.en_uso_por_otro(nombre, self.p.carpeta) == a.nombre:
                    ocupados.add(a.nombre)
        nombres, lineas = {}, []
        cortos = [a.etiqueta.split(",")[0] if a.etiqueta and "," in a.etiqueta else a.nombre for a in lista]
        claves = [(n, a.modelo) for n, a in zip(cortos, lista)]
        for i, a in enumerate(lista):
            alias = cortos[i] + (f" ({a.maquina})" if claves.count(claves[i]) > 1 and a.maquina else "")
            modelo = a.modelo.split("/")[-1].removesuffix(":free").removesuffix("-free")
            nombres[f"agente{i}"] = f"{alias} · {modelo}"
            if a.nombre in ocupados or (quien == "worker" and self._ocupada(a)):
                estado = "en uso por otro lote"
            elif self._fuera[quien].get(i) == "cupo":
                hasta = self._hasta[quien].get(i)
                estado = "sin cupo" + (f" hasta {datetime.fromtimestamp(hasta):%H:%M}" if hasta else "")
            elif i in self._fuera[quien]:
                estado = "falló"
            else:
                nota = f", {a.nota}" if a.nota else ""
                estado = f"a pedido{nota} (solo esta tarea)" if a.a_pedido else "disponible"
            lineas.append(f"• {alias} · {modelo}: {estado}")
        texto = (f"{self._de_quien()}¿qué agente de {quien} pruebo primero? Los demás quedan de respaldo.\n"
                 + "\n".join(lineas))
        return _avisos.decidir(self.p, c.avisos, tarea, f"{quien}-agente", texto, [*nombres, "volver"], espera,
                               c.sondeo_s, c.reloj, c.dormir, c.turnos, etiquetas=nombres)

    def _fallo(self, tarea: TareaLote, t: dict, motivo: str) -> None:
        t["fallos"].append(motivo)
        t["estado"] = PENDIENTE
        self.p.guardar()
        self.p.anotar("intento_fallido", tarea=tarea.id, intento=len(t["fallos"]), motivo=motivo[:600])

    def _anotar_sin_cupo(self, quien: str, modelo: str) -> None:
        if modelo not in self._sin_cupo[quien]:
            self._sin_cupo[quien].append(modelo)

    def _pausar(self, tarea: TareaLote, t: dict, quien: str, motivo: str, evento: str = "pausa_por_cupo",
                respaldo_fallo: bool = False) -> str:
        self.p.estado["pausa"] = {"tarea": tarea.id, "quien": quien, "motivo": motivo[:300], "evento": evento}
        if respaldo_fallo:
            self.p.estado["pausa"]["respaldo_fallo"] = True
        if evento == "pausa_por_cupo" and self._sin_cupo[quien]:
            self.p.estado["pausa"]["modelo"] = ", ".join(self._sin_cupo[quien])
        if evento == "pausa_por_cupo" and self._renuevan:
            self.p.estado["pausa"]["renueva"] = min(self._renuevan)  # basta con que vuelva una máquina
        self.p.guardar()
        self.p.anotar(evento, tarea=tarea.id, quien=quien)
        return "pausa"

    def _cancelar_sesion_vieja(self, tarea: TareaLote, t: dict) -> bool:
        """Tras un corte, la sesión del worker pudo quedar viva en OpenCode y seguir escribiendo en su carpeta.

        La cancelamos y esperamos a que quede quieta ANTES de vaciar la carpeta. False = no se pudo confirmar.
        """
        sid = t.get("sesion_worker")
        if not sid:
            return True
        lista = self.agentes["worker"]
        dueno = next((a for a in lista if a.nombre == t.get("agente_worker")), lista[0])
        quieta = dueno.cliente.abortar(sid)
        self.p.anotar("sesion_vieja_cancelada", tarea=tarea.id, sesion=sid, quieta=quieta)
        if quieta:
            t["sesion_worker"] = None
            self.p.guardar()
            return True
        # No se pudo confirmar. Solo es seguro seguir con otro si no comparten carpeta en esta máquina.
        if dueno.transporte is None:
            fuera = [i for i, a in enumerate(lista) if a.transporte is None]  # todos los locales
            if len(fuera) == len(lista):
                return False
        else:
            fuera = [lista.index(dueno)]
            if len(lista) == 1:
                return False
        for i in fuera:
            self._fuera["worker"][i] = "sin_conexion"
        self.p.estado["agente_worker"] = self._agente("worker").nombre
        self.p.guardar()
        self.p.anotar("agente_cambiado", quien="worker", tarea=tarea.id, de=dueno.nombre,
                      a=self.p.estado["agente_worker"], motivo="su sesión anterior no se pudo cancelar")
        return True

    def _tarea(self, tarea: TareaLote, t: dict) -> str:
        try:
            return self._intentos(tarea, t)
        finally:
            self._soltar_maquina()

    def _intentos(self, tarea: TareaLote, t: dict) -> str:
        c = self.cfg
        while len(t["fallos"]) < c.fallos_para_escalar:
            intento = len(t["fallos"]) + 1
            base = self.p.estado["rama"]
            rama_tmp = f"{self.rama}-{tarea.id}-{intento}"
            if t["estado"] == EN_CURSO:
                self.p.anotar("intento_repetido_tras_corte", tarea=tarea.id, intento=intento)
                if not self._cancelar_sesion_vieja(tarea, t):
                    return self._pausar(tarea, t, "worker", "la sesión anterior del worker sigue ocupada o no se pudo "
                                        "comprobar; no se toca su carpeta hasta que quede quieta", "pausa_sesion_vieja")
            ag = self._agente("worker")
            if not self._tomar_maquina(ag):
                t["estado"] = PENDIENTE
                return self._pausar(tarea, t, "worker", f"la máquina «{ag.maquina}» tiene otro lote y no queda otro "
                                    "agente")
            modelo = ag.modelo or self._modelo_worker()
            t["estado"], t["intentos"], t["modelo_worker"] = EN_CURSO, intento, modelo
            t["agente_worker"] = ag.nombre
            self.p.guardar()  # antes de actuar
            self.p.anotar("tarea_lanzada", tarea=tarea.id, intento=intento, modelo=modelo, agente=ag.nombre)

            motivo_prev = t["fallos"][-1] if t["fallos"] else ""
            def guardar_sesion(sid, t=t, tarea=tarea):  # antes de mandar la tarea: si hay corte, se sabrá cuál cancelar
                t["sesion_worker"] = sid
                self.p.guardar()
                self.p.anotar("sesion_worker", tarea=tarea.id, sesion=sid)

            with self._carpeta_de(ag) as carpeta:
                trabajo.preparar(carpeta, c.repo, base)
                try:
                    enviados = ag.transporte.enviar(carpeta) if ag.transporte else None
                    # En esta máquina y con usuario de pruebas, el único comando permitido es el aislado.
                    aislado = bool(c.usuario_pruebas) and ag.transporte is None
                    pedido = prompt_worker(self.texto, tarea, intento, motivo_prev,
                                           **({"probar": "capataz-aislado -q"} if aislado else {}),
                                           instrucciones=_instrucciones(c.repo, base))
                    with self._observar(ag.cliente, "worker", tarea.id, ag.nombre, carpeta):
                        r = ag.cliente.correr_tarea(pedido, modelo,
                                                    ag.limites or c.limites_worker, c.frases_cupo, titulo=f"capataz-worker-{tarea.id}",
                                                    al_abrir=guardar_sesion)
                    if r.quieta_tras_abort is not False:
                        t["sesion_worker"] = None  # terminó, o se canceló y quedó quieta; si sigue ocupada se cancela al volver
                    t["segundos_worker"] = round(t["segundos_worker"] + r.segundos, 1)
                    tokens = tokens_de(r.mensajes)
                    t["tokens_worker"] = sumar_tokens(t.get("tokens_worker"), tokens)
                    self.p.anotar("worker_termino", tarea=tarea.id, estado=r.estado, segundos=r.segundos,
                                  modelo=modelo, agente=ag.nombre, tokens=tokens)
                    if r.estado == "limite_cupo":
                        self._anotar_sin_cupo("worker", modelo)
                        t["estado"] = PENDIENTE
                        if self._cambiar("worker", tarea, r.motivo, por_cupo=True, renueva=r.renueva):
                            continue  # el mismo intento, desde cero, en la otra máquina
                        t["estado"] = EN_CURSO
                        return self._pausar(tarea, t, "worker", r.motivo)
                    if r.estado == "sin_conexion":
                        raise ErrorApi(r.motivo)
                    # mudo o con error (p. ej. su proveedor caído) y sin otro modelo: otro agente; si no queda, es un fallo
                    if r.estado in ("sin_actividad", "error") and ag.modelo:
                        t["estado"] = PENDIENTE
                        if self._cambiar("worker", tarea, r.motivo):
                            continue
                        if self._hubo_cupo("worker"):
                            # el último respaldo falló y otro solo está sin cupo: se espera, no es un intento fallido
                            t["estado"] = EN_CURSO
                            return self._pausar(tarea, t, "worker", r.motivo, respaldo_fallo=True)
                    if r.estado == "sin_actividad" and not ag.modelo and \
                            self._pasar_al_respaldo(tarea, t, modelo, r.motivo):
                        continue  # el mismo intento vuelve a empezar desde cero con el modelo de respaldo
                    if r.es_fallo:
                        self._fallo(tarea, t, f"el worker no terminó ({r.estado}): {r.motivo}")
                        continue
                    if ag.transporte:
                        ag.transporte.recibir(carpeta, enviados)
                except ErrorApi as e:  # el agente no responde: no es un fallo de la tarea
                    t["estado"] = PENDIENTE
                    self.p.guardar()
                    if self._cambiar("worker", tarea, str(e), caido=True):
                        continue
                    if self._hubo_cupo("worker"):
                        return self._pausar(tarea, t, "worker", f"sin cupo, y el respaldo no responde: {e}")
                    raise

                if ag.transporte is None:
                    trabajo.liberar(c.trabajo, c.usuario_pruebas, c.python)
                cambios, sha = trabajo.confirmar(c.repo, base, carpeta, rama_tmp, f"{tarea.id} (intento {intento})")
            if cambios.rechazos:
                self._fallo(tarea, t, "cambios no aceptados: " + "; ".join(cambios.rechazos))
                continue
            if sha is None:
                self._fallo(tarea, t, "el worker no cambió ningún archivo")
                continue
            self.p.anotar("cambios_recogidos", tarea=tarea.id, archivos=cambios.archivos, commit=sha)

            self._programo, self._en_turno = t.get("modelo_worker"), None
            rev = self._revisar(tarea, base, sha)
            t["segundos_revisor"] = round(t["segundos_revisor"] + rev.segundos, 1)
            t["tokens_revisor"] = sumar_tokens(t.get("tokens_revisor"), rev.tokens)
            self.p.anotar("revision", tarea=tarea.id, decision=rev.decision, motivo=rev.motivo[:600],
                          intentos_revisor=rev.intentos, segundos=rev.segundos, tokens=rev.tokens,
                          **({"en_caja": True} if rev.en_caja else {}))
            if rev.decision == "pausa_cupo":
                return self._pausar(tarea, t, "revisor", rev.motivo)
            if rev.decision == "aprobado":
                t["commit"], t["revision"], t["estado"] = sha, rev.decision, SIN_INTEGRAR
                self.p.guardar()  # aprobación anotada antes de avanzar la rama
                self.p.estado.pop("pedido", None)
                self._integrar(tarea, t)
                return "ok"
            detalle = rev.motivo if rev.decision == "escalar" else rev.compuerta[-500:]
            self._fallo(tarea, t, f"{rev.decision}: {detalle}")
        self.p.estado.pop("pedido", None)
        t["estado"] = ESCALADA
        self.p.guardar()
        self.p.anotar("tarea_escalada", tarea=tarea.id, fallos=len(t["fallos"]))
        self._avisar(f"Lote {self.id}: la tarea {tarea.id} quedó ESCALADA. No pasó la compuerta ni el revisor tras "
                     f"{len(t['fallos'])} intentos; queda para Claude.")
        return "escalada"

    @contextmanager
    def _carpeta_de(self, ag: Agente):
        """La del worker si está en esta máquina; para el puente, una temporal propia (la suya está allá)."""
        c = self.cfg
        if ag.transporte is None:
            trabajo.liberar(c.trabajo, c.usuario_pruebas, c.python)  # restos cerrados de un intento anterior
            yield c.trabajo
        else:
            with tempfile.TemporaryDirectory(prefix="capataz-puente-") as d:
                yield Path(d)

    def _modelo_worker(self) -> str:
        modelos = [self.cfg.modelo_worker, *self.cfg.respaldo_worker]
        return modelos[min(self.p.estado.get("modelo_worker", 0), len(modelos) - 1)]

    def _pasar_al_respaldo(self, tarea: TareaLote, t: dict, modelo: str, motivo: str) -> bool:
        """Si el worker quedó mudo y queda un modelo de respaldo, el resto del lote sigue con ese modelo.

        El cambio no cuenta como intento fallido: la tarea vuelve a pendiente y se repite desde cero.
        """
        indice = self.p.estado.get("modelo_worker", 0)
        if indice >= len(self.cfg.respaldo_worker):
            return False
        self.p.estado["modelo_worker"] = indice + 1
        t["estado"] = PENDIENTE
        self.p.guardar()
        self.p.anotar("worker_sin_respuesta", tarea=tarea.id, modelo=modelo, motivo=motivo[:200],
                      nuevo_modelo=self._modelo_worker())
        return True

    def _revisar(self, tarea: TareaLote, base: str, sha: str):
        """Revisa con el primer modelo; si se cuelga, con el siguiente. Sin cupo o sin respuesta, otra máquina."""
        c = self.cfg
        rev, tokens, segundos = None, None, 0.0
        while True:
            ag = self._agente("revisor")
            try:
                modelos = [ag.modelo] if ag.modelo else c.modelos_revisor[self.p.estado.get("modelo_revisor", 0):]
                for modelo in modelos:
                    # Con otro revisor a mano, a uno mudo no se le insiste: cada intento son minutos con el turno tomado.
                    hay_otro = modelo != modelos[-1] or len(self._fuera["revisor"]) + 1 < len(self.agentes["revisor"])
                    with self._turno_revisor(tarea) as ag:  # la compuerta y el revisor: un lote por revisor
                        modelo = ag.modelo or modelo
                        self.p.anotar("compuerta_iniciada", tarea=tarea.id,
                                      **({"caja": True} if c.usuario_pruebas else {}))
                        with self._observar(ag.cliente, "revisor", tarea.id, ag.nombre):
                            rev = c.revisar(ag.cliente, modelo, c.repo, base, sha, tarea.ruta, c.python, c.tiempo_pruebas,
                                            c.limites_revisor, c.frases_cupo, intentos=1 if hay_otro else 3,
                                            usuario_pruebas=c.usuario_pruebas,
                                            al_revisar=lambda modelo=modelo, ag=ag: self.p.anotar(
                                                "revisor_lanzado", tarea=tarea.id, modelo=modelo, agente=ag.nombre))
                    rev.tokens = tokens = sumar_tokens(tokens, rev.tokens)
                    segundos += rev.segundos
                    rev.segundos = round(segundos, 1)
                    if rev.decision != "escalar" or rev.estado_tarea in ("", "terminada", "sin_conexion"):
                        break
                    self.p.anotar("revisor_sin_respuesta", tarea=tarea.id, modelo=modelo, motivo=rev.motivo[:200])
                if rev.estado_tarea == "sin_conexion":
                    raise ErrorApi(rev.motivo)
                # Un error del revisor (p. ej. su proveedor caído) no es un juicio sobre el trabajo: revisa el respaldo.
                # (con error también si la entrada no tiene modelo propio: ya se probaron los modelos del lote)
                if rev.estado_tarea == "error" or (ag.modelo and rev.estado_tarea == "sin_actividad"):
                    if self._cambiar("revisor", tarea, rev.motivo):
                        continue
                    if rev.estado_tarea in ("error", "sin_actividad") and self._hubo_cupo("revisor"):
                        # el último suplente falló y otro está sin cupo: se espera, no es un rechazo
                        return _revisor.Revision("pausa_cupo", f"sin cupo, y el respaldo falla: {rev.motivo}",
                                                 segundos=rev.segundos, tokens=tokens)
            except ErrorApi as e:
                if self._cambiar("revisor", tarea, str(e), caido=True):
                    continue
                if self._hubo_cupo("revisor"):
                    return _revisor.Revision("pausa_cupo", f"sin cupo, y el respaldo no responde: {e}",
                                             segundos=round(segundos, 1), tokens=tokens)
                raise
            if rev.decision == "pausa_cupo":
                self._anotar_sin_cupo("revisor", modelo)
                if self._cambiar("revisor", tarea, rev.motivo, por_cupo=True, renueva=rev.renueva):
                    continue
            return rev

    @contextmanager
    def _observar(self, cliente, quien: str, tarea: str, agente: str, raiz=None):
        """Mientras dura, anota en la pizarra cada paso nuevo del agente."""
        previo = None

        def anotar_paso(crudo: str) -> None:
            nonlocal previo
            paso = paso_actual(crudo, raiz)
            if paso and paso != previo:
                previo = paso
                self.p.actividad({"tarea": tarea, "quien": quien, "agente": agente, **paso})

        self.p.actividad(None)  # lo de antes ya no vale
        cliente.observador = anotar_paso
        try:
            yield
        finally:
            cliente.observador = None
            self.p.actividad(None)

    @contextmanager
    def _turno_revisor(self, tarea: TareaLote):
        """Entrega el revisor que toma la tarea: el primero libre de la lista. Con todos ocupados, espera. Los revisores
        sin modelo propio comparten un solo turno."""
        turnos, lista, ag = self.cfg.turnos, self.agentes["revisor"], self._agente("revisor")
        esperando = lambda: self.p.anotar("turno_revisor_espera", tarea=tarea.id)
        if turnos is None:
            yield ag
            return
        if not all(a.modelo for a in lista):
            with turnos.cerrojo("revisor", esperando):
                with turnos.usando("revisor", ag.nombre, self.p.carpeta):
                    yield ag
            return
        avisado = False
        while True:
            sanos = [i for i in self._elegibles("revisor") if i not in self._fuera["revisor"]]
            for i in sanos or [lista.index(ag)]:
                nombre = ventanilla(lista[i])
                with turnos.intentar(nombre) as libre:
                    if not libre:
                        continue
                    self._en_turno = lista[i]
                    if self.p.estado.get("agente_revisor") != lista[i].nombre:
                        self.p.estado["agente_revisor"] = lista[i].nombre
                        self.p.guardar()
                    with turnos.usando(nombre, lista[i].nombre, self.p.carpeta):
                        yield lista[i]
                    return
            if not avisado:
                avisado = True
                esperando()
            self.cfg.dormir(ESPERA_REVISOR_S)

    def _integrar(self, tarea: TareaLote, t: dict) -> None:
        """Avanza la rama del lote al commit aprobado. Repetirlo no cambia nada."""
        git.mover_rama(self.cfg.repo, self.rama, t["commit"])
        t["estado"] = APROBADA
        self.p.guardar()
        self.p.anotar("tarea_aprobada", tarea=tarea.id, commit=t["commit"])
