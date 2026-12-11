-- Diagnóstico: series de las entregas de Derivados (ODLN) y cuántas son de D1. Solo conteos.
-- Va a la carpeta _DIAGNOSTICO (robot --diagnostico, solo SDC); nunca se envía a la API.
-- Orden 20261211-bases-sap-050, pregunta del Panel 20261210-panel-002: el Panel cuenta las
-- «mulas» de D1 como valores distintos de entrega (INV1."BaseRef", el DocNum de la entrega) en las
-- líneas de las facturas de su ventana. Si dos series dan el mismo DocNum, dos mulas distintas
-- cuentan como una.
--
-- Una fila por serie de entrega con al menos una entrega de la ventana o de D1:
--   serie         ODLN."Series";
--   nombre_serie  NNM1."SeriesName" de esa serie (ObjectCode '15', entregas);
--   entregas      entregas no canceladas de la ventana, por fecha de la entrega (ODLN."DocDate");
--   entregas_d1   entregas no canceladas que son base de al menos una línea de una factura de D1
--                 no cancelada de la ventana, por fecha de la factura (OINV."DocDate"), como el
--                 Panel saca la entrega (INV1."BaseType" = 15 e INV1."BaseEntry" = ODLN."DocEntry").
--                 Cuenta también una entrega de antes de la ventana facturada dentro de ella.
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
    COUNT(CASE WHEN E."DocDate" >= '2025-01-01'  -- @desde_d1
               THEN 1 END)                                  AS "entregas",
    COUNT(D."entrega")                                      AS "entregas_d1"
FROM "ODLN" E
LEFT JOIN "NNM1" N ON N."Series" = E."Series" AND N."ObjectCode" = '15'
LEFT JOIN (
    SELECT DISTINCT L."BaseEntry" AS "entrega"
    FROM "INV1" L
    INNER JOIN "OINV" F ON F."DocEntry" = L."DocEntry"
    WHERE L."BaseType" = 15
      AND F."CardCode" = 'CN1046AS'  -- @socio_d1
      AND F."CANCELED" = 'N'
      AND F."DocDate" >= '2025-01-01'  -- @desde_d1
) D ON D."entrega" = E."DocEntry"
WHERE E."CANCELED" = 'N'
  AND (E."DocDate" >= '2025-01-01'  -- @desde_d1
       OR D."entrega" IS NOT NULL)
GROUP BY E."Series"
ORDER BY E."Series"
