#!/bin/sh
# Da de baja al worker de la Pi (paso 6h). Uso, como ckomiya:  sudo sh baja_worker.sh --confirmar
# BORRA el usuario «worker» y su carpeta, /srv/venv-worker, /srv/trabajo-worker, /opt/opencode, su clave y su regla
# de sudoers, y apaga el arranque automatico. No toca capataz, sus pizarras, las llaves de GitHub ni Telegram.
set -eu
[ "$(id -u)" = 0 ] || { echo "correr con sudo"; exit 1; }
[ "${1:-}" = "--confirmar" ] || { echo "esto borra el worker. Para seguir: sudo sh baja_worker.sh --confirmar"; exit 1; }
CAPATAZ=/home/capataz
ORIGEN="${OPENCODE_ORIGEN:-/home/${SUDO_USER:-ckomiya}/.opencode/bin/opencode}"
! ls "$CAPATAZ"/trabajo-pendiente*.json >/dev/null 2>&1 || { echo "hay un lote pendiente: no se borra nada"; exit 1; }
if systemctl is-active --quiet capataz-lote; then echo "hay un lote corriendo: no se borra nada"; exit 1; fi
[ -x "$ORIGEN" ] || { echo "no encuentro OpenCode en $ORIGEN: sin el no se podria rehacer el alta. No se borra nada"; exit 1; }

systemctl disable --now capataz-lote.path 2>/dev/null || true
systemctl stop opencode-worker opencode-revisor 2>/dev/null || true
if id worker >/dev/null 2>&1; then
  if pgrep -u worker >/dev/null; then
    echo "worker todavia tiene programas abiertos (tmux?). Cierralos y repite:"; pgrep -u worker -a; exit 1
  fi
  # Sus temporales: si quedan, el worker nuevo (otro numero de usuario) no puede usarlos y las pruebas fallan.
  find /tmp /var/tmp /dev/shm -xdev -user worker -delete
  userdel -r worker 2>/dev/null || userdel -r worker
fi
rm -rf /srv/venv-worker /srv/trabajo-worker /opt/opencode
rm -f /etc/sudoers.d/capataz-worker /etc/capataz/worker.env "$CAPATAZ/.config/capataz/opencode_clave_worker"
echo "Worker dado de baja. Para darlo de alta: sudo sh alta_worker.sh"
