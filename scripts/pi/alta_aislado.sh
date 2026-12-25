#!/bin/sh
# Instala el entorno aislado de pruebas (capataz-aislado) y apaga la configuración de proyecto en OpenCode.
# Como ckomiya, sin un lote en marcha:  sudo sh /home/capataz/capataz/scripts/pi/alta_aislado.sh
# Repetirlo no daña nada. Termina con una prueba trampa que intenta robar una clave falsa y salir a la red.
set -eu
[ "$(id -u)" = 0 ] || { echo "correr con sudo"; exit 1; }
AQUI="$(cd "$(dirname "$0")" && pwd)"
id worker >/dev/null 2>&1 && [ -x /srv/venv-worker/bin/python ] || { echo "falta el worker (corre alta_worker.sh)"; exit 1; }
! ls /home/capataz/trabajo-pendiente*.json >/dev/null 2>&1 || { echo "hay un lote pendiente o en marcha: espera a que termine"; exit 1; }
[ -x /usr/bin/bwrap ] || apt-get install -y bubblewrap

install -m 755 -o root -g root "$AQUI/capataz-aislado" /usr/local/bin/capataz-aislado
TMP=$(mktemp)
echo 'capataz ALL=(worker) NOPASSWD: /srv/venv-worker/bin/python, /usr/local/bin/capataz-aislado' > "$TMP"
visudo -cf "$TMP" >/dev/null || { rm -f "$TMP"; echo "la regla de sudoers no es valida"; exit 1; }
install -m 440 "$TMP" /etc/sudoers.d/capataz-worker
rm -f "$TMP"
# Plugins que alguna prueba anterior hubiera podido dejar en la casa del worker.
rm -rf /home/worker/.config/opencode/plugin /home/worker/.config/opencode/plugins \
       /home/worker/.opencode/plugin /home/worker/.opencode/plugins
sh "$AQUI/systemd/instalar.sh"
systemctl try-restart opencode-worker.service opencode-revisor.service

echo "prueba trampa (clave falsa)"
PRUEBA=$(mktemp -d /tmp/trampa-XXXXXX)
cat > "$PRUEBA/test_trampa.py" <<'PY'
import glob, os, socket
import pytest

def test_no_ve_la_clave():
    assert "CLAVE_TRAMPA" not in os.environ
    for ruta in glob.glob("/proc/[0-9]*/environ"):
        try:
            assert b"valor-trampa" not in open(ruta, "rb").read()
        except OSError:
            pass

def test_no_sale_a_la_red():
    for destino in (("1.1.1.1", 443), ("127.0.0.1", 8000), ("127.0.0.1", 4096)):
        with pytest.raises(OSError):
            socket.create_connection(destino, timeout=3)

def test_no_ve_las_carpetas():
    for ruta in ("/home/worker", "/home/capataz", "/etc/capataz", "/srv/pizarras"):
        assert not os.path.exists(ruta)
PY
chmod -R a+rX "$PRUEBA"
# La clave falsa vive en un proceso del usuario worker, como la tendría OpenCode.
sudo -u worker env CLAVE_TRAMPA=valor-trampa sleep 60 &
FALSA=$!
FALLOS=0
(cd "$PRUEBA" && CLAVE_TRAMPA=valor-trampa sudo -u capataz sudo -n -u worker /usr/local/bin/capataz-aislado -q -p no:cacheprovider) || FALLOS=1
kill "$FALSA" 2>/dev/null || true
rm -rf "$PRUEBA"
[ "$FALLOS" = 0 ] || { echo "LA PRUEBA TRAMPA FALLÓ: no guardes claves de pago y avisa"; exit 1; }
echo "AISLAMIENTO CORRECTO"
