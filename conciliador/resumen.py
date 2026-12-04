"""Resumen semanal en lenguaje natural con Qwen local (Ollama).

Las cifras las calcula Python a partir de salida/resultado.json; el modelo solo redacta.
Cada borrador pasa dos controles antes de aceptarse:
  1. Ningún número del texto puede faltar en los datos entregados (no inventa ni altera cifras).
  2. Toda factura u OC con hallazgo debe aparecer mencionada (no omite problemas).
Hasta 3 intentos con semilla fija (0, 1, 2); si ninguno pasa, se usa un resumen de plantilla.

Uso: python -m conciliador.resumen [--modelo qwen3:14b] [--sin-ia]
Salida: salida/resumen_semanal.md
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request

from conciliador.motor import RAIZ

OLLAMA = "http://localhost:11434/api/chat"
INTENTOS = 3
NOMBRES = {
    "duplicada": "factura duplicada", "sin_oc": "factura sin orden de compra",
    "periodo": "factura fuera de periodo", "nota_credito_pendiente": "nota crédito pendiente",
    "monto": "diferencia de monto", "oc_sin_facturar": "OC sin facturar",
    "pacing_sobre": "campaña gastando por encima del plan",
    "pacing_bajo": "campaña gastando por debajo del plan",
}


def pesos(x: float) -> str:
    return "$" + f"{abs(round(x)):,.0f}".replace(",", ".")


def _facturacion(r: dict) -> list[dict]:
    return sorted([h for h in r["hallazgos"] if not h["tipo"].startswith("pacing")],
                  key=lambda h: -abs(h["monto_diferencia"] or 0))


def _pacing(r: dict) -> list[dict]:
    return [h for h in r["hallazgos"] if h["tipo"].startswith("pacing")]


def hechos(r: dict) -> str:
    """Texto con los datos ya calculados que se le entregan al modelo."""
    s = r["resumen"]
    cliente = {c["campana_id"]: c["cliente"] for c in r["campanas"]}
    oc_info = {p["oc_id"]: (p["campana_id"], p["plataforma"]) for p in r["pacing"]}
    oc_info.update({c["oc_id"]: (c["campana_id"], c["proveedor"]) for c in r["cruce_oc"]})
    lineas = [
        f"Periodo conciliado: {s['periodo']}. Corte de pacing: {s['corte']}.",
        f"OC conciliadas: {s['ocs_conciliadas']}; cuadran: {s['ocs_cuadradas']}.",
        f"Total ordenado: {pesos(s['monto_oc_total'])}; facturado neto: "
        f"{pesos(s['facturado_neto_total'])}.",
        f"Dinero de facturación en riesgo: {pesos(s['dinero_en_riesgo'])}.",
        "",
        "PROBLEMAS DE FACTURACIÓN (ya ordenados de mayor a menor dinero en riesgo):",
    ]
    for h in _facturacion(r):
        cid, quien = oc_info.get(h["oc_id"] or "", ("", "proveedor sin OC"))
        riesgo = (pesos(h["monto_diferencia"]) if h["monto_diferencia"]
                  else "sin monto en riesgo")
        # Solo montos sueltos (5+ dígitos entre espacios): no años ni números de factura.
        detalle = re.sub(r"(?<!\S)(-?\d{5,})(?:\.0)?(?!\S)",
                         lambda m: ("-" if m.group(1).startswith("-") else "") + pesos(int(m.group(1))),
                         h["detalle"])
        lineas.append(f"- Factura {h['factura_id'] or '-'} (OC {h['oc_id'] or 'ninguna'}, "
                      f"{cliente.get(cid, 'sin cliente')}, {quien}): {NOMBRES[h['tipo']]}. "
                      f"{detalle}. En riesgo: {riesgo}. Acción: {h['accion']}")
    lineas += ["", "PACING (campañas del mes en curso; NO son problemas de facturación):"]
    for h in _pacing(r):
        cid, quien = oc_info.get(h["oc_id"], ("", ""))
        efecto = "se pasaría en" if h["tipo"] == "pacing_sobre" else "quedarían sin gastar"
        lineas.append(f"- OC {h['oc_id']} ({cliente.get(cid, '')}, {quien}): {h['detalle']}; "
                      f"{efecto} {pesos(h['monto_diferencia'])}. Acción: {h['accion']}")
    return "\n".join(lineas)


PROMPT = """Eres analista de cuentas por pagar de una agencia de medios. Escribe en español el
resumen semanal de conciliación para el equipo de finanzas, en Markdown, con estas secciones:
## Lo que no cuadra
## Qué hacer esta semana
## Pacing de campañas

Reglas:
- Usa SOLO los datos de abajo. No inventes cifras, clientes, fechas ni porcentajes.
- Copia los montos exactamente como aparecen (formato $12.345.678). No sumes, no restes,
  no redondees ni calcules cifras nuevas.
- "Lo que no cuadra": empieza con una frase con el total en riesgo; luego una viñeta por
  cada problema de facturación, en el mismo orden, en frases normales (no copies el formato
  de los datos). Incluye TODAS, también las "sin monto en riesgo".
- "Qué hacer esta semana": acciones concretas en viñetas, nombrando la factura.
- "Pacing de campañas": una viñeta por cada OC de pacing. No mezcles pacing con facturación.
- Máximo 350 palabras. Sin saludo ni despedida.

DATOS:
{hechos}
"""


def numeros(texto: str) -> set[str]:
    """Números del texto normalizados (sin separadores de miles)."""
    return {n.replace(".", "").replace(",", "") for n in re.findall(r"\d[\d.,]*\d|\d", texto)}


def numeros_inventados(texto: str, base: str) -> set[str]:
    permitidos = numeros(base) | {str(i) for i in range(1, 11)}  # viñetas numeradas
    return numeros(texto) - permitidos


def faltantes(texto: str, r: dict) -> set[str]:
    """Facturas y OC con hallazgo que el texto no menciona."""
    return {h["factura_id"] or h["oc_id"] for h in r["hallazgos"]
            if (h["factura_id"] or h["oc_id"]) not in texto}


def pedir_a_qwen(prompt: str, modelo: str, semilla: int) -> str:
    cuerpo = json.dumps({"model": modelo, "stream": False, "think": False,
                         "options": {"temperature": 0.2, "num_ctx": 8192, "seed": semilla},
                         "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request(OLLAMA, cuerpo, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as resp:
        texto = json.load(resp)["message"]["content"]
    return re.sub(r"<think>.*?</think>", "", texto, flags=re.S).strip()


def plantilla(r: dict) -> str:
    """Resumen sin IA: mismo contenido, redacción fija."""
    s = r["resumen"]
    fact = _facturacion(r)
    out = ["## Lo que no cuadra",
           f"De {s['ocs_conciliadas']} OC de {s['periodo']}, cuadran {s['ocs_cuadradas']}. "
           f"Hay {pesos(s['dinero_en_riesgo'])} de facturación en riesgo.", ""]
    out += [f"- {NOMBRES[h['tipo']].capitalize()}: factura {h['factura_id'] or '-'}, "
            f"OC {h['oc_id'] or 'ninguna'} ({pesos(h['monto_diferencia'] or 0)})." for h in fact]
    out += ["", "## Qué hacer esta semana"]
    out += [f"- {h['factura_id'] or h['oc_id']}: {h['accion']}" for h in fact]
    out += ["", "## Pacing de campañas"]
    out += [f"- OC {h['oc_id']}: {NOMBRES[h['tipo']]}. {h['detalle']}. {h['accion']}"
            for h in _pacing(r)]
    return "\n".join(out)


def generar(modelo: str = "qwen3:14b", usar_ia: bool = True) -> tuple[str, str]:
    r = json.loads((RAIZ / "salida" / "resultado.json").read_text(encoding="utf-8"))
    base = hechos(r)
    origen, cuerpo, problemas = "plantilla", plantilla(r), []
    if usar_ia:
        for semilla in range(INTENTOS):
            try:
                texto = pedir_a_qwen(PROMPT.format(hechos=base), modelo, semilla)
            except OSError as e:
                problemas.append(f"Ollama no disponible: {e}")
                break
            malos, falta = numeros_inventados(texto, base), faltantes(texto, r)
            if not malos and not falta:
                origen, cuerpo = f"Qwen local ({modelo}), intento {semilla + 1}", texto
                break
            problemas.append(f"intento {semilla + 1}: cifras ajenas {sorted(malos)}, "
                             f"sin mencionar {sorted(falta)}")
        if origen == "plantilla":
            origen = "plantilla (Qwen descartado: " + "; ".join(problemas) + ")"
    s = r["resumen"]
    doc = (f"# Resumen semanal de conciliación — {s['periodo']} (pacing al {s['corte']})\n\n"
           f"{cuerpo}\n\n---\n_Redactado por: {origen}. Cifras calculadas por el motor; "
           f"el texto se valida para que no traiga números ajenos a los datos ni omita "
           f"hallazgos._\n")
    (RAIZ / "salida" / "resumen_semanal.md").write_text(doc, encoding="utf-8")
    return doc, origen


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--modelo", default="qwen3:14b")
    ap.add_argument("--sin-ia", action="store_true")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    doc, _ = generar(a.modelo, not a.sin_ia)
    print(doc)


if __name__ == "__main__":
    main()
