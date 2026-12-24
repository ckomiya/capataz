#!/bin/sh
# Instala o reinicia el servicio que atiende /reanudar en Telegram. Repetirlo no daña nada.
#   sudo sh /home/capataz/capataz/scripts/pi/alta_escucha.sh
# Para quitarlo: sudo systemctl disable --now capataz-escucha
set -eu
[ "$(id -u)" = 0 ] || { echo "correr con sudo"; exit 1; }
AQUI="$(cd "$(dirname "$0")" && pwd)/systemd"
install -m 644 "$AQUI/capataz-escucha.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --quiet capataz-escucha.service
systemctl restart capataz-escucha.service
sleep 3
systemctl is-active --quiet capataz-escucha.service \
    || { echo "no arrancó: journalctl -u capataz-escucha -n 20"; exit 1; }
echo "Listo. Escribe /reanudar al bot."
