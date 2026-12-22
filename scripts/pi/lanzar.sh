#!/bin/sh
# Deja un lote pendiente; systemd lo arranca (paso 6f). Como capataz:  sh ~/capataz/scripts/pi/lanzar.sh PIZARRA [L-001]
# Con un identificador (paso 6g) toma lotes/<id> de la rama principal en GitHub; sin él, el lote de ejemplo L-L2.
# El proyecto (repositorio, rama, copia y llave) sale de la ficha. Para otro proyecto:  FICHA=ejemplos/pi/ficha-X.toml sh ...
# Con SUBIR=1 sube la rama del lote y la pizarra. Mismos modelos y opciones que lote_l2.sh.
set -eu
PIZARRA="${1:?uso: sh lanzar.sh CARPETA_PIZARRA [L-001]}"
ID="${2:-}"
PENDIENTE="$HOME/trabajo-pendiente.json"
[ ! -e "$PENDIENTE" ] || { echo "ya hay un lote pendiente ($PENDIENTE): no se toca"; exit 1; }
RAIZ="$(cd "$(dirname "$0")/../.." && pwd)"
PREDETERMINADA="ejemplos/pi/ficha.toml"
FICHA="${FICHA:-$PREDETERMINADA}"   # relativa a la carpeta del capataz, que es donde corre el servicio
[ -f "$RAIZ/$FICHA" ] || { echo "no existe la ficha $RAIZ/$FICHA"; exit 1; }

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
LOTE="$LOTE" DESDE="$DESDE" SUBIR="${SUBIR:-}" PIZARRA="$PIZARRA" FICHA="$FICHA" REPO="$REPO" REMOTO="$REMOTO" LLAVE="$LLAVE" \
    python3 - "$PENDIENTE" <<'PY'
import json, os, sys
e, destino = os.environ, sys.argv[1]
args = [e["LOTE"], "--repo", e["REPO"], "--trabajo", "/srv/trabajo-worker",
        "--pizarra", os.path.abspath(e["PIZARRA"]),
        "--ficha", e["FICHA"], "--reglas", os.path.join(os.path.dirname(e["FICHA"]), "reglas.toml"),
        "--agente-worker", "pi-worker", "--agente-revisor", "pi-revisor",
        "--modelo", "opencode/subq-savant-1.4-free", "--modelo-respaldo", "opencode/deepseek-v4.1-flash-free",
        "--modelo-revisor", "opencode/subq-savant-1.4-free", "--modelo-revisor", "opencode/deepseek-v4.1-flash-free",
        "--python", "/srv/venv-worker/bin/python", "--desde", e["DESDE"]]
if e.get("SUBIR") == "1":
    args += ["--remoto", e["REMOTO"], "--clave-ssh", e["LLAVE"]]
with open(destino + ".tmp", "w", encoding="utf-8") as f:
    json.dump({"args": args}, f, ensure_ascii=False, indent=1)
os.replace(destino + ".tmp", destino)
PY
echo "Lote pendiente ($(basename "$REPO")). Para mirarlo: journalctl -u capataz-lote -f"
