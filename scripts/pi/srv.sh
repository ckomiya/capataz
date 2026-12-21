#!/bin/sh
# Arranca un opencode serve en la Pi, como ckomiya. Uso: sh ~/srv.sh worker | revisor (copia de scripts/pi/srv.sh)
case "$1" in
  worker) PUERTO=4096; CARPETA=/srv/trabajo-worker
    PERM='{"edit":"allow","bash":{"*":"deny","python -m pytest*":"allow"},"webfetch":"deny","external_directory":"deny"}' ;;
  revisor) PUERTO=4097; CARPETA=/home/ckomiya/revisor-trabajo
    PERM='{"edit":"deny","bash":"deny","webfetch":"deny","external_directory":"deny"}' ;;
  *) echo "uso: sh ~/srv.sh worker|revisor"; exit 2 ;;
esac
umask 000
mkdir -p "$CARPETA" && cd "$CARPETA" || exit 1
export PATH=/srv/venv-worker/bin:$PATH
export OPENCODE_PERMISSION="$PERM"
OPENCODE_SERVER_PASSWORD="$(sudo cat /home/capataz/.config/capataz/opencode_clave)" || exit 1
export OPENCODE_SERVER_PASSWORD
echo "$1 en 127.0.0.1:$PUERTO, carpeta $CARPETA"
exec /home/ckomiya/.opencode/bin/opencode serve --hostname 127.0.0.1 --port "$PUERTO"
