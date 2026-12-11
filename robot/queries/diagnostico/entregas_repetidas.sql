-- Diagnóstico: números de entrega (ODLN."DocNum") que se repiten entre series. Solo conteos.
-- Va a la carpeta _DIAGNOSTICO (robot --diagnostico, solo SDC); nunca se envía a la API.
-- Orden 20261211-bases-sap-050, pregunta del Panel 20261210-panel-002 (ver entregas_series.sql):
-- si un mismo DocNum sale en dos series, el Panel junta dos entregas en una sola mula.
--
-- Dos filas:
--   alcance            'todas': las entregas no canceladas de la ventana, por fecha de la
--                      entrega (ODLN."DocDate");
--                      'd1': las de D1 de entregas_series.sql: base de una línea de una factura
--                      de D1 no cancelada de la ventana, por fecha de la factura (OINV."DocDate"),
--                      como el Panel saca la entrega; la entrega puede ser de antes;
--   numeros_repetidos  cuántos DocNum aparecen en más de una serie dentro de ese alcance.
-- Ningún número de documento sale de HANA: solo cuántos se repiten.
--
-- D1 y el primer día de la ventana van como literales marcados (-- @socio_d1, -- @desde_d1) para
-- que corra tal cual en el Query Manager de SAP B1 (HBT_SDERIVADOS). El robot los cambia por
-- diagnostico.SOCIO_D1 y diagnostico.DESDE_D1 (diagnostico.sql_d1): el valor que vale es el de ahí.
-- Los nombres de tabla van sin esquema (lo pone la conexión).
SELECT
    'todas'         AS "alcance",
    COUNT(*)        AS "numeros_repetidos"
FROM (
    SELECT E."DocNum"
    FROM "ODLN" E
    WHERE E."CANCELED" = 'N'
      AND E."DocDate" >= '2025-01-01'  -- @desde_d1
    GROUP BY E."DocNum"
    HAVING COUNT(DISTINCT E."Series") > 1
) T
UNION ALL
SELECT
    'd1',
    COUNT(*)
FROM (
    SELECT E."DocNum"
    FROM "ODLN" E
    INNER JOIN (
        SELECT DISTINCT L."BaseEntry" AS "entrega"
        FROM "INV1" L
        INNER JOIN "OINV" F ON F."DocEntry" = L."DocEntry"
        WHERE L."BaseType" = 15
          AND F."CardCode" = 'CN1046AS'  -- @socio_d1
          AND F."CANCELED" = 'N'
          AND F."DocDate" >= '2025-01-01'  -- @desde_d1
    ) D ON D."entrega" = E."DocEntry"
    WHERE E."CANCELED" = 'N'
    GROUP BY E."DocNum"
    HAVING COUNT(DISTINCT E."Series") > 1
) R
