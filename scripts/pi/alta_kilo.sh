#!/bin/sh
# Deja Kilo listo como respaldo en la Pi. Repetirlo no daña nada. Como ckomiya:
#   sudo sh /home/capataz/capataz/scripts/pi/alta_kilo.sh
# Necesita instalar.sh ya corrido. Instala Kilo en /opt/kilo si falta, genera dos claves (no las imprime)
# y crea los servicios kilo-worker (4296, edita y corre solo pytest) y kilo-revisor (4297, solo lectura).
# Para quitarlo: borrar esos dos servicios y /etc/systemd/system/capataz-lote.service.d/kilo.conf.
set -eu
[ "$(id -u)" = 0 ] || { echo "correr con sudo"; exit 1; }
CLAVES=/home/capataz/.config/capataz
id worker >/dev/null 2>&1 && id revisor >/dev/null 2>&1 || { echo "faltan los usuarios worker o revisor (corre instalar.sh)"; exit 1; }
[ "$(uname -m)" = aarch64 ] || { echo "esto es para una Pi de 64 bits"; exit 1; }

VERSION=7.11.2
SUMA=7510407a5e9a92065ac490547bcd0f4fd4442b1a86b512f4146ebb2c686e1880
if [ "$(/opt/kilo/bin/kilo --version 2>/dev/null || true)" != "$VERSION" ]; then
    TMP="$(mktemp -d)"
    curl -fsSL -o "$TMP/kilo.tgz" "https://registry.npmjs.org/@kilocode/cli-linux-arm64/-/cli-linux-arm64-$VERSION.tgz"
    echo "$SUMA  $TMP/kilo.tgz" | sha256sum -c - >/dev/null || { rm -rf "$TMP"; echo "la descarga no coincide"; exit 1; }
    mkdir -p /opt/kilo
    tar -xzf "$TMP/kilo.tgz" -C /opt/kilo --strip-components=1 --no-same-owner
    chmod -R a+rX /opt/kilo
    rm -rf "$TMP"
fi

clave() {   # crea la clave como capataz, sin mostrarla, si no existe
    [ -s "$CLAVES/$1" ] || sudo -u capataz sh -c 'umask 077; python3 -c "import secrets;print(secrets.token_urlsafe(32))" > "$0"' "$CLAVES/$1"
}
clave kilo_clave_worker
clave kilo_clave_revisor

install -d -m 700 /etc/capataz
umask 077
escribir_env() {   # archivo, clave, permisos
    { printf 'KILO_SERVER_PASSWORD=%s\n' "$(cat "$CLAVES/$2")"
      printf 'KILO_SERVER_USERNAME=opencode\n'        # el usuario con el que entra el capataz
      printf 'KILO_DISABLE_PROJECT_CONFIG=1\n'        # que un repositorio no le cargue configuracion
      printf 'KILO_DISABLE_AUTOUPDATE=1\n'
      printf "KILO_PERMISSION='%s'\n" "$3"
    } > "/etc/capataz/$1"
}
escribir_env kilo-worker.env kilo_clave_worker '{"edit":"allow","bash":{"*":"deny","python -m pytest*":"allow"},"webfetch":"deny","external_directory":"deny"}'
escribir_env kilo-revisor.env kilo_clave_revisor '{"edit":"deny","bash":"deny","webfetch":"deny","external_directory":"deny"}'
umask 022

unidad() {   # rol, usuario, carpeta, puerto, PATH, umask
    cat > "/etc/systemd/system/kilo-$1.service" <<UNIT
[Unit]
Description=kilo serve del $1 (capataz)
StopWhenUnneeded=yes

[Service]
User=$2
Group=$2
WorkingDirectory=$3
EnvironmentFile=/etc/capataz/kilo-$1.env
Environment=HOME=/home/$2
Environment=PATH=$5
UMask=$6
ExecStart=/opt/kilo/bin/kilo serve --hostname 127.0.0.1 --port $4
Restart=on-failure
RestartSec=5
NoNewPrivileges=yes
UNIT
}
unidad worker worker /srv/trabajo-worker 4296 /srv/venv-worker/bin:/usr/local/bin:/usr/bin:/bin 0000
unidad revisor revisor /srv/revisor-trabajo 4297 /usr/local/bin:/usr/bin:/bin 0022

# Wants y no Requires: si Kilo falla, el lote sigue con OpenCode.
mkdir -p /etc/systemd/system/capataz-lote.service.d
cat > /etc/systemd/system/capataz-lote.service.d/kilo.conf <<'UNIT'
[Unit]
Wants=kilo-worker.service kilo-revisor.service
After=kilo-worker.service kilo-revisor.service
UNIT
systemctl daemon-reload
echo "Listo. Los servicios arrancan solos con cada lote."
