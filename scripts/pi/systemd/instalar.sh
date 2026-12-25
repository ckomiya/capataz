#!/bin/sh
# Instala el arranque automatico del paso 6f. Uso, como ckomiya:  sudo sh instalar.sh
# Crea el usuario «revisor» (sin contrasena ni sudo), los archivos de claves de root y las unidades de systemd.
# No imprime ninguna clave. Se puede correr de nuevo sin danar nada.
set -eu
[ "$(id -u)" = 0 ] || { echo "correr con sudo"; exit 1; }
AQUI="$(cd "$(dirname "$0")" && pwd)"
CLAVES=/home/capataz/.config/capataz
[ -x /opt/opencode/bin/opencode ] || { echo "falta /opt/opencode/bin/opencode (paso 6c)"; exit 1; }
id worker >/dev/null 2>&1 || { echo "falta el usuario worker (paso 6c)"; exit 1; }
[ -s "$CLAVES/opencode_clave_worker" ] && [ -s "$CLAVES/opencode_clave" ] || { echo "faltan las claves en $CLAVES"; exit 1; }
id revisor >/dev/null 2>&1 || useradd -m -s /bin/bash revisor
passwd -l revisor >/dev/null
chmod 700 /home/revisor
install -d -m 777 /srv/trabajo-worker
install -d -m 755 -o revisor -g revisor /srv/revisor-trabajo
install -d -m 700 /etc/capataz
umask 077
{ printf 'OPENCODE_SERVER_PASSWORD=%s\n' "$(cat "$CLAVES/opencode_clave_worker")"
  printf 'OPENCODE_DISABLE_PROJECT_CONFIG=1\n'   # que un repositorio no le cargue plugins ni configuracion
  printf '%s\n' "OPENCODE_PERMISSION='{\"edit\":\"allow\",\"bash\":{\"*\":\"deny\",\"capataz-aislado*\":\"allow\"},\"webfetch\":\"deny\",\"external_directory\":\"deny\"}'"
} > /etc/capataz/worker.env
{ printf 'OPENCODE_SERVER_PASSWORD=%s\n' "$(cat "$CLAVES/opencode_clave")"
  printf 'OPENCODE_DISABLE_PROJECT_CONFIG=1\n'
  printf '%s\n' "OPENCODE_PERMISSION='{\"edit\":\"deny\",\"bash\":\"deny\",\"webfetch\":\"deny\",\"external_directory\":\"deny\"}'"
} > /etc/capataz/revisor.env
for u in opencode-worker.service opencode-revisor.service capataz-lote.service capataz-lote.path; do
  install -m 644 "$AQUI/$u" /etc/systemd/system/
done
systemctl daemon-reload
systemctl enable --now capataz-lote.path
echo "Instalado. capataz-lote.path: $(systemctl is-active capataz-lote.path)"
