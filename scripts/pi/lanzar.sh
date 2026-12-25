#!/bin/sh
# Deja un lote pendiente; systemd lo arranca (paso 6f). Como capataz:  sh ~/capataz/scripts/pi/lanzar.sh PIZARRA [L-001]
# Con un identificador (paso 6g) toma lotes/<id> de la rama principal en GitHub; sin él, el lote de ejemplo L-L2.
# El proyecto (repositorio, rama, copia y llave) sale de la ficha. Para otro proyecto:  FICHA=ejemplos/pi/ficha-X.toml sh ...
# Con SUBIR=1 sube la rama del lote y la pizarra. Mismos modelos y opciones que lote_l2.sh.
# WORKER=NOMBRE lanza con ese worker (ver `python3 -m capataz equipos`): la máquina y los agentes salen de él.
# DEV=laptop lanza el lote para la laptop (antes, una vez: sudo sh scripts/pi/alta_dev.sh laptop). Sin DEV es la Pi.
# Cada dev lleva un lote a la vez; el revisor y Telegram se turnan.
set -eu
PIZARRA="${1:?uso: sh lanzar.sh CARPETA_PIZARRA [L-001]}"
ID="${2:-}"
WORKER="${WORKER:-}"
RAIZ="$(cd "$(dirname "$0")/../.." && pwd)"
PREDETERMINADA="ejemplos/pi/ficha.toml"
FICHA="${FICHA:-$PREDETERMINADA}"   # relativa a la carpeta del capataz, que es donde corre el servicio
[ -f "$RAIZ/$FICHA" ] || { echo "no existe la ficha $RAIZ/$FICHA"; exit 1; }
AJUSTES_WORKER="$HOME/.config/capataz/ajustes-lotes/worker-$$.json"
elegido="$(WORKER="$WORKER" DEV="${DEV:-pi}" python3 - "$RAIZ" "$FICHA" "$AJUSTES_WORKER" <<'PY'
import os, sys
from pathlib import Path
raiz, ficha, destino = sys.argv[1:]
sys.path.insert(0, raiz)
from capataz import ajustes, equipos, web_config
try:
    carpeta, actuales = Path(raiz, ficha).parent, ajustes.leer()
    todas, worker = web_config.fichas(carpeta), os.environ["WORKER"]
    if not worker and actuales.get("equipos"):   # sin elegir: el primero del proyecto en esa máquina
        worker = equipos.por_defecto(todas, actuales, Path(ficha).name, os.environ["DEV"])
        if not worker:
            sys.exit(f"el proyecto no tiene un worker en {os.environ['DEV']}: elige uno con WORKER=NOMBRE")
    if worker:
        usada, maquina, lote = equipos.para_lote(todas, actuales, Path(ficha).name, worker)
        ajustes.guardar(lote, destino)
        print(Path(ficha).parent / usada, maquina)
except (OSError, ValueError, KeyError) as e:
    sys.exit(f"no se puede lanzar con ese worker: {e}")
PY
)" || exit 1
if [ -n "$elegido" ]; then
    FICHA="${elegido% *}"
    DEV="${elegido##* }"
else
    AJUSTES_WORKER=""
fi
DEV="${DEV:-pi}"   # la máquina que hace de dev: sus agentes worker son los de este lote
case "$DEV" in *[!a-z0-9]*) echo "DEV no válido: $DEV"; exit 1 ;; esac
if [ "$DEV" = pi ]; then PENDIENTE="$HOME/trabajo-pendiente.json"
else PENDIENTE="$HOME/trabajo-pendiente-$DEV.json"; fi
[ ! -e "$PENDIENTE" ] || { echo "ya hay un lote pendiente ($PENDIENTE): no se toca"; exit 1; }

campo() {   # imprime un campo de [proyecto]; las rutas con ~ salen completas
    python3 - "$RAIZ/$FICHA" "$1" <<'PY'
import os, sys, tomllib
with open(sys.argv[1], "rb") as f:
    valor = tomllib.load(f)["proyecto"].get(sys.argv[2], "")
if not valor or valor.startswith("-") or any(c.isspace() for c in valor):
    sys.exit(f"la ficha no trae un «{sys.argv[2]}» válido en [proyecto]")
print(os.path.expanduser(valor))
PY
}
REMOTO="$(campo remoto)"
RAMA="$(campo rama_principal)"
REPO="$(campo clon)"
LLAVE="$(campo clave_ssh_archivo)"

# Antes de tocar nada: que otro dev no esté con esta pizarra o con este lote de este proyecto.
python3 - "$HOME" "$PIZARRA" "${ID:+$HOME/paquetes/$(basename "$REPO")/$ID/lotes/$ID}" <<'PY'
import glob, json, os, sys
casa, pizarra, lote = sys.argv[1:]
for ruta in glob.glob(os.path.join(glob.escape(casa), "trabajo-pendiente*.json")):
    with open(ruta, encoding="utf-8") as f:
        args = json.load(f)["args"]
    if args[args.index("--pizarra") + 1] == os.path.abspath(pizarra):
        sys.exit(f"esa carpeta de pizarra ya la usa otro lote pendiente ({ruta})")
    if lote and args[0] == lote:
        sys.exit(f"ese lote de este proyecto ya está pendiente ({ruta})")
PY

# Copia de los ajustes de la web para este lote: lo que se cambie después vale desde el siguiente.
AJUSTES="$(AJUSTES_WORKER="$AJUSTES_WORKER" python3 - "$RAIZ" "$PIZARRA" <<'PY'
import hashlib, os, sys
sys.path.insert(0, sys.argv[1])
from capataz import ajustes
nombre = hashlib.sha256(os.path.abspath(sys.argv[2]).encode()).hexdigest()[:12]
destino = os.path.expanduser(f"~/.config/capataz/ajustes-lotes/{nombre}.json")
origen = os.environ.get("AJUSTES_WORKER")
ajustes.guardar(ajustes.leer(origen or None), destino)
if origen:
    os.unlink(origen)
print(destino)
PY
)"
export CAPATAZ_AJUSTES="$AJUSTES"

if [ -n "$ID" ]; then
    case "$ID" in L-*[!A-Za-z0-9._-]*) echo "identificador no válido: $ID"; exit 1 ;; L-?*) ;; *) echo "identificador no válido: $ID"; exit 1 ;; esac
    [ -d "$REPO" ] || { echo "falta la copia del proyecto en $REPO (ver README: otro proyecto)"; exit 1; }
    GIT_SSH_COMMAND="ssh -o BatchMode=yes -i $LLAVE -o IdentitiesOnly=yes" \
        git -C "$REPO" fetch --quiet "$REMOTO" "+refs/heads/$RAMA:refs/remotes/origin/$RAMA"
    DESTINO="$HOME/paquetes/$(basename "$REPO")/$ID"   # por proyecto: dos proyectos pueden tener su propio L-001
    rm -rf "$DESTINO"
    mkdir -p "$DESTINO"
    # El paquete sale de la rama principal (lo que Chris fusionó), sin tocar la carpeta de trabajo del repositorio.
    git -C "$REPO" archive --format=tar -o "$DESTINO/paquete.tar" "origin/$RAMA" "lotes/$ID" \
        || { echo "lotes/$ID no está en $RAMA: ¿fusionaste el PR del paquete?"; exit 1; }
    tar -xf "$DESTINO/paquete.tar" -C "$DESTINO"
    rm "$DESTINO/paquete.tar"
    LOTE="$DESTINO/lotes/$ID"
    DESDE="origin/$RAMA"
else
    [ "$FICHA" = "$PREDETERMINADA" ] || { echo "el lote de ejemplo es de gastos-exp: con otra ficha hace falta el identificador"; exit 1; }
    LOTE="ejemplos/orquesta/lotes/L-L2"
    DESDE="origin/base/L2"
fi
DEV="$DEV" LOTE="$LOTE" RUTA_FICHA="$RAIZ/$FICHA" DESDE="$DESDE" SUBIR="${SUBIR:-}" PIZARRA="$PIZARRA" FICHA="$FICHA" REPO="$REPO" REMOTO="$REMOTO" LLAVE="$LLAVE" \
    WORKER="$WORKER" RAIZ="$RAIZ" python3 - "$PENDIENTE" <<'PY'
import json, os, sys
from pathlib import Path
sys.path.insert(0, os.environ["RAIZ"])
from capataz.comun import Resultado
from capataz.ficha import leer_toml
e, destino = os.environ, sys.argv[1]
args = [e["LOTE"], "--repo", e["REPO"], "--trabajo", "/srv/trabajo-worker",
        "--pizarra", os.path.abspath(e["PIZARRA"]),
        "--ficha", e["FICHA"], "--reglas", os.path.join(os.path.dirname(e["FICHA"]), "reglas.toml"),
        "--modelo", "opencode/deepseek-v4.1-flash-free", "--modelo-respaldo", "opencode/mimo-v2.6-flash-free",
        "--modelo-revisor", "opencode/deepseek-v4.1-flash-free", "--modelo-revisor", "opencode/mimo-v2.6-flash-free",
        "--python", "/srv/venv-worker/bin/python", "--desde", e["DESDE"]]
# Worker y revisor, en el orden de la ficha: el primero manda y los demás son respaldo. La lista de workers puede
# mezclar máquinas: van primero los de la máquina elegida y detrás los de las otras (se saltan si tienen otro lote).
res = Resultado()
ficha = leer_toml(Path(e["RUTA_FICHA"]), res)
if ficha is None:
    sys.exit(res.errores[0])
agentes = ficha["agente"]
# Los workers son los del dev; los revisores, todos (se turnan entre lotes).
for rol in ("worker", "revisor"):
    activos = [a for a in agentes if a.get("estado") == "activo" and a.get("herramienta") in ("opencode", "kilo", "claude")
               and rol in a.get("roles", [])]
    if rol == "worker" and not e.get("WORKER"):   # con worker elegido, su orden ya viene puesto
        activos.sort(key=lambda a: a.get("maquina") != e["DEV"])   # estable: dentro de cada grupo, el orden de la ficha
    nombres = [a["nombre"] for a in activos]
    if not any(rol == "revisor" or (a.get("maquina") == e["DEV"] and not a.get("a_pedido")) for a in activos):
        otros = sorted({a.get("maquina", "") for a in activos} - {e["DEV"]})
        sys.exit(f"la ficha no tiene un agente activo para {rol} en «{e['DEV']}»"
                 + (f" (los hay en: {', '.join(otros)}; usa DEV=...)" if otros and rol == "worker" else ""))
    for nombre in nombres:
        args += [f"--agente-{rol}", nombre]
args += ["--ajustes", os.environ["CAPATAZ_AJUSTES"]]
args += ["--dev", e["DEV"], "--turnos", os.path.expanduser("~/.config/capataz/turnos")]
if e.get("SUBIR") == "1":
    args += ["--remoto", e["REMOTO"], "--clave-ssh", e["LLAVE"]]
with open(destino + ".tmp", "w", encoding="utf-8") as f:
    json.dump({"args": args}, f, ensure_ascii=False, indent=1)
os.replace(destino + ".tmp", destino)
PY
# El equipo de la ficha, junto a la pizarra, para el monitor. Si no se puede, el lote corre igual.
JUNTO="$(cd "$(dirname "$PIZARRA")" 2>/dev/null && pwd)" || JUNTO=""
[ -z "$JUNTO" ] || (cd "$RAIZ" && python3 -m capataz equipo --ficha "$FICHA" --destino "$JUNTO") || true
SERVICIO=capataz-lote
[ "$DEV" = pi ] || SERVICIO="capataz-lote-dev@$DEV"
if [ "$DEV" != pi ] && command -v systemctl >/dev/null && ! systemctl is-active --quiet "$SERVICIO.path"; then
    echo "AVISO: falta activar este dev: sudo sh $RAIZ/scripts/pi/alta_dev.sh $DEV"
fi
echo "Lote pendiente ($(basename "$REPO"), dev $DEV). Para mirarlo: journalctl -u $SERVICIO -f"
