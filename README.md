# Capataz: orquestador sin IA para agentes de código

Programa de control sin IA para repartir un lote de tareas entre agentes OpenCode, con pruebas y revisión humana antes de integrar. Python 3.11+, solo biblioteca estándar.

## Qué es

Tú pides funciones en lenguaje normal. Claude Code escribe el plan del lote (una sola sesión), agentes gratuitos de OpenCode implementan y revisan cada tarea en una Raspberry Pi, y tú fusionas por PR. El capataz es el programa que reparte, comprueba y anota; no usa IA.

```
laptop:  funciones.txt -> analista pedido -> Claude Code -> lotes/L-001 -> PR (tú)
Pi:      lanzar.sh -> worker -> pruebas -> revisor -> rama lote-L-001 -> aviso por Telegram -> PR (tú)
```

Uso diario: [El analista](#el-analista-de-tus-funciones-a-un-lote-paso-6g). Instalación: [en una Pi](#instalación-en-una-pi). Cambiar de agente: [alta y baja](#alta-y-baja-de-un-agente).

## Cómo se ve

El monitor (un repositorio aparte) muestra quién tiene la posta, qué workers y revisores están ocupados y el avance del lote. Captura con datos inventados:

<img src="imagenes/monitor.png" alt="Monitor del capataz: workers y revisores, y la posta de un lote en revisión" width="600">

## Antes de usarlo

- **Es un proyecto personal y experimental**, hecho para una Raspberry Pi concreta. No tiene soporte ni garantías.
- **Depende de modelos gratuitos de terceros** (OpenCode, Kilo, OpenRouter). Sus cupos se agotan, no siempre están documentados, y los modelos pueden fallar, cambiar o desaparecer sin aviso. Cuando pasa, el lote cambia al siguiente agente de la ficha o queda pausado.
- **Esos modelos pueden registrar lo que reciben.** Úsalo solo con código sin claves ni datos personales.
- Cada servicio tiene sus propias condiciones de uso; revísalas. No está pensado para saltarse límites con varias cuentas.
- Solo sirve para proyectos en Python con pytest.
- Las fichas de `ejemplos/pi/` apuntan a repositorios privados del autor: cópialas y cambia `[proyecto]`.

## Cuándo usarlo

El capataz gasta una cuota de Claude casi fija en planificar (entre 89 000 y 129 000 tokens ponderados en tres lotes medidos), así que solo ahorra si programar el encargo cuesta bastante más que describirlo.

| Lote medido (una corrida por lado) | Claude solo | Capataz | Resultado |
|---|---|---|---|
| 5 comandos chicos | 108 233 | 110 599 (102 %) | no ahorra |
| Reorganizar el código, `--json`, `importar`, `deshacer` | 206 674 | 129 341 (63 %) | ahorra 37 % |

- **Úsalo** para encargos cortos de pedir y largos de programar: cambios repetidos en muchos archivos, reorganizaciones, muchas pruebas.
- **No lo uses** para una tarea suelta o unos pocos cambios chicos, ni si lo quieres ya (tardó unos 25 minutos frente a 5).
- Es una guía, no una regla probada: el punto de equilibrio exacto no se conoce.

En el trabajo real no se corre el control, así que el ahorro no se puede medir. Anota por lote la cuota del líder (queda en `lotes/<id>/cuota.json`), cuántas tareas se aprobaron al primer intento y si tuviste que corregir código a mano.

## Instalación en una Pi

**Sin probar de principio a fin.** La Pi actual se montó paso a paso; lo único hecho para repetirse con un comando es el alta del worker y el arranque automático. Antes de eso hacen falta, una sola vez:

1. OpenCode instalado en la cuenta de administrador (`~/.opencode/bin/opencode`).
2. Usuario `capataz` sin sudo (`sudo useradd -m -s /bin/bash capataz`) y este repositorio clonado en `~capataz/capataz` con una *deploy key* de solo lectura.
3. El proyecto clonado en `~capataz/gastos-lote`.
4. Llave de escritura del proyecto en `~capataz/.ssh/gastos_exp_escritura` y `main` protegida (ver [paso 6d](#subir-la-rama-del-lote-a-github-paso-6d)).
5. En `~capataz/.config/capataz/`, cada archivo con permisos 600: `opencode_clave` (clave del servidor del revisor, cualquier texto largo al azar), `telegram_token` y `telegram_chat_id`.

Después, como administrador:

```
sudo sh /home/capataz/capataz/scripts/pi/alta_worker.sh
```

Los usuarios `capataz`, `worker` y `revisor` están fijos en los scripts. El proyecto no: sale de la ficha (ver abajo).

## Otro proyecto

Cada proyecto tiene su ficha. `ejemplos/pi/ficha.toml` es la de gastos-exp y `ejemplos/pi/ficha-tokenscope.toml` la de TokenScope. En `[proyecto]` van `remoto`, `rama_principal`, `clon` (la copia que usa el capataz) y `clave_ssh_archivo` (la ruta de la llave, nunca la llave). Los agentes y modelos se repiten en cada ficha y deben coincidir.

Una vez por proyecto, en la Pi:

1. Una llave de escritura propia para ese repositorio (GitHub no deja repetir una *deploy key* en dos repositorios) y la rama principal protegida, como en el [paso 6d](#subir-la-rama-del-lote-a-github-paso-6d).
2. El proyecto clonado por `capataz` en la carpeta que dice `clon`.
3. Si sus pruebas usan otros paquetes, sumarlos al entorno del worker: `sudo sh alta_worker.sh fastapi uvicorn httpx`. El entorno es uno solo para todos los proyectos.

Después, los comandos de siempre con su ficha: `analista pedido` y `analista cierre` con `--ficha ejemplos/pi/ficha-tokenscope.toml`, y para lanzar:

```
sudo -iu capataz sh -c 'FICHA=ejemplos/pi/ficha-tokenscope.toml SUBIR=1 sh ~/capataz/scripts/pi/lanzar.sh ~/pizarra-tokenscope-L-001 L-001'
```

## Pizarras que otro programa puede mirar

La pizarra dice en cada momento quién tiene la posta. Para que un monitor la lea en vivo sin tocar nada más, se guarda en `/srv/pizarras`:

```
sudo sh /home/capataz/capataz/scripts/pi/alta_monitor.sh
sudo -iu capataz sh -c 'SUBIR=1 sh ~/capataz/scripts/pi/lanzar.sh /srv/pizarras/gastos-exp-L-004 L-004'
```

El alta crea el usuario `monitor`, que solo puede leer esa carpeta. Las pizarras fuera de ella siguen funcionando igual, pero el monitor no las ve.

Mientras un agente OpenCode o Kilo trabaja, la pizarra tiene además `actividad.json`: `hora`, `tarea`, `quien` (worker o revisor), `agente`, `accion`, `archivo` (o `null`) y `pasos`. Solo metadatos (nunca texto, código ni comandos); se borra al terminar el turno del agente y no se sube a GitHub.

`python3 -m capataz equipos` muestra los workers y el equipo de revisores (lo guardado en la web; antes de guardar nada, lo que sale de las fichas). Para lanzar con uno de ellos: `WORKER=NOMBRE sh ~/capataz/scripts/pi/lanzar.sh PIZARRA L-001`, o «Lotes» en la web. La máquina del lote es la de su principal.

Cada lanzamiento deja además `equipo-<proyecto>.json` junto a la pizarra, con los agentes de la ficha y su orden, para el monitor. Tras cambiar la ficha se puede actualizar sin lanzar: `python3 -m capataz equipo --ficha ejemplos/pi/ficha-monitor.toml --destino /srv/pizarras`.

**Pruebas aisladas.** El código que escribe el modelo se prueba encerrado con `bwrap`: sin red, sin claves, sin ver
otros procesos y con solo la carpeta de la tarea. Lo usan el capataz y el worker (`capataz-aislado`). Instalación y
prueba trampa: `sudo sh /home/capataz/capataz/scripts/pi/alta_aislado.sh`. Sin eso, un lote con `usuario_pruebas` no
arranca. Las pruebas que necesiten internet fallan. Además, OpenCode no carga la configuración que traiga el proyecto
(plugins, `opencode.json`); el capataz le pasa `AGENTS.md` o `CLAUDE.md` en el pedido.

Para dejar el monitor (`capataz-monitor`, un repositorio aparte que hoy es privado) corriendo como servicio, o actualizarlo: `sudo sh /home/capataz/capataz/scripts/pi/alta_monitor_servicio.sh`. Escucha solo en 127.0.0.1; al terminar imprime la orden de `tailscale serve` para verlo desde otro equipo de tu red Tailscale.

| En la pizarra | Qué significa |
| --- | --- |
| `tarea_lanzada`, `compuerta_iniciada`, `revisor_lanzado` | La posta pasa al worker, a la compuerta o al revisor. El último de los tres manda, hasta que llega `revision` u otro final. Con `usuario_pruebas`, `compuerta_iniciada` lleva `caja` y `revision` lleva `en_caja` (las pruebas corrieron encerradas) |
| `agentes` y `proyecto` en `estado.json` | Rol, herramienta, versión, máquina y sistema. Se copian de la ficha: son datos declarados, no detectados. El líder sale de la sección opcional `[lider]` |
| `cuota.json` | Lo que gastó el líder, copiado del paquete si se corrió `analista anotar` antes de fusionarlo |
| `tokens_worker` y `tokens_revisor` por tarea | Suma de los intentos, según OpenCode. `null` significa que OpenCode no los informó, no que fueron cero. Lo gastado en un intento cortado por un apagón no se cuenta |

## Alta y baja de un agente

**Worker de la Pi.** El alta crea el usuario sin llaves, copia OpenCode, prepara pytest, limita sudo, genera su clave, instala los servicios y comprueba que funcione. Repetirla no daña nada.

```
sudo sh /home/capataz/capataz/scripts/pi/alta_worker.sh
sudo sh /home/capataz/capataz/scripts/pi/baja_worker.sh --confirmar   # borra el worker
```

La baja no toca `capataz`, las pizarras, las llaves de GitHub ni Telegram, y no hace nada si hay un lote pendiente.

**Modelo nuevo.** Añadir su `[[modelo]]` en `ejemplos/pi/ficha.toml` (aprobado, rol, grupo de cupo) y su nombre en `scripts/pi/lanzar.sh`; después `capataz comprobar`.

**Varios agentes.** La ficha admite respaldos en otra máquina u otra herramienta (ver [puente](#respaldo-en-otra-máquina-puente)). Dentro de un lote trabaja un worker y un revisor a la vez; para avanzar en paralelo se usa [un lote por máquina](#un-lote-por-máquina-varios-devs).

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

Corre la compuerta; si aprueba, manda al revisor el diff, la salida real de pytest, los criterios de la tarea y el informe de la compuerta. Debe terminar con `VEREDICTO: APROBADO` o `VEREDICTO: ESCALAR: motivo`. Todo lo dudoso (sin línea de veredicto, tiempo agotado, error, diff de más de 60 000 caracteres, «aprobado con reparos») cuenta como ESCALAR; un límite de cupo pausa. Una sesión colgada (sin novedades) se cancela y se repite en una sesión nueva, hasta 3 intentos (dentro de un lote, solo 1 si queda otro revisor); los demás errores no se repiten. Salida 0 solo si APROBADO. El revisor debe correr en su propio `opencode serve` con `permisos --rol revisor`, porque el servidor del worker permite editar. La batería guarda lo que contestó en un JSON y no abre la clave de respuestas. Probado con un cliente falso; el comportamiento real se valida en la Pi.

`scripts/prueba_revisor.py` comprueba que el revisor rechace código malo: le manda un cambio bueno y cinco con defectos que pasan la compuerta (la orden para la Pi está al inicio del archivo).

`sudo sh scripts/pi/alta_openrouter.sh` guarda una clave de OpenRouter para el revisor de OpenCode (la pide sin mostrarla). Antes de poner un modelo suyo en una ficha, examínalo con `prueba_revisor.py --agente pi-opencode-revisor --modelo openrouter/...`.

`sudo sh scripts/pi/alta_google.sh` hace lo mismo con una clave de Google AI Studio. Solo quedan a la vista los modelos de Google marcados como gratuitos en `bolsas.toml` y en la ficha; se examinan desde «Modelos» y, si aprueban, se añaden en «Revisores». En el plan gratis Google usa lo que recibe para mejorar sus productos: no lo uses en proyectos con datos o código que no puedas compartir.

### Director de lote (paso 5)

```
python3 -m capataz lote CARPETA_DEL_LOTE --repo R --trabajo W --pizarra P --ficha F \
    --agente-worker N --agente-revisor N --modelo M [--modelo-respaldo M2] --modelo-revisor M [--modelo-revisor RESPALDO] [--python PY] [--desde REF]
python3 -m capataz informe CARPETA_DEL_LOTE --pizarra P
python3 -m capataz comprobar --ficha F [--agente-worker N] [--agente-revisor N]
```

Corre las tareas una a una: carpeta del worker limpia (copia de la versión de partida **sin `.git`**, con archivos 666 y carpetas 777 para que el worker, que es otro usuario, pueda editarlos; la carpeta padre limita quién entra y el servidor del worker corre con `umask 000` para que el capataz pueda borrar lo que él crea), worker, cambios recogidos comparando archivos (nunca se corre git dentro de esa carpeta; enlaces simbólicos, archivos enormes y `opencode.json` se rechazan), commit en una rama temporal, compuerta y revisor. Si aprueba, la rama `lote-<id>` avanza; si no, el worker reintenta con el motivo y al llegar a `fallos_para_escalar` la tarea queda ESCALADA y las que dependen de ella, bloqueadas. Si el revisor se cuelga, se prueba con el siguiente `--modelo-revisor`. Si el worker queda mudo (sin actividad) y hay `--modelo-respaldo` (aprobado para worker en la ficha y de otro grupo de cupo), la tarea vuelve a empezar desde cero con ese modelo sin contar como fallo, y el resto del lote sigue con él; el modelo usado queda anotado por tarea en la pizarra y en el informe. Un límite de cupo pausa el lote (salida 3). Si OpenCode indica cuándo reintentará, el aviso dice a qué hora se renueva el cupo y el lote vuelve entonces, sin esperar las 6 horas. OpenCode no escribe ningún mensaje cuando se acaba el cupo gratuito: reintenta callado, así que el capataz lo lee del estado de la sesión.

Si el último respaldo del worker falla (error o mudo) y otro solo está sin cupo, el lote también se pausa en vez de contar un intento fallido. El mensaje de la pausa trae el botón «Reintentar ahora», que vuelve a empezar por el principal; sirve mientras la pregunta está abierta. «Elegir agente» muestra los agentes de ese rol con su estado (sin cupo, falló, en uso por otro lote o disponible); el elegido se prueba primero hasta que termine el lote y los demás quedan de respaldo. Después de tocar «Esperar», para no esperar: `sudo systemctl restart capataz-lote` (o `capataz-lote-dev@laptop`).

Cada paso se anota en `estado.json` y `registro.jsonl` de la pizarra antes de actuar. Si se corta, al relanzar el mismo comando un intento a medias se repite sin contarlo como fallo y una aprobación sin integrar se integra. `informe.md` y `plan.md` salen de esos archivos. Probado en la Pi, incluido un reinicio a mitad de un lote.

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

### Respaldo en otra máquina (puente)

Si el OpenCode principal no responde o se queda sin cupo, el capataz sigue con el siguiente de la ficha: el orden de los `[[agente]]` es el orden de preferencia, para worker y para revisor. La tarea empieza de cero en la otra máquina, no cuenta como fallo, y llega un aviso por Telegram. Lo mismo si el worker o el revisor devuelven un error: sigue el siguiente. Cada vez que el lote se vuelve a correr se prueba otra vez desde el principal. La ficha de uso diario no trae agentes en la laptop: se añaden como `[[agente]]` con `maquina = "laptop"`, `api` `http://127.0.0.1:4098` (worker, con `api_archivos` `http://127.0.0.1:4100`) o `:4099` (revisor) y `clave_api_archivo = "~/.config/capataz/puente_clave"`. En `ficha-monitor.toml` el worker va Pi (deepseek, subq) y el revisor OpenRouter (Particle-1), Pi (deepseek, subq); los dos agentes de Kilo están `retirado` (su modelo gratuito fallaba). Para cambiar de modelo sin cambiar de máquina se repite el agente con otro `modelo` y la misma `api`.

Cada `[[agente]]` puede llevar un `alias = "MORBIUS"` opcional: sale en los avisos y en el monitor.

El enlace del aviso final abre el PR con el título y la descripción ya escritos (tareas y cómo quedó cada una).

La laptop inicia la conexión; la Pi no recibe acceso a ella. El worker de la laptop solo edita archivos (todo comando está prohibido): las pruebas, la compuerta y los commits siguen en la Pi. Hace falta un OpenCode 1.19.x en la laptop.

Una sola vez, en la laptop (PowerShell, dentro de la carpeta de capataz):

    npm.cmd install --prefix C:\exp\oc-1196 opencode-ai@1.19.6
    python -m capataz puente preparar

Ese último comando dice qué dos archivos copiar a la Pi y con qué orden instalarlos (`scripts/pi/alta_puente.sh`, que crea un usuario que solo puede abrir los puertos 4098 a 4100).

Para prestar la laptop, y mientras dure el lote:

    python -m capataz puente --pi puente@DIRECCION_PI --opencode C:\exp\oc-1196\node_modules\.bin\opencode.cmd

Límites: los datos de OpenCode del puente y su clave quedan en `~/.capataz-puente`. Las condiciones de OpenCode prohíben usar varias **cuentas** para saltarse sus límites; no dicen nada sobre usar el cupo sin cuenta de dos máquinas, así que ese uso queda a tu criterio. Mientras el puente está cerrado, otro programa de la Pi podría escuchar en esos puertos: el código del modelo corre allí como `worker`.

### Claude Code a pedido (laptop)

Un worker que nunca es principal ni respaldo: solo aparece en «Elegir agente» de Telegram, cuando un lote de la laptop se pausa por cupo, y trabaja **únicamente la tarea en curso**. Corre `claude -p` (Sonnet) en la laptop con tu sesión de Claude Code, o sea tu plan y sin API key; la Pi no ve ese login. Solo puede leer y editar en la carpeta del worker: sin comandos, sin MCP, sin la configuración del proyecto ni la tuya. Los tokens quedan anotados por tarea. Si tu plan se agota, el lote avisa y vuelve a los gratuitos.

Para usarlo: Claude Code instalado y con sesión iniciada en la laptop, `capataz puente` reiniciado con el código nuevo, y la ficha con su `[[agente]]` (`herramienta = "claude"`, `a_pedido = true`; ver `ejemplos/pi/ficha-prueba-laptop.toml`).

### Modelo local a pedido (Pi)

Igual que Claude Code a pedido, pero con un modelo que corre en la propia Pi (Qwen3.5 4B, llama.cpp) a través del OpenCode del worker: no gasta cupo y nada sale de la Pi. Es muy lento (una tarea real tardó 57 minutos), así que su `[[agente]]` trae límites propios (`tarea_max_min = 240`, `inactividad_max_min = 45`). Se instala con `sudo sh scripts/pi/alta_modelo_local.sh`; hoy está en `ficha-monitor.toml`.

### Un lote por máquina (varios devs)

Cada máquina es un «dev» y lleva su propio lote, del mismo proyecto o de otro. El capataz corre solo en la Pi: reparte, corre las pruebas, manda a revisar y avisa. La Pi además es un dev.

Una sola vez por cada dev que no sea la Pi (aquí `laptop`):

    sudo sh ~capataz/capataz/scripts/pi/alta_dev.sh laptop

Y para lanzar su lote, con el puente abierto en la laptop y una ficha que tenga workers con `maquina = "laptop"`:

    sudo -iu capataz sh -c 'DEV=laptop FICHA=ejemplos/pi/ficha-prueba-laptop.toml sh ~/capataz/scripts/pi/lanzar.sh /srv/pizarras/laptop-L-001 L-001'

- Sin `DEV` es la Pi, como siempre. Con `DEV`, del worker solo se usan los agentes de esa máquina; los revisores son comunes a todos.
- Un revisor a la vez: el segundo lote espera su turno.
- Los avisos y preguntas de Telegram empiezan con `[dev · proyecto]`, y cada botón contesta a su propio lote.
- Si la laptop se apaga, su lote la espera (avisa una vez y reintenta cada 5 minutos) sin frenar al de la Pi.
- Las pizarras no se comparten. La de la Pi se sube a la rama `capataz/pizarra`; las demás a `capataz/pizarra-<dev>`.
- Cancelar el lote de un dev: borrar `~capataz/trabajo-pendiente-laptop.json` y luego `sudo systemctl stop capataz-lote-dev@laptop`.

### Tercer respaldo: Kilo en la Pi

Kilo trae el mismo servidor que OpenCode y modelos gratuitos sin cuenta. Como sus modelos se llaman distinto, cada agente de Kilo declara el suyo en la ficha (`modelo = "kilo/..."`); si queda mudo, se pasa al siguiente agente. Se instala una vez, después de `instalar.sh`:

    sudo sh /home/capataz/capataz/scripts/pi/alta_kilo.sh

Usarlo solo en proyectos sin claves ni datos personales: Kilo avisa que algunos modelos gratuitos (los de NVIDIA entre ellos) registran lo que reciben. Sin cuenta, su límite se cuenta por dirección IP.

### Comprobar los agentes antes de un lote (paso 6b)

`comprobar` pregunta a cada `opencode serve` de la ficha (solo lectura, no manda tareas ni gasta cupo): si responde y acepta la clave, qué versión dice (se compara con `version_opencode`; solo avisa), si sus modelos aprobados están disponibles ahora (error si no queda ninguno para un rol) y que la carpeta de trabajo del worker se pueda escribir. Salida 0 sin errores, 1 si hay errores.

Tras un corte (por ejemplo `kill -9`), `lote` cancela la sesión que el worker tenía abierta en OpenCode y espera a que quede quieta antes de vaciar su carpeta. Si no se puede confirmar, el lote queda pausado (salida 3) y no toca la carpeta.

### Usuario sin llaves para el worker (paso 6c)

El código que escribe el modelo y sus pruebas no deben correr con un usuario que tenga llaves. Con `usuario_pruebas = "worker"` en `[worker]` de `reglas.toml` (o `--usuario-pruebas worker` en `compuerta` y `revisar`), la compuerta y el revisor corren pytest con `sudo -n -u worker -- PYTHON -B -m pytest ...`. Las carpetas temporales se abren (777) para ese usuario. Si se pasa del tiempo, se manda SIGTERM a `sudo`, que lo reenvía; el SIGKILL no llega a un proceso de otro usuario.

El montaje lo hace `scripts/pi/alta_worker.sh` (ver [alta y baja](#alta-y-baja-de-un-agente)).

`sudoers` solo deja a `capataz` usar ese intérprete como `worker`, nada más. El worker usa su propia clave de OpenCode (`opencode_clave_worker`), distinta de la del revisor, porque el código del modelo puede leer el entorno del servidor del worker. Pasar `--python /srv/venv-worker/bin/python` (el intérprete de `capataz` está en un home privado que `worker` no puede leer). Los servidores los arranca systemd (paso 6f); `scripts/pi/srv.sh` queda para pruebas a mano.


### Subir la rama del lote a GitHub (paso 6d)

Con `--remoto URL --clave-ssh RUTA`, al terminar o pausarse un lote el capataz sube `lote-<id>` y la rama `capataz/pizarra` (solo `estado.json`, `registro.jsonl`, `plan.md` e `informe.md`, en una historia aparte). Solo esas dos ramas: nunca la principal, y nunca con `--force`; si el remoto tiene otra historia, GitHub lo rechaza y queda anotado (`subida_fallida`) sin cambiar el resultado del lote. La llave es una deploy key con escritura solo para el repositorio del proyecto; se pasa por ruta y su contenido no se lee ni se imprime. Chris fusiona `lote-<id>` a `main` por PR en GitHub.

Llave en la Pi: `sudo -iu capataz ssh-keygen -t ed25519 -N "" -C capataz-gastos-exp -f ~/.ssh/gastos_exp_escritura`, y la parte pública como *Deploy key* con *Allow write access* en el repositorio.


### Avisos y preguntas por Telegram (paso 6e)

Con `[avisos] canal = "telegram"`, `token_archivo` y el chat de Chris (`chat_id = NÚMERO`, o `chat_id_archivo = RUTA` para no ponerlo en el repo), `lote` avisa por Telegram y solo atiende ese chat:

- **Avisos:** lote terminado (con el enlace de GitHub para abrir el PR si la rama subió), tarea escalada y subida fallida. No avisa cada tarea aprobada.
- **Cupo agotado:** manda una pregunta numerada con botones: *Esperar*, *Usar otro modelo aprobado* (solo si hay otro modelo de otro grupo de cupo en la ficha) y *Parar el lote*. Plan de pago o Claude con costo no tienen botón: son decisiones de Chris fuera de Telegram. El mismo proceso del lote espera la respuesta hasta 12 horas. Sin respuesta, o con *Esperar*, el lote queda pausado (salida 3) y se reanuda al volver a correrlo. *Parar* lo marca: seguir exige `--reanudar`.
- **Orden de seguridad (T6):** la pregunta se anota en `estado.json` antes de enviarse; al tocar un botón se guarda la respuesta, luego se avanza el offset de `getUpdates` y recién entonces se actúa. Al reiniciar, una pregunta sin respuesta se repite con el mismo número.
- Un fallo de Telegram se anota (`aviso_fallido`) y nunca cambia el resultado del lote. El token se lee del archivo en cada llamada, no se imprime ni se guarda, y los errores no llevan la dirección que lo contiene. `--sin-avisos` apaga todo.

Probar sin gastar cupo: `capataz avisar --probar --ficha F [--pizarra P] [--espera-s N]` manda un mensaje con los tres botones y muestra qué tocaste. Si Telegram no está disponible mientras un lote espera, `capataz responder --pizarra P --pregunta N --respuesta esperar|reintentar|otro_modelo|parar` deja la respuesta en `respuestas.jsonl` y el lote la lee.


### Reanudar un lote desde Telegram

Escribe `/reanudar` en el chat del bot: lista los lotes a medias (parados por ti, abandonados por el capataz o en pausa esperando el cupo) con un botón por cada uno. Al tocarlo, el lote sigue donde quedó; uno en pausa reintenta ya. Instalar una vez, y reiniciar tras cada `git pull`:

```
sudo sh /home/capataz/capataz/scripts/pi/alta_escucha.sh
```

El servicio `capataz-escucha` solo atiende el chat de la ficha y no lanza lotes nuevos. De cada dev guarda un lote parado y uno abandonado, los más recientes.

### Web de configuración

Cuatro secciones: **Workers** (nombre, principal y respaldos), **Revisores** (un equipo para todo el capataz), **Proyectos** (qué workers atienden cada uno y qué revisores no pueden verlo) y **Lotes**. No toca las fichas: guarda `~/.config/capataz/ajustes.json`, que se aplica encima. Vale desde el siguiente lote. Instalar (pide la contraseña), y repetir tras cada `git pull`:

```
sudo sh /home/capataz/capataz/scripts/pi/alta_config.sh
sudo tailscale serve --bg --https=8444 http://127.0.0.1:8091
```

Escucha solo en 127.0.0.1; no la publiques con `funnel`. Para cambiar la contraseña: `sudo -iu capataz sh -c 'cd ~/capataz && python3 -m capataz web-clave'`.

### Arranque automático en la Pi (paso 6f)

El lote lo lanza Chris; si la Pi se reinicia o se corta la luz, se retoma solo. Los dos `opencode serve` solo están encendidos mientras hay un lote (incluidas las 6 horas de espera de uno pausado).

Lo instala `alta_worker.sh`. Para instalar solo esta parte (como ckomiya, con los servidores de tmux apagados):

```
sudo sh /home/capataz/capataz/scripts/pi/systemd/instalar.sh
```

Crea el usuario `revisor` (sin contraseña ni sudo), `/srv/revisor-trabajo`, los archivos de claves `/etc/capataz/*.env` (root, 600) y cuatro unidades: `opencode-worker`, `opencode-revisor`, `capataz-lote.service` y `capataz-lote.path`. No imprime claves. Si cambia una clave o los permisos, se vuelve a correr.

Lanzar y mirar:

```
sudo -iu capataz sh -c 'SUBIR=1 sh ~/capataz/scripts/pi/lanzar.sh ~/pizarra-1'
journalctl -u capataz-lote -f
```

`lanzar.sh` deja `~capataz/trabajo-pendiente.json` con los argumentos de `lote`; `capataz-lote.path` arranca `capataz servicio` cuando el archivo existe, también al encender. Terminado, el archivo queda como `.hecho`; parado desde Telegram, `.parado`; abandonado por un error, `.fallido` (con aviso). Tras una pausa por cupo reintenta cada 6 horas; si un servidor no responde o no hay red, a los pocos segundos y hasta unos 18 minutos.

Cancelar un lote: primero borrar `~capataz/trabajo-pendiente.json` y luego `sudo systemctl stop capataz-lote` (en el otro orden, systemd lo vuelve a arrancar).

### El analista: de tus funciones a un lote (paso 6g)

Se usa en la laptop, con `gastos-exp` en `main` actualizado y este repositorio clonado. Ejemplo en PowerShell, desde la carpeta de `capataz`:

1. Escribe las funciones que quieres en un archivo de texto (`funciones.txt`), en lenguaje normal.
2. `python -m capataz analista pedido --funciones ..\funciones.txt --proyecto ..\gastos-exp --lote L-001 --salida ..\pedido.md`
3. Abre una sesión **nueva** de Claude Code en `gastos-exp` y pega el contenido de `pedido.md`. Claude escribe `lotes/L-001/`, lo valida y sube la rama `paquete-L-001`.
4. Cierra la sesión y corre `python -m capataz analista anotar --proyecto ..\gastos-exp --lote L-001`: guarda los tokens en `lotes/L-001/cuota.json` y lo sube a la misma rama.
5. Lee el paquete, abre el PR y fusiónalo. Esa fusión es tu aprobación del plan.
6. En la Pi: `sudo -iu capataz sh -c 'SUBIR=1 sh ~/capataz/scripts/pi/lanzar.sh ~/pizarra-L-001 L-001'`.

Si quedan tareas escaladas o bloqueadas, `python -m capataz analista cierre --proyecto ..\gastos-exp --lote L-001 --salida ..\cierre.md` arma el pedido de la sesión de cierre; después se anota con `--tipo cierre`.

## Licencia

[MIT](LICENSE).

## Ejecutar un lote desde la web

En la web de configuración, sección **Lotes**: eliges el proyecto, el lote y el worker, y confirmas. Hace lo mismo que
`SUBIR=1 WORKER=NOMBRE sh scripts/pi/lanzar.sh /srv/pizarras/<proyecto>-L-NNN L-NNN`. Se instala con
`sudo sh scripts/pi/alta_config.sh`. La web solo deja la solicitud; la cumple el servicio `capataz-lanzador`.

Cada **worker** tiene un principal y respaldos, de cualquier máquina. Un respaldo «entra solo» o «solo si lo pides»
(«Elegir agente»); Claude Code va siempre «solo si lo pides». Un respaldo en una máquina que está con otro lote se salta.
Los **revisores** son un equipo para todos los proyectos: cada uno atiende un lote a la vez y se llama al primero libre de
la lista; si no puede, revisa el siguiente. No revisa el mismo modelo que programó, si hay otro.

Al elegir modelo se ofrecen los gratuitos de cada servidor y los de pago dados de alta
(`sudo sh scripts/pi/alta_deepseek.sh` para DeepSeek); los de pago o sin probar piden confirmación. Si el servidor de
un modelo ya no lo ofrece, sale como **No disponible** (sin respuesta del servidor no se marca nada).

Un lote corriendo o en pausa tiene el botón **Detener**: corta la tarea en curso y lo deja como detenido. Se continúa con el botón **Reanudar** o con `/reanudar` en Telegram (mismo worker; la tarea cortada empieza de nuevo); en un lote en pausa, **Reanudar** reintenta ya; si aún no había empezado, vuelve a estar pendiente. Vale para lotes lanzados después de actualizar.

Reglas entre lotes (sin IA; las aplica el botón, no la orden a mano):

- Con «Depende de lote: L-004» en `lote.md`, el lote espera a que L-004 esté fusionado en la rama principal.
- Si comparte algún archivo de «Archivos» con un lote corriendo, en pausa, detenido o sin fusionar, espera.
- Un lote que no vas a fusionar se marca con «No lo voy a fusionar» y deja de retener sus archivos.
- No hay cola: cuando deja de esperar, lo ejecutas tú.

La fusión se reconoce por el commit de «Merge pull request» de GitHub. Con «Squash and merge» seguiría como sin fusionar.

## Modelos gratuitos y bolsas de cuota

Desde esa sección, «Examinar» prueba los modelos marcados como worker y como revisor (con `scripts/prueba_worker.py` y `prueba_revisor.py`) y guarda el resultado con su fecha. Lo cumple el servicio `capataz-examen`, que instala `alta_config.sh`. Los modelos de Kilo se listan y examinan aunque sus agentes estén apagados en la ficha (sus servidores quedan encendidos junto a los de OpenCode). No corre con un lote en marcha. «Examinar todo» dice en el botón cuántos modelos y pruebas haría. Salta lo aprobado en los últimos 7 días y lo ya juzgado hoy, deja una bolsa cuando dos modelos seguidos quedan «sin juicio» y deja OpenRouter cuando su contador llega al tope (el dato tiene hasta 10 minutos de atraso). Mientras corre, la página muestra cuántas pruebas faltan. En la bolsa de OpenRouter sale cuántos pedidos gratuitos van hoy: lo consulta `capataz-consumo` cada 10 minutos con un usuario propio sin permisos; la web solo lee los dos números, no la clave.

La sección «Modelos» de la web muestra los modelos gratuitos que ofrecen hoy los servidores, agrupados por la cuota que comparten, con su privacidad y quién los usa. Las cuotas salen de `ejemplos/pi/bolsas.toml`; para actualizarlo, en Claude Code dentro de este repositorio: `/capataz-modelos`. Revisa las cuotas, abre un PR si algo cambió y presenta hasta cinco proveedores gratuitos que no estén en tus bolsas.

Arriba de la lista, «Sugerencia» muestra con reglas fijas (sin IA) lo mejor de cada bolsa (el worker que aprobó más rápido y los revisores con todos los casos bien) y qué usar: un worker, un respaldo de otra bolsa y hasta tres revisores de otro modelo, de preferencia de otra bolsa. No cambia la configuración. La sección avisa además si un worker y todos los revisores gastan la misma bolsa. Un modelo con cupo aparte se anota en `bolsas.toml` con `bolsa`.

## Planificar un lote con `/capataz-planificar`

La skill de `skills/capataz-planificar/SKILL.md` se copia a `.claude/skills/capataz-planificar/SKILL.md` de cada proyecto (la fuente es esta: si cambia, se vuelve a copiar). En Claude Code, dentro del proyecto: `/capataz-planificar` y lo que quieres. En OpenCode: `@capataz-planificar`. Pide el formato a `capataz analista pedido`, valida el lote y abre el PR; no programa, no elige agentes y no lanza nada. Solo se usa cuando la llamas.
