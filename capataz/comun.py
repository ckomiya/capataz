"""Piezas compartidas: resultado de una validación, esquemas simples y detector de claves."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field


@dataclass
class Resultado:
    errores: list[str] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)

    def error(self, donde: str, mensaje: str) -> None:
        self.errores.append(f"{donde}: {mensaje}")

    def aviso(self, donde: str, mensaje: str) -> None:
        self.avisos.append(f"{donde}: {mensaje}")

    def sumar(self, otro: "Resultado") -> None:
        self.errores += otro.errores
        self.avisos += otro.avisos


def normalizar(texto: str) -> str:
    """Minúsculas y sin acentos, para comparar nombres de campos escritos a mano."""
    sin = unicodedata.normalize("NFD", texto)
    return "".join(c for c in sin if unicodedata.category(c) != "Mn").casefold().strip()


# --- Esquemas: nombre -> (tipo, obligatorio, permitidos o None, mínimo o None) ---
TIPOS = {
    "str": (str, "texto"),
    "int": (int, "número entero"),
    "num": ((int, float), "número"),
    "bool": (bool, "verdadero/falso"),
    "lista": (list, "lista de textos"),
    "str|lista": ((str, list), "texto o lista de textos"),
}


def _tipo_ok(valor, tipo: str) -> bool:
    if tipo in ("int", "num") and isinstance(valor, bool):
        return False
    if not isinstance(valor, TIPOS[tipo][0]):
        return False
    if tipo in ("lista", "str|lista") and isinstance(valor, list):
        return all(isinstance(x, str) for x in valor)
    return True


def revisar_tabla(datos, esquema: dict, donde: str, res: Resultado) -> None:
    """Comprueba campos obligatorios, tipos, valores permitidos y mínimos. Campo desconocido = error."""
    if not isinstance(datos, dict):
        res.error(donde, "debe ser una tabla")
        return
    for nombre in datos:
        if nombre not in esquema:
            res.error(donde, f"campo desconocido «{nombre}»")
    for nombre, (tipo, obligatorio, permitidos, minimo) in esquema.items():
        if nombre not in datos:
            if obligatorio:
                res.error(donde, f"falta el campo «{nombre}»")
            continue
        valor = datos[nombre]
        if not _tipo_ok(valor, tipo):
            res.error(donde, f"«{nombre}» debe ser {TIPOS[tipo][1]}")
            continue
        if permitidos is not None and valor not in permitidos:
            res.error(donde, f"«{nombre}» debe ser uno de: {', '.join(permitidos)}")
        if minimo is not None and valor < minimo:
            res.error(donde, f"«{nombre}» debe ser al menos {minimo}")
        if isinstance(valor, str) and not valor.strip():
            res.error(donde, f"«{nombre}» no puede estar vacío")


# --- Detector de claves (T7). Atrapa el descuido común; no promete atrapar todo. ---
PATRONES_CLAVE = [
    re.compile(r"\b\d{6,}:[A-Za-z0-9_-]{30,}"),        # token de bot de Telegram
    re.compile(r"\bghp_[A-Za-z0-9]{20,}"),              # token de GitHub
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),             # claves tipo API
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),                # clave de AWS
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY"),
    re.compile(r"://[^/\s@]+:[^/\s@]+@"),               # usuario:clave dentro de una URL
]
NOMBRE_SECRETO = re.compile(r"clave|token|password|contrase|secret", re.IGNORECASE)


def buscar_claves(datos, donde: str, res: Resultado) -> None:
    """Recorre todo lo leído. Nunca escribe el valor encontrado, solo dónde está."""
    if isinstance(datos, dict):
        for nombre, valor in datos.items():
            ruta = f"{donde}.{nombre}"
            if NOMBRE_SECRETO.search(nombre) and not nombre.endswith("_archivo"):
                res.error(ruta, "los secretos no van en el archivo: usa un campo «…_archivo» con la ruta de un archivo (valor no mostrado)")
            buscar_claves(valor, ruta, res)
    elif isinstance(datos, list):
        for i, valor in enumerate(datos, 1):
            buscar_claves(valor, f"{donde}[{i}]", res)
    elif isinstance(datos, str):
        if any(p.search(datos) for p in PATRONES_CLAVE):
            res.error(donde, "parece una clave o un token (valor no mostrado)")
