#!/bin/sh
# Da de alta al worker de la Pi (paso 6h). Uso, como ckomiya:  sudo sh alta_worker.sh
# Crea el usuario «worker» (sin contrasena, sin sudo), su copia de OpenCode, el entorno de pruebas, la regla de sudoers
# y su clave; al final instala las unidades de systemd (instalar.sh). No imprime ninguna clave. Repetirlo no dana nada.
# Si las pruebas del proyecto usan otros paquetes, se nombran al final:  sudo sh alta_worker.sh fastapi uvicorn httpx
set -eu
[ "$(id -u)" = 0 ] || { echo "correr con sudo"; exit 1; }
INICIO=$(date +%s)
AQUI="$(cd "$(dirname "$0")" && pwd)"
CAPATAZ=/home/capataz
CLAVES="$CAPATAZ/.config/capataz"
ORIGEN="${OPENCODE_ORIGEN:-/home/${SUDO_USER:-ckomiya}/.opencode/bin/opencode}"
PYTEST=pytest==9.2.0
for p in "$@"; do
  case "$p" in ""|*[!A-Za-z0-9._=\<\>~!,-]*|-*) echo "paquete no valido: $p"; exit 1 ;; esac
done

id capataz >/dev/null 2>&1 || { echo "falta el usuario capataz (ver README: instalacion)"; exit 1; }
[ -s "$CLAVES/opencode_clave" ] || { echo "falta $CLAVES/opencode_clave (ver README: instalacion)"; exit 1; }
[ -x /opt/opencode/bin/opencode ] || [ -x "$ORIGEN" ] || { echo "no encuentro OpenCode en $ORIGEN"; exit 1; }

echo "1/6 usuario worker"
id worker >/dev/null 2>&1 || useradd -m -s /bin/bash worker
passwd -l worker >/dev/null
chmod 700 /home/worker
# Temporales de pytest de un worker anterior (otro numero de usuario): pytest se niega a usarlos.
if [ -e /tmp/pytest-of-worker ] && [ "$(stat -c %u /tmp/pytest-of-worker)" != "$(id -u worker)" ]; then
  rm -rf /tmp/pytest-of-worker
fi
case " $(id -nG worker) " in *" sudo "*) echo "worker esta en el grupo sudo: quitalo antes de seguir"; exit 1 ;; esac

echo "2/6 copia de OpenCode"
[ -x /opt/opencode/bin/opencode ] || install -D -m 755 "$ORIGEN" /opt/opencode/bin/opencode
chmod 755 /opt/opencode /opt/opencode/bin

echo "3/6 entorno de pruebas (descarga pytest)"
umask 022
[ -x /srv/venv-worker/bin/python ] || python3 -m venv /srv/venv-worker
/srv/venv-worker/bin/python -c 'import pytest' 2>/dev/null || /srv/venv-worker/bin/python -m pip install -q "$PYTEST"
# Solo paquetes ya compilados: asi ninguno corre codigo propio como root al instalarse.
[ "$#" = 0 ] || /srv/venv-worker/bin/python -m pip install -q --only-binary :all: "$@"

echo "4/6 permiso limitado de capataz para correr pruebas como worker"
TMP=$(mktemp)
echo 'capataz ALL=(worker) NOPASSWD: /srv/venv-worker/bin/python' > "$TMP"
visudo -cf "$TMP" >/dev/null || { rm -f "$TMP"; echo "la regla de sudoers no es valida"; exit 1; }
install -m 440 "$TMP" /etc/sudoers.d/capataz-worker
rm -f "$TMP"

echo "5/6 clave propia del worker"
[ -s "$CLAVES/opencode_clave_worker" ] || sudo -u capataz sh -c \
  "umask 077; python3 -c 'import secrets;print(secrets.token_urlsafe(32))' > '$CLAVES/opencode_clave_worker'"

echo "6/6 servicios"
sh "$AQUI/systemd/instalar.sh"

echo "comprobaciones"
FALLOS=0
mal() { echo "  MAL: $1"; FALLOS=1; }
# Una prueba de verdad que usa carpeta temporal, corrida como lo hara el capataz.
PRUEBA=$(mktemp -d)
echo 'def test_temporal(tmp_path): (tmp_path / "a").write_text("a")' > "$PRUEBA/test_alta.py"
chmod -R a+rX "$PRUEBA"
(cd /tmp && sudo -u capataz sudo -n -u worker /srv/venv-worker/bin/python -B -m pytest -q -p no:cacheprovider "$PRUEBA/test_alta.py" >/dev/null) \
  || mal "capataz no puede correr pruebas como worker"
rm -rf "$PRUEBA"
for f in "$CLAVES/opencode_clave" "$CLAVES/telegram_token" "$CAPATAZ"/.ssh/*; do
  if sudo -u worker test -r "$f"; then mal "worker puede leer $f"; fi
done
MODELOS=$( (cd /tmp && sudo -u worker -H /opt/opencode/bin/opencode models 2>/dev/null) | grep -c -- '-free' || true)
[ "$MODELOS" -gt 0 ] || mal "OpenCode no lista modelos gratuitos como worker"
echo "  modelos gratuitos visibles para worker: $MODELOS"

[ "$FALLOS" = 0 ] || { echo "ALTA CON ERRORES"; exit 1; }
echo "Ahora corre también:  sudo sh $AQUI/alta_aislado.sh"
echo "ALTA CORRECTA en $(( $(date +%s) - INICIO )) segundos"
