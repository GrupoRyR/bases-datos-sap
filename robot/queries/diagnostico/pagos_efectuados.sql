-- Diagnóstico: cómo se registran los pagos efectuados (OVPM y sus líneas VPM2). Solo conteos,
-- sumas y configuración. Va a la carpeta _DIAGNOSTICO (robot --diagnostico, las dos empresas);
-- nunca se envía a la API. Orden 20261214-bases-sap-053, pregunta de Tesorería
-- 20261214-tesoreria-013.
--
-- Pagos: OVPM no cancelados (Canceled = 'N') con DocDate en los últimos 182 días, hasta hoy.
-- Filas seccion;clave;pagos;total. total es la suma en moneda local, redondeada a pesos; el total
-- de un pago es CashSum + CreditSum + CheckSum + TrsfrSum (VALIDAR CON DATOS REALES: que sea el
-- DocTotal del pago).
--   doc_type              una fila por DocType (S proveedor, C cliente, A cuenta, cualquier otro).
--   cruce                 solo los pagos con DocType = 'S', por caso (excluyentes, en este orden):
--                         con_facturas      alguna línea de VPM2 con InvType = 18;
--                         a_cuenta          sin líneas en VPM2, o PayNoDoc = 'Y';
--                         solo_otras_lineas con líneas, ninguna con InvType = 18.
--                         Y la fila mixto: con líneas de InvType = 18 y NoDocSum > 0 (también
--                         cuenta en con_facturas).
--   medio                 una fila por medio de pago con algún pago: transferencia (TrsfrSum),
--                         efectivo (CashSum), cheque (CheckSum), tarjeta (CreditSum). Un pago
--                         con dos medios cuenta en los dos; total es la suma de ese medio.
--   cuenta_transferencia  los pagos con TrsfrSum <> 0, por TrsfrAcct (la cuenta de mayor del
--                         banco propio: configuración, no un dato del tercero) y DocType, con
--                         clave <TrsfrAcct>|<DocType>; total es la suma de TrsfrSum.
--   muestra               hasta 3 pagos por caso y DocType, del más reciente al más antiguo:
--                         clave <caso>|<DocNum>|<DocDate aaaa-mm-dd>|<DocType>|<con líneas de
--                         InvType = 18, Y/N>; pagos = 1 y total vacío. El caso se calcula como en
--                         cruce también para los pagos que no son de proveedor.
-- Nada más: ningún CardCode, CardName, NIT, referencia, comentario ni número de cuenta bancaria.
--
-- VPM2 no está en el catálogo de columnas: VALIDAR CON EL CATÁLOGO sus nombres, DocNum (el
-- DocEntry del pago) e InvType (el tipo del documento pagado; 18 = factura de proveedor; se
-- compara como texto, '18'). Las columnas de OVPM sí están en el catálogo.
--
-- Corre tal cual en el Query Manager de SAP B1 (SEGUREX y HBT_SDERIVADOS): sin parámetros
-- y con nombres de tabla sin esquema (lo pone la conexión).
SELECT
    X."seccion"                                   AS "seccion",
    X."clave"                                     AS "clave",
    COUNT(X."DocEntry")                           AS "pagos",
    CAST(ROUND(SUM(X."importe"), 0) AS BIGINT)    AS "total"
FROM (
    -- Cada pago una vez por cada vista (S) en la que entra.
    SELECT
        S."seccion",
        S."orden",
        P."DocEntry",
        CASE S."vista"
            WHEN 'doc_type' THEN P."DocType"
            WHEN 'cruce'    THEN P."caso"
            WHEN 'mixto'    THEN 'mixto'
            WHEN 'cuenta'   THEN IFNULL(P."TrsfrAcct", '') || '|' || P."DocType"
            WHEN 'muestra'  THEN P."caso" || '|' || CAST(P."DocNum" AS NVARCHAR(20)) || '|'
                                 || TO_VARCHAR(P."DocDate", 'YYYY-MM-DD') || '|' || P."DocType" || '|'
                                 || P."con_facturas"
            ELSE S."vista"  -- medio: transferencia, efectivo, cheque o tarjeta
        END AS "clave",
        -- La muestra va en el orden de reciente; las demás vistas, en 0.
        CASE WHEN S."vista" = 'muestra' THEN P."caso" || '|' || P."DocType" ELSE '' END AS "grupo",
        CASE WHEN S."vista" = 'muestra' THEN P."reciente" ELSE 0 END AS "reciente",
        CASE S."vista"
            WHEN 'transferencia' THEN P."TrsfrSum"
            WHEN 'cuenta'        THEN P."TrsfrSum"
            WHEN 'efectivo'      THEN P."CashSum"
            WHEN 'cheque'        THEN P."CheckSum"
            WHEN 'tarjeta'       THEN P."CreditSum"
            WHEN 'muestra'       THEN NULL
            ELSE P."total"
        END AS "importe"
    FROM (
        -- Los pagos de la ventana con su total y su puesto en la muestra.
        SELECT
            P0."DocEntry", P0."DocNum", P0."DocType", P0."DocDate", P0."TrsfrAcct",
            P0."CashSum", P0."CreditSum", P0."CheckSum", P0."TrsfrSum",
            P0."caso", P0."con_facturas", P0."mixto",
            P0."CashSum" + P0."CreditSum" + P0."CheckSum" + P0."TrsfrSum" AS "total",
            ROW_NUMBER() OVER (PARTITION BY P0."caso", P0."DocType"
                               ORDER BY P0."DocDate" DESC, P0."DocEntry" DESC) AS "reciente"
        FROM (
            SELECT
                T0."DocEntry",
                T0."DocNum",
                T0."DocType",
                T0."DocDate",
                T0."TrsfrAcct",
                IFNULL(T0."CashSum", 0)   AS "CashSum",
                IFNULL(T0."CreditSum", 0) AS "CreditSum",
                IFNULL(T0."CheckSum", 0)  AS "CheckSum",
                IFNULL(T0."TrsfrSum", 0)  AS "TrsfrSum",
                CASE WHEN IFNULL(L."lineas_factura", 0) > 0 THEN 'con_facturas'
                     WHEN IFNULL(L."lineas", 0) = 0 OR T0."PayNoDoc" = 'Y' THEN 'a_cuenta'
                     ELSE 'solo_otras_lineas'
                END AS "caso",
                CASE WHEN IFNULL(L."lineas_factura", 0) > 0 THEN 'Y' ELSE 'N' END AS "con_facturas",
                CASE WHEN IFNULL(L."lineas_factura", 0) > 0 AND IFNULL(T0."NoDocSum", 0) > 0
                     THEN 1 ELSE 0
                END AS "mixto"
            FROM "OVPM" T0
            LEFT JOIN (
                -- VALIDAR CON EL CATÁLOGO: VPM2."DocNum" e VPM2."InvType".
                SELECT
                    V."DocNum",
                    COUNT(V."DocNum")                                AS "lineas",
                    COUNT(CASE WHEN V."InvType" = '18' THEN 1 END)   AS "lineas_factura"
                FROM "VPM2" V
                GROUP BY V."DocNum"
            ) L ON L."DocNum" = T0."DocEntry"
            WHERE T0."Canceled" = 'N'
              AND T0."DocDate" >= ADD_DAYS(CURRENT_DATE, -182)
              AND T0."DocDate" <= CURRENT_DATE
        ) P0
    ) P
    INNER JOIN (
        -- Las vistas: su sección, su orden en el CSV y qué pagos entran (ON de abajo).
        SELECT CAST('doc_type' AS NVARCHAR(30)) AS "seccion",
               CAST('doc_type' AS NVARCHAR(20)) AS "vista", 1 AS "orden" FROM "DUMMY"
        UNION ALL SELECT 'cruce', 'cruce', 2 FROM "DUMMY"
        UNION ALL SELECT 'cruce', 'mixto', 3 FROM "DUMMY"
        UNION ALL SELECT 'medio', 'transferencia', 4 FROM "DUMMY"
        UNION ALL SELECT 'medio', 'efectivo', 4 FROM "DUMMY"
        UNION ALL SELECT 'medio', 'cheque', 4 FROM "DUMMY"
        UNION ALL SELECT 'medio', 'tarjeta', 4 FROM "DUMMY"
        UNION ALL SELECT 'cuenta_transferencia', 'cuenta', 5 FROM "DUMMY"
        UNION ALL SELECT 'muestra', 'muestra', 6 FROM "DUMMY"
    ) S
       ON S."vista" = 'doc_type'
       OR (S."vista" = 'cruce'         AND P."DocType" = 'S')
       OR (S."vista" = 'mixto'         AND P."DocType" = 'S' AND P."mixto" = 1)
       OR (S."vista" = 'transferencia' AND P."TrsfrSum" <> 0)
       OR (S."vista" = 'efectivo'      AND P."CashSum" <> 0)
       OR (S."vista" = 'cheque'        AND P."CheckSum" <> 0)
       OR (S."vista" = 'tarjeta'       AND P."CreditSum" <> 0)
       OR (S."vista" = 'cuenta'        AND P."TrsfrSum" <> 0)
       OR (S."vista" = 'muestra'       AND P."reciente" <= 3)
) X
GROUP BY X."orden", X."seccion", X."grupo", X."reciente", X."clave"
ORDER BY X."orden", X."grupo", X."reciente", X."clave"
