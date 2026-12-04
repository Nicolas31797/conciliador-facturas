"""Motor de conciliación: carga los CSV en SQLite, ejecuta consultas.sql y deja resultados.

Salidas en salida/:
  - conciliacion.db   base con las tablas de entrada y las intermedias (para explorar)
  - hallazgos.csv     un hallazgo por fila: tipo, factura, OC, diferencia, detalle, acción
  - resultado.json    todo lo anterior + cruce por OC y pacing, para el tablero y el resumen

Uso: python -m conciliador.motor [--datos datos] [--salida salida]
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sqlite3
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
PARAMETROS = {"periodo": "2026-10", "corte": "2026-11-20", "tolerancia": 0.005,
              "umbral_sobre": 1.10, "umbral_bajo": 0.85}
NUMERICAS = {"monto", "monto_oc", "gasto", "monto_acordado"}
ACCIONES = {
    "duplicada": "Rechazar la factura duplicada y avisar al proveedor.",
    "sin_oc": "Retener el pago y pedir la OC al área que contrató el servicio.",
    "periodo": "Devolver la factura para corregir el periodo de servicio.",
    "nota_credito_pendiente": "Pedir al proveedor la nota crédito acordada antes de pagar.",
    "monto": "Pedir soporte de la diferencia o factura corregida.",
    "oc_sin_facturar": "Confirmar con el proveedor si falta facturar o si se liberó la OC.",
    "pacing_sobre": "Bajar la puja o el presupuesto diario para no exceder la OC.",
    "pacing_bajo": "Revisar la entrega: subir puja o redistribuir a otra plataforma.",
}
ORDEN_HALLAZGOS = ["hallazgo_duplicada", "hallazgo_sin_oc", "hallazgo_periodo",
                   "hallazgo_nota_credito_pendiente", "hallazgo_monto",
                   "hallazgo_oc_sin_facturar", "hallazgo_pacing"]


def leer_consultas(ruta: Path) -> dict[str, str]:
    """Parte consultas.sql en bloques '-- name: x'."""
    bloques = re.split(r"^-- name:\s*(\w+)\s*$", ruta.read_text(encoding="utf-8"), flags=re.M)
    return {bloques[i]: bloques[i + 1].strip() for i in range(1, len(bloques), 2)}


def cargar(con: sqlite3.Connection, datos: Path) -> None:
    for archivo in sorted(datos.glob("*.csv")):
        tabla = archivo.stem
        if tabla == "errores_sembrados":
            continue  # la verdad sembrada no la ve el motor
        with open(archivo, encoding="utf-8", newline="") as fh:
            filas = list(csv.DictReader(fh))
        cols = list(filas[0])
        tipos = ", ".join(f"{c} {'INTEGER' if c in NUMERICAS else 'TEXT'}" for c in cols)
        con.execute(f"DROP TABLE IF EXISTS {tabla}")
        con.execute(f"CREATE TABLE {tabla} ({tipos})")
        con.executemany(f"INSERT INTO {tabla} VALUES ({', '.join('?' * len(cols))})",
                        [[int(f[c]) if c in NUMERICAS else f[c] for c in cols] for f in filas])


def _filas(cur: sqlite3.Cursor) -> list[dict]:
    nombres = [d[0] for d in cur.description]
    return [dict(zip(nombres, f)) for f in cur.fetchall()]


def conciliar(datos: Path, salida: Path, parametros: dict | None = None) -> dict:
    p = {**PARAMETROS, **(parametros or {})}
    salida.mkdir(parents=True, exist_ok=True)
    db = salida / "conciliacion.db"
    db.unlink(missing_ok=True)
    con = sqlite3.connect(db)
    cargar(con, datos)
    sql = leer_consultas(RAIZ / "consultas.sql")
    for nombre in ("facturas_limpias", "cruce_oc", "pacing"):
        con.execute(sql[nombre], {k: v for k, v in p.items() if f":{k}" in sql[nombre]})
    hallazgos = []
    for nombre in ORDEN_HALLAZGOS:
        cur = con.execute(sql[nombre], {k: v for k, v in p.items() if f":{k}" in sql[nombre]})
        hallazgos += _filas(cur)
    for h in hallazgos:
        h["accion"] = ACCIONES[h["tipo"]]
    cruce = _filas(con.execute("SELECT * FROM cruce_oc ORDER BY oc_id"))
    pacing = _filas(con.execute("SELECT * FROM pacing ORDER BY oc_id"))
    gasto = _filas(con.execute(
        "SELECT fecha, oc_id, gasto FROM gasto_diario ORDER BY oc_id, fecha"))
    campanas = _filas(con.execute("SELECT * FROM campanas"))
    con.commit()
    con.close()

    resumen = {
        "periodo": p["periodo"], "corte": p["corte"],
        "ocs_conciliadas": len(cruce),
        "monto_oc_total": sum(c["monto_oc"] for c in cruce),
        "facturado_neto_total": sum(c["facturado_neto"] for c in cruce),
        "ocs_cuadradas": sum(1 for c in cruce if abs(c["diferencia"]) <= c["monto_oc"] * p["tolerancia"]),
        "hallazgos_por_tipo": {t: sum(1 for h in hallazgos if h["tipo"] == t) for t in ACCIONES},
        "dinero_en_riesgo": sum(abs(h["monto_diferencia"] or 0) for h in hallazgos
                                if not h["tipo"].startswith("pacing")),
    }
    resultado = {"parametros": p, "resumen": resumen, "hallazgos": hallazgos,
                 "cruce_oc": cruce, "pacing": pacing, "gasto_diario": gasto,
                 "campanas": campanas}
    (salida / "resultado.json").write_text(json.dumps(resultado, ensure_ascii=False, indent=1),
                                           encoding="utf-8")
    with open(salida / "hallazgos.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["tipo", "factura_id", "oc_id", "monto_diferencia",
                                           "detalle", "accion"])
        w.writeheader()
        w.writerows(hallazgos)
    return resultado


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--datos", default=str(RAIZ / "datos"))
    ap.add_argument("--salida", default=str(RAIZ / "salida"))
    a = ap.parse_args()
    r = conciliar(Path(a.datos), Path(a.salida))
    s = r["resumen"]
    print(f"OC conciliadas {s['ocs_conciliadas']}, cuadradas {s['ocs_cuadradas']}")
    print(f"Hallazgos: {len(r['hallazgos'])}  {s['hallazgos_por_tipo']}")
    print(f"Dinero en riesgo: ${s['dinero_en_riesgo']:,.0f}")


if __name__ == "__main__":
    main()
