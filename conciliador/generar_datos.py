"""Generador de datos 100 % sintéticos para el conciliador.

Crea, con una semilla fija (reproducible):
  - campanas.csv        campañas de clientes ficticios
  - ordenes_compra.csv  una OC por campaña y plataforma
  - facturas.csv        facturas y notas crédito de proveedores, con errores sembrados
  - gasto_diario.csv    gasto diario por campaña y plataforma (mes de pacing)
  - notas_credito_acordadas.csv  notas crédito que el proveedor aceptó emitir
  - errores_sembrados.csv  la "verdad": qué error se metió en cada factura u OC,
                           para comprobar que el motor los encuentra todos.

Dos meses:
  - MES_CONCILIACION (cerrado): las facturas de ese mes se cruzan contra sus OC.
  - MES_PACING (en curso hasta FECHA_CORTE): gasto real contra plan.

Uso: python -m conciliador.generar_datos [--semilla 42] [--salida datos]
"""
from __future__ import annotations

import argparse
import calendar
import csv
import random
from datetime import date, timedelta
from pathlib import Path

MES_CONCILIACION = (2026, 10)
MES_PACING = (2026, 11)
FECHA_CORTE = date(2026, 11, 20)  # último día con gasto registrado

CLIENTES = ["Café Altamira", "Banco Andino", "Seguros Cumbre", "Lácteos Valle Verde",
            "Moto Ruta", "Farmacias Sol", "Universidad Horizonte", "Viajes Caribe"]
PLATAFORMAS = {  # plataforma -> proveedor que factura
    "Meta": "Meta Platforms (sintético)",
    "Google Ads": "Google Colombia (sintético)",
    "TikTok": "TikTok Ads (sintético)",
    "Programática": "DSP Andina S.A.S. (sintético)",
    "Radio": "Cadena Radial Ficticia S.A.",
}
OBJETIVOS = ["Lanzamiento", "Always on", "Temporada", "Promoción", "Marca"]


def _dias(anio: int, mes: int) -> int:
    return calendar.monthrange(anio, mes)[1]


def _redondear(x: float) -> int:
    return int(round(x / 1000.0) * 1000)  # pesos colombianos, a miles


def generar(semilla: int = 42) -> dict[str, list[dict]]:
    rnd = random.Random(semilla)
    _PENDIENTES[:] = ["monto", "duplicada", "periodo", "nota_credito", "nota_credito", "parcial"]
    rnd.shuffle(_PENDIENTES)
    _NC_VISTAS.clear()
    _ACUERDOS.clear()
    campanas, ocs, facturas, gasto, errores = [], [], [], [], []
    n_fact = 0

    def nueva_factura(**kw) -> dict:
        nonlocal n_fact
        n_fact += 1
        base = {"factura_id": f"F{n_fact:05d}", "tipo": "factura", "factura_referencia": ""}
        base.update(kw)
        return base

    n_oc = 0
    for mes_idx, (anio, mes) in enumerate([MES_CONCILIACION, MES_PACING]):
        ini, fin = date(anio, mes, 1), date(anio, mes, _dias(anio, mes))
        for c in range(1, 13):
            cid = f"C{anio % 100}{mes:02d}{c:02d}"
            cliente = CLIENTES[(c - 1) % len(CLIENTES)]
            plats = rnd.sample(list(PLATAFORMAS), rnd.randint(2, 4))
            campanas.append({"campana_id": cid, "cliente": cliente,
                             "nombre": f"{cliente} - {rnd.choice(OBJETIVOS)} {mes:02d}/{anio}",
                             "fecha_inicio": ini.isoformat(), "fecha_fin": fin.isoformat()})
            for plat in plats:
                n_oc += 1
                monto = _redondear(rnd.uniform(8, 120) * 1_000_000)
                oc = {"oc_id": f"OC{n_oc:04d}", "campana_id": cid, "plataforma": plat,
                      "proveedor": PLATAFORMAS[plat], "monto_oc": monto,
                      "periodo_inicio": ini.isoformat(), "periodo_fin": fin.isoformat(),
                      "fecha_emision": (ini - timedelta(days=rnd.randint(3, 10))).isoformat()}
                ocs.append(oc)
                if mes_idx == 0:
                    _facturas_de_oc(rnd, oc, fin, facturas, errores, nueva_factura)
                else:
                    _gasto_de_oc(rnd, oc, ini, gasto, errores)
    # Factura sin OC: un proveedor factura algo que nadie ordenó.
    anio, mes = MES_CONCILIACION
    f = nueva_factura(numero_proveedor="SN-7781", proveedor=PLATAFORMAS["Radio"], oc_id="",
                      fecha_factura=date(anio, mes, 28).isoformat(),
                      periodo_servicio=f"{anio}-{mes:02d}", monto=_redondear(6_400_000))
    facturas.append(f)
    errores.append({"tipo_error": "sin_oc", "factura_id": f["factura_id"], "oc_id": "",
                    "detalle": "Factura sin orden de compra"})
    return {"campanas": campanas, "ordenes_compra": ocs, "facturas": facturas,
            "gasto_diario": gasto, "notas_credito_acordadas": list(_ACUERDOS),
            "errores_sembrados": errores}


_PENDIENTES: list[str] = []
_NC_VISTAS: list[int] = []
_ACUERDOS: list[dict] = []  # notas crédito que el proveedor aceptó emitir


def _facturas_de_oc(rnd, oc, fin, facturas, errores, nueva_factura):
    """Factura normal por OC; a algunas les mete un error típico."""
    anio, mes = MES_CONCILIACION
    num = f"{oc['proveedor'][:3].upper()}-{rnd.randint(10000, 99999)}"
    monto = oc["monto_oc"]
    # Al menos un caso de cada tipo; el resto, al azar con pesos realistas.
    error = (_PENDIENTES.pop(0) if _PENDIENTES else
             rnd.choices(["ninguno", "monto", "duplicada", "periodo", "nota_credito",
                          "parcial"], weights=[55, 12, 7, 7, 10, 9])[0])
    periodo = f"{anio}-{mes:02d}"
    if error == "monto":
        monto = _redondear(monto * rnd.choice([rnd.uniform(1.03, 1.15), rnd.uniform(0.85, 0.97)]))
    if error == "periodo":
        periodo = f"{anio}-{mes - 1:02d}"  # servicio facturado de otro mes
    f = nueva_factura(numero_proveedor=num, proveedor=oc["proveedor"], oc_id=oc["oc_id"],
                      fecha_factura=(fin + timedelta(days=rnd.randint(1, 6))).isoformat(),
                      periodo_servicio=periodo, monto=monto)
    facturas.append(f)
    if error == "parcial":  # facturación en dos partes que suman lo de la OC: NO es error
        mitad = _redondear(monto * 0.5)
        f["monto"] = mitad
        f2 = nueva_factura(numero_proveedor=num + "-B", proveedor=oc["proveedor"],
                           oc_id=oc["oc_id"], fecha_factura=f["fecha_factura"],
                           periodo_servicio=periodo, monto=monto - mitad)
        facturas.append(f2)
        return
    if error == "duplicada":
        dup = nueva_factura(**{k: v for k, v in f.items() if k != "factura_id"})
        facturas.append(dup)
        errores.append({"tipo_error": "duplicada", "factura_id": dup["factura_id"],
                        "oc_id": oc["oc_id"], "detalle": f"Repite {f['factura_id']} ({num})"})
    elif error == "monto":
        errores.append({"tipo_error": "monto", "factura_id": f["factura_id"], "oc_id": oc["oc_id"],
                        "detalle": f"Factura {monto} vs OC {oc['monto_oc']}"})
    elif error == "periodo":
        errores.append({"tipo_error": "periodo", "factura_id": f["factura_id"], "oc_id": oc["oc_id"],
                        "detalle": f"Periodo {periodo} fuera de la OC"})
    elif error == "nota_credito":
        # El proveedor sobrefacturó y prometió nota crédito; a veces no llega.
        sobre = _redondear(monto * rnd.uniform(0.05, 0.12))
        f["monto"] = monto + sobre
        _NC_VISTAS.append(1)
        _ACUERDOS.append({"acuerdo_id": f"NCA{len(_ACUERDOS) + 1:03d}", "oc_id": oc["oc_id"],
                          "factura_id": f["factura_id"], "monto_acordado": sobre,
                          "fecha_acuerdo": f["fecha_factura"]})
        llega = len(_NC_VISTAS) % 2 == 0  # alterna: una llega, otra queda pendiente
        if llega:
            nc = nueva_factura(numero_proveedor="NC-" + num, proveedor=oc["proveedor"],
                               oc_id=oc["oc_id"], fecha_factura=f["fecha_factura"],
                               periodo_servicio=periodo, monto=-sobre, tipo="nota_credito",
                               factura_referencia=f["factura_id"])
            facturas.append(nc)
        else:
            errores.append({"tipo_error": "nota_credito_pendiente", "factura_id": f["factura_id"],
                            "oc_id": oc["oc_id"],
                            "detalle": f"Sobrefacturó {sobre}; nota crédito no recibida"})


def _gasto_de_oc(rnd, oc, ini, gasto, errores):
    """Gasto diario hasta FECHA_CORTE con un ritmo propio por OC."""
    anio, mes = MES_PACING
    dias_mes = _dias(anio, mes)
    plan_diario = oc["monto_oc"] / dias_mes
    ritmo = rnd.choices([rnd.uniform(0.92, 1.04), rnd.uniform(1.20, 1.40),
                         rnd.uniform(0.50, 0.75)], weights=[60, 20, 20])[0]
    d = ini
    while d <= FECHA_CORTE:
        ruido = rnd.uniform(0.8, 1.2) * (0.85 if d.weekday() >= 5 else 1.05)
        gasto.append({"fecha": d.isoformat(), "oc_id": oc["oc_id"], "campana_id": oc["campana_id"],
                      "plataforma": oc["plataforma"], "gasto": round(plan_diario * ritmo * ruido)})
        d += timedelta(days=1)
    if ritmo > 1.1:
        errores.append({"tipo_error": "pacing_sobre", "factura_id": "", "oc_id": oc["oc_id"],
                        "detalle": f"Ritmo sembrado {ritmo:.2f}"})
    elif ritmo < 0.85:
        errores.append({"tipo_error": "pacing_bajo", "factura_id": "", "oc_id": oc["oc_id"],
                        "detalle": f"Ritmo sembrado {ritmo:.2f}"})


def escribir(tablas: dict[str, list[dict]], salida: Path) -> None:
    salida.mkdir(parents=True, exist_ok=True)
    for nombre, filas in tablas.items():
        with open(salida / f"{nombre}.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(filas[0].keys()))
            w.writeheader()
            w.writerows(filas)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--semilla", type=int, default=42)
    ap.add_argument("--salida", default="datos")
    a = ap.parse_args()
    tablas = generar(a.semilla)
    escribir(tablas, Path(a.salida))
    for k, v in tablas.items():
        print(f"{k:20s} {len(v):5d} filas")


if __name__ == "__main__":
    main()
