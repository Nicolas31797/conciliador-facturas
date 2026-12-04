"""Compara los hallazgos del motor con datos/errores_sembrados.csv.

Sale con código 1 si falta algún error sembrado o aparece un hallazgo que no se sembró
(falso positivo). Uso: python -m conciliador.verificar
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

from conciliador.generar_datos import escribir, generar
from conciliador.motor import RAIZ, conciliar


def clave(fila: dict) -> tuple:
    return fila["tipo"] if "tipo" in fila else fila["tipo_error"], fila["factura_id"] or "", fila["oc_id"] or ""


def main() -> int:
    datos, salida = RAIZ / "datos", RAIZ / "salida"
    if not (datos / "errores_sembrados.csv").exists():
        escribir(generar(), datos)
    with open(datos / "errores_sembrados.csv", encoding="utf-8") as fh:
        sembrados = {(f["tipo_error"], f["factura_id"], f["oc_id"]) for f in csv.DictReader(fh)}
    hallados = {clave(h) for h in conciliar(datos, salida)["hallazgos"]}
    faltan, sobran = sembrados - hallados, hallados - sembrados
    for k in sorted(faltan):
        print("NO DETECTADO   ", k)
    for k in sorted(sobran):
        print("FALSO POSITIVO ", k)
    print(f"Sembrados {len(sembrados)}, hallados {len(hallados)}, "
          f"aciertos {len(sembrados & hallados)}")
    return 1 if faltan or sobran else 0


if __name__ == "__main__":
    sys.exit(main())
