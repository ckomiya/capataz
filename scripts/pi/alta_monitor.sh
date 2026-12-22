#!/bin/sh
# Prepara /srv/pizarras para que el monitor pueda leer las pizarras. Uso:  sudo sh alta_monitor.sh
# Crea el usuario «monitor» (sin contrasena, sin sudo y sin inicio de sesion). Solo capataz escribe en la carpeta;
# monitor la lee por su grupo; worker, revisor y los demas no entran. Se puede correr de nuevo sin danar nada.
set -eu
[ "$(id -u)" = 0 ] || { echo "correr con sudo"; exit 1; }
CARPETA=/srv/pizarras
id capataz >/dev/null 2>&1 || { echo "falta el usuario capataz (ver README: instalacion)"; exit 1; }
[ ! -L "$CARPETA" ] || { echo "$CARPETA es un enlace: no se toca"; exit 1; }
id monitor >/dev/null 2>&1 || useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin monitor
# El 2 inicial hace que lo que cree capataz adentro quede en el grupo monitor.
install -d -m 2750 -o capataz -g monitor "$CARPETA"

echo "comprobaciones"
FALLOS=0
mal() { echo "  MAL: $1"; FALLOS=1; }
bien() { echo "  bien: $1"; }
cd /
P="$CARPETA/.prueba-$$"
trap 'rm -rf "$P"' EXIT
sudo -u capataz sh -c 'umask 022; mkdir "$0" && echo ok > "$0/estado.json"' "$P" || mal "capataz no puede escribir"
if sudo -u monitor cat "$P/estado.json" >/dev/null 2>&1; then bien "monitor lee"; else mal "monitor no puede leer"; fi
if sudo -u monitor sh -c 'echo x >> "$0"' "$P/estado.json" 2>/dev/null; then mal "monitor puede escribir"; else bien "monitor no escribe"; fi
if sudo -u monitor touch "$CARPETA/.intruso" 2>/dev/null; then rm -f "$CARPETA/.intruso"; mal "monitor puede crear archivos"; else bien "monitor no crea archivos"; fi
for u in worker revisor; do
  id "$u" >/dev/null 2>&1 || continue
  if sudo -u "$u" ls "$CARPETA" >/dev/null 2>&1; then mal "$u puede entrar"; else bien "$u no entra"; fi
done
if sudo -u monitor ls /home/capataz/.config/capataz >/dev/null 2>&1; then mal "monitor ve las claves de capataz"; else bien "monitor no ve las claves"; fi
if [ "$FALLOS" = 0 ]; then echo "MONITOR LISTO: usa pizarras dentro de $CARPETA"; else exit 1; fi
