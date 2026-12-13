# Lote L-L2
Variante: serie-5
Motivo: un solo worker; las tareas tocan gastos/cli.py y se hacen en orden.
Recomendación: delegar las 5.

## Convenciones del proyecto
Lote L2. Convenciones del proyecto: Python 3.11+, solo biblioteca estándar, pytest; montos con Decimal, mostrados con 2 decimales y redondeo half-up; opción global --archivo y variable GASTOS_ARCHIVO; errores por la salida de error con código 1 y sin modificar el archivo; categorías y etiquetas en minúsculas y sin distinguir mayúsculas al filtrar. El repositorio ya incluye todo lo que hace la CLI (gastos, presupuestos, recurrentes, monedas, etiquetas y estadísticas): lo nuevo se suma sin romper nada. Las tareas se hacen en orden y cada una puede depender de las anteriores.
