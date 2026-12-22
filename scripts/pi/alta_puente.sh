#!/bin/sh
# Prepara la Pi para recibir el puente de la laptop. Repetirlo no daña nada.
#   sudo sh ~/capataz/scripts/pi/alta_puente.sh puente.pub puente_clave
# Crea el usuario «puente», que solo puede abrir los puertos 4098-4100 en 127.0.0.1 (sin consola ni comandos),
# y deja la clave del puente donde la lee el capataz. Borra el archivo de la clave que copiaste.
set -eu
[ "$(id -u)" = 0 ] || { echo "correlo con sudo"; exit 1; }
PUB="${1:?uso: sudo sh alta_puente.sh puente.pub puente_clave}"
CLAVE="${2:?falta el archivo de la clave del puente}"
LINEA="$(head -n 1 "$PUB" | tr -d '\r')"
case "$LINEA" in "ssh-ed25519 "*) ;; *) echo "$PUB no parece una llave publica ed25519"; exit 1 ;; esac
[ -s "$CLAVE" ] || { echo "el archivo de la clave esta vacio"; exit 1; }

id puente >/dev/null 2>&1 || useradd --system --create-home --home-dir /home/puente --shell /usr/sbin/nologin puente
install -d -o root -g root -m 755 /home/puente/.ssh
OPCIONES='restrict,port-forwarding,permitlisten="127.0.0.1:4098",permitlisten="127.0.0.1:4099",permitlisten="127.0.0.1:4100"'
printf '%s %s\n' "$OPCIONES" "$LINEA" > /home/puente/.ssh/authorized_keys
chmod 644 /home/puente/.ssh/authorized_keys

CONF=/etc/ssh/sshd_config.d/capataz-puente.conf
cat > "$CONF" <<'CFG'
Match User puente
    AllowTcpForwarding remote
    PermitListen 127.0.0.1:4098 127.0.0.1:4099 127.0.0.1:4100
    PermitTTY no
    X11Forwarding no
    AllowAgentForwarding no
    ForceCommand /bin/false
    PasswordAuthentication no
    ClientAliveInterval 15
    ClientAliveCountMax 3
CFG
chmod 644 "$CONF"
sshd -t || { rm -f "$CONF"; echo "sshd no acepta la configuracion; no se cambio nada"; exit 1; }
systemctl reload ssh

install -d -o capataz -g capataz -m 700 /home/capataz/.config/capataz
TMP="$(mktemp)"
tr -d '\r\n' < "$CLAVE" > "$TMP"
install -o capataz -g capataz -m 600 "$TMP" /home/capataz/.config/capataz/puente_clave
rm -f "$TMP" "$CLAVE"
echo "Listo: usuario puente creado y clave guardada."
