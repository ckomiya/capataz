#!/bin/sh
# Activa otro dev además de la Pi: su propio lote pendiente y su propio servicio. Repetirlo no daña nada.
#   sudo sh /home/capataz/capataz/scripts/pi/alta_dev.sh laptop
# Necesita instalar.sh ya corrido (y alta_puente.sh si el dev está en otra máquina).
# Para quitarlo: sudo systemctl disable --now capataz-lote-dev@laptop.path
set -eu
[ "$(id -u)" = 0 ] || { echo "correr con sudo"; exit 1; }
DEV="${1:?uso: sudo sh alta_dev.sh laptop}"
case "$DEV" in pi) echo "la Pi ya tiene su servicio (capataz-lote)"; exit 1 ;; *[!a-z0-9]*) echo "nombre de dev no válido: $DEV"; exit 1 ;; esac
AQUI="$(cd "$(dirname "$0")" && pwd)/systemd"
[ -f /etc/systemd/system/opencode-revisor.service ] || { echo "falta el revisor (corre instalar.sh)"; exit 1; }
for u in capataz-lote-dev@.service capataz-lote-dev@.path; do
  install -m 644 "$AQUI/$u" /etc/systemd/system/
done
systemctl daemon-reload
systemctl enable --now "capataz-lote-dev@$DEV.path"
echo "Listo. Lanzar para ese dev: DEV=$DEV ... sh scripts/pi/lanzar.sh PIZARRA L-00X"
