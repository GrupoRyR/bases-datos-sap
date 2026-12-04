-- Diagnóstico: si las facturas y notas crédito traen la ciudad de envío. Solo conteos.
-- Va a la carpeta _DIAGNOSTICO (robot --diagnostico, las dos empresas); nunca se envía a la API.
-- Orden 20261204-bases-sap-036, pedido del Panel 20261204-panel-004 punto 3: hoy "Ciudad envío"
-- de VENTAS va en NULL. Hay dos candidatas en la tabla de direcciones del documento
-- (INV12 de las facturas, RIN12 de las notas crédito):
--   CityS          la ciudad de envío estándar de SAP;
--   U_HBT_MunMedS  el municipio de envío (campo de usuario), que el reporte VENTAS_DETALLADAS
--                  de Segurex muestra como «CIUDAD ENVIO» con el nombre de @HBT_MUNICIPIO.
--
-- Una fila por tipo de documento (factura, nota_credito) con:
--   documentos             documentos en la ventana;
--   con_fila_direccion     con fila en INV12/RIN12;
--   con_citys              CityS no vacía;
--   con_municipio          U_HBT_MunMedS no vacío;
--   municipio_con_nombre   U_HBT_MunMedS que está en @HBT_MUNICIPIO;
--   citys_igual_municipio  CityS igual al nombre del municipio (sin mayúsculas ni espacios).
-- Ningún nombre de ciudad, cliente ni documento sale de HANA.
--
-- Ventana: la de ventas_vs_reporte.sql, desde el primer día del mes de hace 15 meses hasta hoy,
-- por DocDate.
-- Corre tal cual en el Query Manager de SAP B1 (SEGUREX y HBT_SDERIVADOS): sin parámetros y con
-- nombres de tabla sin esquema (lo pone la conexión).
-- VALIDAR CON DATOS REALES: que INV12/RIN12 tengan una fila por documento (DocEntry) y que
-- U_HBT_MunMedS guarde el Code de @HBT_MUNICIPIO (el catálogo lo muestra en las dos empresas).
SELECT
    D."tipo"                                                                    AS "tipo",
    COUNT(*)                                                                    AS "documentos",
    SUM(D."con_fila")                                                           AS "con_fila_direccion",
    SUM(CASE WHEN LENGTH(TRIM(D."ciudad")) > 0 THEN 1 ELSE 0 END)               AS "con_citys",
    SUM(CASE WHEN LENGTH(TRIM(D."municipio")) > 0 THEN 1 ELSE 0 END)            AS "con_municipio",
    SUM(CASE WHEN M."Code" IS NOT NULL THEN 1 ELSE 0 END)                       AS "municipio_con_nombre",
    SUM(CASE WHEN M."Code" IS NOT NULL AND LENGTH(TRIM(D."ciudad")) > 0
                  AND UPPER(TRIM(D."ciudad")) = UPPER(TRIM(M."Name")) THEN 1 ELSE 0 END)
                                                                                AS "citys_igual_municipio"
FROM (
    SELECT
        CAST('factura' AS NVARCHAR(20))                         AS "tipo",
        CASE WHEN T1."DocEntry" IS NULL THEN 0 ELSE 1 END       AS "con_fila",
        T1."CityS"                                              AS "ciudad",
        T1."U_HBT_MunMedS"                                      AS "municipio"
    FROM "OINV" T0
    LEFT JOIN "INV12" T1 ON T1."DocEntry" = T0."DocEntry"
    WHERE T0."DocDate" >= ADD_MONTHS(ADD_DAYS(CURRENT_DATE, 1 - DAYOFMONTH(CURRENT_DATE)), -15)
      AND T0."DocDate" <= CURRENT_DATE

    UNION ALL

    SELECT
        'nota_credito',
        CASE WHEN T1."DocEntry" IS NULL THEN 0 ELSE 1 END,
        T1."CityS",
        T1."U_HBT_MunMedS"
    FROM "ORIN" T0
    LEFT JOIN "RIN12" T1 ON T1."DocEntry" = T0."DocEntry"
    WHERE T0."DocDate" >= ADD_MONTHS(ADD_DAYS(CURRENT_DATE, 1 - DAYOFMONTH(CURRENT_DATE)), -15)
      AND T0."DocDate" <= CURRENT_DATE
) D
LEFT JOIN "@HBT_MUNICIPIO" M ON M."Code" = D."municipio"
GROUP BY D."tipo"
ORDER BY D."tipo"
