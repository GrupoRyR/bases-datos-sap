-- Diagnóstico: series de las entregas de Derivados (ODLN) y cuántas son de D1. Solo conteos.
-- Va a la carpeta _DIAGNOSTICO (robot --diagnostico, solo SDC); nunca se envía a la API.
-- Orden 20261211-bases-sap-050, pregunta del Panel 20261210-panel-002: el Panel cuenta las
-- «mulas» de D1 como valores distintos de entrega (INV1."BaseRef", el DocNum de la entrega). Si
-- dos series dan el mismo DocNum, dos mulas distintas cuentan como una.
--
-- Una fila por serie de entrega usada en la ventana:
--   serie         ODLN."Series";
--   nombre_serie  NNM1."SeriesName" de esa serie (ObjectCode '15', entregas);
--   entregas      entregas no canceladas de la ventana;
--   entregas_d1   de ellas, las que son base de al menos una línea de una factura de D1 no
--                 cancelada (INV1."BaseType" = 15 e INV1."BaseEntry" = ODLN."DocEntry").
-- Ningún número de documento, monto, artículo ni nombre de socio sale de HANA.
--
-- D1 y el primer día de la ventana van como literales marcados (-- @socio_d1, -- @desde_d1) para
-- que corra tal cual en el Query Manager de SAP B1 (HBT_SDERIVADOS). El robot los cambia por
-- diagnostico.SOCIO_D1 y diagnostico.DESDE_D1 (diagnostico.sql_d1): el valor que vale es el de ahí.
-- Los nombres de tabla van sin esquema (lo pone la conexión).
-- VALIDAR CON DATOS REALES: que las entregas canceladas (y sus documentos de cancelación) lleven
-- CANCELED distinto de 'N', como las facturas.
SELECT
    E."Series"                                              AS "serie",
    MAX(N."SeriesName")                                     AS "nombre_serie",
    COUNT(*)                                                AS "entregas",
    COUNT(CASE WHEN D."entrega" IS NOT NULL THEN 1 END)     AS "entregas_d1"
FROM "ODLN" E
LEFT JOIN "NNM1" N ON N."Series" = E."Series" AND N."ObjectCode" = '15'
LEFT JOIN (
    SELECT DISTINCT L."BaseEntry" AS "entrega"
    FROM "INV1" L
    INNER JOIN "OINV" F ON F."DocEntry" = L."DocEntry"
    WHERE L."BaseType" = 15
      AND F."CardCode" = 'CN1046AS'  -- @socio_d1
      AND F."CANCELED" = 'N'
) D ON D."entrega" = E."DocEntry"
WHERE E."CANCELED" = 'N'
  AND E."DocDate" >= '2025-01-01'  -- @desde_d1
GROUP BY E."Series"
ORDER BY E."Series"
