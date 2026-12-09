-- Diagnóstico: por qué VENTAS no suma lo mismo que el reporte «ventas detalladas» de SAP.
-- Va a la carpeta _DIAGNOSTICO (robot --diagnostico, las dos empresas); nunca se envía a la API.
-- Orden 20261204-bases-sap-036, pedido del Panel 20261204-panel-005: v_ventas de Segurex suma
-- menos que la columna «Total» del reporte todos los meses.
--
-- El reporte es la consulta guardada «VENTAS_DETALLADAS(Fecha Inicio / Fin)» de Segurex
-- (OUQR, IntrnalKey 421 en el archivo del 2026-11-29). Filtra por DocDate, igual que VENTAS, y
-- su «Total» resta el descuento de la línea y el global del documento, igual que VENTAS. La
-- diferencia está en sus uniones:
--   * LEFT JOIN CRD1 con WHERE AdresType = 'S': una fila por cada DIRECCIÓN DE ENVÍO del
--     cliente, así que la línea sale repetida tantas veces como direcciones de envío tenga el
--     cliente, y no sale si no tiene ninguna;
--   * INNER JOIN ITM1 con OPLN."ListName" = 'LISTA PUBLICO': no sale la línea sin artículo o
--     cuyo artículo no tiene precio en esa lista (y saldría repetida si tuviera varios);
--   * INNER JOIN OITM, OSLP, OCRD y OCRG: no sale la línea sin artículo, vendedor o grupo.
--
-- Por cada línea de VENTAS (facturas y notas débito de OINV/INV1 con signo +, notas crédito de
-- ORIN/RIN1 con signo -) en la ventana, esta consulta calcula:
--   total_robot     el «Total» de queries/ventas/ventas.sql;
--   total_formula   el «Total» de la línea con la fórmula del reporte, una sola vez;
--   filas_reporte   cuántas veces sale la línea en el reporte (direcciones de envío del cliente
--                   por precios en la lista pública del artículo; 0 si falta una unión).
-- Y suma por mes de DocDate y canal (grupo actual del cliente, OCRG, como VENTAS):
--   lineas, total_robot;
--   lineas_sin_fila_en_reporte, total_robot_sin_fila_en_reporte  las que el reporte no trae;
--   lineas_repetidas_en_reporte, total_extra_por_repeticion      las que trae más de una vez y
--                                                                cuánto suman las copias;
--   total_formula_reporte  todas las líneas una vez, con la fórmula del reporte;
--   filas_reporte, total_reporte  lo que suma el reporte: debe dar su columna «Total»;
--   lineas_solo_impuesto, total_formula_solo_impuesto  las líneas de solo impuesto
--                                                      (TaxOnly = 'Y'), que VENTAS deja en 0,
--                                                      con la fórmula del reporte, una vez;
--   lineas_sin_fila_servicio, total_robot_sin_fila_servicio  de las que el reporte no trae, las
--                                                            de documentos de servicio
--                                                            (DocType = 'S', sin artículo).
-- (Las cuatro últimas, orden 20261204-bases-sap-037: explican el resto de la diferencia.)
-- Así: total_reporte = total_formula_reporte - (fórmula de las líneas sin fila) + extra por
-- repetición, y la diferencia de fórmula es total_formula_reporte - total_robot.
--
-- Ventana: desde el primer día del mes de hace 15 meses hasta hoy, por DocDate. Solo sumas por
-- mes y canal: ningún cliente, documento ni artículo.
--
-- Corre tal cual en el Query Manager de SAP B1 (SEGUREX y HBT_SDERIVADOS): sin parámetros y con
-- nombres de tabla sin esquema (lo pone la conexión). En Derivados replica la consulta de
-- Segurex: el reporte de Derivados puede ser otro.
-- VALIDAR CON DATOS REALES: que total_reporte de Segurex dé la columna «Total» del reporte por
-- mes y canal (por ejemplo, 2026-10 CONS. INSTITUCIONAL) y total_robot la de v_ventas; y que la
-- lista pública se llame 'LISTA PUBLICO' en la empresa.
SELECT
    R."mes"                                                                     AS "mes",
    R."canal"                                                                   AS "canal",
    COUNT(*)                                                                    AS "lineas",
    ROUND(SUM(R."total_robot"), 2)                                              AS "total_robot",
    SUM(CASE WHEN R."filas_reporte" = 0 THEN 1 ELSE 0 END)                      AS "lineas_sin_fila_en_reporte",
    ROUND(SUM(CASE WHEN R."filas_reporte" = 0 THEN R."total_robot" ELSE 0 END), 2)
                                                                                AS "total_robot_sin_fila_en_reporte",
    SUM(CASE WHEN R."filas_reporte" > 1 THEN 1 ELSE 0 END)                      AS "lineas_repetidas_en_reporte",
    ROUND(SUM(CASE WHEN R."filas_reporte" > 1
                   THEN R."total_formula" * (R."filas_reporte" - 1) ELSE 0 END), 2)
                                                                                AS "total_extra_por_repeticion",
    ROUND(SUM(R."total_formula"), 2)                                            AS "total_formula_reporte",
    SUM(R."filas_reporte")                                                      AS "filas_reporte",
    ROUND(SUM(R."total_formula" * R."filas_reporte"), 2)                        AS "total_reporte",
    SUM(CASE WHEN R."solo_impuesto" = 'Y' THEN 1 ELSE 0 END)                    AS "lineas_solo_impuesto",
    ROUND(SUM(CASE WHEN R."solo_impuesto" = 'Y' THEN R."total_formula" ELSE 0 END), 2)
                                                                                AS "total_formula_solo_impuesto",
    SUM(CASE WHEN R."filas_reporte" = 0 AND R."tipo_documento" = 'S' THEN 1 ELSE 0 END)
                                                                                AS "lineas_sin_fila_servicio",
    ROUND(SUM(CASE WHEN R."filas_reporte" = 0 AND R."tipo_documento" = 'S'
                   THEN R."total_robot" ELSE 0 END), 2)                         AS "total_robot_sin_fila_servicio"
FROM (
    SELECT
        TO_VARCHAR(X."DocDate", 'YYYY-MM')                                      AS "mes",
        T7."GroupName"                                                          AS "canal",
        X."TaxOnly"                                                             AS "solo_impuesto",
        X."DocType"                                                             AS "tipo_documento",
        -- «Total» de queries/ventas/ventas.sql.
        CASE WHEN X."TaxOnly" = 'Y' THEN 0
             ELSE ROUND(IFNULL(X."LineTotal", 0) * (1 - IFNULL(X."DiscPrcnt", 0) / 100), 2) * X."Signo"
        END                                                                     AS "total_robot",
        -- «Total» de VENTAS_DETALLADAS, tal cual (también en las líneas de solo impuesto).
        X."Quantity" * (CASE
            WHEN X."DescLinea" IS NULL
                THEN X."PriceBefDi" - X."PriceBefDi" * (X."DiscPrcnt" / 100)
            WHEN X."DocCur" = 'USD'
                THEN (X."Price" - X."Price" * (X."DiscPrcnt" / 100)) * X."DocRate"
            ELSE (X."PriceBefDi" - X."PriceBefDi" * (X."DescLinea" / 100))
                 - (X."PriceBefDi" - X."PriceBefDi" * (X."DescLinea" / 100)) * (X."DiscPrcnt" / 100)
        END) * X."Signo"                                                        AS "total_formula",
        -- Filas de la línea en el reporte: 0 si falta una de sus uniones internas.
        CASE WHEN T2."CardCode" IS NULL OR T3."SlpCode" IS NULL OR T4."ItemCode" IS NULL
                  OR T7."GroupCode" IS NULL THEN 0
             ELSE COALESCE(E."n", 0) * COALESCE(P."n", 0)
        END                                                                     AS "filas_reporte"
    FROM (
        -- Facturas y notas débito: signo positivo.
        SELECT
            1 AS "Signo", T0."DocDate", T0."CardCode", T0."SlpCode", T0."DiscPrcnt", T0."DocCur",
            T0."DocRate", T0."DocType", T1."ItemCode", T1."Quantity", T1."Price", T1."PriceBefDi",
            T1."DiscPrcnt" AS "DescLinea", T1."LineTotal", T1."TaxOnly"
        FROM "OINV" T0
        INNER JOIN "INV1" T1 ON T1."DocEntry" = T0."DocEntry"
        WHERE T0."DocDate" >= ADD_MONTHS(ADD_DAYS(CURRENT_DATE, 1 - DAYOFMONTH(CURRENT_DATE)), -15)
          AND T0."DocDate" <= CURRENT_DATE

        UNION ALL

        -- Notas crédito: signo negativo.
        SELECT
            -1 AS "Signo", T0."DocDate", T0."CardCode", T0."SlpCode", T0."DiscPrcnt", T0."DocCur",
            T0."DocRate", T0."DocType", T1."ItemCode", T1."Quantity", T1."Price", T1."PriceBefDi",
            T1."DiscPrcnt" AS "DescLinea", T1."LineTotal", T1."TaxOnly"
        FROM "ORIN" T0
        INNER JOIN "RIN1" T1 ON T1."DocEntry" = T0."DocEntry"
        WHERE T0."DocDate" >= ADD_MONTHS(ADD_DAYS(CURRENT_DATE, 1 - DAYOFMONTH(CURRENT_DATE)), -15)
          AND T0."DocDate" <= CURRENT_DATE
    ) X
    LEFT JOIN "OCRD" T2 ON T2."CardCode" = X."CardCode"
    LEFT JOIN "OSLP" T3 ON T3."SlpCode" = X."SlpCode"
    LEFT JOIN "OITM" T4 ON T4."ItemCode" = X."ItemCode"
    LEFT JOIN "OCRG" T7 ON T7."GroupCode" = T2."GroupCode"
    -- Direcciones de envío de cada cliente.
    LEFT JOIN (
        SELECT C."CardCode" AS "socio", COUNT(*) AS "n"
        FROM "CRD1" C
        WHERE C."AdresType" = 'S'
        GROUP BY C."CardCode"
    ) E ON E."socio" = X."CardCode"
    -- Precios de cada artículo en la lista pública.
    LEFT JOIN (
        SELECT I."ItemCode" AS "articulo", COUNT(*) AS "n"
        FROM "ITM1" I
        INNER JOIN "OPLN" O ON O."ListNum" = I."PriceList"
        WHERE O."ListName" = 'LISTA PUBLICO'
        GROUP BY I."ItemCode"
    ) P ON P."articulo" = X."ItemCode"
) R
GROUP BY R."mes", R."canal"
ORDER BY R."mes", R."canal"
