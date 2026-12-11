# capataz

Programa de control sin IA para repartir un lote de tareas entre agentes OpenCode, con pruebas y revisión humana antes de integrar. Python 3.11+, solo biblioteca estándar.

## Estado

Paso 1 de 6: lectura y validación de la ficha, las reglas y el paquete del lote. Todavía no habla con OpenCode, Claude ni GitHub.

## Uso

```
python3 -m capataz validar ejemplos/orquesta/lotes/L-004
```

Busca `ficha.toml` y `reglas.toml` dos carpetas más arriba del lote. Opciones: `--ficha`, `--reglas`, `--proyecto DIR` (avisa si los archivos listados en una tarea no existen). Código de salida: 0 todo bien, 1 hay errores, 2 mal uso. Solo lee archivos.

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
