#!/bin/sh
# Deja el lote L-L2 pendiente; systemd lo arranca (paso 6f). Como capataz:  sh ~/capataz/scripts/pi/lanzar.sh PIZARRA
# Con SUBIR=1 sube la rama del lote y la pizarra. Mismos modelos y opciones que lote_l2.sh.
set -eu
PIZARRA="${1:?uso: sh lanzar.sh CARPETA_PIZARRA}"
PENDIENTE="$HOME/trabajo-pendiente.json"
[ ! -e "$PENDIENTE" ] || { echo "ya hay un lote pendiente ($PENDIENTE): no se toca"; exit 1; }
SUBIR="${SUBIR:-}" PIZARRA="$PIZARRA" python3 - "$PENDIENTE" <<'PY'
import json, os, sys
home, destino = os.path.expanduser("~"), sys.argv[1]
args = ["ejemplos/orquesta/lotes/L-L2", "--repo", f"{home}/gastos-lote", "--trabajo", "/srv/trabajo-worker",
        "--pizarra", os.path.abspath(os.environ["PIZARRA"]),
        "--ficha", "ejemplos/pi/ficha.toml", "--reglas", "ejemplos/pi/reglas.toml",
        "--agente-worker", "pi-worker", "--agente-revisor", "pi-revisor",
        "--modelo", "opencode/subq-savant-1.4-free", "--modelo-respaldo", "opencode/deepseek-v4.1-flash-free",
        "--modelo-revisor", "opencode/subq-savant-1.4-free", "--modelo-revisor", "opencode/deepseek-v4.1-flash-free",
        "--python", "/srv/venv-worker/bin/python", "--desde", "origin/base/L2"]
if os.environ.get("SUBIR") == "1":
    args += ["--remoto", "git@github.com:ckomiya/gastos-exp.git", "--clave-ssh", f"{home}/.ssh/gastos_exp_escritura"]
with open(destino + ".tmp", "w", encoding="utf-8") as f:
    json.dump({"args": args}, f, ensure_ascii=False, indent=1)
os.replace(destino + ".tmp", destino)
PY
echo "Lote pendiente. Para mirarlo: journalctl -u capataz-lote -f"
