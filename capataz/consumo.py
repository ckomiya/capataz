"""Cuántos pedidos gratuitos de OpenRouter van hoy. Lo corre capataz-consumo, aparte del resto.

La clave llega por el entorno (la pone systemd) y no se imprime ni se guarda: solo se escriben los dos números.
alta_config.sh copia este archivo a una carpeta de root, así que no puede importar nada del capataz.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from pathlib import Path

URL = "https://openrouter.ai/api/v1/key"
ARCHIVO = Path("/run/capataz-consumo/openrouter.json")


class _SinRedirigir(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):   # la clave no viaja a otra dirección
        return None


def _pedir(clave: str) -> bytes:
    pedido = urllib.request.Request(URL, headers={"Authorization": f"Bearer {clave}"})
    with urllib.request.build_opener(_SinRedirigir).open(pedido, timeout=20) as r:
        return r.read(100_000)


def consultar(clave: str, pedir=_pedir) -> dict | None:
    """{usados, limite, hora}; None si OpenRouter no dio el contador."""
    try:
        datos = json.loads(pedir(clave))["data"]["free_model_daily_requests"]
        usados, limite = datos["used"], datos["limit"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if type(usados) is not int or type(limite) is not int:
        return None
    return {"usados": usados, "limite": limite, "hora": time.time()}


def main(archivo: Path = ARCHIVO) -> int:
    datos = consultar(os.environ.get("OPENROUTER_API_KEY", ""))
    if datos is None:
        print("OpenRouter no dio el contador de hoy.", file=sys.stderr)
        return 1
    temporal = archivo.with_suffix(".tmp")
    temporal.write_text(json.dumps(datos), encoding="utf-8")
    temporal.chmod(0o644)
    os.replace(temporal, archivo)
    return 0


if __name__ == "__main__":
    sys.exit(main())
