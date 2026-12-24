#!/bin/sh
# Modelo local «a pedido» en la Pi (Qwen3.5 4B con llama.cpp). Como ckomiya, sin un lote en marcha:
#   sudo sh /home/capataz/capataz/scripts/pi/alta_modelo_local.sh
# Deja llama-server como servicio en 127.0.0.1:8081 (con tu usuario, que es quien tiene el modelo) y se lo presenta
# al OpenCode del worker. Repetirlo no daña nada. Otro modelo o ruta:  sudo MODELO=/ruta.gguf LLAMA=/ruta/llama-server sh ...
# Para quitarlo: sudo systemctl disable --now capataz-llama; borrar /etc/systemd/system/capataz-llama.service,
# /etc/systemd/system/opencode-worker.service.d/local.conf y /opt/opencode/capataz-local.json; daemon-reload.
set -eu
[ "$(id -u)" = 0 ] || { echo "correr con sudo"; exit 1; }
DUENO="${SUDO_USER:-ckomiya}"
CASA="$(getent passwd "$DUENO" | cut -d: -f6)"
MODELO="${MODELO:-$CASA/models/Qwen3.5-4B-Q4_K_M.gguf}"
LLAMA="${LLAMA:-$CASA/llama.cpp/build/bin/llama-server}"
[ "$DUENO" != root ] || { echo "córrelo con sudo desde tu usuario, no como root"; exit 1; }
[ -f "$MODELO" ] || { echo "no existe el modelo $MODELO"; exit 1; }
[ -x "$LLAMA" ] || { echo "no existe llama-server en $LLAMA"; exit 1; }
[ -f /etc/systemd/system/opencode-worker.service ] || { echo "falta opencode-worker (corre instalar.sh)"; exit 1; }
! ls /home/capataz/trabajo-pendiente*.json >/dev/null 2>&1 || { echo "hay un lote pendiente o en marcha: espera a que termine"; exit 1; }
case "$MODELO$LLAMA" in *[!A-Za-z0-9._/-]*) echo "las rutas no pueden tener espacios ni símbolos"; exit 1 ;; esac

cat > /etc/systemd/system/capataz-llama.service <<CFG
[Unit]
Description=llama-server del modelo local (capataz, a pedido)

[Service]
User=$DUENO
ExecStart=$LLAMA -m $MODELO --host 127.0.0.1 --port 8081 -c 32768 --jinja --alias qwen3-4b --timeout 3600
Restart=on-failure
RestartSec=10
Nice=5
NoNewPrivileges=yes

[Install]
WantedBy=multi-user.target
CFG

install -d -m 755 /opt/opencode
cat > /opt/opencode/capataz-local.json <<'CFG'
{
  "$schema": "https://opencode.ai/config.json",
  "provider": {
    "llamacpp": {
      "npm": "@ai-sdk/openai-compatible",
      "name": "Modelo local de la Pi",
      "options": {"baseURL": "http://127.0.0.1:8081/v1", "timeout": false},
      "models": {"qwen3-4b": {"name": "Qwen3.5 4B local", "limit": {"context": 32768, "output": 8192}}}
    }
  }
}
CFG
chmod 644 /opt/opencode/capataz-local.json
mkdir -p /etc/systemd/system/opencode-worker.service.d
printf '[Service]\nEnvironment=OPENCODE_CONFIG=/opt/opencode/capataz-local.json\n' \
    > /etc/systemd/system/opencode-worker.service.d/local.conf
chmod 644 /etc/systemd/system/capataz-llama.service /etc/systemd/system/opencode-worker.service.d/local.conf
systemctl daemon-reload
systemctl enable --now capataz-llama.service
systemctl try-restart opencode-worker.service
echo "Listo. capataz-llama: $(systemctl is-active capataz-llama.service). Tarda unos segundos en cargar el modelo."
