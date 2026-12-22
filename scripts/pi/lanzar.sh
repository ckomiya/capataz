#!/bin/sh
# Deja un lote pendiente; systemd lo arranca (paso 6f). Como capataz:  sh ~/capataz/scripts/pi/lanzar.sh PIZARRA [L-001]
# Con un identificador (paso 6g) toma lotes/<id> de main en GitHub; sin él, el lote de ejemplo L-L2.
# Con SUBIR=1 sube la rama del lote y la pizarra. Mismos modelos y opciones que lote_l2.sh.
set -eu
PIZARRA="${1:?uso: sh lanzar.sh CARPETA_PIZARRA [L-001]}"
ID="${2:-}"
PENDIENTE="$HOME/trabajo-pendiente.json"
[ ! -e "$PENDIENTE" ] || { echo "ya hay un lote pendiente ($PENDIENTE): no se toca"; exit 1; }
LOTE="ejemplos/orquesta/lotes/L-L2"
DESDE="origin/base/L2"
if [ -n "$ID" ]; then
    case "$ID" in L-*[!A-Za-z0-9._-]*) echo "identificador no válido: $ID"; exit 1 ;; L-?*) ;; *) echo "identificador no válido: $ID"; exit 1 ;; esac
    REPO="$HOME/gastos-lote"
    GIT_SSH_COMMAND="ssh -o BatchMode=yes -i $HOME/.ssh/gastos_exp_escritura -o IdentitiesOnly=yes" \
        git -C "$REPO" fetch --quiet git@github.com:ckomiya/gastos-exp.git +refs/heads/main:refs/remotes/origin/main
    DESTINO="$HOME/paquetes/$ID"
    rm -rf "$DESTINO"
    mkdir -p "$DESTINO"
    # El paquete sale de main (lo que Chris fusionó), sin tocar la carpeta de trabajo del repositorio.
    git -C "$REPO" archive --format=tar -o "$DESTINO/paquete.tar" origin/main "lotes/$ID" \
        || { echo "lotes/$ID no está en main: ¿fusionaste el PR del paquete?"; exit 1; }
    tar -xf "$DESTINO/paquete.tar" -C "$DESTINO"
    rm "$DESTINO/paquete.tar"
    LOTE="$DESTINO/lotes/$ID"
    DESDE="origin/main"
fi
LOTE="$LOTE" DESDE="$DESDE" SUBIR="${SUBIR:-}" PIZARRA="$PIZARRA" python3 - "$PENDIENTE" <<'PY'
import json, os, sys
home, destino = os.path.expanduser("~"), sys.argv[1]
args = [os.environ["LOTE"], "--repo", f"{home}/gastos-lote", "--trabajo", "/srv/trabajo-worker",
        "--pizarra", os.path.abspath(os.environ["PIZARRA"]),
        "--ficha", "ejemplos/pi/ficha.toml", "--reglas", "ejemplos/pi/reglas.toml",
        "--agente-worker", "pi-worker", "--agente-revisor", "pi-revisor",
        "--modelo", "opencode/subq-savant-1.4-free", "--modelo-respaldo", "opencode/deepseek-v4.1-flash-free",
        "--modelo-revisor", "opencode/subq-savant-1.4-free", "--modelo-revisor", "opencode/deepseek-v4.1-flash-free",
        "--python", "/srv/venv-worker/bin/python", "--desde", os.environ["DESDE"]]
if os.environ.get("SUBIR") == "1":
    args += ["--remoto", "git@github.com:ckomiya/gastos-exp.git", "--clave-ssh", f"{home}/.ssh/gastos_exp_escritura"]
with open(destino + ".tmp", "w", encoding="utf-8") as f:
    json.dump({"args": args}, f, ensure_ascii=False, indent=1)
os.replace(destino + ".tmp", destino)
PY
echo "Lote pendiente. Para mirarlo: journalctl -u capataz-lote -f"
