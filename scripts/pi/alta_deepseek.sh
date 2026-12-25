#!/bin/sh
# Da tu clave de DeepSeek (de pago) al worker de OpenCode en la Pi. Como ckomiya, sin un lote en marcha:
#   sudo sh /home/capataz/capataz/scripts/pi/alta_deepseek.sh
# Pide la clave sin mostrarla y la guarda en un archivo que solo root puede leer. Repetirlo cambia la clave.
# Para quitarlo: borrar /etc/capataz/deepseek-worker.env, /etc/systemd/system/opencode-worker.service.d/deepseek.conf
# y /home/capataz/.config/capataz/de_pago.json; luego «sudo systemctl daemon-reload» y reiniciar opencode-worker.
set -eu
[ "$(id -u)" = 0 ] || { echo "correr con sudo"; exit 1; }
[ -f /etc/systemd/system/opencode-worker.service ] || { echo "falta opencode-worker (corre instalar.sh)"; exit 1; }
! ls /home/capataz/trabajo-pendiente*.json >/dev/null 2>&1 || { echo "hay un lote pendiente o en marcha: espera a que termine"; exit 1; }

echo "OJO: el worker ejecuta código que escribe un modelo, y ese código puede leer esta clave."
echo "Usa una clave solo para esto y con poco saldo: lo más que se puede perder es ese saldo."
printf 'Escribe SI para seguir: '
IFS= read -r OK
[ "$OK" = SI ] || { echo "no se guardó nada"; exit 1; }
printf 'Pega la clave de DeepSeek (no se verá) y pulsa Enter: '
trap 'stty echo 2>/dev/null || true' EXIT
trap 'exit 1' INT TERM
stty -echo 2>/dev/null || true
IFS= read -r CLAVE
stty echo 2>/dev/null || true
echo
case "$CLAVE" in
    sk-*) ;;
    *) echo "eso no parece una clave de DeepSeek (empiezan con sk-); no se guardó nada"; exit 1 ;;
esac

install -d -m 700 /etc/capataz
( umask 077; printf 'DEEPSEEK_API_KEY=%s\n' "$CLAVE" > /etc/capataz/deepseek-worker.env )
mkdir -p /etc/systemd/system/opencode-worker.service.d
printf '[Service]\nEnvironmentFile=-/etc/capataz/deepseek-worker.env\n' \
    > /etc/systemd/system/opencode-worker.service.d/deepseek.conf
chmod 644 /etc/systemd/system/opencode-worker.service.d/deepseek.conf
sudo -u capataz -H sh -c 'mkdir -p ~/.config/capataz && echo "[\"deepseek\"]" > ~/.config/capataz/de_pago.json'
systemctl daemon-reload
systemctl try-restart opencode-worker.service
echo "Guardada. En la web de configuración ya puedes elegir un modelo de DeepSeek (marcado «de pago»)."
