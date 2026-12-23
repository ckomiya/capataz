#!/bin/sh
# Instala o actualiza el monitor como servicio en la Pi. Uso, como ckomiya:  sudo sh alta_monitor_servicio.sh
# Copia «monitor/» de la rama main de capataz-monitor a /opt/capataz-monitor (de root) y lo corre como el usuario
# «monitor», que solo lee /srv/pizarras. Escucha en 127.0.0.1; no configura Tailscale: imprime la orden al final.
# Se puede correr de nuevo sin danar nada.
set -eu
[ "$(id -u)" = 0 ] || { echo "correr con sudo"; exit 1; }
AQUI="$(cd "$(dirname "$0")" && pwd)"
CLON=/home/capataz/monitor-lote
LLAVE=/home/capataz/.ssh/monitor_escritura
DESTINO=/opt/capataz-monitor
PUERTO=8090
[ -d "$CLON/.git" ] || { echo "falta la copia de capataz-monitor en $CLON"; exit 1; }
sh "$AQUI/alta_monitor.sh"   # usuario «monitor» y permisos de /srv/pizarras

cd /
sudo -u capataz -H env GIT_SSH_COMMAND="ssh -o BatchMode=yes -i $LLAVE -o IdentitiesOnly=yes" \
    git -C "$CLON" fetch --quiet origin "+refs/heads/main:refs/remotes/origin/main"
NUEVO="$(mktemp -d)"
trap 'rm -rf "$NUEVO"' EXIT
sudo -u capataz -H git -C "$CLON" archive --format=tar origin/main monitor > "$NUEVO/monitor.tar"
tar -xf "$NUEVO/monitor.tar" -C "$NUEVO" --no-same-owner --no-same-permissions
grep -q -- "--host-permitido" "$NUEVO/monitor/servidor.py" \
    || { echo "main de capataz-monitor no tiene --host-permitido: fusiona primero su PR"; exit 1; }
install -d -m 755 "$DESTINO"
rm -rf "$DESTINO/monitor"
cp -r "$NUEVO/monitor" "$DESTINO/monitor"
chown -R root:root "$DESTINO"
chmod -R u=rwX,go=rX "$DESTINO"

# Las pizarras que ya existen quedan legibles para el grupo (las nuevas ya nacen asi).
chgrp -R monitor /srv/pizarras
chmod -R g+rX /srv/pizarras

# Nombres con los que se puede llegar por Tailscale (ademas de 127.0.0.1 y localhost).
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

cat > /etc/systemd/system/capataz-monitor.service <<UNIDAD
[Unit]
Description=Monitor del capataz (solo lectura, 127.0.0.1:$PUERTO)

[Service]
User=monitor
Group=monitor
WorkingDirectory=$DESTINO
ExecStart=/usr/bin/python3 -B -u -m monitor --pizarras /srv/pizarras --puerto $PUERTO$EXTRA
Restart=on-failure
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
CapabilityBoundingSet=
IPAddressDeny=any
IPAddressAllow=localhost

[Install]
WantedBy=multi-user.target
UNIDAD
systemctl daemon-reload
systemctl enable --quiet capataz-monitor.service
systemctl restart capataz-monitor.service
sleep 2
systemctl is-active --quiet capataz-monitor.service \
    || { echo "el monitor no arranco: journalctl -u capataz-monitor -n 20"; exit 1; }
python3 - "$PUERTO" <<'PY'
import json, sys, urllib.request
lotes = json.load(urllib.request.urlopen(f"http://127.0.0.1:{sys.argv[1]}/api/lotes", timeout=10))
print(f"Monitor en marcha. Lotes que ve: {len(lotes)}")
for x in lotes:
    print(f"  {x['carpeta']}: {x['resultado']}")
PY
echo "Para verlo desde el celular (primero mira que no pise nada: tailscale serve status):"
echo "  sudo tailscale serve --bg --https=8443 http://127.0.0.1:$PUERTO"
echo "  y abre https://NOMBRE-DE-LA-PI:8443 (con http los celulares no abren direcciones ts.net)"
echo "Nombres aceptados:${NOMBRES:+ $NOMBRES}"
