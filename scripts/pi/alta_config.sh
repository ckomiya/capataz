#!/bin/sh
# Instala o reinicia la web de configuración (127.0.0.1:8091) y los servicios que cumplen «Ejecutar» (capataz-lanzador)
# y «Examinar» (capataz-examen), y el contador de OpenRouter (capataz-consumo).
# Repetirlo no daña nada; la contraseña se pide una vez.
#   sudo sh /home/capataz/capataz/scripts/pi/alta_config.sh
# Para quitarlos: sudo systemctl disable --now capataz-config capataz-lanzador capataz-examen.path capataz-consumo.timer
set -eu
[ "$(id -u)" = 0 ] || { echo "correr con sudo"; exit 1; }
PUERTO=8091
if [ ! -e /home/capataz/.config/capataz/web_clave ]; then
    sudo -u capataz -H sh -c 'cd /home/capataz/capataz && python3 -m capataz web-clave'
fi
# Nombres con los que se puede llegar por Tailscale (además de 127.0.0.1 y localhost).
NOMBRES=""
if command -v tailscale >/dev/null 2>&1; then
    NOMBRES="$(tailscale status --json | python3 -c '
import json, re, sys
yo = json.load(sys.stdin).get("Self") or {}
completo = (yo.get("DNSName") or "").rstrip(".")
vistos = [completo, completo.split(".")[0]] + list(yo.get("TailscaleIPs") or [])[:1]
print(" ".join(n for n in vistos if re.fullmatch(r"[A-Za-z0-9.-]+", n)))
')"
fi
EXTRA=""
for n in $NOMBRES; do EXTRA="$EXTRA --host-permitido $n"; done
cat > /etc/systemd/system/capataz-config.service <<UNIDAD
[Unit]
Description=capataz: web de configuración (127.0.0.1:$PUERTO)

[Service]
User=capataz
WorkingDirectory=/home/capataz/capataz
Environment=HOME=/home/capataz
ExecStart=/usr/bin/python3 -B -u -m capataz web --puerto $PUERTO --pizarras /srv/pizarras$EXTRA
Restart=on-failure
NoNewPrivileges=yes
PrivateTmp=yes
CapabilityBoundingSet=
IPAddressDeny=any
IPAddressAllow=localhost

[Install]
WantedBy=multi-user.target
UNIDAD
install -m 644 "$(cd "$(dirname "$0")" && pwd)/systemd/capataz-lanzador.service" /etc/systemd/system/
install -m 644 "$(cd "$(dirname "$0")" && pwd)/systemd/capataz-examen.service" \
    "$(cd "$(dirname "$0")" && pwd)/systemd/capataz-examen.path" /etc/systemd/system/
# Consumo de OpenRouter: la copia que ve la clave es de root, el usuario capataz no puede cambiarla
id capataz-consumo >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin capataz-consumo
install -d -m 755 /usr/local/lib/capataz-consumo
install -m 644 "$(cd "$(dirname "$0")/../.." && pwd)/capataz/consumo.py" /usr/local/lib/capataz-consumo/
install -m 644 "$(cd "$(dirname "$0")" && pwd)/systemd/capataz-consumo.service" \
    "$(cd "$(dirname "$0")" && pwd)/systemd/capataz-consumo.timer" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --quiet capataz-consumo.timer
systemctl restart capataz-consumo.timer
systemctl enable --quiet capataz-examen.path
systemctl restart capataz-examen.path
systemctl enable --quiet capataz-lanzador.service
systemctl restart capataz-lanzador.service
systemctl enable --quiet capataz-config.service
systemctl restart capataz-config.service
sleep 2
systemctl is-active --quiet capataz-config.service \
    || { echo "no arrancó: journalctl -u capataz-config -n 20"; exit 1; }
systemctl is-active --quiet capataz-lanzador.service \
    || { echo "no arrancó: journalctl -u capataz-lanzador -n 20"; exit 1; }
echo "En marcha. Para verla desde fuera (mira antes: tailscale serve status):"
echo "  sudo tailscale serve --bg --https=8444 http://127.0.0.1:$PUERTO"
