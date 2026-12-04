"""Tablero web: un solo HTML autocontenido con los resultados del motor y el resumen.

Lee salida/resultado.json y salida/resumen_semanal.md y escribe salida/tablero.html con los
datos incrustados (se abre con doble clic, sin servidor ni dependencias).

Uso: python -m conciliador.tablero
"""
from __future__ import annotations

import json
from pathlib import Path

from conciliador.motor import RAIZ

PLANTILLA = Path(__file__).with_name("tablero.html")


def construir() -> Path:
    salida = RAIZ / "salida"
    r = json.loads((salida / "resultado.json").read_text(encoding="utf-8"))
    md = salida / "resumen_semanal.md"
    r["resumen_md"] = md.read_text(encoding="utf-8") if md.exists() else ""
    datos = json.dumps(r, ensure_ascii=False).replace("</", "<\\/")
    html = PLANTILLA.read_text(encoding="utf-8").replace("/*__DATOS__*/null", datos)
    destino = salida / "tablero.html"
    destino.write_text(html, encoding="utf-8")
    return destino


if __name__ == "__main__":
    print(construir())
