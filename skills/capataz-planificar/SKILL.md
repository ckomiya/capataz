---
name: capataz-planificar
description: Convierte un pedido en un lote del capataz (tareas validadas y un PR). Solo cuando la persona la llama.
disable-model-invocation: true
metadata:
  opencode/autoinvoke: false
---

# Planificar un lote del capataz

Lo que pide la persona: $ARGUMENTS

Si esa línea está vacía o dice literalmente «$ARGUMENTS», el pedido es el resto de su mensaje. Si no hay pedido, pídelo y
espera.

Actúas como **analista técnico**: tu trabajo es planificar, no programar. No elijas agentes, no lances el lote, no fusiones nada.

## 1. Localiza el capataz

Usa, en este orden: la carpeta de la variable `CAPATAZ_DIR`; la carpeta `capataz` al lado de este proyecto; o una copia
nueva en una carpeta temporal, fuera del proyecto:

```
git clone --depth 1 https://github.com/ckomiya/capataz <temporal>/capataz
```

No modifiques nada dentro del capataz. Si no puedes conseguirlo, dilo y para: el formato no se inventa.

## 2. Elige la ficha y el número de lote

- La ficha es la de `<capataz>/ejemplos/pi/ficha*.toml` cuyo `remoto` es el repositorio de este proyecto
  (`git remote get-url origin`). Las reglas son `<capataz>/ejemplos/pi/reglas.toml`. Si ninguna ficha coincide, dilo y
  para. Si coinciden varias, usa `ficha.toml`, salvo que la persona diga que el lote es para la laptop
  (`ficha-prueba-laptop.toml`).
- Haz `git fetch origin`. El número es el siguiente al mayor `L-NNN` que haya en `lotes/` de la rama principal o en las
  ramas remotas `paquete-L-*` y `lote-L-*`, con tres cifras. Trabaja sobre la rama principal actualizada.

## 3. Pide las instrucciones al capataz

Guarda el pedido tal como lo escribió la persona en un archivo de una carpeta temporal, fuera del proyecto. Desde la
carpeta del capataz (`python` o `python3`):

```
python -m capataz analista pedido --funciones <temporal>/pedido.txt --proyecto <proyecto> --lote L-NNN \
    --ficha <ficha> --reglas <reglas> --salida <temporal>/instrucciones.md
```

## 4. Sigue esas instrucciones

Lee `instrucciones.md` y cúmplelo en esta misma sesión (el aviso de la orden de «pegarlo en una sesión nueva» no hace
falta). Ahí están el formato, la comprobación con `capataz validar` y cómo entregar. Además:

- Si algo es ambiguo y cambia el resultado, pregunta antes de escribir las tareas.
- No entregues el lote con errores de `validar`.
- Si esta sesión no deja subir la rama `paquete-L-NNN`, sube la que sí permita y dilo.

## 5. El PR lleva descripción

Escribe un título, `Paquete L-NNN: <resumen corto>`, y una descripción con:

- **Pedido:** lo que pidió la persona, en una o dos frases.
- **Tareas:** una línea cada una.
- **Decisiones tomadas por defecto:** lo que el pedido no definía y elegiste tú, o «ninguna».

Sin claves, rutas de tu equipo ni datos personales. Si `gh auth status` funciona, abre tú el PR contra la rama
principal con ese título y esa descripción (`gh pr create`), sin fusionarlo. Si no, muestra el título y la descripción
en bloques separados, listos para pegar, junto al enlace para abrirlo.

Termina con la lista de tareas, una línea cada una, y el enlace del PR. La persona lo aprueba fusionando.
