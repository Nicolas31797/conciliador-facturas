# Media invoice reconciler · Conciliador de facturas de medios

[English](#english) · [Español](#español)

![Flow: run the pipeline, explore the dashboard, read the weekly summary](docs/flujo.gif)

> All data is **100 % synthetic**: clients, vendors and amounts are invented by a seeded generator.
> Todos los datos son **100 % sintéticos**: clientes, proveedores y montos los inventa un generador con semilla.

---

## English

### What it does

Media agencies buy ads on many platforms against **purchase orders (POs)**, and vendors invoice
them at month end. This project reconciles those invoices against the POs and tracks
**budget pacing** for campaigns still running:

| Check | How it is detected |
|---|---|
| Duplicate invoice | `ROW_NUMBER()` over vendor + invoice number + amount |
| Invoice without a PO | `LEFT JOIN` + `IS NULL` (anti-join) |
| Service outside the PO period | period comparison on ISO dates |
| Agreed credit note not received | anti-join between agreements and received credit notes |
| Amount mismatch | net invoiced (invoices − credit notes, no duplicates) vs. PO, 0.5 % relative tolerance |
| PO never invoiced | PO with zero invoices in a closed period |
| Pacing over / under | cumulative spend + 7-day moving average × days left; alert outside 85 %–110 % |

Every finding comes with a suggested action. A **local LLM** (Qwen 3 14B through Ollama) writes
the weekly summary in plain Spanish, and a static **dashboard** shows everything.

### Run it

Requirements: Python 3.10+ (standard library only). Optional: [Ollama](https://ollama.com) with
`qwen3:14b` for the AI summary.

```bash
python -m conciliador            # data -> reconciliation -> verification -> summary -> dashboard
python -m conciliador --sin-ia   # same, with a template summary (no Ollama needed)
```

Then open `salida/tablero.html` with a double click (no server needed).

Individual steps: `python -m conciliador.generar_datos`, `.motor`, `.verificar`, `.resumen`, `.tablero`.

### How it is built

```
conciliador/generar_datos.py   seeded synthetic data with planted errors (+ ground truth)
consultas.sql                  all reconciliation SQL, commented for study (SQLite)
conciliador/motor.py           loads CSVs into SQLite, runs consultas.sql, writes results
conciliador/verificar.py       compares findings with the planted errors; exit 1 on any miss
conciliador/resumen.py         weekly summary with local Qwen, with guardrails
conciliador/tablero.html/.py   self-contained dashboard (SVG, no libraries, dark mode)
```

Design decisions worth explaining:

- **The SQL is the single source of truth.** `motor.py` executes the named blocks in
  `consultas.sql` as they are, so the file you study is the code that runs.
- **The generator plants known errors and records them** (`datos/errores_sembrados.csv`), so the
  engine is tested against ground truth, including a trap: invoices split in two parts that add
  up to the PO are *legitimate* and must not be flagged.
- **The LLM only writes; Python does the math.** A draft is rejected if it contains any number
  that is not in the data it was given, or if it skips a flagged invoice or PO. Up to 3 attempts
  with fixed seeds, then a template fallback. The footer of the summary says which one wrote it.

### Verification

- `python -m conciliador.verificar`: **18/18 planted errors found, 0 false positives**.
- Ran across 200 random seeds: billing checks are perfect in all of them; 4 seeds raise one extra
  pacing alert where the last week really did accelerate (reasonable, documented).
- The guardrail is not decorative: with the first prompt Qwen invented two totals
  ($113,249,031 and $97,742,431). The check caught them and the template was used instead.
- Dashboard checked in Chrome at 320, 360, 390, 414 and 1280 px: no overflow, chart text ≥ 12 px,
  44 px touch targets, no console errors, figures equal to the engine's output.

### Limitations

Synthetic data only, one currency (COP), one closed month and one running month, SQLite.
In production the CSV loader would be replaced by the ERP / ad-platform exports and the
tolerances would be agreed with finance.

---

## Español

### Qué hace

Las agencias de medios compran pauta en muchas plataformas contra **órdenes de compra (OC)** y los
proveedores facturan a fin de mes. Este proyecto concilia esas facturas contra las OC y sigue el
**pacing** del presupuesto de las campañas que siguen corriendo:

| Revisión | Cómo se detecta |
|---|---|
| Factura duplicada | `ROW_NUMBER()` por proveedor + número + monto |
| Factura sin OC | `LEFT JOIN` + `IS NULL` (anti-join) |
| Servicio fuera del periodo de la OC | comparación de periodos en fechas ISO |
| Nota crédito acordada sin recibir | anti-join entre acuerdos y notas crédito recibidas |
| Diferencia de monto | facturado neto (facturas − notas crédito, sin duplicados) contra la OC, tolerancia relativa de 0,5 % |
| OC sin facturar | OC del periodo cerrado sin ninguna factura |
| Pacing alto / bajo | gasto acumulado + media móvil de 7 días × días restantes; alerta fuera de 85 %–110 % |

Cada hallazgo trae una acción sugerida. Un **modelo de lenguaje local** (Qwen 3 14B en Ollama)
redacta el resumen semanal, y un **tablero** estático muestra todo.

### Cómo correrlo

Requisitos: Python 3.10+ (solo librería estándar). Opcional: [Ollama](https://ollama.com) con
`qwen3:14b` para el resumen con IA.

```bash
python -m conciliador            # datos -> conciliación -> verificación -> resumen -> tablero
python -m conciliador --sin-ia   # igual, con resumen de plantilla (sin Ollama)
```

Luego abre `salida/tablero.html` con doble clic (no necesita servidor).

Pasos sueltos: `python -m conciliador.generar_datos`, `.motor`, `.verificar`, `.resumen`, `.tablero`.

### Cómo está hecho

```
conciliador/generar_datos.py   datos sintéticos con semilla y errores sembrados (+ la verdad)
consultas.sql                  todo el SQL de conciliación, comentado para estudiar (SQLite)
conciliador/motor.py           carga los CSV en SQLite, ejecuta consultas.sql, escribe resultados
conciliador/verificar.py       compara hallazgos con los errores sembrados; sale con 1 si falta algo
conciliador/resumen.py         resumen semanal con Qwen local, con controles
conciliador/tablero.html/.py   tablero autocontenido (SVG, sin librerías, modo oscuro)
```

Decisiones que vale la pena explicar:

- **El SQL es la única fuente.** `motor.py` ejecuta tal cual los bloques con nombre de
  `consultas.sql`: el archivo que se estudia es el código que corre.
- **El generador siembra errores conocidos y los anota** (`datos/errores_sembrados.csv`), así el
  motor se prueba contra la verdad, incluida una trampa: facturas partidas en dos que suman la OC
  son *legítimas* y no se deben marcar.
- **El modelo solo redacta; Python hace las cuentas.** Un borrador se descarta si trae un número
  que no está en los datos que recibió, o si omite una factura u OC con hallazgo. Hasta 3 intentos
  con semilla fija y luego plantilla. El pie del resumen dice quién lo redactó.

### Verificación

- `python -m conciliador.verificar`: **18/18 errores sembrados encontrados, 0 falsos positivos**.
- Probado con 200 semillas: la facturación sale perfecta en todas; en 4 aparece una alerta de
  pacing extra donde la última semana sí se aceleró (razonable, documentado).
- El control no es decorativo: con el primer prompt Qwen inventó dos totales ($113.249.031 y
  $97.742.431). El control los detectó y se usó la plantilla.
- Tablero revisado en Chrome a 320, 360, 390, 414 y 1280 px: sin desbordes, texto de gráficos
  ≥ 12 px, áreas táctiles de 44 px, sin errores de consola y cifras iguales a las del motor.

### Límites

Solo datos sintéticos, una moneda (COP), un mes cerrado y uno en curso, SQLite. En producción el
cargador de CSV se reemplazaría por las exportaciones del ERP y de las plataformas, y las
tolerancias se acordarían con finanzas.
