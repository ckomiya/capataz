#!/bin/sh
# Da la clave de Google AI Studio al revisor de OpenCode en la Pi. Como ckomiya, sin un lote en marcha:
#   sudo sh /home/capataz/capataz/scripts/pi/alta_google.sh
# Pide la clave sin mostrarla y la guarda en un archivo que solo root puede leer; systemd se la pasa al servidor
# del revisor. Repetirlo cambia la clave. No la imprime ni la deja en el historial.
# Para quitarlo: borrar /etc/capataz/google-revisor.env y
# /etc/systemd/system/opencode-revisor.service.d/google.conf, y correr «sudo systemctl daemon-reload».
set -eu
[ "$(id -u)" = 0 ] || { echo "correr con sudo"; exit 1; }
[ -f /etc/systemd/system/opencode-revisor.service ] || { echo "falta opencode-revisor (corre instalar.sh)"; exit 1; }
! ls /home/capataz/trabajo-pendiente*.json >/dev/null 2>&1 || { echo "hay un lote pendiente o en marcha: espera a que termine"; exit 1; }

printf 'Pega la clave de Google AI Studio (no se verá) y pulsa Enter: '
trap 'stty echo 2>/dev/null || true' EXIT
trap 'exit 1' INT TERM
stty -echo 2>/dev/null || true
IFS= read -r CLAVE
stty echo 2>/dev/null || true
echo
case "$CLAVE" in
    *[!A-Za-z0-9._-]*|"") echo "eso no parece una clave de Google (sin espacios ni comillas); no se guardó nada"; exit 1 ;;
esac
[ "${#CLAVE}" -ge 20 ] || { echo "la clave es demasiado corta; no se guardó nada"; exit 1; }

install -d -m 700 /etc/capataz
( umask 077; printf 'GOOGLE_GENERATIVE_AI_API_KEY=%s\n' "$CLAVE" > /etc/capataz/google-revisor.env )
mkdir -p /etc/systemd/system/opencode-revisor.service.d
printf '[Service]\nEnvironmentFile=-/etc/capataz/google-revisor.env\n' \
    > /etc/systemd/system/opencode-revisor.service.d/google.conf
chmod 644 /etc/systemd/system/opencode-revisor.service.d/google.conf
systemctl daemon-reload
systemctl try-restart opencode-revisor.service
echo "Guardada. El revisor de OpenCode ya puede usar modelos de Google."
