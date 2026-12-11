-- Diagnóstico: textos de la unidad de medida en las líneas de D1. Solo textos de unidad y conteos.
-- Va a la carpeta _DIAGNOSTICO (robot --diagnostico, las dos empresas); nunca se envía a la API.
-- Orden 20261211-bases-sap-050, pregunta del Panel 20261210-panel-002: el Panel lee las cajas por
-- unidad de VENTAS.unidad_medida (el unitMsr de la línea) y necesita saber qué textos trae D1.
--
-- Una fila por texto distinto de "unitMsr", tal cual lo guarda SAP (NULL sale vacío en el CSV),
-- de las líneas de facturas (INV1) y notas crédito (RIN1) de D1 no canceladas de la ventana:
--   unidad_medida  el texto;
--   lineas         cuántas líneas lo traen.
-- Ordenadas por lineas, de más a menos. Ningún monto, artículo, nombre ni número de documento.
--
-- D1 y el primer día de la ventana van como literales marcados (-- @socio_d1, -- @desde_d1) para
-- que corra tal cual en el Query Manager de SAP B1 (SEGUREX y HBT_SDERIVADOS). El robot los cambia por
-- diagnostico.SOCIO_D1 y diagnostico.DESDE_D1 (diagnostico.sql_d1): el valor que vale es el de ahí.
-- Los nombres de tabla van sin esquema (lo pone la conexión).
SELECT
    U."unidad_medida"   AS "unidad_medida",
    COUNT(*)            AS "lineas"
FROM (
    SELECT L."unitMsr" AS "unidad_medida"
    FROM "INV1" L
    INNER JOIN "OINV" F ON F."DocEntry" = L."DocEntry"
    WHERE F."CardCode" = 'CN1046AS'  -- @socio_d1
      AND F."CANCELED" = 'N'
      AND F."DocDate" >= '2025-01-01'  -- @desde_d1
    UNION ALL
    SELECT L."unitMsr"
    FROM "RIN1" L
    INNER JOIN "ORIN" F ON F."DocEntry" = L."DocEntry"
    WHERE F."CardCode" = 'CN1046AS'  -- @socio_d1
      AND F."CANCELED" = 'N'
      AND F."DocDate" >= '2025-01-01'  -- @desde_d1
) U
GROUP BY U."unidad_medida"
ORDER BY COUNT(*) DESC, U."unidad_medida"
