#!/bin/sh
# Corre (o reanuda) el lote L-L2 en la Pi, como usuario capataz. Uso: sh ~/capataz/scripts/pi/lote_l2.sh PIZARRA
# Worker: SubQ Savant. Revisor: SubQ, con DeepSeek de respaldo (y DeepSeek como respaldo del worker si queda mudo).
# Sirve para las pruebas de aceptacion de la Pi (pasos 5 y 6). Reutiliza la ficha y reglas de ejemplos/pi.
# Con SUBIR=1 sube lote-<id> y capataz/pizarra a GitHub (paso 6d) con la llave de escritura de gastos-exp.
PIZARRA="${1:?uso: sh lote_l2.sh CARPETA_PIZARRA}"
SUBIDA=""
if [ "${SUBIR:-}" = "1" ]; then
  SUBIDA="--remoto git@github.com:ckomiya/gastos-exp.git --clave-ssh $HOME/.ssh/gastos_exp_escritura"
fi
cd ~/capataz || exit 1
python3 -m capataz lote ejemplos/orquesta/lotes/L-L2 \
  --repo ~/gastos-lote --trabajo /srv/trabajo-worker --pizarra "$PIZARRA" \
  --ficha ejemplos/pi/ficha.toml --reglas ejemplos/pi/reglas.toml \
  --agente-worker pi-opencode-worker --agente-revisor pi-opencode-revisor \
  --modelo opencode/subq-savant-1.4-free --modelo-respaldo opencode/deepseek-v4.1-flash-free \
  --modelo-revisor opencode/subq-savant-1.4-free --modelo-revisor opencode/deepseek-v4.1-flash-free \
  --python /srv/venv-worker/bin/python --desde origin/base/L2 $SUBIDA
echo "capataz salio con codigo $? a las $(date +%H:%M)"
