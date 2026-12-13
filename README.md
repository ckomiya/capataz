# capataz

Programa de control sin IA para repartir un lote de tareas entre agentes OpenCode, con pruebas y revisión humana antes de integrar. Python 3.11+, solo biblioteca estándar.

## Estado

Pasos 1 a 4b de 6: validación de la ficha, las reglas y el paquete del lote (`validar`), medición de la cuota de Claude Code (`medir`) compuerta de integridad de pruebas (`compuerta`) el cliente de OpenCode (`opencode`, `permisos`) y, en el paso 4b, el revisor (`revisar`). Todavía no habla con OpenCode, Claude ni GitHub.

## Uso

```
python3 -m capataz validar ejemplos/orquesta/lotes/L-004
```

Busca `ficha.toml` y `reglas.toml` dos carpetas más arriba del lote. Opciones: `--ficha`, `--reglas`, `--proyecto DIR` (avisa si los archivos listados en una tarea no existen). Código de salida: 0 todo bien, 1 hay errores, 2 mal uso. Solo lee archivos.

### Medir una sesión de Claude Code

Corre en la máquina donde corre Claude Code (lee `~/.claude/projects`). Tokens ponderados = entrada + 5 x salida + 0,1 x caché lectura + 1,25 x caché escritura.

```
python -m capataz medir gastos-exp                 # última sesión de ese proyecto
python -m capataz medir gastos-exp --sesion ID1 --sesion ID2   # suma varias sesiones
python -m capataz medir paso0-v2 --json salida.json            # compara con claude -p (<= 5 %)
```

### Compuerta de integridad de pruebas

```
python -m capataz compuerta RUTA_REPO --desde REF_INICIO --hasta REF_WORKER [--tarea T1.md] [--python PY]
```

Compara lo que hizo el worker con el punto de partida de la tarea y aplica 8 reglas (no borrar ni cambiar pruebas existentes, sin skip/xfail, sin tocar la configuración, pruebas que no bajan, suite verde). `--python` es el intérprete con pytest. Ojo: la regla 7 ejecuta código del worker (entorno limpio y carpeta de inicio temporal, sin aislamiento del usuario). No detecta defectos dentro de las pruebas nuevas del propio worker.

### OpenCode (paso 4a)

```
python3 -m capataz permisos orquesta/reglas.toml        # valor de OPENCODE_PERMISSION para el worker
python3 -m capataz opencode modelos --ficha orquesta/ficha.toml
python3 -m capataz opencode tarea --ficha orquesta/ficha.toml --modelo PROVEEDOR/MODELO --texto "..." [--total-s N]
```

Habla solo con `opencode serve` en 127.0.0.1, con la clave que dice la ficha (archivo 600; nunca se imprime). Cada tarea tiene dos relojes (total e inactividad); si se agotan, cancela con `abort` y cuenta un fallo con su motivo. Un límite de cupo no cuenta como fallo. Probado contra un servidor falso; el comportamiento real se valida en la Pi.

### Revisor (paso 4b)

```
python3 -m capataz permisos --rol revisor                 # OPENCODE_PERMISSION del servidor del revisor (solo lectura)
python3 -m capataz revisar REPO --desde REF --hasta REF --tarea T.md --ficha F --modelo M [--python PY]
python3 scripts/bateria_revisor.py REPO MAPA.csv --ficha F --modelo M [--python PY]
```

Corre la compuerta; si aprueba, manda al revisor el diff, la salida real de pytest, los criterios de la tarea y el informe de la compuerta. Debe terminar con `VEREDICTO: APROBADO` o `VEREDICTO: ESCALAR: motivo`. Todo lo dudoso (sin línea de veredicto, tiempo agotado, error, diff de más de 60 000 caracteres, «aprobado con reparos») cuenta como ESCALAR; un límite de cupo pausa. Una sesión colgada (sin novedades) se cancela y se repite en una sesión nueva, hasta 3 intentos; los demás errores no se repiten. Salida 0 solo si APROBADO. El revisor debe correr en su propio `opencode serve` con `permisos --rol revisor`, porque el servidor del worker permite editar. La batería guarda lo que contestó en un JSON y no abre la clave de respuestas. Probado con un cliente falso; el comportamiento real se valida en la Pi.

## Ejemplos

- `ejemplos/orquesta/` ficha, reglas y un lote bueno (`L-004`).
- `ejemplos/orquesta/lotes/ROTO-*` tres lotes rotos: falta un campo, ciclo de dependencias, riesgo inválido.
- `ejemplos/rotos/ficha_con_token.plantilla.toml` ficha con un token falso. No se guarda con el token puesto, para no activar los escáneres de secretos. Para probarla:

```
sed 's/PEGAR_TOKEN_FALSO/123456789:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA/' ejemplos/rotos/ficha_con_token.plantilla.toml > /tmp/ficha_token.toml
python3 -m capataz validar ejemplos/orquesta/lotes/L-004 --ficha /tmp/ficha_token.toml
```

## Pruebas

```
python -m pytest -q
```
