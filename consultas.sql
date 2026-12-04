-- =====================================================================================
-- consultas.sql — conciliación de facturas de medios contra órdenes de compra (SQLite)
-- =====================================================================================
-- Este archivo es a la vez código y material de estudio: el motor (conciliador/motor.py)
-- ejecuta cada bloque "-- name: <nombre>" tal cual, así que lo que lees es lo que corre.
--
-- Parámetros (los pone el motor):
--   :periodo      '2026-10'     mes que se concilia (facturas contra OC)
--   :corte        '2026-11-20'  último día con gasto registrado (pacing)
--   :tolerancia   0.005         0,5 % de diferencia se acepta como redondeo
--   :umbral_sobre 1.10          alerta si la proyección pasa del 110 % de la OC
--   :umbral_bajo  0.85          alerta si la proyección queda por debajo del 85 %
--
-- Tablas de entrada (una por CSV de datos/):
--   campanas(campana_id, cliente, nombre, fecha_inicio, fecha_fin)
--   ordenes_compra(oc_id, campana_id, plataforma, proveedor, monto_oc, periodo_inicio, ...)
--   facturas(factura_id, tipo['factura'|'nota_credito'], factura_referencia,
--            numero_proveedor, proveedor, oc_id, fecha_factura, periodo_servicio, monto)
--   notas_credito_acordadas(acuerdo_id, oc_id, factura_id, monto_acordado, fecha_acuerdo)
--   gasto_diario(fecha, oc_id, campana_id, plataforma, gasto)
--
-- Orden de ejecución: facturas_limpias -> cruce_oc -> pacing (crean tablas) y luego los
-- bloques hallazgo_* (cada uno devuelve filas con el mismo formato:
-- tipo, factura_id, oc_id, monto_diferencia, detalle). Todos se unen en hallazgos.csv.
--
-- Mapa de conceptos para estudiar:
--   JOIN interno ........... hallazgo_periodo, hallazgo_monto
--   LEFT JOIN + IS NULL .... hallazgo_sin_oc, nc_pendiente (anti-join: "lo que NO tiene pareja")
--   CTE (WITH) ............. cruce_oc, hallazgo_monto, pacing
--   Agregación condicional . cruce_oc (SUM(CASE WHEN ...))
--   ROW_NUMBER() ........... facturas_limpias (duplicados), hallazgo_monto (elegir 1 por grupo)
--   SUM() OVER ............. pacing (acumulado corrido)
--   AVG() OVER ROWS ........ pacing (media móvil de 7 días)
--   COALESCE ............... cruce_oc (OC sin facturas -> 0 y no NULL)
-- =====================================================================================

-- name: facturas_limpias
-- Qué hace: copia las facturas y numera cada una dentro de su grupo de "posibles gemelas"
--   (mismo proveedor, mismo número, mismo monto). aparicion = 1 es la original.
-- Por qué ROW_NUMBER y no GROUP BY: GROUP BY colapsa las filas y pierdes cuál es cuál;
--   la ventana conserva cada factura y solo le añade un número.
-- Por qué ORDER BY factura_id: decide cuál se considera original (la que entró primero).
-- Todas las consultas siguientes filtran aparicion = 1 para no contar dos veces.
-- Pregunta de entrevista: ¿qué cambia si usas RANK() en vez de ROW_NUMBER()?
--   (RANK da empate si el ORDER BY empata; aquí factura_id es único, así que daría igual,
--    pero ROW_NUMBER garantiza exactamente una fila con 1 por grupo.)
CREATE TABLE facturas_limpias AS
SELECT f.*,
       ROW_NUMBER() OVER (
           PARTITION BY f.proveedor, f.numero_proveedor, f.monto
           ORDER BY f.factura_id
       ) AS aparicion
FROM facturas AS f;

-- name: hallazgo_duplicada
-- Toda fila que no es la primera aparición es una duplicada. El monto completo está en riesgo
-- (se pagaría dos veces).
SELECT 'duplicada' AS tipo, factura_id, oc_id, monto AS monto_diferencia,
       'Repite número ' || numero_proveedor || ' del mismo proveedor' AS detalle
FROM facturas_limpias
WHERE aparicion > 1;

-- name: hallazgo_sin_oc
-- Patrón anti-join: LEFT JOIN conserva todas las facturas; si la OC no existe, las columnas
-- de oc llegan en NULL. Filtrar oc.oc_id IS NULL deja justo las facturas "huérfanas".
-- Alternativa equivalente: WHERE NOT EXISTS (SELECT 1 FROM ordenes_compra WHERE oc_id = f.oc_id).
-- Ojo: el filtro va en WHERE, no en el ON. Si lo pones en el ON no filtra nada.
SELECT 'sin_oc' AS tipo, f.factura_id, f.oc_id, f.monto AS monto_diferencia,
       'Factura sin orden de compra válida' AS detalle
FROM facturas_limpias AS f
LEFT JOIN ordenes_compra AS oc ON oc.oc_id = f.oc_id
WHERE oc.oc_id IS NULL AND f.aparicion = 1;

-- name: hallazgo_periodo
-- El periodo de servicio facturado ('AAAA-MM') debe caer dentro del periodo de la OC.
-- substr(fecha, 1, 7) recorta '2026-10-01' a '2026-10'; como el formato es ISO, comparar
-- texto equivale a comparar fechas (por eso BETWEEN funciona).
-- JOIN interno: aquí solo interesan facturas que sí tienen OC (las huérfanas ya salieron arriba).
SELECT 'periodo' AS tipo, f.factura_id, f.oc_id, 0 AS monto_diferencia,
       'Servicio ' || f.periodo_servicio || ' fuera de la OC ('
       || substr(oc.periodo_inicio, 1, 7) || ')' AS detalle
FROM facturas_limpias AS f
JOIN ordenes_compra AS oc ON oc.oc_id = f.oc_id
WHERE f.aparicion = 1
  AND f.periodo_servicio NOT BETWEEN substr(oc.periodo_inicio, 1, 7)
                                 AND substr(oc.periodo_fin, 1, 7);

-- name: cruce_oc
-- El corazón de la conciliación: una fila por OC del periodo con lo facturado contra lo
-- ordenado.
--   facturado (CTE): agregación condicional. Un solo recorrido suma por separado facturas
--     y notas crédito (las NC vienen en negativo, por eso bruto + notas_credito = neto).
--   nc_pendiente (CTE): anti-join entre lo acordado y las NC que de verdad llegaron
--     (una NC "llega" si referencia la factura del acuerdo).
--   SELECT final: parte de ordenes_compra con LEFT JOIN para que una OC sin facturas
--     también aparezca (con COALESCE a 0, no NULL: NULL - monto daría NULL).
-- diferencia > 0: se facturó de más; < 0: de menos (o falta facturar).
-- Pregunta de entrevista: ¿por qué no unir facturas directamente y agrupar al final?
--   (Porque con dos tablas "hijas" — facturas y acuerdos — el JOIN multiplica filas y las
--    sumas salen infladas. Agregar cada una en su CTE antes del JOIN lo evita.)
CREATE TABLE cruce_oc AS
WITH facturado AS (
    SELECT oc_id,
           SUM(CASE WHEN tipo = 'factura' THEN monto ELSE 0 END)      AS bruto,
           SUM(CASE WHEN tipo = 'nota_credito' THEN monto ELSE 0 END) AS notas_credito,
           COUNT(CASE WHEN tipo = 'factura' THEN 1 END)               AS n_facturas
    FROM facturas_limpias
    WHERE aparicion = 1
    GROUP BY oc_id
),
nc_pendiente AS (
    -- Acordada pero sin nota crédito que la referencie.
    SELECT a.oc_id, a.factura_id, SUM(a.monto_acordado) AS pendiente
    FROM notas_credito_acordadas AS a
    LEFT JOIN facturas AS nc
           ON nc.tipo = 'nota_credito' AND nc.factura_referencia = a.factura_id
    WHERE nc.factura_id IS NULL
    GROUP BY a.oc_id, a.factura_id
)
SELECT oc.oc_id, oc.campana_id, oc.proveedor, oc.monto_oc,
       COALESCE(fa.bruto, 0)          AS facturado_bruto,
       COALESCE(fa.notas_credito, 0)  AS notas_credito,
       COALESCE(fa.n_facturas, 0)     AS n_facturas,
       COALESCE(fa.bruto, 0) + COALESCE(fa.notas_credito, 0) AS facturado_neto,
       COALESCE(fa.bruto, 0) + COALESCE(fa.notas_credito, 0) - oc.monto_oc AS diferencia,
       COALESCE(p.pendiente, 0)       AS nc_pendiente,
       p.factura_id                   AS factura_nc_pendiente
FROM ordenes_compra AS oc
LEFT JOIN facturado    AS fa ON fa.oc_id = oc.oc_id
LEFT JOIN nc_pendiente AS p  ON p.oc_id  = oc.oc_id
WHERE substr(oc.periodo_inicio, 1, 7) = :periodo;

-- name: hallazgo_nota_credito_pendiente
-- El proveedor aceptó devolver plata con una NC y todavía no la mandó: no pagar hasta tenerla.
SELECT 'nota_credito_pendiente' AS tipo, factura_nc_pendiente AS factura_id, oc_id,
       nc_pendiente AS monto_diferencia,
       'Nota crédito acordada sin recibir' AS detalle
FROM cruce_oc
WHERE nc_pendiente > 0;

-- name: hallazgo_monto
-- Diferencia de monto que NO se explica por una NC pendiente y que supera la tolerancia.
--   desvio (CTE): restar nc_pendiente evita reportar dos veces el mismo dinero.
--   candidata (CTE): para señalar una factura concreta, toma la de monto más alejado de la
--     OC. ROW_NUMBER ... ORDER BY ABS(f.monto - d.monto_oc) DESC — un "top 1 por grupo".
--     (Con facturación parcial legítima las partes suman la OC, no hay desvío y la OC no
--      entra; sin el DESC se señalaría la factura más parecida a la OC, que es la inocente.)
-- La tolerancia es relativa (0,5 % de la OC), no un valor fijo: $50.000 de diferencia son
-- redondeo en una OC de 100 millones pero no en una de 2.
WITH desvio AS (
    SELECT c.oc_id, c.monto_oc, c.diferencia - c.nc_pendiente AS diferencia_real
    FROM cruce_oc AS c
    WHERE c.n_facturas > 0
      AND ABS(c.diferencia - c.nc_pendiente) > c.monto_oc * :tolerancia
),
candidata AS (
    SELECT f.factura_id, f.oc_id,
           ROW_NUMBER() OVER (PARTITION BY f.oc_id ORDER BY ABS(f.monto - d.monto_oc) DESC) AS rn
    FROM facturas_limpias AS f
    JOIN desvio AS d ON d.oc_id = f.oc_id
    WHERE f.aparicion = 1 AND f.tipo = 'factura'
)
SELECT 'monto' AS tipo, ca.factura_id, d.oc_id, d.diferencia_real AS monto_diferencia,
       'Facturado neto difiere de la OC en ' || d.diferencia_real AS detalle
FROM desvio AS d
JOIN candidata AS ca ON ca.oc_id = d.oc_id AND ca.rn = 1;

-- name: hallazgo_oc_sin_facturar
-- OC del periodo cerrado sin ninguna factura: o el proveedor no ha facturado (pasivo oculto)
-- o la OC sobra y hay que liberarla del presupuesto.
SELECT 'oc_sin_facturar' AS tipo, NULL AS factura_id, oc_id, -monto_oc AS monto_diferencia,
       'OC del periodo sin ninguna factura' AS detalle
FROM cruce_oc
WHERE n_facturas = 0;

-- name: pacing
-- Pacing = ¿a qué ritmo se está gastando el presupuesto?
--   diario (CTE): dos funciones de ventana sobre el mismo PARTITION BY oc_id ORDER BY fecha:
--     SUM(gasto) OVER (...)  -> acumulado corrido día a día (el marco por defecto va desde
--                               el inicio hasta la fila actual).
--     AVG(gasto) OVER (... ROWS BETWEEN 6 PRECEDING AND CURRENT ROW) -> media de los últimos
--                               7 días: el ritmo reciente, que pesa más que el de inicio de mes.
--   al_corte: se queda con la fila del día de corte (ahí están acumulado y media al día).
--   plan_a_la_fecha = monto_oc × días corridos / días del mes (plan lineal).
--   proyeccion_fin_mes = acumulado + media_7d × días que faltan.
-- Por qué media de 7 días: cubre una semana completa, así fines de semana (que gastan menos)
-- no distorsionan el ritmo.
-- Pregunta de entrevista: ¿diferencia entre ROWS y RANGE en el marco de la ventana?
--   (ROWS cuenta filas físicas; RANGE agrupa por valor del ORDER BY. Con una fila por día
--    da igual, pero si faltara un día ROWS seguiría tomando 7 filas, no 7 días calendario.)
CREATE TABLE pacing AS
WITH diario AS (
    SELECT oc_id, fecha, gasto,
           SUM(gasto) OVER (PARTITION BY oc_id ORDER BY fecha)            AS acumulado,
           AVG(gasto) OVER (PARTITION BY oc_id ORDER BY fecha
                            ROWS BETWEEN 6 PRECEDING AND CURRENT ROW)       AS media_7d
    FROM gasto_diario
    WHERE fecha <= :corte
),
al_corte AS (
    SELECT * FROM diario WHERE fecha = :corte
)
SELECT oc.oc_id, oc.campana_id, oc.plataforma, oc.monto_oc,
       CAST(strftime('%d', oc.periodo_fin) AS INTEGER)                   AS dias_mes,
       CAST(strftime('%d', :corte) AS INTEGER)                            AS dias_corridos,
       a.acumulado                                                        AS gasto_real,
       ROUND(oc.monto_oc * strftime('%d', :corte) / strftime('%d', oc.periodo_fin)) AS plan_a_la_fecha,
       ROUND(a.acumulado + a.media_7d *
             (strftime('%d', oc.periodo_fin) - strftime('%d', :corte)))  AS proyeccion_fin_mes
FROM ordenes_compra AS oc
JOIN al_corte AS a ON a.oc_id = oc.oc_id;

-- name: hallazgo_pacing
-- Alerta si la proyección se sale de la banda [85 %, 110 %] del presupuesto de la OC.
-- monto_diferencia es cuánto se pasaría (positivo) o cuánto quedaría sin gastar (negativo).
SELECT CASE WHEN proyeccion_fin_mes > monto_oc * :umbral_sobre THEN 'pacing_sobre'
            ELSE 'pacing_bajo' END AS tipo,
       NULL AS factura_id, oc_id,
       proyeccion_fin_mes - monto_oc AS monto_diferencia,
       'Proyección ' || CAST(ROUND(100.0 * proyeccion_fin_mes / monto_oc) AS INTEGER)
       || '% del presupuesto' AS detalle
FROM pacing
WHERE proyeccion_fin_mes > monto_oc * :umbral_sobre
   OR proyeccion_fin_mes < monto_oc * :umbral_bajo;
