-- Diagnóstico: VENTAS neta frente a la contabilidad (libro mayor, JDT1). Solo sumas.
-- Va a la carpeta _DIAGNOSTICO (robot --diagnostico, las dos empresas); nunca se envía a la API.
-- Orden 20261204-bases-sap-037, punto A.5: el usuario eligió VENTAS neta como «la venta» si
-- cuadra con contabilidad.
--
-- Una fila por mes y cuenta de ingreso (clase 4 del PUC, "Account" LIKE '4%'), con:
--   mes, cuenta, nombre_cuenta (OACT);
--   clase                     cómo se compara con VENTAS (por el código de la cuenta, tomado del
--                             plan de cuentas de las dos empresas, archivo OACT del 2026-12-06):
--       venta              4120 (industria: SGX 412063 ferretería; SDC 412047 químicos, con
--                          descuento por volumen, fletes recuperados, maquila y otros
--                          servicios) y 4135 (comercio: SGX 413548 y 413550);
--       devolucion         4175, devoluciones y descuentos en ventas (SDC 41750510: provisión
--                          de devoluciones por rebates);
--       otro_operacional   el resto del grupo 41, hoy 4195 de SGX (otros ingresos
--                          operacionales y servicio de administración). DUDOSA: VENTAS trae
--                          esas facturas (canal OTROS INGRESOS), así que entra en la comparación;
--       financiero         4150 de SDC (intereses). DUDOSA: no es venta; no entra;
--       no_operacional     42 en adelante (no entra; sirve para ver facturas que no van a 41);
--   neto                      Crédito - Débito en moneda local, por mes de RefDate;
--   neto_factura, neto_nota_credito, neto_asiento_manual, neto_otros
--                             el mismo neto por TransType: 13, 14, 30 y los demás;
--   neto_por_fecha_documento  el mismo neto por mes del DocDate del documento de origen (OINV
--                             para 13 y ORIN para 14, por CreatedBy; los demás, su RefDate): la
--                             diferencia con neto es lo que se contabilizó en otro mes;
--   ventas_neta_mes           VENTAS neta del mes: el «Total» de queries/ventas/ventas.sql por
--                             DocDate. Es la misma en todas las cuentas del mes: no se suma.
--
-- Ventana: la de ventas_vs_reporte.sql, desde el primer día del mes de hace 15 meses hasta hoy,
-- por RefDate (y por DocDate para VENTAS y para la fecha del documento). Solo sumas por mes y
-- cuenta: ningún socio, documento ni tercero.
--
-- Corre tal cual en el Query Manager de SAP B1 (SEGUREX y HBT_SDERIVADOS): sin parámetros y con
-- nombres de tabla sin esquema (lo pone la conexión).
-- VALIDAR CON DATOS REALES: que JDT1."CreatedBy" sea el DocEntry del documento de origen en las
-- líneas de TransType 13 y 14, y que "Debit" y "Credit" estén en moneda local.
SELECT
    L."mes"                                                                     AS "mes",
    L."cuenta"                                                                  AS "cuenta",
    L."nombre_cuenta"                                                           AS "nombre_cuenta",
    L."clase"                                                                   AS "clase",
    ROUND(SUM(L."neto"), 2)                                                     AS "neto",
    ROUND(SUM(CASE WHEN L."tipo" = '13' THEN L."neto" ELSE 0 END), 2)           AS "neto_factura",
    ROUND(SUM(CASE WHEN L."tipo" = '14' THEN L."neto" ELSE 0 END), 2)           AS "neto_nota_credito",
    ROUND(SUM(CASE WHEN L."tipo" = '30' THEN L."neto" ELSE 0 END), 2)           AS "neto_asiento_manual",
    ROUND(SUM(CASE WHEN L."tipo" IN ('13', '14', '30') THEN 0 ELSE L."neto" END), 2)
                                                                                AS "neto_otros",
    ROUND(SUM(L."neto_documento"), 2)                                           AS "neto_por_fecha_documento",
    ROUND(MAX(V."ventas"), 2)                                                   AS "ventas_neta_mes"
FROM (
    -- Por mes de RefDate.
    SELECT
        TO_VARCHAR(J."RefDate", 'YYYY-MM')                                      AS "mes",
        J."Account"                                                             AS "cuenta",
        A."AcctName"                                                            AS "nombre_cuenta",
        CAST(CASE
            WHEN J."Account" LIKE '4175%' THEN 'devolucion'
            WHEN J."Account" LIKE '4120%' OR J."Account" LIKE '4135%' THEN 'venta'
            WHEN J."Account" LIKE '4150%' THEN 'financiero'
            WHEN J."Account" LIKE '41%' THEN 'otro_operacional'
            ELSE 'no_operacional'
        END AS NVARCHAR(20))                                                    AS "clase",
        J."TransType"                                                           AS "tipo",
        CAST(IFNULL(J."Credit", 0) - IFNULL(J."Debit", 0) AS DECIMAL(21, 6))    AS "neto",
        CAST(0 AS DECIMAL(21, 6))                                               AS "neto_documento"
    FROM "JDT1" J
    LEFT JOIN "OACT" A ON A."AcctCode" = J."Account"
    WHERE J."Account" LIKE '4%'
      AND J."RefDate" >= ADD_MONTHS(ADD_DAYS(CURRENT_DATE, 1 - DAYOFMONTH(CURRENT_DATE)), -15)
      AND J."RefDate" <= CURRENT_DATE

    UNION ALL

    -- Por mes del DocDate del documento de origen (facturas y notas crédito; los demás, RefDate).
    SELECT
        TO_VARCHAR(COALESCE(F."DocDate", N."DocDate", J."RefDate"), 'YYYY-MM'),
        J."Account",
        A."AcctName",
        CAST(CASE
            WHEN J."Account" LIKE '4175%' THEN 'devolucion'
            WHEN J."Account" LIKE '4120%' OR J."Account" LIKE '4135%' THEN 'venta'
            WHEN J."Account" LIKE '4150%' THEN 'financiero'
            WHEN J."Account" LIKE '41%' THEN 'otro_operacional'
            ELSE 'no_operacional'
        END AS NVARCHAR(20)),
        J."TransType",
        CAST(0 AS DECIMAL(21, 6)),
        CAST(IFNULL(J."Credit", 0) - IFNULL(J."Debit", 0) AS DECIMAL(21, 6))
    FROM "JDT1" J
    LEFT JOIN "OACT" A ON A."AcctCode" = J."Account"
    LEFT JOIN "OINV" F ON J."TransType" = '13' AND F."DocEntry" = J."CreatedBy"
    LEFT JOIN "ORIN" N ON J."TransType" = '14' AND N."DocEntry" = J."CreatedBy"
    WHERE J."Account" LIKE '4%'
      AND J."RefDate" >= ADD_MONTHS(ADD_DAYS(CURRENT_DATE, 1 - DAYOFMONTH(CURRENT_DATE)), -15)
      AND J."RefDate" <= CURRENT_DATE
      AND COALESCE(F."DocDate", N."DocDate", J."RefDate")
          >= ADD_MONTHS(ADD_DAYS(CURRENT_DATE, 1 - DAYOFMONTH(CURRENT_DATE)), -15)
) L
-- VENTAS neta por mes de DocDate: el «Total» de ventas.sql.
LEFT JOIN (
    SELECT
        TO_VARCHAR(X."DocDate", 'YYYY-MM')                                      AS "mes",
        SUM(CASE WHEN X."TaxOnly" = 'Y' THEN 0
                 ELSE ROUND(IFNULL(X."LineTotal", 0) * (1 - IFNULL(X."DiscPrcnt", 0) / 100), 2) * X."Signo"
            END)                                                                AS "ventas"
    FROM (
        SELECT 1 AS "Signo", T0."DocDate", T0."DiscPrcnt", T1."LineTotal", T1."TaxOnly"
        FROM "OINV" T0
        INNER JOIN "INV1" T1 ON T1."DocEntry" = T0."DocEntry"
        WHERE T0."DocDate" >= ADD_MONTHS(ADD_DAYS(CURRENT_DATE, 1 - DAYOFMONTH(CURRENT_DATE)), -15)
          AND T0."DocDate" <= CURRENT_DATE

        UNION ALL

        SELECT -1 AS "Signo", T0."DocDate", T0."DiscPrcnt", T1."LineTotal", T1."TaxOnly"
        FROM "ORIN" T0
        INNER JOIN "RIN1" T1 ON T1."DocEntry" = T0."DocEntry"
        WHERE T0."DocDate" >= ADD_MONTHS(ADD_DAYS(CURRENT_DATE, 1 - DAYOFMONTH(CURRENT_DATE)), -15)
          AND T0."DocDate" <= CURRENT_DATE
    ) X
    GROUP BY TO_VARCHAR(X."DocDate", 'YYYY-MM')
) V ON V."mes" = L."mes"
GROUP BY L."mes", L."cuenta", L."nombre_cuenta", L."clase"
ORDER BY L."mes", L."cuenta"
