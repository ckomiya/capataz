#!/bin/sh
# Arranca un opencode serve en la Pi, como ckomiya. Uso: sh ~/srv.sh worker | revisor (copia de scripts/pi/srv.sh)
case "$1" in
  worker) PUERTO=4096; CARPETA=/srv/trabajo-worker; CLAVE=opencode_clave_worker; USUARIO=worker
    PERM='{"edit":"allow","bash":{"*":"deny","capataz-aislado*":"allow"},"webfetch":"deny","external_directory":"deny"}' ;;
  revisor) PUERTO=4097; CARPETA=/home/ckomiya/revisor-trabajo; CLAVE=opencode_clave; USUARIO=ckomiya
    PERM='{"edit":"deny","bash":"deny","webfetch":"deny","external_directory":"deny"}' ;;
  *) echo "uso: sh ~/srv.sh worker|revisor"; exit 2 ;;
esac
umask 000
export OPENCODE_DISABLE_PROJECT_CONFIG=1
mkdir -p "$CARPETA" && cd "$CARPETA" || exit 1
export OPENCODE_PERMISSION="$PERM"
# Cada servidor tiene su propia clave: el worker corre codigo del modelo y no debe conocer la del revisor.
OPENCODE_SERVER_PASSWORD="$(sudo cat /home/capataz/.config/capataz/$CLAVE)" || exit 1
export OPENCODE_SERVER_PASSWORD
echo "$1 en 127.0.0.1:$PUERTO como $USUARIO, carpeta $CARPETA"
if [ "$USUARIO" = worker ]; then
  # Sin llaves de GitHub ni acceso a las carpetas de capataz y ckomiya. El programa y el venv estan en /opt y /srv.
  export PATH=/srv/venv-worker/bin:/usr/local/bin:/usr/bin:/bin
  exec sudo --preserve-env=OPENCODE_DISABLE_PROJECT_CONFIG,OPENCODE_PERMISSION,OPENCODE_SERVER_PASSWORD,PATH -u worker -H \
    sh -c 'umask 000; exec /opt/opencode/bin/opencode serve --hostname 127.0.0.1 --port "$0"' "$PUERTO"
fi
export PATH=/srv/venv-worker/bin:$PATH
exec /home/ckomiya/.opencode/bin/opencode serve --hostname 127.0.0.1 --port "$PUERTO"
