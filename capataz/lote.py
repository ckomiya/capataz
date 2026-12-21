"""Director de lote (paso 5): corre un lote de tareas una a una y no pierde el hilo si se apaga.

Por tarea: carpeta limpia del worker -> worker -> cambios (sin git dentro de su carpeta) -> commit en una
rama temporal -> compuerta y revisor -> si aprueba, avanza la rama del lote; si no, reintenta con el motivo
y, al llegar a `fallos_para_escalar`, la tarea queda «escalada» para Claude. Un límite de cupo pausa el lote.

Todo paso se anota en estado.json (y en registro.jsonl) ANTES de actuar. Al relanzar, un intento a medias se
repite sin contarlo como fallo, y una aprobación sin integrar se integra (la integración es idempotente).
"""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import repo as git
from . import revisor as _revisor
from . import trabajo
from .opencode_api import Limites
from .paquete import TareaLote

PENDIENTE, EN_CURSO, SIN_INTEGRAR, APROBADA, ESCALADA, BLOQUEADA = (
    "pendiente", "en_curso", "aprobada_sin_integrar", "aprobada", "escalada", "bloqueada")
TERMINALES = (APROBADA, ESCALADA, BLOQUEADA)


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

    def anotar(self, evento: str, **datos) -> None:
        linea = json.dumps({"hora": self.ahora(), "evento": evento, **datos}, ensure_ascii=False)
        with open(self.ruta_registro, "a", encoding="utf-8") as f:
            f.write(linea + "\n")
            f.flush()
            os.fsync(f.fileno())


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


def prompt_worker(texto_lote: str, tarea: TareaLote, intento: int, motivo_anterior: str) -> str:
    partes = [
        "Eres el worker de un capataz. Trabaja SOLO en la carpeta actual e implementa la tarea de abajo.",
        "Reglas: no borres ni debilites pruebas existentes; no uses skip ni xfail; no cambies la configuración de "
        "pytest ni archivos opencode.json; no uses git. Antes de terminar corre `python -m pytest -q`. "
        "Al terminar responde con un resumen corto de lo que cambiaste.",
        "Contexto del lote:\n" + texto_lote.strip(),
    ]
    if motivo_anterior:
        partes.append(f"El intento anterior (intento {intento - 1}) fue rechazado. Motivo:\n{motivo_anterior}\n"
                      "Corrige eso sin romper lo demás.")
    partes.append(f"TAREA {tarea.id}\n{tarea.texto.strip()}")
    return "\n\n".join(partes)


class Lote:
    def __init__(self, cfg: Config, id_lote: str, texto_lote: str, tareas: list[TareaLote], pizarra: Pizarra):
        self.cfg, self.id, self.texto, self.tareas, self.p = cfg, id_lote, texto_lote, tareas, pizarra
        self.rama = f"lote-{id_lote}"

    # --- arranque ------------------------------------------------------------
    def iniciar(self) -> None:
        if self.p.cargar():
            e = self.p.estado
            if e.get("lote") != self.id or [t["id"] for t in e["tareas"]] != [t.id for t in self.tareas]:
                raise ValueError("el estado guardado es de otro lote o de otro plan: usa otra carpeta de pizarra")
            self.p.anotar("reanudado")
            return
        base = git.resolver(self.cfg.repo, self.cfg.base)
        git.mover_rama(self.cfg.repo, self.rama, base)
        self.p.estado = {"lote": self.id, "rama": self.rama, "base": base, "pausa": None, "modelo_worker": 0,
                         "tareas": [{"id": t.id, "estado": PENDIENTE, "fallos": [], "commit": None,
                                     "revision": None, "segundos_worker": 0.0, "segundos_revisor": 0.0,
                                     "intentos": 0, "modelo_worker": None,
                                     "sesion_worker": None} for t in self.tareas]}
        self.p.guardar()
        self.p.anotar("lote_iniciado", lote=self.id, base=base)

    def _t(self, ident: str) -> dict:
        return next(t for t in self.p.estado["tareas"] if t["id"] == ident)

    # --- bucle ---------------------------------------------------------------
    def correr(self) -> str:
        """Devuelve 'terminado' o 'pausado'."""
        self.iniciar()
        self.p.estado["pausa"] = None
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
        try:
            git.commit_pizarra(c.repo, self.p.carpeta, mensaje=f"pizarra del lote {self.id}")
        except git.ErrorGit as e:
            self.p.anotar("pizarra_no_guardada", motivo=str(e)[:300])
        for rama in (self.rama, "capataz/pizarra"):
            try:
                commit = git.subir(c.repo, rama, c.remoto, c.clave_ssh, c.rama_principal)
                self.p.anotar("rama_subida", rama=rama, commit=commit)
            except (git.ErrorGit, OSError, subprocess.SubprocessError) as e:
                self.p.anotar("subida_fallida", rama=rama, motivo=str(e)[:300])

    def _fallo(self, tarea: TareaLote, t: dict, motivo: str) -> None:
        t["fallos"].append(motivo)
        t["estado"] = PENDIENTE
        self.p.guardar()
        self.p.anotar("intento_fallido", tarea=tarea.id, intento=len(t["fallos"]), motivo=motivo[:600])

    def _pausar(self, tarea: TareaLote, t: dict, quien: str, motivo: str, evento: str = "pausa_por_cupo") -> str:
        self.p.estado["pausa"] = {"tarea": tarea.id, "quien": quien, "motivo": motivo[:300]}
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
        quieta = self.cfg.worker.abortar(sid)
        self.p.anotar("sesion_vieja_cancelada", tarea=tarea.id, sesion=sid, quieta=quieta)
        if quieta:
            t["sesion_worker"] = None
            self.p.guardar()
        return quieta

    def _tarea(self, tarea: TareaLote, t: dict) -> str:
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
            modelo = self._modelo_worker()
            t["estado"], t["intentos"], t["modelo_worker"] = EN_CURSO, intento, modelo
            self.p.guardar()  # antes de actuar
            self.p.anotar("tarea_lanzada", tarea=tarea.id, intento=intento, modelo=modelo)

            trabajo.preparar(c.trabajo, c.repo, base)
            motivo_prev = t["fallos"][-1] if t["fallos"] else ""
            def guardar_sesion(sid, t=t, tarea=tarea):  # antes de mandar la tarea: si hay corte, se sabrá cuál cancelar
                t["sesion_worker"] = sid
                self.p.guardar()
                self.p.anotar("sesion_worker", tarea=tarea.id, sesion=sid)

            r = c.worker.correr_tarea(prompt_worker(self.texto, tarea, intento, motivo_prev), modelo,
                                      c.limites_worker, c.frases_cupo, titulo=f"capataz-worker-{tarea.id}",
                                      al_abrir=guardar_sesion)
            if r.quieta_tras_abort is not False:
                t["sesion_worker"] = None  # terminó, o se canceló y quedó quieta; si sigue ocupada se cancela al volver
            t["segundos_worker"] = round(t["segundos_worker"] + r.segundos, 1)
            self.p.anotar("worker_termino", tarea=tarea.id, estado=r.estado, segundos=r.segundos, modelo=modelo)
            if r.estado == "limite_cupo":
                return self._pausar(tarea, t, "worker", r.motivo)
            if r.estado == "sin_actividad" and self._pasar_al_respaldo(tarea, t, modelo, r.motivo):
                continue  # el mismo intento vuelve a empezar desde cero con el modelo de respaldo
            if r.es_fallo:
                self._fallo(tarea, t, f"el worker no terminó ({r.estado}): {r.motivo}")
                continue

            cambios, sha = trabajo.confirmar(c.repo, base, c.trabajo, rama_tmp, f"{tarea.id} (intento {intento})")
            if cambios.rechazos:
                self._fallo(tarea, t, "cambios no aceptados: " + "; ".join(cambios.rechazos))
                continue
            if sha is None:
                self._fallo(tarea, t, "el worker no cambió ningún archivo")
                continue
            self.p.anotar("cambios_recogidos", tarea=tarea.id, archivos=cambios.archivos, commit=sha)

            rev = self._revisar(tarea, base, sha)
            t["segundos_revisor"] = round(t["segundos_revisor"] + rev.segundos, 1)
            self.p.anotar("revision", tarea=tarea.id, decision=rev.decision, motivo=rev.motivo[:600],
                          intentos_revisor=rev.intentos)
            if rev.decision == "pausa_cupo":
                return self._pausar(tarea, t, "revisor", rev.motivo)
            if rev.decision == "aprobado":
                t["commit"], t["revision"], t["estado"] = sha, rev.decision, SIN_INTEGRAR
                self.p.guardar()  # aprobación anotada antes de avanzar la rama
                self._integrar(tarea, t)
                return "ok"
            detalle = rev.motivo if rev.decision == "escalar" else rev.compuerta[-500:]
            self._fallo(tarea, t, f"{rev.decision}: {detalle}")
        t["estado"] = ESCALADA
        self.p.guardar()
        self.p.anotar("tarea_escalada", tarea=tarea.id, fallos=len(t["fallos"]))
        return "escalada"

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
        """Revisa con el primer modelo; si se cuelga o no termina, con el siguiente (respaldo)."""
        c = self.cfg
        rev = None
        for modelo in c.modelos_revisor:
            rev = c.revisar(c.revisor, modelo, c.repo, base, sha, tarea.ruta, c.python, c.tiempo_pruebas,
                            c.limites_revisor, c.frases_cupo, usuario_pruebas=c.usuario_pruebas)
            if rev.decision != "escalar" or rev.estado_tarea in ("", "terminada"):
                break
            self.p.anotar("revisor_sin_respuesta", tarea=tarea.id, modelo=modelo, motivo=rev.motivo[:200])
        return rev

    def _integrar(self, tarea: TareaLote, t: dict) -> None:
        """Avanza la rama del lote al commit aprobado. Repetirlo no cambia nada."""
        git.mover_rama(self.cfg.repo, self.rama, t["commit"])
        t["estado"] = APROBADA
        self.p.guardar()
        self.p.anotar("tarea_aprobada", tarea=tarea.id, commit=t["commit"])
